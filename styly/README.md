# Štýly videí

**Historické (2026-12-14 vybrané A a B; od 2026-12-15 sú v configu vypnuté, zapnuté sú len strihy `rytmus-4` a `rytmus-6`).** Sú v `config.yaml` → `render.styles` ako `A-dennik` a `B-vers`, plus `veta-vers` ako kontrola.
Rozloženie textu je v `rozlozenie.py`, nastavenie v `styly/A-dennik.yaml` a `styly/B-vers.yaml`. C ostáva len ako ukážka.
Štýl A už nemá čas „piatok, 23:48“ (zapneš `text.stamp: true`). Text sa strieda vo formách **veta**, **POV** a **citát** podľa stĺpca `format` v `strategy/captions.csv` (pov → POV, lyric_overlay/mood → citát verša), alebo podľa stĺpca `forma`, ak ho riadok má.
Fázový model (`strategy/fazy.csv`, dimenzia `styl_videa`) má mať aktívne `A-dennik`, `B-vers`, `veta-vers`.

## Pôvodné porovnanie

Vyber jedno písmeno: **A**, **B** alebo **C**. Ukážky: `python tools/styly.py ukazky` (po 1 videu na štýl, bez zvuku) → `output/styly/`.
Nič z toho nemení `lavide.py` ani `config.yaml`. Po výbere sa zvolený štýl zapojí do týždennej dávky.

| | A · Denník | B · Verš | C · Príbeh |
|---|---|---|---|
| Pocit | poznámka v mobile o 23:48 | pokojná nálada, len text piesne | kamoš ti rozpráva, čo sa stalo |
| Text na videu | malý čas/deň + 1 veta v 1. osobe, vľavo hore | 1 verš v strede, riadky sa pomaly objavia | 2 vety príbehu hore (vymenia sa) → verš dole |
| Písmo | tenké, malé písmená | tenké, bez obrysu, mäkký tieň | veta polotučná, verš tenký |
| Obraz | „mobilný“ (chvenie, zrnitosť) | tmavší, menej farieb, bez chvenia | „mobilný“ |
| Na čo | zdieľania („to som ja“) | uloženia, opakované pozretia | dopozeranie (chceš vedieť, ako to skončí) |
| Riziko | málo hudby na obrazovke | menej osobné, môže splynúť s lyric videami | vety musia byť pravdivé (pravidlo 12) |
| Námaha | najmenšia, vety sú krátke | žiadna, verše sú hotové | treba pravdivé príbehy od kapely |

## Popisy (Špaky)

**A · Denník**
1. `piatok, 23:48` · „povedal som, že idem len na jedno“ — popis: *a potom bolo 3:00. Špaky* · #piatokvecer #introvert #slovenskahudba #lavide
2. `sobota, 9:41` · „skladám si včerajšok z fotiek v mobile“ — *nechcem to vidieť, ale už je neskoro. Špaky* · #ranopo #vikend #slovenskahudba #lavide
3. `nedeľa, 22:10` · „sociálna batéria: 3 %“ — *jeden piatok vonku, tri dni doma. introvert, poznáš to? Špaky* · #introvert #socialnabateria #slovenskahudba #lavide

**B · Verš**
1. „mám nárok na vrátenie / tejto noci?“ — *niektoré noci by som vrátil. Špaky* · #ranopo #smutnepesnicky #slovenskahudba #lavide
2. „nepýtaš sa, čo ostane v nás / keď nám skončí tento náramný čas?“ — *ktorý verš je o tebe? Špaky* · #situationship #laska #slovenskahudba #lavide
3. „ale dnes nikomu nepoviem / že v duši som introvert“ — *na dni, keď sa usmievam viac, než chcem. Špaky* · #introvert #akustickypop #slovenskahudba #lavide

**C · Príbeh** (vety o tom, čo sa stalo, sú vzor: uprav podľa skutočnosti)
1. „minulý piatok som išiel von, hoci som nechcel“ → „a celý večer som sa tváril, že ma to baví“ → verš SP-L1 — *z toho večera je táto pieseň. Špaky*
2. „ráno som mal v mobile 200 fotiek“ → „nepamätám si ani polovicu“ → „mám nárok na vrátenie / tejto noci?“ — *aj ty máš takú noc? Špaky*
3. „obaja sme vedeli, že sa už neuvidíme“ → „aj tak som ostal do rána“ → verš SP-L5 — *pre noci bez pokračovania. Špaky*

Pravidlá z `strategy/tiktok-captions-pravidla.md`: bez názvu piesne na videu, bez emoji, 1 otázka max, 4 hashtagy, bez #fyp, text v pásmach y 300–600 a 1000–1350 px.
Videá sú bez zvuku: oficiálny zvuk LaVide pridáš v TikToku. Zábery v ukážkach z cloudu sú len zástupné (rozostrené nočné svetlá), doma sa použijú tvoje zábery z `footage/`.
