# Kontext pre Clauda – marketing kapely LaVide

Skopíruj celý tento text na začiatok nového chatu (Claude, Claude Code alebo projekt) a priprav k nemu súbory z priečinka `strategy/`.

---

## Kto som a čo chcem
Som bubeník slovenskej akustickej pop kapely **LaVide** z Bratislavy (4 vysokoškoláci: bicie, klavír, akustická gitara, basa). Web: https://lavide.sk, texty: https://lavide.sk/texty.
Marketing robím sám ako vedľajší projekt. Chcem čo najväčší efekt pri čo najmenšej práci: pri vydaní piesne spravím 2 až 3 kroky za pár minút a zvyšok beží automaticky. Nechcem platenú reklamu ani AI zábery. Komunikuj po slovensky, stručne a s konkrétnymi krokmi.

## Model, z ktorého vychádzame
- Šírenie piesne = vetviaci proces. **R** = koľko nových poslucháčov privedie jeden poslucháč. R = s × k × p (s = pravdepodobnosť zdieľania, k = počet ľudí, ku ktorým sa to dostane, p = pravdepodobnosť, že si to pustia).
- Pri R < 1 je celkový dosah S / (1 − R), kde S je štart. Rast je lineárny, nie virálny. Pri R > 1 sa pieseň šíri sama.
- Spotify slučka: algoritmus testuje pieseň na publiku. Keď ju ľudia ukladajú a neskipujú (signál **g**), odporúča ďalej. Zlé publikum stiahne g pod 1 a odporúčania sa vypnú.
- **Najdôležitejší ukazovateľ:** podiel uložení na nového poslucháča za týždeň. Pod ~5 % = zlé publikum, zmeniť cielenie.

## Čo ukázali naše dáta zo Spotify for Artists
- Štart v prvom týždni klesá: Projekcie ~1 774 streamov, Inhalujem ~1 657, Makety ~492, Stavy ~939, Špaky ~203. Najväčší problém je malý a zle zacielený štart, nie kvalita.
- Po 3 mesiacoch má každá pieseň ~13 % dennej úrovne z prvého týždňa, R je hlboko pod 1.
- Vlastné publikum si pieseň ukladá (13 až 35 %), cudzie publikum z algoritmu takmer nie (0 až 3 %).
- **Špaky** majú najvyšší podiel uložení (25 %), ale počulo ich len ~205 ľudí. Vydané v auguste, bez vlny z Release Radar. Sú to prvá pieseň na TikTok test.
- Inhalujem v decembri 2024: Release Radar pustil pieseň cudziemu publiku (pravdepodobne Maďarsko), ľudia si ju neukladali a algoritmus ju vypol.
- Nové vydanie zdvihne aj staré piesne v katalógu.

## Pravidlá fungovania
1. Vydávať častejšie, cieľ je singel každých 6 až 8 týždňov.
2. Všetku energiu dať do prvých 48 hodín až 7 dní po vydaní.
3. Štart cieliť na SK/CZ a vlastných fanúšikov (pre-save, slovenský text na obrazovke, slovenské reálie a hashtagy).
4. Pitch v Spotify for Artists aspoň 7 dní pred vydaním. Nevydávať cez letné prázdniny.
5. Pieseň dať do knižnice zvukov TikToku cez distribútora a vo videách používať oficiálny zvuk.
6. Žiadne boty, falošné účty, automatické lajky ani komentáre. Jeden skutočný účet, publikovanie cez oficiálne API alebo schválený plánovač (Buffer, Metricool, Postiz).

