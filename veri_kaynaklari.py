"""Scout panosunun canlı veri katmanı.

Hiçbir veri dosyada tutulmaz, her şey canlı çekilir:
- xG, xA, xGChain, xGBuildup ve diğer istatistikler: PitchAPI (resmi API, ücretsiz anahtar).
  Understat geri gelirse yedek kaynak olarak kullanılır.
- Yaş, mevki ve kaleci istatistikleri: FBref.
FBref ve Understat Cloudflare arkasında olduğu için onlara istekler ScraperAPI üzerinden gider.

Bu modül Streamlit'e bağlı değildir; böylece tek başına test edilebilir.
"""
import difflib
import json
import re
import threading
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor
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


def sayfa_getir(url, api_key, basliklar=None, oturum=None, premium=True, timeout=70, deneme=2, ultra=False):
    """Sayfayı ScraperAPI üzerinden getirir ve metnini döndürür.

    basliklar: siteye iletilecek özel HTTP başlıkları (ScraperAPI'de keep_headers=true ile gider).
    oturum: aynı sayıyla yapılan istekler ScraperAPI'de aynı proxy'yi kullanır (sticky session).
    """
    if not api_key:
        raise VeriHatasi("ScraperAPI anahtarı tanımlı değil.")
    params = {'api_key': api_key, 'url': url}
    if ultra:
        params['ultra_premium'] = 'true'   # en zor korumalar için (ScraperAPI'de daha çok kredi harcar)
    elif premium:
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


# --- PITCHAPI --------------------------------------------------------------
# Belgeler: https://pitchapi.dev/docs  (yanıtlar {"data": ...} ya da {"error": {...}} zarfında gelir)
# PitchAPI istatistikleri maç bazında verir; sezon toplamlarını burada oynanan maçları toplayarak
# hesaplıyoruz. Oynanmış bir maçın verisi değişmediği için her maç sadece bir kez çekilir.

PITCH_URL = "https://api.pitchapi.dev/v1"
# Panodaki lig adı -> (PitchAPI'deki adın sadeleştirilmiş hali, kabul edilen ülke kodları)
PITCH_LIGLER = {
    'ENG-Premier League': ('premierleague', {'ENG', 'GB', 'GB-ENG', 'UK', 'EN'}),
    'ESP-La Liga': ('laliga', {'ESP', 'ES'}),
    'GER-Bundesliga': ('bundesliga', {'GER', 'DE', 'DEU'}),
    'ITA-Serie A': ('seriea', {'ITA', 'IT'}),
    'FRA-Ligue 1': ('ligue1', {'FRA', 'FR'}),
}
_pitch_mac_onbellegi = {}
_pitch_kilit = threading.Lock()


class PitchIstemcisi:
    """PitchAPI için küçük bir istemci: anahtar başlıkta gider, 429'da bekleyip tekrar dener."""

    def __init__(self, api_key, timeout=30):
        if not api_key:
            raise VeriHatasi("PitchAPI anahtarı tanımlı değil.")
        self.oturum = requests.Session()
        self.oturum.headers.update({'X-API-KEY': api_key, 'Accept': 'application/json'})
        self.timeout = timeout

    def get(self, yol, params=None, deneme=4):
        son_hata = None
        for i in range(deneme):
            try:
                r = self.oturum.get(PITCH_URL + yol, params=params, timeout=self.timeout)
            except requests.RequestException as e:
                son_hata = type(e).__name__
                time.sleep(2)
                continue
            if r.status_code == 429 or r.status_code >= 500:
                son_hata = f"HTTP {r.status_code}"
                try:
                    bekle = float(r.headers.get('Retry-After', 2))
                except ValueError:
                    bekle = 2
                time.sleep(min(max(bekle, 1), 30))
                continue
            try:
                govde = r.json()
            except ValueError:
                raise VeriHatasi(f"PitchAPI JSON olmayan yanıt verdi (HTTP {r.status_code}).")
            if isinstance(govde, dict) and govde.get('error'):
                kod = govde['error'].get('code', r.status_code)
                if kod == 'UNAUTHORIZED':
                    raise VeriHatasi("PitchAPI anahtarı geçersiz (UNAUTHORIZED).")
                raise VeriHatasi(f"PitchAPI {kod}: {govde['error'].get('message', '')}")
            if not isinstance(govde, dict) or 'data' not in govde:
                raise VeriHatasi(f"PitchAPI beklenmeyen yanıt verdi (HTTP {r.status_code}).")
            return govde['data']
        raise VeriHatasi(f"PitchAPI'ye ulaşılamadı ({son_hata}).")


