# Model – prehľad parametrov

Zdroj: strategy/data/ (Spotify for Artists) a strategy/videa-log.csv + metriky.csv. Tabuľka sa prepisuje každý týždeň; poznámky pod ňou sú ručné.

<!-- AUTO:START -->
_Automaticky generované `tools/analyza.py`, 2026-12-13. Intervaly 95 %. Ručné poznámky pod blokom sa nemenia._

| Parameter | Odhad | Interval | n | Metóda / poznámka |
| --- | --- | --- | --- | --- |
| Save rate Hranica Maskulinizmu (uloženia / poslucháči, 12 mes.) | 4,8 % | 2,7 % – 8,4 % | 229 posl. | Wilson 95 % |
| Save rate Nočná (uloženia / poslucháči, 12 mes.) | 9,2 % | 5,2 % – 15,7 % | 120 posl. | Wilson 95 % |
| Save rate Nechám Ťa Dnu (uloženia / poslucháči, 12 mes.) | 8,9 % | 5,1 % – 15,3 % | 123 posl. | Wilson 95 % |
| Save rate Zlatý Bakteriofág (uloženia / poslucháči, 12 mes.) | 4,8 % | 2,1 % – 10,8 % | 104 posl. | Wilson 95 % |
| Save rate Vinylové Platne - Bonus (uloženia / poslucháči, 12 mes.) | 4,0 % | 1,4 % – 11,1 % | 75 posl. | Wilson 95 % |
| Save rate Fred Na Učenie (uloženia / poslucháči, 12 mes.) | 5,6 % | 2,2 % – 13,6 % | 71 posl. | Wilson 95 % |
| Save rate Projekcie (uloženia / poslucháči, 12 mes.) | 6,1 % | 4,1 % – 8,9 % | 379 posl. | Wilson 95 % |
| Save rate Inhalujem (uloženia / poslucháči, 12 mes.) | 6,0 % | 4,5 % – 7,9 % | 737 posl. | Wilson 95 % |
| Save rate Makety (uloženia / poslucháči, 12 mes.) | 7,3 % | 4,7 % – 11,1 % | 261 posl. | Wilson 95 % |
| Save rate Stavy (uloženia / poslucháči, 12 mes.) | 8,1 % | 6,8 % – 9,7 % | 1293 posl. | Wilson 95 % |
| Save rate Inhalujem - Piano Version (uloženia / poslucháči, 12 mes.) | 11,6 % | 6,6 % – 19,6 % | 95 posl. | Wilson 95 % |
| Save rate Špaky (uloženia / poslucháči, 12 mes.) | 25,4 % | 19,9 % – 31,7 % | 205 posl. | Wilson 95 % |
| Save rate ostatné piesne spolu (bez Špaky) | 7,1 % | 6,3 % – 8,0 % | 3487 posl. | Wilson; poslucháči sa medzi piesňami prekrývajú → interval je príliš úzky |
| Rozdiel Špaky vs. ostatné | 18,3 p. b. | z = 9,3; p < 0,001 |  | test dvoch podielov; nezávislosť porušená, nehovorí o príčine (kvalita vs. zloženie publika) |
| Streamy v 1. týždni po vydaní (proxy pre S) | 1774, 1657, 492, 939, 203 |  | 5 vydaní | Spearman ρ = -0,90 vs. poradie vydania, exaktný (120 permutácií), jednostranný p = 0,042. n je príliš malé na spoľahlivý záver; jedna odľahlá hodnota by ho zmenila. |
|   p-hodnota trendu S | 0,042 |  | 5 vydaní | exaktný (120 permutácií) |
| Retencia (priem. denné streamy dni 29–90 / 1. týždeň) | medián 0,13 | rozsah 0,13 – 0,26 | 5 vydaní | bez intervalu spoľahlivosti; konzistentné s R < 1, ak hlboko pod 1 |
| Konverzia fanúšikov Projekcie (2024-05-12) | 1,18 |  |  | nadbytočné uloženia dni −1…+6 (83) / followeri pred vydaním (71); počíta uloženia, nie ľudí |
| Konverzia fanúšikov Inhalujem (2024-11-24) | 0,59 |  |  | nadbytočné uloženia dni −1…+6 (73) / followeri pred vydaním (124); počíta uloženia, nie ľudí |
| Zdvih predchádzajúcej piesne Projekcie po Inhalujem | 1,70 |  |  | streamy 28 dní po / 28 dní pred; mätúci faktor: prirodzený pokles starej piesne |
| Konverzia fanúšikov Makety (2025-06-29) | 0,14 |  |  | nadbytočné uloženia dni −1…+6 (39) / followeri pred vydaním (290); počíta uloženia, nie ľudí |
| Zdvih predchádzajúcej piesne Inhalujem po Makety | 0,78 |  |  | streamy 28 dní po / 28 dní pred; mätúci faktor: prirodzený pokles starej piesne |
| Konverzia fanúšikov Stavy (2026-01-09) | 0,39 |  |  | nadbytočné uloženia dni −1…+6 (88) / followeri pred vydaním (226); počíta uloženia, nie ľudí |
| Zdvih predchádzajúcej piesne Makety po Stavy | 2,13 |  |  | streamy 28 dní po / 28 dní pred; mätúci faktor: prirodzený pokles starej piesne |
| Konverzia fanúšikov Špaky (2026-08-14) | 0,12 |  |  | nadbytočné uloženia dni −1…+6 (31) / followeri pred vydaním (255); počíta uloženia, nie ľudí |
| Zdvih predchádzajúcej piesne Stavy po Špaky | 1,98 |  |  | streamy 28 dní po / 28 dní pred; mätúci faktor: prirodzený pokles starej piesne |
<!-- AUTO:END -->

