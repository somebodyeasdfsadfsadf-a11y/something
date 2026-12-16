# Ako to celé funguje (jedna strana)

Cieľ: z piesne automaticky vyrobiť krátke videá 9:16, nechať ťa len schváliť a zverejniť ich. Žiadne AI zábery, žiadne boty, kľúče len v `.env`.

## Tok od záberu po zverejnenie

1. **Zábery** (`zabery.py`, `iarchiv.py`, `tools/clip_tagger.py`). Zdroje: vlastné videá, Internet Archive (hlavný), Pixabay/Pexels (len záloha, ~20 %). Dlhé video z `footage/vstup/` sa nareže na klipy 5–10 s.
   - Archív: len farebné filmy od 1950 (Prelinger), čiernobiele sa zahodia už podľa náhľadu, predfilter obsahu (reklamy, vojna, deti, alkohol) a zhoda tagov filmu s témou.
   - CLIP označí klipy; klipy s ľuďmi/tvárou a klipy bez zmeranej kvality alebo bez CLIP sa nikdy nedostanú do hlasovania ani výberu.
   - Ty hlasuješ ÁNO/NIE (karta **Zábery**); model sa z hlasov učí a skóruje aj celé filmy.
2. **Video** (`lavide.py`, `beats.py`, `rozlozenie.py`, `pohyb.py`). Strih viacerých rôznych klipov z jedného filmu do rytmu (`rytmus-4`, `rytmus-6`), zvyčajne 1 zdrojový film na video. Zdroj sa ukáže **celý v pôvodnom pomere (letterbox 9:16)**, max. 2x zväčšený, s filtrom kamery podľa účtu (handycam / vhs / kompakt). Klipy pod prahom kvality (výška, jas, ostrosť, sýtosť farieb) sa preskočia. Text: veta hore, verš dole, mimo spodných 300 px.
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