def pitch_sezonu(sezon_baslangic):
    """'2026' -> '2026/2027' (PitchAPI sonbahar-ilkbahar ligleri için eğik çizgili biçim)."""
    y = int(sezon_baslangic)
    return f"{y}/{y + 1}"


def _sade(metin):
    return re.sub(r'[^a-z0-9]', '', unicodedata.normalize('NFKD', str(metin or '')).lower())


def pitch_ligleri_bul(istemci, sezon_baslangic):
    """5 ligin PitchAPI kimliklerini ve sezon değerini bulur: {lig_adi: (lig_id, sezon)}."""
    ligler = istemci.get('/leagues').get('leagues', [])
    hedef_sezon = pitch_sezonu(sezon_baslangic)
    bulunan = {}
    for lig_adi, (ad, ulkeler) in PITCH_LIGLER.items():
        adaylar = [l for l in ligler if _sade(l.get('name')) == ad]
        uygun = [l for l in adaylar if str(l.get('country_code', '')).upper() in ulkeler]
        if not uygun:
            continue
        lig = uygun[0]
        sezonlar = lig.get('seasons') or []
        sezon = hedef_sezon if hedef_sezon in sezonlar else (str(sezon_baslangic) if str(sezon_baslangic) in sezonlar else None)
        bulunan[lig_adi] = (lig['id'], sezon)
    return bulunan


# /matches/{id}/players içindeki istatistikleri anahtar ya da etiketle bulmak için
PITCH_ISTATISTIKLER = {
    'goals': ({'goals'}, {'goals'}),
    'assists': ({'assists', 'goal_assist'}, {'assists'}),
    'xg': ({'expected_goals', 'xg'}, {'expected goals (xg)', 'expected goals', 'xg'}),
    'xa': ({'expected_assists', 'xa'}, {'expected assists (xa)', 'expected assists', 'xa'}),
    'shots': ({'total_shots', 'shots'}, {'total shots', 'shots'}),
    'minutes': ({'minutes_played', 'mins_played', 'minutes'}, {'minutes played', 'minutes'}),
    'saves': ({'saves'}, {'saves'}),
    'conceded': ({'goals_conceded', 'conceded'}, {'goals conceded', 'conceded'}),
}


def pitch_mevki(pozisyon_id):
    """PitchAPI'nin position_id değerini Understat tarzı harfe çevirir.

    İki numaralandırma da destekleniyor: 0-3 (kaleci, defans, orta saha, forvet) ve
    ayrıntılı kimlikler (11 kaleci, 20-59 defans, 60-99 orta saha, 100+ forvet).
    """
    try:
        k = int(pozisyon_id)
    except (TypeError, ValueError):
        return ''
    if 0 <= k <= 3:
        return ['GK', 'D', 'M', 'F'][k]
    if k < 20:
        return 'GK'
    if k < 60:
        return 'D'
    if k < 100:
        return 'M'
    return 'F'


def pitch_stat_degerleri(gruplar):
    """Bir oyuncunun stat gruplarını {istatistik: değer} sözlüğüne çevirir."""
    sonuc = {}
    for grup in gruplar or []:
        for etiket, giris in (grup.get('stats') or {}).items():
            anahtar = str((giris or {}).get('key', '')).lower()
            stat = (giris or {}).get('stat') or {}
            deger = stat.get('value')
            if deger is None:
                continue
            etiket = str(etiket).strip().lower()
            for ad, (anahtarlar, etiketler) in PITCH_ISTATISTIKLER.items():
                if ad not in sonuc and (anahtar in anahtarlar or etiket in etiketler):
                    sonuc[ad] = deger
    return sonuc


