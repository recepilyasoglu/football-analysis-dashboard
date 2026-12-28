import streamlit as st
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import os
import time
import numpy as np

import veri_kaynaklari as vk

# --- 1. SAYFA AYARLARI ---
st.set_page_config(page_title="Scout Pano", layout="wide")
st.title("⚽ Dinamik Oyuncu Scout Panosu")


# --- 2. API ANAHTARLARI ---
# Anahtarlar koda yazılmaz: Streamlit Cloud'da Settings > Secrets'e, yerelde .streamlit/secrets.toml'a eklenir.
#   PITCHAPI_KEY    -> xG, xA, xGChain, xGBuildup ve diğer istatistikler (pitchapi.dev, ücretsiz)
#   SCRAPER_API_KEY -> FBref (yaş, mevki, kaleci) ve yedek kaynak Understat
def anahtar_oku(ad):
    try:
        return st.secrets[ad]
    except Exception:
        return os.environ.get(ad)


# --- 3. CANLI VERİ (her kaynak ayrı önbellekte, 12 saatte bir yenilenir) ---
# Veri işleme değiştiğinde bu sayıyı artırın: önbellekteki eski sonuçlar beklemeden yenilenir.
VERI_SURUMU = 3
@st.cache_data(ttl=43200, show_spinner="Understat istatistikleri çekiliyor...")
def understat_verisi(api_key, sezon):
    df, uyarilar = vk.understat_cek(api_key, sezon)
    if df.empty:
        # Hata fırlatınca Streamlit sonucu önbelleğe almaz; böylece boş sonuç 12 saat takılı kalmaz
        raise vk.VeriHatasi(" | ".join(uyarilar) or "Understat boş yanıt verdi.")
    return df, uyarilar


# Başarısız denemeyi 30 dakika hatırla: kapalı bir kaynak her sayfa açılışında
# hem ScraperAPI kredisi harcamasın hem de sayfayı bekletmesin.
HATA_BEKLEME_SN = 1800


@st.cache_resource
def hata_hafizasi():
    return {}


def hatayi_hatirlayarak(ad, fonksiyon, *args):
    kayitlar = hata_hafizasi()
    kayit = kayitlar.get(ad)
    if kayit and time.time() - kayit['zaman'] < HATA_BEKLEME_SN:
        raise kayit['hata']
    try:
        sonuc = fonksiyon(*args)
    except vk.VeriHatasi as e:
        kayitlar[ad] = {'zaman': time.time(), 'hata': e}
        raise
    kayitlar.pop(ad, None)
    return sonuc


def understat_verisi_guvenli(api_key, sezon):
    return hatayi_hatirlayarak('understat', understat_verisi, api_key, sezon)


@st.cache_data(ttl=43200, show_spinner="PitchAPI'den bu sezonun maçları toplanıyor (ilk açılış birkaç dakika sürebilir)...")
def pitch_verisi(api_key, sezon, surum=VERI_SURUMU):
    df, uyarilar = vk.pitch_cek(api_key, sezon)
    if df.empty:
        raise vk.VeriHatasi(" | ".join(uyarilar) or "PitchAPI boş yanıt verdi.")
    return df, uyarilar


def istatistikleri_getir(pitch_key, scraper_key):
    """Önce PitchAPI, olmazsa Understat (geri geldiyse). (df, uyarılar, kaynak adı) döndürür."""
    sezon = vk.guncel_sezon()
    hatalar = []
    if pitch_key:
        try:
            df, uyarilar = pitch_verisi(pitch_key, sezon)
            return df, uyarilar, "PitchAPI"
        except vk.VeriHatasi as e:
            hatalar.append(f"PitchAPI: {e}")
    else:
        hatalar.append("PitchAPI: anahtar tanımlı değil (Secrets'e PITCHAPI_KEY ekleyin).")
    if scraper_key:
        try:
            df, uyarilar = understat_verisi_guvenli(scraper_key, sezon)
            return df, uyarilar, "Understat"
        except vk.UnderstatBakimda:
            hatalar.append("Understat: bakımda (\"We will come back soon\").")
        except vk.VeriHatasi as e:
            hatalar.append(f"Understat: {e}")
    raise vk.VeriHatasi(" | ".join(hatalar))


