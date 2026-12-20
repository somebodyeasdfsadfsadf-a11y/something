# Katalóg záberov (zabery.py)

Cieľ: videá nemajú vyzerať ako stock footage. Katalóg zbiera zábery z internetu (legálne zdroje) a z tvojho mobilu,
ty na ne len klikáš ÁNO/NIE a generovanie videí berie len to, čo prešlo.

## Jeden príkaz

Najjednoduchšie: v ovládacom paneli (`gui.bat`) karta **Zábery**, tam je hlasovanie aj tlačidlo **Nájsť nové zábery**.

    zabery.bat          (Windows, dvojklik)
    ./zabery.sh         (Mac/Linux)

Urobí 4 kroky:
1. **Vlastné videá**: všetko z `footage/vlastne/` (aj v podpriečinkoch) nareže na klipy ~6 s. Strihy, tmavé úseky (mobil vo vrecku) a prudké švihy vynechá. Video, ktoré už spracoval, znova nereže.
2. **Už stiahnuté zábery**: zaeviduje Pixabay/Pexels (`footage/stock/zdroje.csv`) a Wikimedia (`footage/archive/LICENSES.csv`).
3. **Internet**: stiahne ~30 nových kandidátov cez oficiálne API Pexels a Pixabay (kľúče v `.env`, obe zadarmo). Hľadania sú „surové“ (mobil, pov, z ruky), lesklé zábery (dron, timelapse, cinematic, štúdio) a alkohol/cigarety sa vyradia hneď.
4. **Hlasovanie**: otvorí v prehliadači stránku `http://127.0.0.1:8765` (beží len na tvojom PC).

## Hlasovanie

Klip hrá na výšku v slučke. Jednou rukou vľavo: **D = ÁNO, A = NIE, S = preskočiť, W = späť, Q = znova, E alebo medzerník = pauza, 1–9 = niky** (šípky → áno, ← nie tiež fungujú). Pomaly nemusíš: pár stoviek klipov za pár minút. Hlasy aj čas rozhodnutia a príznaky klipu sa ukladajú; `python zabery.py export-hlasy` ich vyexportuje do CSV na budúci klasifikátor.
Pod videom sú niky (introvert, piatok_vecer …): predvybrané sú tie, ktoré skript odhadol. Klikni (alebo 1–9) a oprav, potom hlasuj. Ručne nastavené niky sa už neprepíšu.
Pár minút klikania na 30 klipov stačí. Ukončíš Ctrl+C v okne príkazu.

Čo sa z hlasov deje:
- **NIE** = záber sa do videa nikdy nedostane.
- **ÁNO** = má prednosť pred neodhlasovanými.
- **Model sa učí**: logistická regresia na príznakoch klipu (jas, sýtosť, pohyb, chvenie z ruky, ostrosť, zdroj, slová z hľadania, niky). Po prvých hlasoch odhadne P(áno) pre každý neodhlasovaný klip. Front ukazuje najprv sľubné klipy a každý 4. najneistejší (z neho sa model naučí najviac). Neodhlasované klipy z internetu s P(áno) < 45 % sa do videí nepoužijú.
- **Ďalšie sťahovanie sa učí tiež**: každé hľadanie má Beta(1 + áno, 1 + nie). Pri ďalšom `stiahni` sa hľadania losujú Thompson samplingom, takže hľadania, ktoré ti dávajú dobré zábery, sa sťahujú častejšie a zlé vypadnú.

## Vlastné videá (najdôveryhodnejšie)

Hoď videá z mobilu do `footage/vlastne/`. **Názov priečinka = tag**: `footage/vlastne/bubny/`, `footage/vlastne/introvert/`, `footage/vlastne/piatok_vecer/` … Názov niky alebo slovo ako izba, ulica, električka, dážď, ráno, bubny sa priradí k nike automaticky. Bez priečinka sa nika odhadne z obrazu (tma + pokoj = introvert …) a opravíš ju pri hlasovaní.

Čo natočiť: `python zabery.py stav` zapíše `footage/katalog/CO-NATOCIT.md` (koľko vlastných klipov chýba ku ktorej nike a konkrétne zábery).

## Ako sa záber vyberá pri generovaní videí

`lavide.py render` (aj týždenný beh) sa katalógu spýta sám, keď existuje `footage/katalog/katalog.sqlite`. Pre každé video podľa niky z `captions.csv`:
1. vlastný záber k nike, kým sa v dávke neopakuje,
2. inak záber s najnižšou cenou: stock skóre, (1 − P(áno)), bonus za ÁNO a za zhodu niky, penalizácia za použitie v posledných 21 dňoch, za opakovanie v dávke a za dva klipy po sebe z toho istého surového videa,
3. **aspoň `zabery.vlastne_podiel` (0,7) videí v dávke má vlastný záber** (ak nejaký existuje).

