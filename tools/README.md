# tools/archive_fetch.py
Knižnica surových záberov (Wikimedia Commons, voliteľne Internet Archive). Spustiť **na svojom PC** (cloud IP má od Wikimedie limit na sťahovanie).

    pip install -r requirements.txt
    python tools/archive_fetch.py run --target 80
    # pozri footage/archive/sheet-1.jpg ...; nechcené ID (napr. cm-12345-1) dopíš do footage/archive/rejected.txt
    python tools/archive_fetch.py run

Predvolene len CC0 / Public domain. `--allow-by` pridá CC BY (autor v LICENSES.csv, uviesť v popise). CC BY-SA/NC/ND sa nikdy nepoužijú.
Internet Archive (`--ia prelinger`) je len doplnok: tamojšie licencie nahráva používateľ a materiál je väčšinou 4:3 480p.
`lavide.py` číta `footage/archive/` ako skupinu "archive" (podiel v `config.yaml` -> `footage_mix`).
