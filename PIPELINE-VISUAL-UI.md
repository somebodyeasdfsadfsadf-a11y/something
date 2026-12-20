# LaVide – Visual Pipeline UI update

Táto aktualizácia mení kartu **Pipeline** na run-inspector rozloženie:

- vľavo: história behov s vyhľadávaním a filtrom stavu;
- v strede: vizuálny graf vykonaných krokov, výber kroku kliknutím;
- vpravo: run info, parametre, dostupné výstupy a detail vybraného kroku;
- dole: Console, Artifacts / Výstupy a Context.

## Inštalácia

1. Zavri LaVide.
2. Rozbaľ ZIP do koreňového priečinka projektu, kde sa nachádza `gui.py`.
3. Potvrď prepísanie súborov.
4. Spusti `gui.bat`.
5. Otvor kartu **Pipeline** v hornej navigácii.

Aktualizácia obsahuje `gui.py` s už zahrnutým nastavením, v ktorom je Pixabay voliteľný, a predchádzajúci pipeline recorder. Neobsahuje `.env`, API kľúče, footage, SQLite databázu ani výstupné videá.

## Čo táto obrazovka robí

Zobrazuje kroky, ktoré LaVide skutočne zapísalo do run reportu. Kliknutím na uzol sa zobrazí detail daného kroku. Logy, parametre a artifacts sú naviazané na vybraný beh.

Graf momentálne kreslí zaznamenané kroky v poradí vykonania. Nie je to zatiaľ plnohodnotný DAG editor, drag-and-drop návrh workflowov ani nový orchestrátor úloh. Ak určitá fáza zatiaľ neposiela event do recorderu, v grafe sa nezobrazí.

## Overenie

- Python kompilácia `gui.py` prešla.
- JavaScript z HTML šablóny prešiel `node --check`.
- 13 cielených testov pre pipeline recorder a GUI server prešlo.
