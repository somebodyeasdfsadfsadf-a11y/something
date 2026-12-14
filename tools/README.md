# tools/archive_fetch.py
Knižnica surových záberov (Wikimedia Commons, voliteľne Internet Archive). Spúšťať na svojom PC.

    pip install -r requirements.txt
    python tools/archive_fetch.py run --target 80
    # ak skončí hláškou o limite: počkať ~15 min a spustiť ten istý príkaz znova (nadviaže, hotové nesťahuje)
    # pozri footage/archive/sheet-1.jpg; nechcené ID (napr. cm-12345-1) dopíš do footage/archive/rejected.txt a spusti `run` znova

Predvolene len CC0 / Public domain. `--allow-by` pridá CC BY; autori sa zapíšu do `footage/archive/ATTRIBUTION.txt` (uviesť v popise videa).
CC BY-SA/NC/ND sa nikdy nepoužijú. Voliteľne `--contact tvoj@mail` (alebo premenná LAVIDE_CONTACT): Wikimedia žiada kontakt v User-Agent.
Sťahuje sa po jednom, s pauzou, najprv menšie transkódy (nie originály), rešpektuje Retry-After.
Internet Archive (`--ia prelinger`) je len doplnok (licencie nahráva používateľ, väčšinou 4:3 480p).

# tools/fazy.py
Štart modelu na malej množine ramien (háčik, nika, popis, hashtagy, vizuálny preset, zábery) a postupné rozširovanie.
Beží samo v týždennom behu. Ručne: `python tools/fazy.py stav` (len výpis), `python tools/fazy.py krok`. Popis v `strategy/model-prehlad.md`.
