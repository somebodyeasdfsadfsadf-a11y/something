# Dosah a úroveň účtov (2027-01-20)

_Automaticky z `tools/dosah.py`. Podozrivé = po ≥ 1 dni menej ako max(20, 10% mediánu posledných 10 videí účtu) zhliadnutí. 3 po sebe = potlačený účet. Z týchto videí sa model neučí. Je to odhad: TikTok potlačenie nepotvrdzuje._

## Účty

| účet | stav | hodnotených videí | podozrivých z posledných 5 | medián zhliadnutí (ok videá) | posledné video |
|---|---|---|---|---|---|

## Úroveň účtu po týždňoch

Oddeľuje účet od obsahu: ak klesne celý týždeň na účte, je to účet (alebo TikTok), nie háčik či preset.

| účet | týždeň | ok videí | medián zhliadnutí | podozrivých |
|---|---|---|---|---|

## Ramená s podozrivo veľa ~0 videami (skôr obsah než chyba TikToku)

Žiadne (potrebné aspoň 3 také videá a dolná hranica intervalu nad 2x zvyškom).

## Podozrivé videá

| video | účet | dátum | zhliadnutia | základ | stav | dôvod |
|---|---|---|---|---|---|---|
