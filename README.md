# Sinyal: Binance vadeli tarayıcı (yalnızca sanal para)

Binance USDT-M vadeli piyasasında hacimde ilk 100 tokeni her saat arka planda tarar. Gerçek emir
gönderen kod yoktur, API anahtarı istemez ve kullanmaz, kaldıraç yoktur.
**Kazanç garantisi vermez. Yatırım tavsiyesi değildir.**

## Şu anki durum (23.12.2026)

Gerçek Binance vadeli geçmişinde (Aralık 2023 – Aralık 2026, kaldırılan kontratlar dahil) yapılan
testte **15 kurulum-grubun hiçbiri geçmedi** ([rapor](docs/dogrulama-raporu.md)). Bu yüzden uygulama
tarar ve izler ama **öneri kartı göstermez, İŞLEM AÇ kapalı kalır**. Bu bilerek böyledir: eşikler
gevşetilmez.

## Açma

Gerekenler: Python 3.12 ya da yenisi, `git`, `make` (macOS / Linux / Windows'ta WSL).

```sh
git clone https://github.com/fenerf4444-cpu/tradeee.git && cd tradeee
git checkout claude/festive-hopper-uh7vn5
make run            # ilk açılışta kurulum yapar, sonra http://localhost:8000
```

- Docker ile: `docker compose up -d` (aynı adres).
- Durdurmak: `Ctrl+C` (Docker: `docker compose down`). Açık sanal işlemler `var/` altında saklanır.
- İsteğe bağlı: `make dogrula` geçmiş veriyi indirip testi kendi bilgisayarında yeniden çalıştırır
  (yaklaşık 500 MB, 20–30 dakika).
- Uygulama, Binance'in erişime kapalı olduğu ülkelerden (ör. ABD) veri alamaz; ekranda
  "Veri kaynağında sorun var" yazar.
- Tarama yalnızca uygulama ve bilgisayar açıkken sürer; tarayıcı sekmesi kapalı olabilir.

## Ekranda ne var

- **Üst:** son tarama saati, Bitcoin'in yönü, kaç token tarandı, kaçı öneriye kapalı, kaç yöntem testi geçti.
- **Kartlar:** en fazla 5 öneri (token, yön, giriş, zarar durdur, hedef, risk, miktar, gerekçe, süre).
- **Arama:** her tokenin fiyatı, yönü, fonlama ücreti ve durumu.

| Buton | Ne yapar |
|---|---|
| AL / SAT | O yönde şimdi girmek için testi geçmiş bir fırsat var mı bakar |
| DİP | En yakın destekten bekleyen AL emri önerir |
| TEP | Açık AL işlemin varsa kâr al seviyesi, yoksa dirençten bekleyen SAT emri |
| İŞLEM AÇ | Ekrandaki geçerli öneriyi sanal olarak uygular (fiyat %0,3 kaydıysa önce yeniler) |
| İŞLEMİ KAPAT | Onay sorar, açık sanal işlemi kapatır ya da bekleyen emri iptal eder |

## Repo yöntemleri

| Kaynak | Burada |
|---|---|
| ccxt | Binance vadeli verisi; doğrulama için OKX, yedek olarak Bybit |
| quant-trading-math | Kelly, Sharpe t-istatistiği, şans düzeltmesi |
| TradingAgents, janestreet | Boğa / ayı / şeytanın avukatı / risk / fonlama eleştirmenleri (kural tabanlı) |
| freqtrade | Likidite filtreleri, geleceği görme ve başlangıç uzunluğu testleri, fonlama maliyeti |
| jesse | Monte Carlo sıra karıştırma |
| Vibe-Trading | Walk-forward, ikinci kaynak boşsa yedeğe geçme |
| ai-hedge-fund | Zincirli, yalnızca eklemeli kayıt defteri |
| kraken-cli | Bilgisayarda kuruluysa üçüncü fiyat kontrolü (yalnızca okuma) |
| Kronos | **Yok.** Ancak geçmiş testte maliyet sonrası katkı gösterirse eklenmeli |

## Prompt'tan sapmalar

- Spot yerine Binance USDT-M vadeli (isteğe göre). Ücret %0,26 yerine vadelinin %0,05 ücreti, ayrıca fonlama.
- Ajanlar dil modeli kullanmaz (API anahtarı istenmedi); maliyetleri sıfır.
- Likidite filtresine takılan token taranır ama ona öneri verilmez; böylece 100 token izlenir.
- Kilitli kasa (son 6 ay) her kural sürümü için bir kez açılır; sonucu raporda.
- Arayüzde demo / sahte veri yoktur. Sentetik veri yalnızca `tests/` içindedir.

## Bilinen sınırlar

- Canlı Binance bağlantısı geliştirme sunucusundan denenemedi (Binance o ülkeye kapalı). Canlı tarama
  gerçek OKX vadeli verisiyle, geçmiş testi gerçek Binance arşiviyle yapıldı.
- Dockerfile derlenip denenmedi.
- Gerçek parayla çalışmaz: emir gönderimi yok; sanal dolumlar gerçek kayma ve derinliği yansıtmaz.
- "Net sinyal yok" der: test geçmiş yöntem yoksa, koşul oluşmadıysa ya da risk sınırı dolduysa.
- Veri bekler: saat farkı 10 sn'yi aşarsa, BTC verisi bozuksa, tokenlerin %10'undan fazlası kontrolde kalırsa.

## Geliştirme

`make test` (birim), `make e2e` (tarayıcı), `python -m sinyal.replay <kayıt_no>` (kararı yeniden üretir).
