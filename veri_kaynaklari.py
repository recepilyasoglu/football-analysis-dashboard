"""Scout panosunun canlı veri katmanı.

Hiçbir veri dosyada tutulmaz: istatistikler Understat'tan, yaşlar ve kaleci
istatistikleri FBref'ten, her çalıştırmada canlı olarak çekilir. İki site de
Cloudflare arkasında olduğu için istekler ScraperAPI üzerinden gider.

Bu modül Streamlit'e bağlı değildir; böylece tek başına test edilebilir.
"""
import difflib
import json
import re
import time
import unicodedata
from datetime import date
from io import StringIO

import pandas as pd
import requests

LIGLER = {
    'EPL': 'ENG-Premier League',
    'La_liga': 'ESP-La Liga',
    'Bundesliga': 'GER-Bundesliga',
    'Serie_A': 'ITA-Serie A',
    'Ligue_1': 'FRA-Ligue 1',
}

FBREF_STANDART_URL = "https://fbref.com/en/comps/Big5/stats/players/Big-5-European-Leagues-Stats"
FBREF_KALECI_URL = "https://fbref.com/en/comps/Big5/keepers/players/Big-5-European-Leagues-Stats"
SCRAPER_API_URL = "https://api.scraperapi.com"


class VeriHatasi(Exception):
    """Bir kaynaktan veri alınamadığında fırlatılır."""


class UnderstatBakimda(VeriHatasi):
    """Understat tüm adreslerde bakım sayfası ("We will come back soon") gösteriyor."""


BAKIM_IFADESI = "we will come back soon"


def bakim_kontrol(metin):
    if BAKIM_IFADESI in (metin or "").lower():
        raise UnderstatBakimda("Understat şu anda bakım sayfası gösteriyor (\"We will come back soon\"), veri vermiyor.")


# --- YARDIMCILAR ---------------------------------------------------------

def super_temizle(isim):
    """İsimleri karşılaştırılabilir hale getirir: küçük harf, aksansız, sadece a-z."""
    if pd.isna(isim):
        return ""
    t = str(isim).lower()
    t = ''.join(c for c in unicodedata.normalize('NFD', t) if unicodedata.category(c) != 'Mn')
    t = t.replace('ı', 'i').replace('ö', 'o').replace('ü', 'u').replace('ş', 's').replace('ğ', 'g').replace('ç', 'c')
    return re.sub(r'[^a-z]', '', t)


def guncel_sezon(bugun=None):
    """Understat sezonu başladığı yılla adlandırır: Aralık 2026 -> '2026', Mart 2027 -> '2026'."""
    bugun = bugun or date.today()
    return str(bugun.year if bugun.month >= 7 else bugun.year - 1)


TARAYICI_BASLIKLARI = {
    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) '
                  'Chrome/131.0.0.0 Safari/537.36',
    'Accept-Language': 'en-US,en;q=0.9',
}


def sayfa_getir(url, api_key, basliklar=None, oturum=None, premium=True, timeout=70, deneme=2):
    """Sayfayı ScraperAPI üzerinden getirir ve metnini döndürür.

    basliklar: siteye iletilecek özel HTTP başlıkları (ScraperAPI'de keep_headers=true ile gider).
    oturum: aynı sayıyla yapılan istekler ScraperAPI'de aynı proxy'yi kullanır (sticky session).
    """
    if not api_key:
        raise VeriHatasi("ScraperAPI anahtarı tanımlı değil.")
    params = {'api_key': api_key, 'url': url}
    if premium:
        params['premium'] = 'true'
    if basliklar:
        params['keep_headers'] = 'true'
    if oturum is not None:
        params['session_number'] = str(oturum)
    son_hata = None
    for i in range(deneme):
        try:
            r = requests.get(SCRAPER_API_URL, params=params, headers=basliklar or None, timeout=timeout)
            if r.status_code == 200 and r.text:
                return r.text
            son_hata = f"HTTP {r.status_code}"
            if r.status_code in (401, 403):   # anahtar hatalı ya da kredi bitmiş: tekrar denemenin anlamı yok
                break
        except requests.RequestException as e:
            son_hata = type(e).__name__
        if i + 1 < deneme:
            time.sleep(3)
    raise VeriHatasi(f"{url} alınamadı ({son_hata})")


