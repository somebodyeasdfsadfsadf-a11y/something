# Dosah a úroveň účtov (2026-12-22)

_Automaticky z `tools/dosah.py`. Podozrivé = po ≥ 1 dni menej ako max(20, 10% mediánu posledných 10 videí účtu) zhliadnutí. 3 po sebe = potlačený účet. Z týchto videí sa model neučí. Je to odhad: TikTok potlačenie nepotvrdzuje._

## Účty

| účet | stav | hodnotených videí | podozrivých z posledných 5 | medián zhliadnutí (ok videá) | posledné video |
|---|---|---|---|---|---|
| tiktok | v poriadku | 2 | 0 | 238 | 2026-12-14 |
| tt-hudba | podozrenie | 1 | 1 |  | 2026-12-15 |
| tt-noc | podozrenie | 4 | 1 | 229 | 2026-12-15 |
| tt-vnutro | pravdepodobne potlačený dosah | 5 | 3 | 534 | 2026-12-15 |

**tt-hudba:** Zatiaľ len podozrenie (1–2 videá). Nič nemeň, model tieto videá neučí. Ak budú ďalšie 3 po sebe s ~0 zhliadnutiami, odporučí pauzu.

**tt-noc:** Zatiaľ len podozrenie (1–2 videá). Nič nemeň, model tieto videá neučí. Ak budú ďalšie 3 po sebe s ~0 zhliadnutiami, odporučí pauzu.

**tt-vnutro:** Na tomto účte daj 2–3 dni pauzu, potom pokračuj pomalšie (1 video denne) a 1 týždeň nemeň nič iné, aby bolo vidno, či to pomohlo. V TikToku pozri Nastavenia → Účet → Stav účtu: ak je tam porušenie, ktoré nesedí, podaj odvolanie priamo v appke. Videá nemaž a nenahrávaj tie isté znova (opakovaný obsah môže potlačenie predĺžiť). Ostatné účty pokračujú normálne.

## Úroveň účtu po týždňoch

Oddeľuje účet od obsahu: ak klesne celý týždeň na účte, je to účet (alebo TikTok), nie háčik či preset.

| účet | týždeň | ok videí | medián zhliadnutí | podozrivých |
|---|---|---|---|---|
| tiktok | 2026-W51 | 2 | 238 | 0 |
| tt-hudba | 2026-W51 | 0 |  | 1 |
| tt-noc | 2026-W51 | 3 | 229 | 1 |
| tt-vnutro | 2026-W51 | 2 | 534 | 3 |

## Ramená s podozrivo veľa ~0 videami (skôr obsah než chyba TikToku)

Žiadne (potrebné aspoň 3 také videá a dolná hranica intervalu nad 2x zvyškom).

## Podozrivé videá

| video | účet | dátum | zhliadnutia | základ | stav | dôvod |
|---|---|---|---|---|---|---|
| spaky-SP-L1-63aecc | tt-hudba | 2026-12-15 | 0 |  | podozrenie | 0 zhliadnutí < 20 (účet ešte nemá základ) |
| spaky-SP-L2-727dfe | tt-noc | 2026-12-15 | 0 |  | podozrenie | 0 zhliadnutí < 20 (účet ešte nemá základ) |
| spaky-SP-L1-64eb23 | tt-vnutro | 2026-12-15 | 0 |  | zasumene | séria 3 videí s ~0 dosahom na účte tt-vnutro; 0 zhliadnutí < 20 (účet ešte nemá základ) |
| spaky-SP-L3-4407b0 | tt-vnutro | 2026-12-15 | 0 |  | zasumene | séria 3 videí s ~0 dosahom na účte tt-vnutro; 0 zhliadnutí < 20 (účet ešte nemá základ) |
| spaky-SP-L1-68247f | tt-vnutro | 2026-12-15 | 0 |  | zasumene | séria 3 videí s ~0 dosahom na účte tt-vnutro; 0 zhliadnutí < 20 (účet ešte nemá základ) |