@st.cache_data(ttl=43200, show_spinner="FBref'ten oyuncu yaşları ve mevkileri çekiliyor...")
def fbref_oyuncu_bilgisi(api_key, surum=VERI_SURUMU):
    return vk.fbref_oyuncu_bilgisi_cek(api_key)


@st.cache_data(ttl=43200, show_spinner="FBref'ten kaleci istatistikleri çekiliyor...")
def fbref_kalecileri(api_key, surum=VERI_SURUMU):
    return vk.fbref_kalecileri_cek(api_key)


def sade_pozisyon_bul(poz_metni):
    if pd.isna(poz_metni): return 'Bilinmiyor'
    p = str(poz_metni).upper()
    if 'GK' in p: return 'GK'
    elif any(x in p for x in ['M R', 'M L', 'AMR', 'AML', 'W']): return 'W'
    elif 'F' in p: return 'FW'
    elif 'M' in p: return 'MF'
    elif 'D' in p: return 'DF'
    return 'Diğer'


def verileri_hazirla(pitch_key, scraper_key):
    try:
        df_istatistik, uyarilar, kaynak = istatistikleri_getir(pitch_key, scraper_key)
    except vk.VeriHatasi as e:
        for u in str(e).split(" | "):
            st.warning(f"⚠️ {u}")
        st.error("🚨 Hiçbir kaynaktan istatistik çekilemedi. Biraz sonra sayfayı yenileyin.")
        return pd.DataFrame()
    for u in uyarilar:
        st.warning(f"⚠️ {kaynak}: {u}")
    st.caption(f"İstatistikler: {kaynak} · Yaş, mevki ve kaleci verisi: FBref")

    df_istatistik = df_istatistik.copy()
    df_istatistik['merge_key'] = df_istatistik['player'].apply(vk.super_temizle)

    # Yaş ve mevki (FBref)
    try:
        if not scraper_key:
            raise vk.VeriHatasi("SCRAPER_API_KEY tanımlı değil.")
        df_istatistik = vk.yaslari_ekle(df_istatistik, hatayi_hatirlayarak('fbref_oyuncu', fbref_oyuncu_bilgisi, scraper_key))
    except vk.VeriHatasi as e:
        st.warning(f"⚠️ FBref'ten yaşlar çekilemedi, U23 filtresi çalışmaz (30 dakikada bir yeniden denenir): {e}")
        df_istatistik['Age'] = pd.array([pd.NA] * len(df_istatistik), dtype='Int64')

    # Kaleciler (FBref)
    try:
        if not scraper_key:
            raise vk.VeriHatasi("SCRAPER_API_KEY tanımlı değil.")
        df_istatistik = vk.kalecileri_ekle(df_istatistik, hatayi_hatirlayarak('fbref_kaleci', fbref_kalecileri, scraper_key))
    except vk.VeriHatasi as e:
        if kaynak == "PitchAPI":
            st.info("ℹ️ FBref'e ulaşılamadı; kaleci değerleri PitchAPI maç verilerinden hesaplandı.")
        else:
            st.warning(f"⚠️ Kaleci istatistikleri çekilemedi: {e}")

    df_istatistik = df_istatistik.drop(columns=['merge_key'], errors='ignore')

    if 'position' in df_istatistik.columns:
        df_istatistik['sade_pozisyon'] = df_istatistik['position'].apply(sade_pozisyon_bul)
        bilinmeyen = (df_istatistik['sade_pozisyon'] == 'Diğer').mean()
        if bilinmeyen > 0.5:
            st.warning(f"⚠️ Oyuncuların %{bilinmeyen * 100:.0f}'inin mevkisi bulunamadı; mevkiye göre ayrılan sekmeler eksik görünebilir.")

    mevcut_sure = next((col for col in ['time', 'minutes', 'min', 'dakika', 'süre', 'mins'] if col in df_istatistik.columns), None)
    metrikler_map = {'xg': 'xG_90', 'xa': 'xA_90', 'shots': 'shots_90', 'key_passes': 'key_passes_90', 'xgchain': 'xGChain_90', 'xgbuildup': 'xGBuildup_90', 'goals': 'goals_90', 'assists': 'assists_90'}
    for ham, p90 in metrikler_map.items():
        if ham in df_istatistik.columns:
            if mevcut_sure: df_istatistik[p90] = round(df_istatistik[ham] * (90 / df_istatistik[mevcut_sure].replace(0, 1)), 2)
            else: df_istatistik[p90] = df_istatistik[ham]
        else: df_istatistik[p90] = None

    return df_istatistik


