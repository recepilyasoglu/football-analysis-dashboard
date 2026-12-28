# ⚽ Dinamik Oyuncu Scout Panosu (Football Analytics Dashboard)

![Python](https://img.shields.io/badge/Python-3.9+-blue.svg)
![Streamlit](https://img.shields.io/badge/Streamlit-FF4B4B?logo=streamlit&logoColor=white)
![Plotly](https://img.shields.io/badge/Plotly-3f4f75?logo=plotly&logoColor=white)
![Pandas](https://img.shields.io/badge/Pandas-150458?logo=pandas&logoColor=white)

Avrupa'nın 5 Büyük Ligi'ndeki oyuncuların detaylı hücum, pas ve savunma metriklerini analiz etmek, yeni yetenekleri (U23) keşfetmek ve oyuncu performanslarını görselleştirmek için geliştirilmiş veri bilimi destekli **Scout (Yetenek Avcısı) Panosu**.

## 🚀 Proje Hakkında

Bu proje, futbol veri analitiğini kolaylaştırmak amacıyla tasarlanmıştır. **PitchAPI** üzerinden çekilen güncel performans verileri (xG, xA, xGChain, xGBuildup vb.) ile **FBref** kaynaklı oyuncu yaşları ve mevkileri, özel geliştirilmiş bir **Yapay Zeka Destekli Bulanık Eşleştirme (Fuzzy Matching)** algoritması ile birleştirilmektedir. 

Böylece isimler farklı formatlarda yazılmış olsa bile (örn. *Kylian Mbappé* ile *Kylian Mbappe-Lottin*), sistem oyuncuları otomatik tanır ve yaş, mevki, dakika filtrelerinin kusursuz çalışmasını sağlar.

## ✨ Öne Çıkan Özellikler

- 🤖 **Akıllı Veri Eşleştirme:** Özel `super_temizle` fonksiyonu ve `difflib` algoritması sayesinde farklı veri setlerindeki özel karakterli ve uyumsuz isimler %80 benzerlik eşiğiyle otomatik eşleşir.
- 🔄 **Tamamen Canlı Veri:** PitchAPI ve FBref verileri her açılışta canlı çekilir, hiçbir CSV dosyası tutulmaz.
- 🎯 **Mevkiye Özel Sekmeler ve Tablolar:**
  - **Keskin Nişancılar:** Forvetler için Gol vs xG analizi.
  - **10 Numaralar & Kanatlar:** Playmaker'lar için Asist vs xA analizi.
  - **Gizli Kahramanlar:** Orta saha ve defanslar için xGChain vs xGBuildup (Oyun Kurulumu) analizi.
  - **Eldivenler:** Kaleciler için Kurtarış Yüzdesi analizi.
- 🕸️ **Bireysel Profil Radarı:** Seçilen oyuncunun tüm metriklerini tek bir radar grafiğinde (Plotly) rakipleriyle kıyaslanabilir formatta sunar.
- 👦 **U23 Akıllı Filtreleme:** Sadece 23 yaş ve altı oyuncuları filtreleyerek "Wonderkid" avına çıkmanızı sağlar. Yaşı bulunamayan verileri (manipülasyondan kaçınarak) filtre dışında tutar.

## 📂 Veri Kaynakları

Hiçbir veri dosyada tutulmaz. Pano her açıldığında (12 saatlik önbellekle) verileri canlı çeker:

1. **İstatistikler:** [PitchAPI](https://pitchapi.dev/) (xG, xA, xGChain, xGBuildup, şut, kilit pas, dakika, gol, asist). PitchAPI verileri maç maç verir; pano bu sezon oynanan maçları toplayıp sezon değerlerini kendisi hesaplar. Oynanmış bir maç yalnızca bir kez çekilir, bu yüzden ilk açılış birkaç dakika sürebilir.
2. **Yedek kaynak:** [Understat](https://understat.com/). Kasım 2026'dan beri bakımda; geri gelirse PitchAPI'ye ulaşılamadığında otomatik kullanılır.
3. **Yaş ve mevki:** [FBref](https://fbref.com/) 5 Büyük Lig oyuncu tablosu
4. **Kaleci Verileri:** [FBref](https://fbref.com/) 5 Büyük Lig kaleci tablosu (kurtarış %, yenilen gol, gol yemeden biten maç)

FBref ve Understat Cloudflare arkasında olduğu için onlara istekler [ScraperAPI](https://www.scraperapi.com/) üzerinden gider.

## 🛠️ Kurulum ve Çalıştırma

1. Repoyu klonlayın:
   ```bash
   git clone https://github.com/recepilyasoglu/football-analysis-dashboard.git
   cd football-analysis-dashboard
   ```

2. Gerekli kütüphaneleri yükleyin:
   ```bash
   pip install -r requirements.txt
   ```

3. API anahtarlarınızı ekleyin. `.streamlit/secrets.toml.example` dosyasını `.streamlit/secrets.toml` olarak kopyalayıp `PITCHAPI_KEY` ve `SCRAPER_API_KEY` değerlerini yazın. Streamlit Cloud'da aynı satırları uygulamanın **Settings > Secrets** bölümüne ekleyin. Anahtarlar asla koda yazılmaz.

4. Uygulamayı başlatın:
   ```bash
   streamlit run app.py
   ```

## 📜 Dosya Yapısı

- `app.py`: Streamlit arayüzü, filtreler, grafikler ve benzerlik motoru.
- `veri_kaynaklari.py`: PitchAPI, FBref ve (yedek) Understat'tan canlı veri çekme, isim eşleştirme (Fuzzy Matching) ve birleştirme.
- `.streamlit/secrets.toml.example`: API anahtarları için örnek ayar dosyası.

---
*Bu proje açık kaynaklıdır ve futbol veri analizine ilgi duyan herkesin katkısına açıktır.*