# --- UNDERSTAT -------------------------------------------------------------
# Understat 2025'te oyuncu verisini sayfanın içinden çıkarıp ayrı bir JSON adresine taşıdı:
#   https://understat.com/getLeagueData/<lig>/<sezon>  ->  {"players": [...], "teams": {...}, "dates": [...]}
# Bu adres sadece "X-Requested-With: XMLHttpRequest" başlığıyla (tarayıcının arka plan isteği gibi) yanıt verir.

def understat_json_ayikla(metin):
    """getLeagueData yanıtından oyuncu listesini alır."""
    bakim_kontrol(metin)
    try:
        veri = json.loads(metin)
    except ValueError:
        baslik = re.search(r"<title[^>]*>(.*?)</title>", metin or "", re.S | re.I)
        ipucu = f'başlığı "{baslik.group(1).strip()[:60]}" olan bir sayfa' if baslik else f"{len(metin or '')} karakterlik JSON olmayan bir yanıt"
        raise VeriHatasi(f"Understat JSON yerine {ipucu} döndürdü.")
    oyuncular = veri.get('players') if isinstance(veri, dict) else None
    if not isinstance(oyuncular, list):
        raise VeriHatasi("Understat yanıtında oyuncu listesi yok.")
    return oyuncular


def understat_oyunculari_ayikla(html):
    """Eski düzen: lig sayfasındaki playersData JSON'unu listeye çevirir."""
    bakim_kontrol(html)
    m = re.search(r"var\s+playersData\s*=\s*JSON\.parse\((['\"])(.*?)\1\)", html, re.S)
    if not m:
        raise VeriHatasi("Sayfada playersData bulunamadı.")
    ham = m.group(2)
    return json.loads(bytes(ham, 'utf-8').decode('unicode_escape'))


def understat_lig_cek(kod, sezon, api_key, getir=None, oturum=None):
    """Bir ligin oyuncularını çeker: önce JSON adresi, olmazsa lig sayfası."""
    getir = getir or sayfa_getir
    lig_url = f"https://understat.com/league/{kod}/{sezon}"
    json_url = f"https://understat.com/getLeagueData/{kod}/{sezon}"
    json_basliklari = dict(TARAYICI_BASLIKLARI, **{
        'X-Requested-With': 'XMLHttpRequest',
        'Accept': 'application/json, text/javascript, */*; q=0.01',
        'Referer': lig_url,
    })
    hatalar = []
    try:
        return understat_json_ayikla(getir(json_url, api_key, basliklar=json_basliklari, oturum=oturum))
    except UnderstatBakimda:
        raise
    except VeriHatasi as e:
        hatalar.append(f"JSON: {e}")
    # Yedek yol: lig sayfasını aynı oturumla aç (çerezler oluşsun), sayfada veri varsa onu kullan,
    # yoksa JSON adresini bir kez daha dene.
    try:
        html = getir(lig_url, api_key, oturum=oturum)
        try:
            return understat_oyunculari_ayikla(html)
        except UnderstatBakimda:
            raise
        except VeriHatasi:
            pass
        return understat_json_ayikla(getir(json_url, api_key, basliklar=json_basliklari, oturum=oturum))
    except UnderstatBakimda:
        raise
    except VeriHatasi as e:
        hatalar.append(f"sayfa: {e}")
    raise VeriHatasi(" / ".join(hatalar))