Použitia sa zapisujú (tabuľka `pouzitia`), aby sa zábery točili. Bez katalógu funguje render ako doteraz.

## Prestrihy a typ záberu (premenné pre štatistiku)

Každé video má jeden zo strihov, ktoré sa po videách striedajú (A/B test):
- `jeden`: celý úryvok jeden záber,
- `dva`: strih v polovici,
- `rytmus`: strih každých ~2,4 s (3–6 záberov).

Prvý záber určí **typ záberu** (`zaber_typ` = svetlo × pohyb: `noc-pohyb`, `noc-pokoj`, `sero-…`, `den-…`), ďalšie zábery v tom istom videe ho preferujú, aby video držalo jednu náladu. Viac záberov sa spojí tvrdým strihom do `footage/katalog/montaze/` a lavide.py ich použije ako jeden klip.

Každé vyrobené video sa zapíše do `strategy/zabery-log.csv`: `video_id, nika, strih, zaber_typ, pocet_zaberov, zdroje, klipy, vlastny`. `tools/analyza.py` ho pripojí podľa `video_id` a porovnáva `strih` aj `zaber_typ` rovnako ako háčiky a niky (zmenšený efekt, bootstrap interval, permutačný test). Strihy sa dajú obmedziť v `config.yaml`:

    zabery:
      strihy: [jeden, dva, rytmus]
      min_p: 0.45     # neodhlasované klipy z internetu pod touto P(áno) sa nepoužijú

## Hodnotenie zo snímok (bez modelu, cez Claude)

    python zabery.py snimky

vyrobí `footage/katalog/snimky/list-001.jpg …` (každý klip = 3 snímky: začiatok, stred, koniec, s ID) a `hodnotenie-vzor.csv`. Listy nahraj do projektu v Claude a popros o hodnotenie: Claude vráti CSV `id, niky, stock_skore, poznamka`. Načítaš ho:

    python zabery.py hodnotenie hodnotenie.csv

Hodnotenie zo snímok sa spriemeruje so stock skóre z obrazu, jeho niky sa pridajú k odhadnutým a model ich berie ako príznak. Hlasy ani ručne nastavené niky neprepíše.

## Dlhé dávky na druhom PC (voliteľné, stačí CPU)

`tools/clip_tagger.py` ohodnotí celú knižnicu modelom CLIP: pre každý klip 5 snímok porovná s popismi „amatérske video z mobilu“ vs. „stock, dron, reklama“ (`ext_stock`) a s popismi nálad (izba v noci, nočná ulica, ruky na bicích …) (`ext_json`, `ext_niky`). Výsledky idú do toho istého katalógu a výber aj model ich použijú samé.

    pip install -r requirements-model.txt
    python tools/clip_tagger.py                  # ViT-B-32 na CPU: ~1 GB RAM, ~1–3 s na klip
    python tools/clip_tagger.py --model ViT-L-14 # presnejší: ~2,5 GB RAM, ~10 s na klip

Je navrhnutý na slabý PC, ktorý beží dlho: výsledok každého klipu sa uloží hneď, po prerušení pokračuje, beží s nízkou prioritou a 2 vláknami (`--vlakna`). 1 000 klipov s ViT-L-14 je zhruba 3 hodiny. Katalóg (`footage/katalog/`) prenesieš medzi PC skopírovaním priečinka (alebo zdieľaným diskom); hlasovanie a dávka nemajú bežať naraz nad tým istým súborom.

## Stock skóre (0 = mobil kamaráta, 1 = reklama)

Polovica je zdroj (vlastné 0,05, Wikimedia 0,4, Pexels/Pixabay 0,7–0,75), polovica obraz: sýte farby, plynulý pohyb bez chvenia (gimbal, dron), technika (4K na šírku, 50+ fps slow-mo), vysoká ostrosť, a +0,15 za „lesklé“ slová v popise. Pri výbere sa použije priemer tejto heuristiky, hodnotenia zo snímok a CLIP (čo je k dispozícii). Je to odhad; hlasy ho postupne prebijú.

## Ďalšie príkazy

    python zabery.py import            # len vlastné videá
    python zabery.py stiahni -n 40     # len sťahovanie (--niky introvert rano_po = len pre tieto niky)
    python zabery.py hlasuj            # len hlasovanie
    python zabery.py stav              # prehľad + katalog.csv + CO-NATOCIT.md + ATTRIBUTION.txt
    python zabery.py vyber introvert -n 6   # ukážka výberu bez renderu
    python zabery.py snimky            # kontaktné listy na hodnotenie (--vsetky aj už ohodnotené)
    python zabery.py hodnotenie x.csv  # načíta hodnotenie zo snímok

