# Doğrulama raporu

Kural sürümü: k1 · token: 869 · dönem: 2023-12-01 → 2026-12-23 · denenen kombinasyon: 60
Geleceği görme testi: GEÇTİ
Veri: Binance USDT-M vadeli arşivi (kaldırılan kontratlar dahil). Maliyet: ücret, kayma ve gerçek fonlama.
Hayatta kalma yanlılığı riski: arşivde hiç bulunmayan kontratlar testte yok.

| Kurulum | Grup | Sonuç | İşlem | Token | Beklenen R | Kâr f. | t | Düz. Sharpe | MC düşüş | Kasa işlem / R | Neden |
|---|---|---|---|---|---|---|---|---|---|---|---|
| trend_devam | ilk 20 | kaldı | 594 | 119 | -0.1153 | 0.837 | -1.98 | -0.2261 | 0.642 | 207 / -0.2181 | beklenen getiri sıfır ya da eksi; kâr faktörü < 1,2; t-istatistiği < 2; şans düzeltmesi sonrası Sharpe <= 0; Monte Carlo düşüşü > %20 |
| trend_devam | 21-50 | kaldı | 758 | 224 | -0.1636 | 0.775 | -3.16 | -0.2595 | 0.788 | 201 / -0.2947 | beklenen getiri sıfır ya da eksi; kâr faktörü < 1,2; t-istatistiği < 2; şans düzeltmesi sonrası Sharpe <= 0; Monte Carlo düşüşü > %20 |
| trend_devam | 51-100 | kaldı | 1844 | 372 | -0.2767 | 0.636 | -8.97 | -0.3536 | 0.931 | 331 / -0.1143 | beklenen getiri sıfır ya da eksi; kâr faktörü < 1,2; t-istatistiği < 2; şans düzeltmesi sonrası Sharpe <= 0; Monte Carlo düşüşü > %20 |
| kirilim | ilk 20 | kaldı | 2843 | 100 | -0.0344 | 0.953 | -1.1 | -0.1654 | 0.894 | 905 / -0.0662 | beklenen getiri sıfır ya da eksi; kâr faktörü < 1,2; t-istatistiği < 2; şans düzeltmesi sonrası Sharpe <= 0; Monte Carlo düşüşü > %20 |
| kirilim | 21-50 | kaldı | 4321 | 212 | -0.0623 | 0.915 | -2.52 | -0.1831 | 0.981 | 1291 / -0.1206 | beklenen getiri sıfır ya da eksi; kâr faktörü < 1,2; t-istatistiği < 2; şans düzeltmesi sonrası Sharpe <= 0; Monte Carlo düşüşü > %20 |
| kirilim | 51-100 | kaldı | 8598 | 390 | -0.1089 | 0.853 | -6.49 | -0.2147 | 0.994 | 2418 / -0.2406 | beklenen getiri sıfır ya da eksi; kâr faktörü < 1,2; t-istatistiği < 2; şans düzeltmesi sonrası Sharpe <= 0; Monte Carlo düşüşü > %20 |
| destek_donus | ilk 20 | kaldı | 2610 | 235 | -0.097 | 0.859 | -3.5 | -0.2132 | 0.959 | 646 / -0.2218 | beklenen getiri sıfır ya da eksi; kâr faktörü < 1,2; t-istatistiği < 2; şans düzeltmesi sonrası Sharpe <= 0; Monte Carlo düşüşü > %20 |
| destek_donus | 21-50 | kaldı | 3425 | 354 | -0.1291 | 0.813 | -5.43 | -0.2375 | 0.994 | 984 / -0.1502 | beklenen getiri sıfır ya da eksi; kâr faktörü < 1,2; t-istatistiği < 2; şans düzeltmesi sonrası Sharpe <= 0; Monte Carlo düşüşü > %20 |
| destek_donus | 51-100 | kaldı | 6038 | 470 | -0.1559 | 0.773 | -8.91 | -0.2594 | 0.993 | 1658 / -0.1578 | beklenen getiri sıfır ya da eksi; kâr faktörü < 1,2; t-istatistiği < 2; şans düzeltmesi sonrası Sharpe <= 0; Monte Carlo düşüşü > %20 |
| direnc_donus | ilk 20 | kaldı | 2761 | 189 | -0.0557 | 0.918 | -2.0 | -0.1828 | 0.914 | 756 / -0.053 | beklenen getiri sıfır ya da eksi; kâr faktörü < 1,2; t-istatistiği < 2; şans düzeltmesi sonrası Sharpe <= 0; Monte Carlo düşüşü > %20 |
| direnc_donus | 21-50 | kaldı | 4005 | 311 | -0.1068 | 0.844 | -4.91 | -0.2223 | 0.993 | 1239 / -0.0256 | beklenen getiri sıfır ya da eksi; kâr faktörü < 1,2; t-istatistiği < 2; şans düzeltmesi sonrası Sharpe <= 0; Monte Carlo düşüşü > %20 |
| direnc_donus | 51-100 | kaldı | 6816 | 458 | -0.0827 | 0.875 | -4.98 | -0.205 | 0.961 | 2206 / -0.1511 | beklenen getiri sıfır ya da eksi; kâr faktörü < 1,2; t-istatistiği < 2; şans düzeltmesi sonrası Sharpe <= 0; Monte Carlo düşüşü > %20 |
| goreli_guc | ilk 20 | kaldı | 370 | 134 | -0.1083 | 0.845 | -1.48 | -0.2218 | 0.495 | 84 / 0.2705 | beklenen getiri sıfır ya da eksi; kâr faktörü < 1,2; t-istatistiği < 2; şans düzeltmesi sonrası Sharpe <= 0; Monte Carlo düşüşü > %20 |
| goreli_guc | 21-50 | kaldı | 384 | 189 | -0.0747 | 0.893 | -1.01 | -0.1962 | 0.464 | 152 / -0.3365 | beklenen getiri sıfır ya da eksi; kâr faktörü < 1,2; t-istatistiği < 2; şans düzeltmesi sonrası Sharpe <= 0; Monte Carlo düşüşü > %20 |
| goreli_guc | 51-100 | kaldı | 434 | 232 | -0.2896 | 0.621 | -4.59 | -0.3652 | 0.507 | 156 / -0.0926 | beklenen getiri sıfır ya da eksi; kâr faktörü < 1,2; t-istatistiği < 2; şans düzeltmesi sonrası Sharpe <= 0; Monte Carlo düşüşü > %20 |

**0 / 15 kurulum-grup geçti.**
Hiçbiri geçmedi: uygulama "net sinyal yok" demeye devam eder.
