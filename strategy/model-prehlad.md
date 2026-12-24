# Model – prehľad parametrov

Zdroj: strategy/data/ (Spotify for Artists) a strategy/videa-log.csv + metriky.csv. Tabuľka sa prepisuje každý týždeň; poznámky pod ňou sú ručné.

<!-- AUTO:START -->
_Automaticky generované `tools/analyza.py`, 2026-12-24. Intervaly 95 %. Ručné poznámky pod blokom sa nemenia._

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
| [tiktok] zhliadnutia (medián) | 243 |  | 7 videí | efekt platformy: úroveň sa nepoolovala, normalizuje sa |
| [tiktok] lajky / 1000 zhliadnutí (medián) | 12,3 |  | 7 videí | po platforme |
| [tiktok] zdieľania+uloženia / 1000 zhliadnutí (priemer) | 0,0 | 0,0 – 0,0 | 7 videí | bootstrap po videách |
| háčik SP-L1: spoločné skóre (log, všetky platformy) | 0,09 (zmenšený, w = 0,40) |  | 2 kreatív | empirický Bayes k = 3; permutačný test skupina vs. ostatné, p = netestované (n < 5 kreatív) |
| háčik SP-L3: spoločné skóre (log, všetky platformy) | -0,06 (zmenšený, w = 0,40) |  | 2 kreatív | empirický Bayes k = 3; permutačný test skupina vs. ostatné, p = netestované (n < 5 kreatív) |
| háčik SP-L5: spoločné skóre (log, všetky platformy) | 0,12 (zmenšený, w = 0,50) |  | 3 kreatív | empirický Bayes k = 3; permutačný test skupina vs. ostatné, p = netestované (n < 5 kreatív) |
| háčik SP-L1: zdieľania+uloženia (log, TikTok+IG) | 0,00 (zmenšený, w = 0,40) |  | 2 kreatív | empirický Bayes k = 3; permutačný test skupina vs. ostatné, p = netestované (n < 5 kreatív) |
| háčik SP-L3: zdieľania+uloženia (log, TikTok+IG) | 0,00 (zmenšený, w = 0,40) |  | 2 kreatív | empirický Bayes k = 3; permutačný test skupina vs. ostatné, p = netestované (n < 5 kreatív) |
| háčik SP-L5: zdieľania+uloženia (log, TikTok+IG) | 0,00 (zmenšený, w = 0,50) |  | 3 kreatív | empirický Bayes k = 3; permutačný test skupina vs. ostatné, p = netestované (n < 5 kreatív) |
| formát (zdroj|štýl) internet|B-vers: spoločné skóre (log, všetky platformy) | -0,09 (zmenšený, w = 0,25) |  | 1 kreatív | empirický Bayes k = 3; permutačný test skupina vs. ostatné, p = netestované (n < 5 kreatív) |
| formát (zdroj|štýl) stock|A-dennik: spoločné skóre (log, všetky platformy) | 0,26 (zmenšený, w = 0,50) |  | 3 kreatív | empirický Bayes k = 3; permutačný test skupina vs. ostatné, p = netestované (n < 5 kreatív) |
| formát (zdroj|štýl) stock|B-vers: spoločné skóre (log, všetky platformy) | -0,06 (zmenšený, w = 0,40) |  | 2 kreatív | empirický Bayes k = 3; permutačný test skupina vs. ostatné, p = netestované (n < 5 kreatív) |
| formát (zdroj|štýl) stock|veta-vers: spoločné skóre (log, všetky platformy) | 0,04 (zmenšený, w = 0,25) |  | 1 kreatív | empirický Bayes k = 3; permutačný test skupina vs. ostatné, p = netestované (n < 5 kreatív) |
| formát (zdroj|štýl) internet|B-vers: zdieľania+uloženia (log, TikTok+IG) | 0,00 (zmenšený, w = 0,25) |  | 1 kreatív | empirický Bayes k = 3; permutačný test skupina vs. ostatné, p = netestované (n < 5 kreatív) |
| formát (zdroj|štýl) stock|A-dennik: zdieľania+uloženia (log, TikTok+IG) | 0,00 (zmenšený, w = 0,50) |  | 3 kreatív | empirický Bayes k = 3; permutačný test skupina vs. ostatné, p = netestované (n < 5 kreatív) |
| formát (zdroj|štýl) stock|B-vers: zdieľania+uloženia (log, TikTok+IG) | 0,00 (zmenšený, w = 0,40) |  | 2 kreatív | empirický Bayes k = 3; permutačný test skupina vs. ostatné, p = netestované (n < 5 kreatív) |
| formát (zdroj|štýl) stock|veta-vers: zdieľania+uloženia (log, TikTok+IG) | 0,00 (zmenšený, w = 0,25) |  | 1 kreatív | empirický Bayes k = 3; permutačný test skupina vs. ostatné, p = netestované (n < 5 kreatív) |
| nika ?: spoločné skóre (log, všetky platformy) | 0,03 (zmenšený, w = 0,40) |  | 2 kreatív | empirický Bayes k = 3; permutačný test skupina vs. ostatné, p = netestované (n < 5 kreatív) |
| nika introvert: spoločné skóre (log, všetky platformy) | 0,11 (zmenšený, w = 0,25) |  | 1 kreatív | empirický Bayes k = 3; permutačný test skupina vs. ostatné, p = netestované (n < 5 kreatív) |
| nika rano_po: spoločné skóre (log, všetky platformy) | -0,08 (zmenšený, w = 0,25) |  | 1 kreatív | empirický Bayes k = 3; permutačný test skupina vs. ostatné, p = netestované (n < 5 kreatív) |
| nika situationship: spoločné skóre (log, všetky platformy) | 0,12 (zmenšený, w = 0,50) |  | 3 kreatív | empirický Bayes k = 3; permutačný test skupina vs. ostatné, p = netestované (n < 5 kreatív) |
| nika ?: zdieľania+uloženia (log, TikTok+IG) | 0,00 (zmenšený, w = 0,40) |  | 2 kreatív | empirický Bayes k = 3; permutačný test skupina vs. ostatné, p = netestované (n < 5 kreatív) |
| nika introvert: zdieľania+uloženia (log, TikTok+IG) | 0,00 (zmenšený, w = 0,25) |  | 1 kreatív | empirický Bayes k = 3; permutačný test skupina vs. ostatné, p = netestované (n < 5 kreatív) |
| nika rano_po: zdieľania+uloženia (log, TikTok+IG) | 0,00 (zmenšený, w = 0,25) |  | 1 kreatív | empirický Bayes k = 3; permutačný test skupina vs. ostatné, p = netestované (n < 5 kreatív) |
| nika situationship: zdieľania+uloženia (log, TikTok+IG) | 0,00 (zmenšený, w = 0,50) |  | 3 kreatív | empirický Bayes k = 3; permutačný test skupina vs. ostatné, p = netestované (n < 5 kreatív) |
| štýl popisu ?: spoločné skóre (log, všetky platformy) | 0,05 (zmenšený, w = 0,70) |  | 7 kreatív | empirický Bayes k = 3; permutačný test skupina vs. ostatné, p = netestované (n < 5 kreatív) |
| štýl popisu ?: zdieľania+uloženia (log, TikTok+IG) | 0,00 (zmenšený, w = 0,70) |  | 7 kreatív | empirický Bayes k = 3; permutačný test skupina vs. ostatné, p = netestované (n < 5 kreatív) |
| sada hashtagov ?: spoločné skóre (log, všetky platformy) | 0,05 (zmenšený, w = 0,70) |  | 7 kreatív | empirický Bayes k = 3; permutačný test skupina vs. ostatné, p = netestované (n < 5 kreatív) |
| sada hashtagov ?: zdieľania+uloženia (log, TikTok+IG) | 0,00 (zmenšený, w = 0,70) |  | 7 kreatív | empirický Bayes k = 3; permutačný test skupina vs. ostatné, p = netestované (n < 5 kreatív) |
| strih (jeden/dva/rytmus) ?: spoločné skóre (log, všetky platformy) | 0,05 (zmenšený, w = 0,70) |  | 7 kreatív | empirický Bayes k = 3; permutačný test skupina vs. ostatné, p = netestované (n < 5 kreatív) |
| strih (jeden/dva/rytmus) ?: zdieľania+uloženia (log, TikTok+IG) | 0,00 (zmenšený, w = 0,70) |  | 7 kreatív | empirický Bayes k = 3; permutačný test skupina vs. ostatné, p = netestované (n < 5 kreatív) |
| typ záberu (svetlo-pohyb) ?: spoločné skóre (log, všetky platformy) | 0,05 (zmenšený, w = 0,70) |  | 7 kreatív | empirický Bayes k = 3; permutačný test skupina vs. ostatné, p = netestované (n < 5 kreatív) |
| typ záberu (svetlo-pohyb) ?: zdieľania+uloženia (log, TikTok+IG) | 0,00 (zmenšený, w = 0,70) |  | 7 kreatív | empirický Bayes k = 3; permutačný test skupina vs. ostatné, p = netestované (n < 5 kreatív) |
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