PITCH_KEY = anahtar_oku("PITCHAPI_KEY")
SCRAPER_KEY = anahtar_oku("SCRAPER_API_KEY")
if not (PITCH_KEY or SCRAPER_KEY):
    st.error("🔑 API anahtarı bulunamadı. Streamlit Cloud'da Settings > Secrets bölümüne "
             "`PITCHAPI_KEY = \"...\"` ve `SCRAPER_API_KEY = \"...\"` satırlarını ekleyin.")
    st.stop()

df = verileri_hazirla(PITCH_KEY, SCRAPER_KEY)

# --- TABLOLAR İÇİN DİNAMİK RENKLENDİRME ---
def dinamik_renklendir(row):
    styles = [''] * len(row)
    if 'goals_90' in row.index and 'xG_90' in row.index:
        try:
            fark_g = float(row['goals_90']) - float(row['xG_90'])
            idx_g = row.index.get_loc('goals_90')
            if fark_g > 0.15: styles[idx_g] = 'background-color: rgba(39, 174, 96, 0.4)'
            elif fark_g < -0.15: styles[idx_g] = 'background-color: rgba(231, 76, 60, 0.4)'
        except: pass
    if 'assists_90' in row.index and 'xA_90' in row.index:
        try:
            fark_a = float(row['assists_90']) - float(row['xA_90'])
            idx_a = row.index.get_loc('assists_90')
            if fark_a > 0.10: styles[idx_a] = 'background-color: rgba(39, 174, 96, 0.4)'
            elif fark_a < -0.10: styles[idx_a] = 'background-color: rgba(231, 76, 60, 0.4)'
        except: pass
    return styles

def sekme_tablosu_ciz(df_tab, kolonlar, sort_cols):
    if df_tab.empty: return
    mevcut_kolonlar = [c for c in kolonlar if c and c in df_tab.columns]
    df_gosterim = df_tab[mevcut_kolonlar].copy()
    mevcut_sort = [c for c in sort_cols if c in df_gosterim.columns]
    if mevcut_sort: df_gosterim = df_gosterim.sort_values(by=mevcut_sort, ascending=[False]*len(mevcut_sort))
    if 'Age' in df_gosterim.columns: df_gosterim['Age'] = df_gosterim['Age'].apply(lambda x: '-' if pd.isna(x) else int(x))
    format_dict = {col: '{:.2f}' for col in ['xG_90', 'xA_90', 'goals_90', 'assists_90', 'ga90', 'xGBuildup_90', 'xGChain_90', 'save_percent'] if col in df_gosterim.columns}
    st.markdown("---")
    st.dataframe(df_gosterim.style.format(format_dict).apply(dinamik_renklendir, axis=1))

