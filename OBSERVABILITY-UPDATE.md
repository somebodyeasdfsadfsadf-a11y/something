# LaVide – observability update

Táto aktualizácia patrí do projektu po prvom „local footage library“ slice. Nemení tvoje médiá ani API konfiguráciu.

## Inštalácia

1. Zavri LaVide GUI.
2. Rozbaľ tento ZIP priamo do existujúceho koreňového priečinka `something-main` (tam, kde je `gui.py`).
3. Potvrď prepísanie existujúcich zdrojových súborov. ZIP obsahuje iba súbory uvedené nižšie; neobsahuje `.env`, `footage/library`, katalógovú databázu ani `output/`.
4. Znova spusti `gui.bat`.
5. Spusť ľubovoľnú úlohu z GUI a otvor kartu **Pipeline**.

## Súbory v aktualizácii

- `gui.py` – karta Pipeline, história behov, detaily, logy a odkazy na MP4.
- `lavide.py` – interné fázy renderu sa zapisujú do reportu.
- `pipeline_runs.py` – nový lokálny event recorder.
- `README.md`, `REWORK_NOTES.md` – dokumentácia.
- `tests/test_gui.py`, `tests/test_pipeline_runs.py` – regresné testy.

## Kde sú reporty

`stav-beh/pipeline-runs/` (JSONL + lock súbory). Je to lokálny stav ignorovaný Gitom.

## Kontrola

52 cielených testov prešlo. Úplná historická testovacia sada sa nedokončila v limite 300 sekúnd, preto ju nepovažuj za plne overenú. Nevykonal sa reálny export cez FFmpeg ani živý upload do Buffera.
