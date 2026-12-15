# Niky a cielenie – LaVide (v1, 2026-12-13)

## Pravidlo fan pages (2026-12-15)
Účty sú fan pages s rôznymi témami, nie profil kapely. Texty sú vždy z pohľadu poslucháča (pocit, situácia, otázka divákovi) a nikdy netvrdia nič o kapele, jej tvorbe, členoch ani zákulisí, lebo o nich systém nič nevie. Pieseň sa spomína len ako hudba, ktorú počuť. Vynucuje `bezpecnost.yaml` (kategória vymyslene_tvrdenia).

## Princíp
TikTok dnes cieli hlavne podľa toho, čo je **v obsahu**: text na obrazovke, slová v popise (TikTok SEO), zvuk a správanie divákov (dopozeranie, zdieľania, uloženia). Hashtagy sú len pomocný signál: 3–4 na video (1 široký SK/CZ hudobný, 1–2 nika, #lavide). Kľúčové slovo niky preto **musí byť v on_screen_text aj v caption**, nie len v hashtagu.

## O čom je Špaky
Introvert, ktorý sa na jeden piatok nechá viesť. Noc vonku s cudzím človekom, potom ráno ľútosť („mám nárok na vrátenie tejto noci?“). Úryvky (SP-L1 až L5) sú v captions.csv priamo vyplnené.

## Niky (hypotézy na test)
| niche | publikum | signál v obsahu | footage |
|---|---|---|---|
| introvert | študenti, „sociálna batéria“ | „introvert“, „vytiahli von“ | človek sám v izbe / v rohu na párty, zozadu |
| rano_po | víkendové ráno, 18–25 | „sobota ráno“, „včerajšok“ | rozostlaná posteľ, svetlo cez žalúzie, mesto ráno |
| piatok_vecer | študenti, intrák, mesto | „piatok“, „len na jedno“ | nočná ulica, električka, neóny |
| situationship | vzťahy na jednu noc | „už sa neuvidíte“ | dvaja zozadu, odchod, taxík |
| silvester | sezónne 28. 12. až 3. 1. | „1. januára“, „posledná noc roka“ | ohňostroj, ráno po |
| sk_cz_hudba | hľadači SK/CZ hudby | „slovenská hudba“ | stock nástroje |
| muzikanti | hudobníci | nástroje (len ako obraz, bez tvrdení o kapele) | ruky na bicích/klavíri |

Špaky: 7 nik. Silvester len medzi 28. 12. a 3. 1., inak jeho sloty prevezme rano_po. Kontrola: Inhalujem 4 varianty (red_flags, situationship) a Stavy 4 varianty. Makety vypadli, lebo k nim nie je text. Všetky úryvky sú vyplnené, žiadny {LYRIC}. Mesto: Bratislava.
Footage: nezobrazovať zblízka fajčenie ani alkohol. TikTok také videá obmedzuje v dosahu pre mladšie publikum.

## Pravidlá (proti spamu a klamaniu)
- Bez „počkaj do konca“, falošných čísel, #fyp/#viral, cudzích trendových hashtagov bez súvislosti.
- Výzva k zdieľaniu len konkrétna a pravdivá („pošli tomu, s kým…“), max 1 výzva na video.
- Stock footage nezobrazovať ako kapelu; žiadne texty z pohľadu kapely (pravidlo od 2026-12-15), len pohľad poslucháča.

## Plán testu (matematika)
- Bunka = niche × cta_type. Týždeň 1–2: každú niku rovnomerne (12 videí/týždeň, 2 denne).
- Metrika: skóre = (zdieľania + uloženia) / 1 000 zhliadnutí, váha 2× pre dopozeranie > 60 %.
- Od 3. týždňa Thompson sampling: pre každú niku Beta(α=1+úspechy, β=1+neúspechy), kde úspech = video nad mediánom skóre. Každý týždeň vyžrebovať niky pre 12 slotov; nika s P(najlepšia) < 5 % po 6 videách vypadne.
- Vstupy pre automatizáciu: `captions.csv` (riadok = hotový variant), `posting_slots.csv`. `{LYRIC}` = uryvok_text z `hooky.csv` podľa `lyric_ref` (SP-L1..L3, MK-L1..L2, ST-L1..L2 → doplní analytické vlákno). `[mesto]` vyplniť raz.
- Do videa: 7–12 s, text v prvej sekunde, zvuk = oficiálny zvuk piesne z TikToku (nie nahraný), aby sa videá sčítavali pod jeden sound.