def understat_cek(api_key, sezon=None, getir=None):
    """5 ligin oyuncu istatistiklerini çeker. (DataFrame, uyarı listesi) döndürür."""
    sezon = sezon or guncel_sezon()
    tum, uyarilar = [], []
    for sira, (kod, ad) in enumerate(LIGLER.items()):
        try:
            oyuncular = understat_lig_cek(kod, sezon, api_key, getir=getir, oturum=int(time.time()) % 100000 + sira)
        except UnderstatBakimda:
            raise   # site tamamen kapalı: kalan liglere boşuna ScraperAPI kredisi harcama
        except (VeriHatasi, ValueError) as e:
            uyarilar.append(f"{ad}: {e}")
            continue
        for o in oyuncular:
            o['league'] = ad
            o['player'] = o.pop('player_name', None)
        tum.extend(oyuncular)

    df = pd.DataFrame(tum)
    if df.empty:
        return df, uyarilar
    df = df.rename(columns={'team_title': 'team', 'time': 'minutes'})
    for col in ['goals', 'assists', 'shots', 'key_passes', 'xG', 'xA', 'xGChain', 'xGBuildup', 'minutes']:
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors='coerce').fillna(0)
    df.columns = [c.strip().lower() for c in df.columns]
    for col in ['goals', 'assists']:
        if col in df.columns:
            df[col] = df[col].astype(int)
    return df, uyarilar


# --- FBREF -----------------------------------------------------------------

def fbref_tablosu_ayikla(html, tablo_id):
    """FBref sayfasından id'si verilen tabloyu okur.

    FBref bazı tabloları HTML yorumu içine saklar, iki satırlı başlık kullanır ve
    her 25 satırda başlığı tekrarlar; bunların hepsi burada temizlenir.
    """
    html = html.replace('<!--', '').replace('-->', '')
    try:
        tablolar = pd.read_html(StringIO(html), attrs={'id': tablo_id})
    except ValueError:
        raise VeriHatasi(f"FBref sayfasında '{tablo_id}' tablosu bulunamadı.")
    df = tablolar[0]
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = [c[-1] for c in df.columns]
    # Tekrarlanan kolon adlarını pandas'ın CSV'deki gibi ".1", ".2" ile ayır (ör. iki tane Save%)
    goruldu, yeni = {}, []
    for c in df.columns:
        c = str(c).strip()
        if c in goruldu:
            goruldu[c] += 1
            yeni.append(f"{c}.{goruldu[c]}")
        else:
            goruldu[c] = 0
            yeni.append(c)
    df.columns = yeni
    if 'Rk' in df.columns:
        df = df[df['Rk'].astype(str) != 'Rk']
    if 'Player' in df.columns:
        df = df[df['Player'].notna() & (df['Player'].astype(str) != 'Player')]
    return df.reset_index(drop=True)


def fbref_yas_coz(yas, dogum_yili=None, bugun=None):
    """FBref yaşını sayıya çevirir. "25-276" (yıl-gün) -> 25. Yoksa doğum yılından tahmin eder."""
    if pd.notna(yas):
        parca = str(yas).split('-')[0].strip()
        if parca.isdigit():
            return int(parca)
    if pd.notna(dogum_yili) and str(dogum_yili).strip().isdigit():
        return (bugun or date.today()).year - int(str(dogum_yili).strip())
    return pd.NA


def fbref_yaslari_cek(api_key, getir=None):
    """5 ligdeki tüm oyuncuların yaşını {temiz_isim: yaş} olarak döndürür."""
    getir = getir or sayfa_getir
    df = fbref_tablosu_ayikla(getir(FBREF_STANDART_URL, api_key), 'stats_standard')
    if 'Player' not in df.columns or not ({'Age', 'Born'} & set(df.columns)):
        raise VeriHatasi(f"FBref oyuncu tablosunda Player/Age kolonları yok: {list(df.columns)[:12]}")
    sozluk = {}
    for isim, yas, dogum in zip(df['Player'], df.get('Age', pd.Series([pd.NA] * len(df))), df.get('Born', pd.Series([pd.NA] * len(df)))):
        anahtar = super_temizle(isim)
        y = fbref_yas_coz(yas, dogum)
        if anahtar and pd.notna(y) and anahtar not in sozluk:
            sozluk[anahtar] = y
    return sozluk