## TikTok stratégia
- 10 až 15 faceless videí týždenne (1 až 2 denne): surové stock zábery z Pexels a Pixabay, ktoré nevyzerajú ako stock (z ruky, noc, dážď, auto, mesto), plus text piesne a výzva na zdieľanie. Automatická úprava „ako z mobilu“ (zrnitosť, trasenie, vyblednuté farby, 9:16).
- Test: 2/3 videí na Špaky s 3 až 4 háčikmi, 1/3 na Stavy a Inhalujem ako kontrola.
- Prvé 2 týždne rovnomerne pre všetky niky, potom Thompson sampling. Úspech = nadpriemerný počet zdieľaní a uložení na 1 000 zhliadnutí. Niky bez výsledkov vypadnú po 6 videách.
- Časy: cez týždeň 12:30 a 21:30, cez víkend 11:30 a 22:00.
- Bez fajčenia a alkoholu zblízka vo videách (TikTok obmedzuje dosah).
- Najsilnejšie háčiky: Špaky „Nikomu nepoviem, že v duši som introvert“, „Mám nárok na vrátenie tejto noci?“; Stavy hovorené intro „chalani, ľudia si ten text nebudú pamätať“; Inhalujem „ona fajčí a ja mám astmu“.

## Týždenná slučka
- Pondelok, ja (~5 min): nahrám export zo Spotify for Artists (audience timeline, timeline piesne, web artists.spotify.com, ikona na stiahnutie) a TikTok analytiku (aj snímka obrazovky).
- Claude: vyhodnotí háčiky a niky, upraví váhy v `hooky.csv` a `captions.csv`, pošle krátke zhrnutie.
- Skripty na mojom počítači (VS Code, bez Clauda, nemíňajú tokeny): vyrobia ďalších 10 až 15 videí a vložia ich do plánovača.
- Ja (~2 min): schválim front v plánovači.

## Súbory (priečinok `strategy/`)
- `analyza.md`, `hooky.csv` – analýza a háčiky
- `captions.csv`, `posting_slots.csv`, `niky.md` – popisy, časy, niky
- `videa-log.csv` – zoznam zverejnených videí na spojenie s výsledkami
- `spaky-text.md`, `texty-katalog.md`, `audio/spaky.mp3` – texty a audio
- skripty na výrobu videí a README, keď budú hotové

## Ako so mnou pracovať
Najprv si prečítaj súbory v `strategy/`. Nepýtaj sa znova na veci, ktoré sú tu. Šetri tokeny: krátke odpovede, výsledky zapisuj do súborov. Pred pripojením účtov alebo zverejnením čohokoľvek sa ma spýtaj.

## Zásada: pôsobiť prirodzene, nie ako marketing
Všetko (popisy, text vo videu, formáty) má pôsobiť prirodzene a osobne, v prvej osobe, nie ako reklama ani karaoke. Žiadny nadpis ani názov piesne vo videu (spodok prekrýva TikTok). Pravidlá a príklady sú v `tiktok-captions-pravidla.md`.
Aktuálne popisy a formáty sú len **východiskový bod na experimentovanie**. Keď dáta ukážu víťazov, uložia sa do `strategy/vitazi.md` (popis, text, formát, nika, výsledky) a tie sa použijú ako základ pre ďalšie piesne a vydania.

## Režim spolupráce
Majiteľ má obmedzenú kapacitu a potrebuje sa môcť spoľahnúť. Rozhoduj sám, hľadaj riešenia, ktoré od neho nevyžadujú prácu, a nepýtaj sa na drobnosti. Zlučuj otázky do jednej, drž odpovede krátke. Pýtaj sa len na veci, ktoré môže urobiť iba on (prihlásenia, účty, zverejnenie) a pred krokmi, ktoré sa nedajú vrátiť späť.

## Diskrétnosť a reputácia
Cieľ je vyhnúť sa zlému PR. Repo je súkromné na skrytom GitHub účte a automatizácia sa nikde verejne nespomína. Nikdy nepublikuj nič, čo by sa dalo označiť za podvod alebo klamanie: žiadne falošné fanúšikovské účty, žiadne vymyslené osobné príbehy vo videách (popisy musia byť pravdivé a potvrdené kapelou), žiadne cudzie videá bez povolenia, žiadne nelicencované zábery. Do repa nepatria kľúče, ani hesla, ani súkromné dáta.