if not df.empty:
    st.sidebar.header("🔍 Filtreleme Seçenekleri")
    secili_ligler = st.sidebar.multiselect("Lig Seçin", df['league'].unique(), default=df['league'].unique()) if 'league' in df.columns else []
    mevcut_sade_mevkiler = df['sade_pozisyon'].dropna().unique() if 'sade_pozisyon' in df.columns else []
    secili_mevki = st.sidebar.selectbox("Mevki Seçin", ['Tümü'] + list(mevcut_sade_mevkiler))
    u23_sart = st.sidebar.checkbox("Sadece U23 Oyuncuları Göster", value=False)
    
    mevcut_sure = next((col for col in ['time', 'minutes', 'min', 'dakika', 'süre', 'mins'] if col in df.columns), None)
    min_dakika = st.sidebar.slider("Minimum Oynama Süresi", 0, int(df[mevcut_sure].max()), 300) if mevcut_sure else 0
    
    df_filtrelenmis = df.copy()
    if secili_ligler: df_filtrelenmis = df_filtrelenmis[df_filtrelenmis['league'].isin(secili_ligler)]
    if secili_mevki != 'Tümü': df_filtrelenmis = df_filtrelenmis[df_filtrelenmis['sade_pozisyon'] == secili_mevki]
    if u23_sart: df_filtrelenmis = df_filtrelenmis[df_filtrelenmis['Age'] <= 23]
    if mevcut_sure: df_filtrelenmis = df_filtrelenmis[df_filtrelenmis[mevcut_sure] >= min_dakika]

    takim_kolonu = 'team' if 'team' in df_filtrelenmis.columns else None
    temel_hover = {'Age': True, 'sade_pozisyon': True}
    if takim_kolonu: temel_hover[takim_kolonu] = True

    tab1, tab2, tab3, tab4, tab5 = st.tabs(["Keskin Nişancılar", "10 Numaralar & Kanatlar", "Gizli Kahramanlar", "Eldivenler (Kaleciler)", "Profil & Benzerlik"])

    df_filtrelenmis[['xG_90', 'goals_90', 'xA_90', 'assists_90', 'xGBuildup_90', 'xGChain_90']] = df_filtrelenmis[['xG_90', 'goals_90', 'xA_90', 'assists_90', 'xGBuildup_90', 'xGChain_90']].fillna(0)
    df_filtrelenmis['size_tab1'] = df_filtrelenmis['xG_90'] + df_filtrelenmis['goals_90'] + 0.1
    df_filtrelenmis['size_tab2'] = df_filtrelenmis['xA_90'] + df_filtrelenmis['assists_90'] + 0.1
    df_filtrelenmis['size_tab3'] = df_filtrelenmis['xGBuildup_90'] + df_filtrelenmis['xGChain_90'] + 0.1
    max_b = 12

    with tab1:
        st.subheader("Gol vs xG (90dk)")
        df_tab1 = df_filtrelenmis[df_filtrelenmis['sade_pozisyon'].isin(['FW', 'W'])] if secili_mevki == 'Tümü' else df_filtrelenmis
        if not df_tab1.empty:
            hover = temel_hover.copy()
            hover['size_tab1'] = False
            if 'goals' in df_tab1.columns: hover['goals'] = True
            fig1 = px.scatter(df_tab1, x='xG_90', y='goals_90', hover_name='player', hover_data=hover, color=takim_kolonu, size='size_tab1', size_max=max_b, text='goals' if 'goals' in df_tab1.columns else None)
            fig1.update_traces(textposition='top center')
            st.plotly_chart(fig1, use_container_width=True)
            sekme_tablosu_ciz(df_tab1, ['player', takim_kolonu, 'league', 'Age', 'sade_pozisyon', mevcut_sure, 'goals', 'goals_90', 'xG_90'], ['goals', 'goals_90', 'xG_90'])

    with tab2:
        st.subheader("Asist vs xA (90dk)")
        df_tab2 = df_filtrelenmis[df_filtrelenmis['sade_pozisyon'].isin(['W', 'MF', 'FW'])] if secili_mevki == 'Tümü' else df_filtrelenmis
        if not df_tab2.empty:
            hover = temel_hover.copy()
            hover['size_tab2'] = False
            if 'assists' in df_tab2.columns: hover['assists'] = True
            fig2 = px.scatter(df_tab2, x='xA_90', y='assists_90', hover_name='player', hover_data=hover, color=takim_kolonu, size='size_tab2', size_max=max_b, text='assists' if 'assists' in df_tab2.columns else None)
            fig2.update_traces(textposition='top center')
            st.plotly_chart(fig2, use_container_width=True)
            sekme_tablosu_ciz(df_tab2, ['player', takim_kolonu, 'league', 'Age', 'sade_pozisyon', mevcut_sure, 'assists', 'assists_90', 'xA_90'], ['assists', 'assists_90', 'xA_90'])

    with tab3:
        st.subheader("xGChain vs xGBuildup (90dk)")
        df_tab3 = df_filtrelenmis[df_filtrelenmis['sade_pozisyon'].isin(['MF', 'DF', 'W'])] if secili_mevki == 'Tümü' else df_filtrelenmis
        if not df_tab3.empty:
            hover = temel_hover.copy()
            hover['size_tab3'] = False
            fig3 = px.scatter(df_tab3, x='xGBuildup_90', y='xGChain_90', hover_name='player', hover_data=hover, color=takim_kolonu, size='size_tab3', size_max=max_b)
            st.plotly_chart(fig3, use_container_width=True)
            sekme_tablosu_ciz(df_tab3, ['player', takim_kolonu, 'league', 'Age', 'sade_pozisyon', mevcut_sure, 'xGBuildup_90', 'xGChain_90'], ['xGBuildup_90', 'xGChain_90'])

    with tab4:
        st.subheader("Kurtarış Yüzdesi vs Yediği Gol")
        df_gk = df_filtrelenmis[df_filtrelenmis['sade_pozisyon'] == 'GK'] if secili_mevki == 'Tümü' else df_filtrelenmis
        if not df_gk.empty and 'save_percent' in df_gk.columns:
            df_gk['size_tab4'] = pd.to_numeric(df_gk['saves'], errors='coerce').fillna(0).clip(lower=0) + 0.1
            hover = temel_hover.copy()
            hover['size_tab4'] = False
            fig_gk = px.scatter(df_gk, x='save_percent', y='ga90', hover_name='player', hover_data=hover, color=takim_kolonu, size='size_tab4', size_max=max_b)
            st.plotly_chart(fig_gk, use_container_width=True)
            sekme_tablosu_ciz(df_gk, ['player', takim_kolonu, 'league', 'Age', 'sade_pozisyon', mevcut_sure, 'saves', 'save_percent', 'ga90', 'cs'], ['save_percent', 'saves'])

    with tab5:
        st.subheader("Bireysel Profil Analizi ve Benzerlik Motoru")
        if not df_filtrelenmis.empty:
            secilen = st.selectbox("Oyuncu seçin:", df_filtrelenmis['player'].unique())
            if secilen:
                veri = df_filtrelenmis[df_filtrelenmis['player'] == secilen].iloc[0]
                kat = ['xG_90', 'xA_90', 'shots_90', 'key_passes_90', 'xGChain_90', 'xGBuildup_90']
                deg = [veri.get(k) or 0 for k in kat]
                
                c1, c2 = st.columns([2, 1])
                with c1:
                    fig4 = go.Figure()
                    fig4.add_trace(go.Scatterpolar(r=deg, theta=['xG', 'xA', 'Şut', 'K.Pas', 'xGChain', 'xGBuildup'], fill='toself', line=dict(color='#00cc96')))
                    fig4.update_layout(polar=dict(radialaxis=dict(visible=True, showline=False)), title=dict(text=f"<b>{secilen}</b>", x=0.5))
                    st.plotly_chart(fig4, use_container_width=True)
                
                with c2:
                    st.markdown("### 🤖 Benzerlik")
                    hedef_mevki = veri.get('sade_pozisyon')
                    df_havuz = df_filtrelenmis[df_filtrelenmis['sade_pozisyon'] == hedef_mevki].dropna(subset=kat)
                    if len(df_havuz) > 1:
                        X = df_havuz[kat].values
                        X_norm = (X - X.min(axis=0)) / (X.max(axis=0) - X.min(axis=0) + 1e-9)
                        hedef_vektor = X_norm[df_havuz.index.get_loc(veri.name)]
                        df_havuz['Skor'] = 100 - (np.linalg.norm(X_norm - hedef_vektor, axis=1) / np.sqrt(len(kat)) * 100)
                        en_benzer = df_havuz[df_havuz['player'] != secilen].nlargest(3, 'Skor')
                        for idx, r in en_benzer.iterrows(): st.success(f"⭐ {r['player']}\n\nSkor: **%{r['Skor']:.1f}**")