def pitch_mac_satirlari(istemci, mac_id, takimlar):
    """Bir maçtaki her oyuncunun satırını döndürür (iki istek: /players ve /advanced/players)."""
    with _pitch_kilit:
        if mac_id in _pitch_mac_onbellegi:
            return _pitch_mac_onbellegi[mac_id]

    satirlar = {}
    for p in istemci.get(f'/matches/{mac_id}/players') or []:
        oyuncu = p.get('player') or {}
        if not oyuncu.get('id'):
            continue
        stat = pitch_stat_degerleri(p.get('stats'))
        satirlar[oyuncu['id']] = {
            'player_id': oyuncu['id'], 'player': oyuncu.get('name'),
            'team': takimlar.get(p.get('team_id'), p.get('team_id')),
            'is_gk': 'saves' in stat, 'pos': pitch_mevki(oyuncu.get('position_id', p.get('position_id'))),
            'minutes': stat.get('minutes', 0), 'goals': stat.get('goals', 0), 'assists': stat.get('assists', 0),
            'shots': stat.get('shots', 0), 'xG': stat.get('xg'), 'xA_fotmob': stat.get('xa'),
            'key_passes': 0, 'xA': None, 'xGChain': None, 'xGBuildup': None, 'games': 1,
            'saves': stat.get('saves'), 'conceded': stat.get('conceded'),
        }

    # /players mevki vermediyse kadrolardan al (kadroda her oyuncunun position_id'si var)
    if satirlar and not any(r['pos'] for r in satirlar.values()):
        try:
            kadro = istemci.get(f'/matches/{mac_id}/lineups') or {}
        except VeriHatasi:
            kadro = {}
        for taraf in ('home', 'away'):
            yan = kadro.get(taraf) or {}
            for k in (yan.get('starters') or []) + (yan.get('subs') or []):
                r = satirlar.get(k.get('player_id'))
                if r is not None and not r['pos']:
                    r['pos'] = pitch_mevki(k.get('position_id'))

    try:
        ileri = istemci.get(f'/matches/{mac_id}/advanced/players') or {}
    except VeriHatasi:
        ileri = {}   # ANALYTICS_UNAVAILABLE: bu maç için ileri metrik yok, temel satırlar yine de sayılır
    for p in ileri.get('players') or []:
        oyuncu = p.get('player') or {}
        s = satirlar.setdefault(oyuncu.get('id'), {
            'player_id': oyuncu.get('id'), 'player': oyuncu.get('name'),
            'team': takimlar.get(p.get('team_id'), p.get('team_id')), 'is_gk': False, 'pos': '',
            'minutes': 0, 'goals': 0, 'assists': 0, 'shots': 0, 'xG': None, 'xA_fotmob': None,
            'key_passes': 0, 'xA': None, 'xGChain': None, 'xGBuildup': None, 'games': 1,
            'saves': None, 'conceded': None,
        })
        yaratim = p.get('creation') or {}
        pas = p.get('passing') or {}
        if p.get('minutes_played') is not None:
            s['minutes'] = p['minutes_played']
        s['key_passes'] = pas.get('key_passes', 0) or 0
        if not s['assists']:
            s['assists'] = pas.get('assists', 0) or 0
        s['xA'] = yaratim.get('xag')          # pasların yarattığı şutların xG'si (Understat'ın xA'sı gibi)
        s['xGChain'] = yaratim.get('xg_chain')
        s['xGBuildup'] = yaratim.get('xg_buildup')
        if p.get('goalkeeping'):
            s['is_gk'] = True

    sonuc = [r for r in satirlar.values() if r.get('player_id')]
    for r in sonuc:
        if r['xA'] is None:
            r['xA'] = r.pop('xA_fotmob', None)
        else:
            r.pop('xA_fotmob', None)
    with _pitch_kilit:
        _pitch_mac_onbellegi[mac_id] = sonuc
    return sonuc