## Čo by zmenilo závery
- Save rate Špaky: ak sa pri cudzích poslucháčoch z TikToku dostane pod ~10 %, vysoká hodnota bola efekt publika, nie piesne.
- Trend S: ďalšie vydanie s 1. týždňom > 1 000 streamov by trend oslabilo (ρ by stúpol).

## Prenos publika medzi piesňami (proxy pre veľkosť štýlovej zmeny)
Spotify nedáva prekryv poslucháčov na úrovni používateľov, preto dve nepriame miery (n = 5 vydaní, bez intervalov – len popis):

- Nadbytočné uloženia = uloženia účtu v dňoch −1 až +6 mínus priemer 28 dní pred tým. Počíta uloženia, nie unikátnych ľudí.
- Makety: followeri boli nafúknutí májovou kampaňou 2025 (+64), ktorí novú pieseň neuložili → kampaň nepriniesla fanúšikov.
- Zdvih > 1: poslucháči novej piesne idú aj na predchádzajúcu (štýlovo blízko). Mätúci faktor: prirodzený pokles staršej piesne.
- Presnejšie: snímka „Fans also like“ pred a po každom vydaní; zhoda zoznamov (Jaccard) = miera, či vás algoritmus po vydaní presunul inam.

## Exploration vs. exploitation (riziko lokálneho minima)
- Výber háčikov/formátov ako viacramenný bandit: Thompson sampling s Beta priormi na zdieľania na zhliadnutie (alebo dopozeranie). Každý týždeň sa varianty losujú úmerne pravdepodobnosti, že sú najlepšie → slabšie dostávajú menej, ale nikdy nula.
- Pevná rezerva: ≥ 20–25 % videí týždenne na nové formáty/niky mimo top háčikov (ochrana pred lokálnym minimom, aj pri zmene štýlu piesní).
- Kedy veriť víťazovi: zhliadnutia sú silne zhlukované po videách (heavy tail), preto jednotka vzorky = video, nie zhliadnutie. Minimum ≥ 5 videí na variant a rozdiel overiť permutačným testom na úrovni videí.
- Orientačne: zistiť zdvojnásobenie share rate 1 % → 2 % (α = 0,05, sila 80 %) chce ~2 300 zhliadnutí na variant pri nezávislých zhliadnutiach; reálne viac kvôli zhlukovaniu.
