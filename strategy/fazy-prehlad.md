# Fázy modelu (2026-12-21)

_Automaticky z `tools/fazy.py`. Zmeraných videí (≥ 100 zhliadnutí): 7. Fáza 1, nové ramená dostávajú spolu 0% videí. Ďalšia fáza od 15 zmeraných videí._

Úspech = video nad priemerom (zdieľania + uloženia na 1000 zhliadnutí). Kým má rameno menej ako 5 videí, interval je taký široký, že sa o ňom nič netvrdí; P(najlepšie) je vtedy skoro náhoda.
Slabé video = pod 50% mediánu; v P(najlepšie) sa počíta ako 2 neúspechy (penalizácia). Rameno s ≥ 8 videami, ktorého podiel slabých má dolnú hranicu 95 % intervalu nad 50%, vypadne. Nové ramená sú len mutácie ramien s aspoň mediánovým skóre. História účtov (`historia-prehlad.md`) vstupuje do prahu ako 5 videí s priemerom 0.9; aktuálny prah 0.4.

## hacik (Špaky)

Rozšírenie: fáza 1: čaká sa na 15 zmeraných videí (teraz 7)

| rameno | stav | videí | úspechy | úspešnosť (95 % interval) | slabé | P(najlepšie) | poznámka |
|---|---|---|---|---|---|---|---|
| SP-L1 | aktivne | 2 | 0 | 0% (0% – 66%) málo dát | 0 | – | štart |
| SP-L3 | aktivne | 2 | 0 | 0% (0% – 66%) málo dát | 0 | – | štart |
| SP-L5 | aktivne | 3 | 0 | 0% (0% – 56%) málo dát | 0 | – | štart |
| SP-L2 | caka | 0 | 0 | – |  | – |  |
| SP-L6 | caka | 0 | 0 | – |  | – |  |
| SP-L4 | caka | 0 | 0 | – |  | – |  |

## nika

Rozšírenie: fáza 1: čaká sa na 15 zmeraných videí (teraz 7)

| rameno | stav | videí | úspechy | úspešnosť (95 % interval) | slabé | P(najlepšie) | poznámka |
|---|---|---|---|---|---|---|---|
| introvert | aktivne | 1 | 0 | 0% (0% – 79%) málo dát | 0 | – | štart |
| rano_po | aktivne | 1 | 0 | 0% (0% – 79%) málo dát | 0 | – | štart |
| situationship | aktivne | 3 | 0 | 0% (0% – 56%) málo dát | 0 | – | štart |
| piatok_vecer | caka | 0 | 0 | – |  | – |  |
| sk_cz_hudba | aktivne | 0 | 0 | – |  | – |  |
| muzikanti | aktivne | 0 | 0 | – |  | – |  |
| silvester | caka | 0 | 0 | – |  | – |  |
| red_flags | caka | 0 | 0 | – |  | – |  |
| zly_den | caka | 0 | 0 | – |  | – |  |
| skuskove | caka | 0 | 0 | – |  | – |  |

## caption_styl

Rozšírenie: fáza 1: čaká sa na 15 zmeraných videí (teraz 7)

| rameno | stav | videí | úspechy | úspešnosť (95 % interval) | slabé | P(najlepšie) | poznámka |
|---|---|---|---|---|---|---|---|
| vyzva | aktivne | 0 | 0 | – |  | – | štart |
| priznanie | aktivne | 0 | 0 | – |  | – | štart |
| kratke | caka | 0 | 0 | – |  | – |  |

## tag_set

Rozšírenie: fáza 1: čaká sa na 15 zmeraných videí (teraz 7)

| rameno | stav | videí | úspechy | úspešnosť (95 % interval) | slabé | P(najlepšie) | poznámka |
|---|---|---|---|---|---|---|---|
| N2_SK | aktivne | 0 | 0 | – |  | – | štart |
| N1_SKCZ | aktivne | 0 | 0 | – |  | – | štart |
| N2_CZ | caka | 0 | 0 | – |  | – |  |
| N1_ZANER | caka | 0 | 0 | – |  | – |  |

## styl_videa

Rozšírenie: fáza 1: čaká sa na 15 zmeraných videí (teraz 7)

| rameno | stav | videí | úspechy | úspešnosť (95 % interval) | slabé | P(najlepšie) | poznámka |
|---|---|---|---|---|---|---|---|
| veta-vers | vyradene | 1 | 0 | 0% (0% – 79%) málo dát | 0 | – | 2026-12-15: jednoklipový štýl vypnutý (príkaz používateľa) |
| len-vers | vyradene | 0 | 0 | – |  | – | 2026-12-15: jednoklipový štýl vypnutý (príkaz používateľa) |
| karaoke-jemne | vyradene | 0 | 0 | – |  | – | 2026-12-15: jednoklipový štýl vypnutý (príkaz používateľa) |
| len-veta | vyradene | 0 | 0 | – |  | – | 2026-12-15: jednoklipový štýl vypnutý (príkaz používateľa) |
| A-dennik | vyradene | 3 | 0 | 0% (0% – 56%) málo dát | 0 | – | 2026-12-15: jednoklipový štýl vypnutý (príkaz používateľa) |
| B-vers | vyradene | 3 | 0 | 0% (0% – 56%) málo dát | 0 | – | 2026-12-15: jednoklipový štýl vypnutý (príkaz používateľa) |
| C-pribeh | vyradene | 0 | 0 | – |  | – | 2026-12-15: jednoklipový štýl vypnutý (príkaz používateľa) |
| rytmus-4 | aktivne | 0 | 0 | – |  | – | príkaz používateľa 2026-12-15: len strih do rytmu |
| rytmus-6 | aktivne | 0 | 0 | – |  | – | príkaz používateľa 2026-12-15: len strih do rytmu |

## zaber

Rozšírenie: fáza 1: čaká sa na 15 zmeraných videí (teraz 7)

| rameno | stav | videí | úspechy | úspešnosť (95 % interval) | slabé | P(najlepšie) | poznámka |
|---|---|---|---|---|---|---|---|
| archive | aktivne | 0 | 0 | – |  | – | štart |
| stock | aktivne | 6 | 0 | 0% (0% – 39%) | 0 | 12% | štart |
| vlastne | caka | 0 | 0 | – |  | – |  |