def pitch_cek(api_key, sezon=None, istemci=None, isci=6):
    """5 ligin oynanmış tüm maçlarını toplayıp oyuncu başına sezon değerleri çıkarır.

    (DataFrame, uyarı listesi) döndürür; kolonlar understat_cek ile aynıdır.
    """
    sezon = sezon or guncel_sezon()
    istemci = istemci or PitchIstemcisi(api_key)
    uyarilar = []
    ligler = pitch_ligleri_bul(istemci, sezon)
    for lig_adi in PITCH_LIGLER:
        if lig_adi not in ligler:
            uyarilar.append(f"{lig_adi}: PitchAPI lig listesinde bulunamadı.")

    isler = []   # (lig_adi, mac_id, takimlar)
    for lig_adi, (lig_id, lig_sezonu) in ligler.items():
        params = {'status': 'played'}
        if lig_sezonu:
            params['season'] = lig_sezonu
        try:
            veri = istemci.get(f'/leagues/{lig_id}/matches', params=params) or {}
        except VeriHatasi as e:
            uyarilar.append(f"{lig_adi}: maç listesi alınamadı ({e})")
            continue
        for m in veri.get('matches') or []:
            if str(m.get('status') or '').lower() in ('upcoming', 'scheduled', 'postponed', 'cancelled', 'canceled', 'live'):
                continue
            takimlar = {}
            for taraf in ('home_team', 'away_team'):
                t = m.get(taraf) or {}
                if t.get('id'):
                    takimlar[t['id']] = t.get('name')
            isler.append((lig_adi, m['id'], takimlar))

    satirlar, hatali = [], 0

    def calis(is_):
        lig_adi, mac_id, takimlar = is_
        return lig_adi, pitch_mac_satirlari(istemci, mac_id, takimlar)

    with ThreadPoolExecutor(max_workers=isci) as havuz:
        for gelecek in [havuz.submit(calis, i) for i in isler]:
            try:
                lig_adi, mac_satirlari = gelecek.result()
            except VeriHatasi:
                hatali += 1
                continue
            for r in mac_satirlari:
                satirlar.append(dict(r, league=lig_adi))
    if hatali:
        uyarilar.append(f"{hatali} maçın verisi alınamadı, toplamlara katılmadı.")

    df = pd.DataFrame(satirlar)
    if df.empty:
        return df, uyarilar
    for c in ['minutes', 'goals', 'assists', 'shots', 'key_passes', 'xG', 'xA', 'xGChain', 'xGBuildup', 'saves', 'conceded']:
        df[c] = pd.to_numeric(df[c], errors='coerce')
    # Kaleci için gol yemeden biten maç: en az 60 dakika oynayıp 0 gol yemek
    df['cs'] = ((df['is_gk']) & (df['conceded'] == 0) & (df['minutes'] >= 60)).astype(int)
    toplam = df.groupby(['player_id', 'league'], as_index=False).agg(
        player=('player', 'last'),
        team=('team', lambda t: ','.join(dict.fromkeys(x for x in t if x))),
        is_gk=('is_gk', 'max'), games=('games', 'sum'),
        pos=('pos', lambda x: (x[x != ''].mode().iloc[0] if (x != '').any() else '')),
        minutes=('minutes', 'sum'), goals=('goals', 'sum'), assists=('assists', 'sum'),
        shots=('shots', 'sum'), key_passes=('key_passes', 'sum'),
        xG=('xG', lambda x: x.sum(min_count=1)), xA=('xA', lambda x: x.sum(min_count=1)),
        xGChain=('xGChain', lambda x: x.sum(min_count=1)), xGBuildup=('xGBuildup', lambda x: x.sum(min_count=1)),
        saves=('saves', lambda x: x.sum(min_count=1)), conceded=('conceded', lambda x: x.sum(min_count=1)),
        cs=('cs', 'sum'),
    )
    # Kaleci istatistikleri (FBref'e ulaşılamazsa panonun kullandığı değerler)
    kaleci = toplam['is_gk'].astype(bool)
    karsilanan = toplam['saves'] + toplam['conceded']
    toplam['ga'] = toplam['conceded'].where(kaleci)
    toplam['ga90'] = (toplam['conceded'] * 90 / toplam['minutes'].where(toplam['minutes'] > 0)).round(2).where(kaleci)
    toplam['save_percent'] = (toplam['saves'] * 100 / karsilanan.where(karsilanan > 0)).round(1).where(kaleci)
    toplam['saves'] = toplam['saves'].where(kaleci)
    toplam['cs'] = toplam['cs'].where(kaleci)
    toplam = toplam.drop(columns=['conceded'])
    if toplam['xG'].isna().all():
        uyarilar.append("PitchAPI oyuncu xG değerini beklenen alanda vermedi; xG grafikleri boş kalabilir.")
    toplam['position'] = [('GK' if g else p) for g, p in zip(toplam['is_gk'], toplam['pos'])]
    toplam = toplam.drop(columns=['is_gk', 'player_id', 'pos'])
    for c in ['minutes', 'goals', 'assists', 'shots', 'key_passes', 'xG', 'xA', 'xGChain', 'xGBuildup']:
        toplam[c] = toplam[c].fillna(0)
    toplam['goals'] = toplam['goals'].astype(int)
    toplam['assists'] = toplam['assists'].astype(int)
    toplam.columns = [c.lower() for c in toplam.columns]
    if (toplam['position'] == '').mean() > 0.5:
        uyarilar.append("PitchAPI oyuncuların çoğu için mevki vermedi.")
    return toplam, uyarilar


# --- FBREF -----------------------------------------------------------------

def fbref_sayfasi(url, api_key, getir=None):
    """FBref sayfasını getirir: premium olmazsa bir kez ultra_premium ile dener."""
    getir = getir or sayfa_getir
    try:
        return getir(url, api_key, deneme=1)
    except VeriHatasi as ilk:
        try:
            return getir(url, api_key, deneme=1, ultra=True)
        except VeriHatasi as ikinci:
            raise VeriHatasi(f"FBref alınamadı (premium: {ilk}; ultra_premium: {ikinci})")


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