## Databáza

`footage/katalog/katalog.sqlite` (v `.gitignore`, ostáva na PC). Tabuľka `klipy`: id, súbor, zdroj (vlastne / library / internet / stock / archive), poskytovateľ, url, autor, licencia, licencia_url, kredit (treba uviesť autora), rodič (surové video), od_s, dĺžka, rozmery, fps, jas, sýtosť, pohyb, chvenie, ostrosť, stock_skore, nálady, niky, tagy, hľadanie, hlas, ručne, vizual_skore/vizual_niky (snímky), ext_stock/ext_niky/ext_json (CLIP). Ďalej `pouzitia`, `hlasy_log`, `surove`. `stav` exportuje `katalog.csv`, ktorý môžeš nahrať do projektu na analýzu.

## Zdroje a licencie (overené 14. 12. 2026)

| zdroj | licencia | použitie | v skripte |
|---|---|---|---|
| tvoj mobil | tvoje | najlepšie, najmenej „stock“ | import |
| Pexels (záloha) | Pexels License: zadarmo, bez uvedenia autora; nie predávať nezmenené, nie zobrazovať ľudí urážlivo, nie naznačovať, že ťa podporujú | áno | API (`PEXELS_API_KEY`) |
| Pixabay (záloha) | Content License: zadarmo, bez uvedenia autora, dá sa upravovať; zakázané samostatné predávanie, klamlivé použitie, rozpoznateľné osoby v nemorálnom kontexte, značky na tovar | áno | API (`PIXABAY_API_KEY`) |
| Wikimedia Commons | podľa súboru; berieme len CC0/PD (a s `--allow-by` CC BY s uvedením autora), nikdy BY-SA/NC/ND | áno, menej lesklé | `tools/archive_fetch.py` + `zabery.py sync` |
| Mixkit | Free License dovoľuje sociálne siete aj hudobné videá bez uvedenia autora, ale podmienky (bod 9.10) zakazujú skripty/boty na hromadné sťahovanie | len ručne: pár klipov do `footage/stock/mixkit/` + riadok do `zdroje.csv`, potom `zabery.py sync` | ručne |
| **Internet Archive (hlavný zdroj)** | berie sa len kolekcia Prelinger Archives (verejná doména) alebo položka s PD/CC0 URL a rokom ≤ 1930 (v praxi sa ale berú len farebné filmy od 1950, pozri nižšie); licenciu zadanú nahrávajúcim bez roka nebereme; zvuk sa zahadzuje | áno, málo používané retro zábery (celý záber v pôvodnom pomere, letterbox 9:16, zrno a farby pridá render) | `iarchiv.py` (volá ho `zabery.py` automaticky) |

Sťahovanie je zdvorilé: oficiálne API, po jednom, pauza 2 s medzi požiadavkami (`--pauza`), rešpektuje `Retry-After`, identifikácia je len odkaz na projekt (`LAVIDE_CONTACT` ho môže nahradiť verejným https odkazom, napr. stránkou kapely). E-mail sa neposiela nikdy, skript ho ignoruje.

**Prečo Wikimedia doteraz padala na limite**: od 2026 dáva klientom bez kontaktu v User-Agent ~10 dotazov/min, s kontaktom (URL alebo e-mail) ~200/min. `tools/archive_fetch.py` teraz posiela odkaz na repo.

Ľudia v archívnych záberoch sú od 2026-12-16 povolení, aj zblízka (zabery.ludia_max: 0 v config.yaml; hodnota 0,25 ich zakáže späť). Deti sú zakázané vždy: CLIP príznak `deti` a slová child, kids, baby, school v metadátach filmu. Stock zostáva bez ľudí.

Rozpoznateľní ľudia v záberoch z internetu: nepoužívaj ich tak, aby to pôsobilo, že sú z kapely alebo že pieseň podporujú (stock záber nezobrazovať ako kapelu).


## Internet Archive ako hlavný zdroj (`iarchiv.py`)

`zabery.py` (aj panel) najprv zavolá `iarchiv.py`: dopyty podľa tém (noc, ulica, mesto, dážď, okno, retro), kontrola licencie v metadátach, filter (dĺžka ≥ 40 s, výška ≥ 480 px, dátový tok, bez reklám, vojny, detí, alkoholu), výber úsekov bez strihu a tmy, jemné odšumenie; celý záber v pôvodnom pomere (bez orezu, letterbox ho vloží do zvislého rámu). Berú sa len farebné filmy od 1950 (Prelinger, color; náhľad s nízkou sýtosťou sa nesťahuje), predfilter obsahu a zhoda tagov filmu s témou riadi výber filmov a CLIP tvorí náhľad. Každý preskúmaný film sa zapíše do tabuľky `ia_filmy` (aj zamietnutý, s dôvodom), takže sa nič nerobí dvakrát.

