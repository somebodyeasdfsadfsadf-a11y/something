# Nápady kapely – denník so štatistickým verdiktom

Každý nápad: dátum, čo, verdikt (áno / nie / testovať), prečo, stav. Kontroluje sa pri každom audite workflowu.

| Dátum | Nápad | Verdikt | Prečo (štatistika) | Stav |
|---|---|---|---|---|
| 2026-12-13 | Spájať dáta z TikToku, Reels a Shorts (rovnaké video na 3 platformách = rýchlejšie učenie, ~3× viac zhliadnutí) | Áno, s obmedzeniami | Jednotka vzorky je video, nie zhliadnutie, takže 3 platformy nedajú 3× viac nezávislých pozorovaní. Zrýchlenie učenia je menšie než 3× a závisí od toho, ako veľmi sa výsledky platforiem zhodujú. Zdieľania aj uloženia vracajú cez Postiz len TikTok a Instagram (overené v kóde Postizu), YouTube nie. Preto sa poolujú len spoločné metriky, po normalizácii podľa platformy. Zhliadnutia navyše (dosah) sú reálne a nezávislé od učenia. | Implementované v PR 6 (váhy: TikTok 1, IG 0,5, YouTube 0; empirický Bayes pre efekt háčika) |
| 2026-12-13 | TikTok s oficiálnym zvukom (UPLOAD) namiesto automatického zverejnenia | Áno | Videá sa zbierajú pod stránkou oficiálneho zvuku, ktorá vedie na Spotify. Cena cca 30 s ručnej práce na video. | Nastavené v PR 7 |