def fbref_mevki_coz(pos):
    """FBref 'FW,MF' -> Understat tarzı 'F M' (ilk harf birincil mevki)."""
    harita = {'GK': 'GK', 'DF': 'D', 'MF': 'M', 'FW': 'F'}
    parcalar = [harita[p.strip()] for p in str(pos or '').split(',') if p.strip() in harita]
    return ' '.join(parcalar)


def fbref_oyuncu_bilgisi_cek(api_key, getir=None):
    """5 ligdeki oyuncuların yaşını ve mevkisini {temiz_isim: (yaş, mevki)} olarak döndürür."""
    getir = getir or sayfa_getir
    df = fbref_tablosu_ayikla(fbref_sayfasi(FBREF_STANDART_URL, api_key, getir), 'stats_standard')
    if 'Player' not in df.columns or not ({'Age', 'Born'} & set(df.columns)):
        raise VeriHatasi(f"FBref oyuncu tablosunda Player/Age kolonları yok: {list(df.columns)[:12]}")
    bos = pd.Series([pd.NA] * len(df))
    sozluk = {}
    for isim, yas, dogum, pos in zip(df['Player'], df.get('Age', bos), df.get('Born', bos), df.get('Pos', bos)):
        anahtar = super_temizle(isim)
        if anahtar and anahtar not in sozluk:
            sozluk[anahtar] = (fbref_yas_coz(yas, dogum), fbref_mevki_coz(pos))
    return sozluk


def fbref_yaslari_cek(api_key, getir=None):
    """Geriye uyumluluk: sadece {temiz_isim: yaş}."""
    return {k: y for k, (y, _) in fbref_oyuncu_bilgisi_cek(api_key, getir).items() if pd.notna(y)}


def fbref_kalecileri_cek(api_key, getir=None):
    """Kaleci istatistiklerini (gol, kurtarış, kurtarış %, gol yemeden) çeker."""
    getir = getir or sayfa_getir
    df = fbref_tablosu_ayikla(fbref_sayfasi(FBREF_KALECI_URL, api_key, getir), 'stats_keeper')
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

def _eslestir(anahtarlar_df, sozluk, cutoff):
    anahtarlar = list(sozluk.keys())
    for k in anahtarlar_df:
        if k in sozluk:
            yield sozluk[k]
            continue
        m = difflib.get_close_matches(k, anahtarlar, n=1, cutoff=cutoff) if k else []
        yield sozluk[m[0]] if m else None


def yaslari_ekle(df, sozluk, cutoff=0.80):
    """Her oyuncuya yaş ekler (önce birebir isim, sonra bulanık eşleşme).

    sozluk {isim: yaş} ya da {isim: (yaş, mevki)} olabilir; mevki varsa, kaynaktan mevki
    gelmeyen oyuncuların (PitchAPI'de sadece kaleciler işaretli) mevkisi de doldurulur.
    """
    eslesen = list(_eslestir(df['merge_key'], sozluk, cutoff))
    yaslar = [(e[0] if isinstance(e, tuple) else e) if e is not None else pd.NA for e in eslesen]
    df['Age'] = pd.array([y if pd.notna(y) else pd.NA for y in yaslar], dtype='Int64')
    if eslesen and any(isinstance(e, tuple) for e in eslesen if e is not None):
        mevkiler = [e[1] if isinstance(e, tuple) else '' for e in eslesen]
        if 'position' not in df.columns:
            df['position'] = ''
        bos = df['position'].fillna('').astype(str).str.strip() == ''
        df.loc[bos, 'position'] = [m for m, b in zip(mevkiler, bos) if b]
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
    df = df.merge(df_k.rename(columns={'merge_key': 'gk_key'}), on='gk_key', how='left', suffixes=('', '_fbref'))
    for c in [c[:-6] for c in df.columns if c.endswith('_fbref')]:
        df[c] = df[c + '_fbref'].combine_first(df[c])
        df = df.drop(columns=[c + '_fbref'])
    df.loc[df['is_gk'] == True, 'position'] = 'GK'  # noqa: E712
    df['Age'] = df['Age'].fillna(pd.Series(pd.array(df['age_gk'], dtype='Int64'), index=df.index))
    return df.drop(columns=['gk_key', 'is_gk', 'age_gk'])