- `python iarchiv.py stav`: koľko filmov prešlo a prečo ostatné nie. `python iarchiv.py --len-meta`: suchý beh bez sťahovania.
- **Opakovanie**: záber z Archive sa na jednom TikTok účte nepoužije dvakrát (evidencia na účet je v `zabery.py`, `zabery.ucet_znovu_po_dni`), na inom účte smie.
- **Pixabay/Pexels sú len záloha**: sťahujú sa, len keď je použiteľných klipov z Archive menej než 60, a pri výbere majú penalizáciu (`zabery.zaloha_penalta`, predvolene 0,8).
- Klip, ktorý nechceš, zamietni v hlasovaní (NIE), rovnako ako doteraz.

## Automatické tagovanie záberov modelom CLIP (voliteľné)

    pip install -r requirements-model.txt     # ľahké, bez torchu (onnxruntime + tokenizers)
    python tools/clip_tagger.py

Pri prvom behu stiahne ONNX modely CLIP ViT-B/32 (~150 MB) do `footage/katalog/modely/`, potom beží offline na CPU s nízkou prioritou a po každom klipe ukladá, takže sa dá prerušiť. Každý klip dostane `ext_stock` (mobil vs. stock), skóre príznakov (izba v noci, ulica v noci, mesto, príroda, voda, ľudia, interiér, dážď, nástroje ...) a niky. Hlasovanie ÁNO/NIE ich používa ako príznaky modelu, takže tvoje hlasy upravujú, ktoré štítky sú dobré. Výber záberov ich už berie do ceny (niky a stock skóre) a opakovanie podobných záberov penalizuje existujúca penalizácia za použitie a za rovnaké surové video.
Torch verzia ostáva ako `--backend torch`.

Ak je nainštalované `requirements-model.txt`, `zabery.bat` (aj tlačidlo v paneli) tagovanie spustí samo po kroku „už stiahnuté zábery“: najviac 60 nových klipov za beh. Bez knižníc sa krok ticho preskočí.

## Zdroje, stock a film na video (2026-12-16)

- Hlasovanie, katalóg aj výber poznajú zdroje `vlastne`, `library`, `archive` a (ak `zabery.stock: true`) stock. Kurátorovaná lokálna knižnica `library` sa importuje príkazom `python zabery.py library-import` a pri renderovaní sa používa bez CLIP skenovania. Stock sa nikdy nepoužije bez CLIP kontroly a nikdy s ľuďmi/tvárou. `stock: false` ho vypne všade (údaje ostávajú).
- `zabery.stock_podiel: 0.2` = 20 % videí má stock záber, zvyšok Archive a vlastné.
- Hľadania na Pixabay sa učia z hlasov: okrem hľadania samotného sa hodnotia aj jeho slová (slovo s ≥4 hlasmi a <20 % ÁNO vyradí všetky hľadania, ktoré ho obsahujú).
- `zabery.jeden_film: true`: video z viacerých klipov sa strihá z jedného zdrojového filmu archívu (`rodic = ia:<id>`); ak film nemá dosť klipov, doplní sa z filmu s najpodobnejším jasom a sýtosťou. Stock má každý klip vlastný zdroj.
- Panel hlasovania: klip sa zobrazuje celý (bez orezu), rýchle dvojité stlačenie už nehlasuje dvakrát o ten istý klip a už odhlasované sa nevrátia.
- Skóre filmu (podiel ÁNO s priorom, počet hlasov) sa ukladá v tabuľke `filmy` aj v `strategy/filmy_skore.csv` (prežije nový katalóg). Výber uprednostní dobré filmy, `zabery.film_prieskum: 0.15` = podiel videí, kde sa skúšajú nové filmy. Panel hlasovania ukazuje pri klipe film a jeho skóre.
- Rezanie zdrojov (`vstup.cut`, `vstup.fade` v config.yaml): prestrih vnútri klipu rozdelí zdroj na čisté úseky, fade-in/out na okrajoch úseku sa odreže. Platí pri nareznutí (vlastné aj Internet Archive), teda pred hlasovaním aj renderom. Už nareznuté klipy sa nemenia; staré archívne klipy s fade treba odhlasovať NIE alebo ich nechať znova nareznúť.
- Náhľad v paneli ukazuje celý zdroj v jeho pomere strán (aj 16:9 s čiernymi pruhmi), nie orez. Klipy s ľuďmi/tvárou (CLIP) sa z hlasovania aj výberu vyraďujú vždy.