## Fázy: štart na malej množine, potom rozširovanie (`tools/fazy.py`)
Cieľ: prvé týždne nemíňať videá na desiatky kombinácií, ale rýchlo spoznať malé jadro a až z neho skúšať nové veci. Beží samo v týždennom behu (`captions_bandit.py weights` → `fazy.py`), stav je v `strategy/fazy.csv`, prehľad v `strategy/fazy-prehlad.md`.

**Štartová množina (Špaky).** Zatiaľ nie sú žiadne dáta z videí, preto je výber podľa pravidiel, nie podľa výsledkov:

| dimenzia | štart | čaká (poradie) | prečo |
|---|---|---|---|
| háčik | SP-L1, SP-L3, SP-L5 | SP-L2, SP-L6, SP-L4 | SP-L3 je refrén, SP-L1 opakovaný „nikomu nepoviem“ + najsilnejšia nika, SP-L5 tretia emócia (situationship); každý má vlastnú niku |
| nika | introvert, rano_po, situationship | piatok_vecer, sk_cz_hudba, muzikanti, silvester, … | jedna na háčik, aby sa efekt niky nemiešal |
| štýl popisu | vyzva, priznanie | kratke | pravidlá: zdieľania vs. uloženia |
| sada hashtagov | N2_SK, N1_SKCZ | N2_CZ, N1_ZANER | pravidlo 11 (1 široký SK/CZ, 1–2 nika, #lavide) |
| **obraz: vizuálny preset** | veta-vers, len-vers, karaoke-jemne | len-veta, A-dennik, B-vers, C-pribeh | obraz má veľký vplyv, preto 3 presety hneď od začiatku (strop 4) |
| **obraz: zdroj záberov** | archive, stock | vlastne | vlastné zábery sa zapnú, keď budú v `footage/vlastne/` |

A/B/C z PR 13 sa môžu pridať až keď budú v `config.yaml` → `render.styles` (inak ich model preskočí).

**Prečo nie všetky kombinácie.** Štart má 3 × 3 × 2 × 2 × 3 × 2 = 216 buniek, pri ~15 videách týždenne by každá bunka dostala zhruba 1 video za štvrťrok. Každá dimenzia sa preto hodnotí zvlášť (aditívny model hlavných efektov, ~15 parametrov). Funguje to, lebo `lavide.py` strieda dimenzie nezávisle (vyvážený, takmer faktorový dizajn). Cena: interakcie (napr. preset X funguje len s háčikom Y) model nevidí; overiť sa dajú neskôr cieleným testom dvoch víťazov.

**Pravidlá rozširovania** (pre každú dimenziu zvlášť, háčiky zvlášť pre každú pieseň):
1. Fáza 1: kým nie je 15 zmeraných videí (≥ 100 zhliadnutí), nepridáva sa nič.
2. Nové rameno sa pridá, až keď má každé aktívne rameno ≥ 5 zmeraných videí a dimenzia nemá vyzývateľa (nové rameno pod 5 videí). Naraz najviac 1 nové rameno na dimenziu.
3. Ktoré: najprv „mutácia lídra“ (riadok s `rodic` = rameno s najlepším priemerom), potom potomok iného aktívneho ramena, potom podľa poradia. Nika sa pridá len ak ju používa aktívny háčik; nový háčik si zapne aj svoju niku.
4. Strop (háčiky 4, niky 4, popis 3, hashtagy 3, presety 4, zábery 3): pri plnej dimenzii sa niečo vyradí len ak má ≥ 8 videí a P(najlepšie) < 5 %. Inak sa čaká na dáta, nič sa nehádže.
5. Podiel videí pre vyzývateľov rastie s dátami: fáza 2 (od 15 videí) 15 %, fáza 3 (od 45) 25 %, fáza 4 (od 90) 33 %. Zvyšok sa delí podľa váh banditu, v ktorom aj naďalej ide 20 % rovnomerne (`weights.explore`). Vizuálne presety, zábery a niky sa striedajú rovnomerne, tam fáza len zapína a vypína.

**Neistota.** `fazy-prehlad.md` ukazuje pri každom ramene úspechy / videá s 95 % Wilsonovým intervalom a P(najlepšie). Pri n < 5 je označené „málo dát“ a o ramene sa nič netvrdí. Pri 5 videách je interval napr. 40 % úspešnosti = 12 – 77 %, takže rozšírenie po 5 videách neznamená, že víťaz je známy, len že jadro je dosť zmapované na to, aby sa oplatilo skúšať ďalej.

**Ručné zásahy.** V `fazy.csv` sa dá zmeniť `stav` (aktivne / caka / vyradene) alebo poradie čakajúcich. Zmazanie súboru = návrat na štart. Nová pieseň v `weekly_song` dostane automaticky prvé 3 háčiky z `hooky.csv` ako štart.

## Potlačený dosah a penalizácia slabých videí (`tools/dosah.py`, `tools/fazy.py`)
TikTok niekedy omylom pošle aj originálne video na ~0 zhliadnutí. Model nič neobchádza, len také videá rozpozná a neučí sa z nich, aby nevyradil dobrý háčik kvôli chybe distribúcie.

**Podozrenie na potlačenie** (každý TikTok účet zvlášť, účet podľa niky z `publish.buffer.ucty`):
- Video sa hodnotí po ≥ 1 dni. Podozrivé = menej ako max(20, 10 % mediánu posledných 10 nepodozrivých videí účtu) zhliadnutí. Účet bez 5 videí má len pevnú hranicu 20.
- 3 podozrivé po sebe na jednom účte = pravdepodobne potlačený účet. Panel (Čo potrebujem od teba + Model) odporučí 2–3 dni pauzu na tom účte, potom 1 video denne, kontrolu Stavu účtu v appke a odvolanie, ak je porušenie neoprávnené. Videá nemazať a nenahrávať znova tie isté.
- Podozrivé videá sa vynechajú vo všetkých učeniach: fázy, váhy háčikov (`lavide.py weights`), popisy a hashtagy, týždenná analýza. Zoznam a dôvody sú v `strategy/dosah.csv` a `dosah-prehlad.md`.
- Ak má jedno rameno výrazne viac ~0 videí ako zvyšok (aspoň 3 a dolná hranica 95 % intervalu nad 2× podielom ostatných), príčina je skôr obsah (napr. fajčenie v zábere). Fázy také rameno vyradia. Toto je jediný prípad, keď ~0 videá rameno trestajú.

**Úroveň účtu zvlášť.** `dosah-prehlad.md` má týždenný medián zhliadnutí každého účtu (bez podozrivých videí) a relatívny dosah videa = zhliadnutia / základ účtu. Ak klesne celý týždeň na účte, je to účet, nie háčik. Úspech v modeli je pomer (zdieľania + uloženia na 1000 zhliadnutí), teda od dosahu účtu už z veľkej časti očistený. Obmedzenie: účty sú rozdelené podľa niky, takže efekt niky a efekt účtu sa na zhliadnutiach oddeliť nedajú, na pomere áno.

**Penalizácia slabých videí** (aby sa model neučil robiť slabé videá; oddelené od potlačenia, lebo potlačené videá sa sem vôbec nedostanú):
- Slabé video = (zdieľania + uloženia) / 1000 zhliadnutí pod 50 % mediánu. V posteriori Beta sa počíta ako 2 neúspechy namiesto 1, takže slabé ramená rýchlejšie strácajú podiel videí.
- Rameno s ≥ 8 videami, ktorého podiel slabých má dolnú hranicu 95 % Wilsonovho intervalu nad 50 %, vypadne aj vtedy, keď dimenzia nie je plná. Posledné rameno dimenzie nevypadne nikdy.
- Nové ramená sú len mutácie víťazov (rodič má aspoň mediánové penalizované skóre) alebo ramená bez rodiča; potomkovia slabých čakajú.
- Váhy jadra počítajú fázy samé z penalizovaného Thompson samplingu (20 % ostáva rovnomerne, `weights.explore`), a prebijú váhy z `lavide.py` a `captions_bandit.py`.
