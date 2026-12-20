# Ako to celé funguje (jedna strana)

Cieľ: z piesne automaticky vyrobiť krátke videá 9:16, nechať ťa len schváliť a zverejniť ich. Žiadne AI zábery, žiadne boty, kľúče len v `.env`.

## Tok od záberu po zverejnenie

1. **Zábery – od 2026-12-20 len ručne.** Automatické získavanie (Internet Archive, Commons, Pixabay/Pexels, CLIP, rezanie z `footage/vstup/`) je vypnuté (`config.yaml`: `zabery.ziskavanie: false`, `archiv: false`, `stock: false`). Hotové klipy daj do `footage/library/<téma>/` a v karte **Knižnica záberov** klikni „Importovať klipy“ (alebo `python zabery.py library-import`). Staré príkazy (`stiahni`, `archive`, `sync`, `priprav`, `import`) len vypíšu, že sú vypnuté. Popis nižšie je historický.
   Pôvodne: **Zábery** (`zabery.py`, `iarchiv.py`, `tools/clip_tagger.py`). Zdroje: vlastné videá, Internet Archive (hlavný), Pixabay/Pexels (len záloha, ~20 %). Dlhé video z `footage/vstup/` sa nareže na klipy 5–10 s.
   - Archív: len farebné filmy od 1950 (Prelinger), čiernobiele sa zahodia už podľa náhľadu, predfilter obsahu (reklamy, vojna, deti, alkohol) a zhoda tagov filmu s témou.
   - CLIP označí klipy; klipy s ľuďmi/tvárou a klipy bez zmeranej kvality alebo bez CLIP sa nikdy nedostanú do hlasovania ani výberu.
   - Ty hlasuješ ÁNO/NIE (karta **Zábery**); model sa z hlasov učí a skóruje aj celé filmy.
2. **Video** (`lavide.py`, `zostrih.py`, `beats.py`, `rozlozenie.py`). Zostrih do rytmu (od 2026-12-16): záber ~1,25–1,6 s, strih na dobe hudby, prvý záber ~2 s (háčik). Zábery jedného videa patria k sebe: najprv z jedného filmu, doplnok len z filmu s rovnakou témou, podobným obsahom (CLIP) a farbou; rovnaký pomer strán (4:3 so 4:3). Farba sa dorovná na spoločný cieľ, záber, ktorý ani tak nesedí, ide von. Poradie bez skokov tma/svetlo, zábery jedného filmu pokope. Hotový zostrih sa premeria: strih alebo čierna vnútri záberu = záber von, zostrih znova; prelínačky a stmievačky sa obídu. Keď k sebe patriacich záberov nie je dosť, berú sa po stupňoch: iný pomer strán a tá istá téma, potom celý archív. Pri malom katalógu dostane každé video z dávky svoj diel klipov. Ten istý klip, ten istý úsek filmu ani rovnaký obraz sa v jednom videu neopakuje a zostrih sa nikdy neprehráva dokola. Menej ako 4 rôzne klipy = video sa nevyrobí, vo vzorke ho nahradí ďalšie z plánu. Vlastné zábery sa nepoužívajú (`zabery.vlastne: false`). Zdroj v letterboxe 9:16, max. 2,5x zväčšený, filter kamery podľa účtu. Text: veta hore, verš dole, mimo spodných 300 px.
3. **Formát LV-1** (`format_lv1.py`, `docs/FORMAT-LV1.md`, `strategy/scenar-karty.csv`): scenár-karta, tvrdé brány (hook ≤ 8 slov, bezpečná zóna, true peak), jeden hook = jeden účet.
4. **Kontrola textov** (`bezpecnost.py`, `bezpecnost.yaml`): čo neprejde, video sa nevyrobí a nezverejní; popis sa nahradí bezpečným. Záznamy sú v karte **Bezpečnosť**.
5. **Schválenie**: hotové videá čakajú v karte **Videá** na ÁNO/NIE (`output/<pieseň>/schvalenie.json`). Nezverejní sa nič neschválené; `tyzden` videá sám nezverejňuje.
6. **Zverejnenie**: Buffer (`tools/buffer_fronta.py`) alebo ručne z mobilu (karta **Na mobil**). Časy podľa `strategy/posting_slots.csv`.
7. **Metriky a učenie** (`tools/analyza.py`, `fazy.py`, `dosah.py`, `historia.py`, `captions_bandit.py`): týždenne sa stiahnu čísla, banditný model upraví váhy háčikov, ník, popisov a štýlov (20 % videí ide vždy na skúmanie). Prehľady sú v `strategy/*-prehlad.md`.

## Panel a automatika

- **Čo potrebujem od teba**: jediné miesto pre všetko, čo musíš urobiť ty (kľúč, nahrávka, hlas, otázka).
- **Stav**: čo beží, čo čaká, posledné behy, odhady dokončenia. **Audit**: týždenné návrhy. **Automatika**: úlohy v Plánovači (`automat.py`), panel a automatika nikdy nebežia naraz (zámok).
- **Čistenie disku** (`cistenie.py`, denne 4:30): maže len testovacie vzorky, zamietnuté a neplatné súbory a staré logy; schválené, naplánované, zverejnené, katalóg, hlasy, modely, `.env` a piesne nikdy (kontrolujú to testy).
- Denník: `strategy/dennik.csv` a `dennik-report.md`.

## Čo je kde

| Čo | Kde |
| --- | --- |
| Nastavenie | `config.yaml` (sekcie `render`, `zabery`, `vstup`, `cleanup`, `publish`, `weights`) |
| Katalóg záberov, hlasy, modely | `footage/katalog/` (nikdy sa nemaže) |
| Dáta a texty pre stratégiu | `strategy/` |
| Piesne a texty | `songs/<pieseň>/` |
| Testy | `tests/` (CI: `.github/workflows/testy.yml`) |

Podrobnosti: `README.md` (ovládanie), `ZABERY.md` (zábery), `docs/FORMAT-LV1.md`, `strategy/model-prehlad.md` (model).
