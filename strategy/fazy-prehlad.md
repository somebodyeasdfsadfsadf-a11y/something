# Fázy modelu (2026-12-17)

_Automaticky z `tools/fazy.py`. Zmeraných videí (≥ 100 zhliadnutí): 0. Fáza 1, nové ramená dostávajú spolu 0% videí. Ďalšia fáza od 15 zmeraných videí._

Úspech = video nad priemerom (zdieľania + uloženia na 1000 zhliadnutí). Kým má rameno menej ako 5 videí, interval je taký široký, že sa o ňom nič netvrdí; P(najlepšie) je vtedy skoro náhoda.
Slabé video = pod 50% mediánu; v P(najlepšie) sa počíta ako 2 neúspechy (penalizácia). Rameno s ≥ 8 videami, ktorého podiel slabých má dolnú hranicu 95 % intervalu nad 50%, vypadne. Nové ramená sú len mutácie ramien s aspoň mediánovým skóre. Vynechaných 7 videí s podozrením na potlačený dosah (`dosah-prehlad.md`). História účtov (`historia-prehlad.md`) vstupuje do prahu ako 5 videí s priemerom 0.9.

## hacik (Špaky)

Rozšírenie: fáza 1: čaká sa na 15 zmeraných videí (teraz 0)

| rameno | stav | videí | úspechy | úspešnosť (95 % interval) | slabé | P(najlepšie) | poznámka |
|---|---|---|---|---|---|---|---|
| SP-L1 | aktivne | 0 | 0 | – |  | – | štart |
| SP-L3 | aktivne | 0 | 0 | – |  | – | štart |
| SP-L5 | aktivne | 0 | 0 | – |  | – | štart |
| SP-L2 | caka | 0 | 0 | – |  | – |  |
| SP-L6 | caka | 0 | 0 | – |  | – |  |
| SP-L4 | caka | 0 | 0 | – |  | – |  |

## nika

Rozšírenie: fáza 1: čaká sa na 15 zmeraných videí (teraz 0)

| rameno | stav | videí | úspechy | úspešnosť (95 % interval) | slabé | P(najlepšie) | poznámka |
|---|---|---|---|---|---|---|---|
| introvert | aktivne | 0 | 0 | – |  | – | štart |
| rano_po | aktivne | 0 | 0 | – |  | – | štart |
| situationship | aktivne | 0 | 0 | – |  | – | štart |
| piatok_vecer | caka | 0 | 0 | – |  | – |  |
| sk_cz_hudba | aktivne | 0 | 0 | – |  | – |  |
| muzikanti | aktivne | 0 | 0 | – |  | – |  |
| silvester | caka | 0 | 0 | – |  | – |  |
| red_flags | caka | 0 | 0 | – |  | – |  |
| zly_den | caka | 0 | 0 | – |  | – |  |
| skuskove | caka | 0 | 0 | – |  | – |  |

## caption_styl

Rozšírenie: fáza 1: čaká sa na 15 zmeraných videí (teraz 0)

| rameno | stav | videí | úspechy | úspešnosť (95 % interval) | slabé | P(najlepšie) | poznámka |
|---|---|---|---|---|---|---|---|
| vyzva | aktivne | 0 | 0 | – |  | – | štart |
| priznanie | aktivne | 0 | 0 | – |  | – | štart |
| kratke | caka | 0 | 0 | – |  | – |  |

## tag_set

Rozšírenie: fáza 1: čaká sa na 15 zmeraných videí (teraz 0)

| rameno | stav | videí | úspechy | úspešnosť (95 % interval) | slabé | P(najlepšie) | poznámka |
|---|---|---|---|---|---|---|---|
| N2_SK | aktivne | 0 | 0 | – |  | – | štart |
| N1_SKCZ | aktivne | 0 | 0 | – |  | – | štart |
| N2_CZ | caka | 0 | 0 | – |  | – |  |
| N1_ZANER | caka | 0 | 0 | – |  | – |  |

## styl_videa

Rozšírenie: fáza 1: čaká sa na 15 zmeraných videí (teraz 0)

| rameno | stav | videí | úspechy | úspešnosť (95 % interval) | slabé | P(najlepšie) | poznámka |
|---|---|---|---|---|---|---|---|
| veta-vers | vyradene | 0 | 0 | – |  | – | 2026-12-15: jednoklipový štýl vypnutý (príkaz používateľa) |
| len-vers | vyradene | 0 | 0 | – |  | – | 2026-12-15: jednoklipový štýl vypnutý (príkaz používateľa) |
| karaoke-jemne | vyradene | 0 | 0 | – |  | – | 2026-12-15: jednoklipový štýl vypnutý (príkaz používateľa) |
| len-veta | vyradene | 0 | 0 | – |  | – | 2026-12-15: jednoklipový štýl vypnutý (príkaz používateľa) |
| A-dennik | vyradene | 0 | 0 | – |  | – | 2026-12-15: jednoklipový štýl vypnutý (príkaz používateľa) |
| B-vers | vyradene | 0 | 0 | – |  | – | 2026-12-15: jednoklipový štýl vypnutý (príkaz používateľa) |
| C-pribeh | vyradene | 0 | 0 | – |  | – | 2026-12-15: jednoklipový štýl vypnutý (príkaz používateľa) |
| rytmus-4 | aktivne | 0 | 0 | – |  | – | príkaz používateľa 2026-12-15: len strih do rytmu |
| rytmus-6 | aktivne | 0 | 0 | – |  | – | príkaz používateľa 2026-12-15: len strih do rytmu |

## zaber

Rozšírenie: fáza 1: čaká sa na 15 zmeraných videí (teraz 0)

| rameno | stav | videí | úspechy | úspešnosť (95 % interval) | slabé | P(najlepšie) | poznámka |
|---|---|---|---|---|---|---|---|
| archive | aktivne | 0 | 0 | – |  | – | štart |
| stock | aktivne | 0 | 0 | – |  | – | štart |
| vlastne | caka | 0 | 0 | – |  | – |  |