def fbref_kalecileri_cek(api_key, getir=None):
    """Kaleci istatistiklerini (gol, kurtarış, kurtarış %, gol yemeden) çeker."""
    getir = getir or sayfa_getir
    df = fbref_tablosu_ayikla(getir(FBREF_KALECI_URL, api_key), 'stats_keeper')
    df.columns = [c.lower().replace('%', '_percent') for c in df.columns]
    if 'player' not in df.columns:
        raise VeriHatasi("FBref kaleci tablosunda Player kolonu yok.")
    df['merge_key'] = df['player'].apply(super_temizle)
    kolonlar = [c for c in ['merge_key', 'ga', 'ga90', 'saves', 'save_percent', 'cs', 'age', 'born'] if c in df.columns]
    df_k = df[kolonlar].copy()
    for c in ['ga', 'ga90', 'saves', 'save_percent', 'cs']:
        if c in df_k.columns:
            df_k[c] = pd.to_numeric(df_k[c], errors='coerce')
    df_k['age_gk'] = [fbref_yas_coz(a, b) for a, b in zip(df_k.get('age', [pd.NA] * len(df_k)), df_k.get('born', [pd.NA] * len(df_k)))]
    df_k = df_k.drop(columns=[c for c in ['age', 'born'] if c in df_k.columns])
    df_k['is_gk'] = True
    # Sezon içinde takım değiştiren kaleci FBref'te iki satır olur: ilkini al
    return df_k[df_k['merge_key'] != ''].drop_duplicates(subset='merge_key').reset_index(drop=True)


# --- BİRLEŞTİRME -------------------------------------------------------------

def yaslari_ekle(df, yas_sozlugu, cutoff=0.80):
    """Her oyuncuya yaş ekler: önce birebir isim, sonra bulanık eşleşme."""
    anahtarlar = list(yas_sozlugu.keys())
    yaslar = []
    for k in df['merge_key']:
        if k in yas_sozlugu:
            yaslar.append(yas_sozlugu[k])
            continue
        m = difflib.get_close_matches(k, anahtarlar, n=1, cutoff=cutoff) if k else []
        yaslar.append(yas_sozlugu[m[0]] if m else pd.NA)
    df['Age'] = pd.array(yaslar, dtype='Int64')
    return df


def kalecileri_ekle(df, df_k, cutoff=0.85):
    """Kaleci istatistiklerini bağlar. Bulanık eşleşme sadece Understat'ta GK görünen
    oyunculara uygulanır, böylece benzer isimli bir saha oyuncusu kaleci olmaz."""
    gk_keys = list(df_k['merge_key'])
    gk_set = set(gk_keys)
    pozisyonlar = df['position'] if 'position' in df.columns else [''] * len(df)
    esleme = {}
    for k, poz in zip(df['merge_key'], pozisyonlar):
        if k in gk_set:
            esleme[k] = k
        elif 'GK' in str(poz).upper():
            m = difflib.get_close_matches(k, gk_keys, n=1, cutoff=cutoff)
            if m:
                esleme[k] = m[0]
    df['gk_key'] = df['merge_key'].map(esleme)
    df = df.merge(df_k.rename(columns={'merge_key': 'gk_key'}), on='gk_key', how='left')
    df.loc[df['is_gk'] == True, 'position'] = 'GK'  # noqa: E712
    df['Age'] = df['Age'].fillna(pd.Series(pd.array(df['age_gk'], dtype='Int64'), index=df.index))
    return df.drop(columns=['gk_key', 'is_gk', 'age_gk'])
