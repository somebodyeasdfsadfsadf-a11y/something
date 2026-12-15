# Dosah a úroveň účtov (2026-12-15)

_Automaticky z `tools/dosah.py`. Podozrivé = po ≥ 1 dni menej ako max(20, 10% mediánu posledných 10 videí účtu) zhliadnutí. 3 po sebe = potlačený účet. Z týchto videí sa model neučí. Je to odhad: TikTok potlačenie nepotvrdzuje._

## Účty

| účet | stav | hodnotených videí | podozrivých z posledných 5 | medián zhliadnutí (ok videá) | posledné video |
|---|---|---|---|---|---|
| tiktok | podozrenie | 2 | 2 |  | 2026-12-14 |
| tt-noc | podozrenie | 2 | 2 |  | 2026-12-14 |
| tt-vnutro | podozrenie | 2 | 2 |  | 2026-12-14 |

**tiktok:** Zatiaľ len podozrenie (1–2 videá). Nič nemeň, model tieto videá neučí. Ak budú ďalšie 3 po sebe s ~0 zhliadnutiami, odporučí pauzu.

**tt-noc:** Zatiaľ len podozrenie (1–2 videá). Nič nemeň, model tieto videá neučí. Ak budú ďalšie 3 po sebe s ~0 zhliadnutiami, odporučí pauzu.

**tt-vnutro:** Zatiaľ len podozrenie (1–2 videá). Nič nemeň, model tieto videá neučí. Ak budú ďalšie 3 po sebe s ~0 zhliadnutiami, odporučí pauzu.

## Úroveň účtu po týždňoch

Oddeľuje účet od obsahu: ak klesne celý týždeň na účte, je to účet (alebo TikTok), nie háčik či preset.

| účet | týždeň | ok videí | medián zhliadnutí | podozrivých |
|---|---|---|---|---|
| tiktok | 2026-W51 | 0 |  | 2 |
| tt-noc | 2026-W51 | 0 |  | 2 |
| tt-vnutro | 2026-W51 | 0 |  | 2 |

## Ramená s podozrivo veľa ~0 videami (skôr obsah než chyba TikToku)

Žiadne (potrebné aspoň 3 také videá a dolná hranica intervalu nad 2x zvyškom).

## Podozrivé videá

| video | účet | dátum | zhliadnutia | základ | stav | dôvod |
|---|---|---|---|---|---|---|
| spaky-SP-L3-eddf41 | tiktok | 2026-12-14 | 0 |  | podozrenie | 0 zhliadnutí < 20 (účet ešte nemá základ) |
| spaky-SP-L1-9425f3 | tiktok | 2026-12-14 | 0 |  | podozrenie | 0 zhliadnutí < 20 (účet ešte nemá základ) |
| spaky-SP-L5-9e9f9c | tt-noc | 2026-12-14 | 0 | 293 | podozrenie | 0 zhliadnutí < 29 (10% základu účtu 293) |
| spaky-SP-L5-eed16d | tt-noc | 2026-12-14 | 0 | 293 | podozrenie | 0 zhliadnutí < 29 (10% základu účtu 293) |
| spaky-SP-L1-172bf0 | tt-vnutro | 2026-12-14 | 0 | 298 | podozrenie | 0 zhliadnutí < 30 (10% základu účtu 298) |
| spaky-SP-L3-bc569f | tt-vnutro | 2026-12-14 | 0 | 298 | podozrenie | 0 zhliadnutí < 30 (10% základu účtu 298) |
