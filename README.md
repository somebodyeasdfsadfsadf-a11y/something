# LaVide – automatické videá k vydaniu


> **Prvé spustenie po rozbalení:** tento kompletne zostavený balík už obsahuje `config.yaml`, vzorové priečinky piesní, stratégiu a fonty. Ak máš vlastné lokálne dáta v staršom projekte, spusti `PRENES-DATA-ZO-STAREHO-PROJEKTU.bat` a zadaj cestu k starému priečinku `something-main`. Nástroj prenesie iba používateľské dáta, nie starý zdrojový kód.

Prehľad celého systému na jednej strane: [docs/JAK-TO-FUNGUJE.md](docs/JAK-TO-FUNGUJE.md).

## Ovládací panel (najjednoduchšie, bez terminálu)

**Dvojklik na `gui.bat`** (Mac: `gui.command`, Linux: `./gui.sh`). Na Windows sa panel otvorí ako aplikácia vo vlastnom okne (bez čierneho okna) a na ploche aj v ponuke Štart pribudne ikona **LaVide**, odteraz stačí klik na ňu. Pri prvom spustení sa všetko samo nainštaluje (pár minút); chýba len Python, ak ho nemáš, `gui.bat` otvorí stránku na stiahnutie (pri inštalácii zaškrtni „Add python.exe to PATH“). Aplikáciu vypneš zavretím okna; ak práve beží úloha, dobehne potichu na pozadí. Výpisy sú v `app.log`; štruktúrované reporty behov sú lokálne v `stav-beh/pipeline-runs/`. Ikonu znova vytvoríš príkazom `powershell -ExecutionPolicy Bypass -File tools\zastupca.ps1`. Mac a Linux: panel sa otvorí v prehliadači.

| Pracovné miesto | Čo tam robíš |
| --- | --- |
| **Prehľad** | Spustenie bezpečných kontrol a rýchly prístup k práci. |
| **Vytvárať videá** | Výber piesne, testovacie video a dávkové generovanie. |
| **Kontrola videí** | Náhľad a schvaľovanie hotových videí. |
| **Knižnica záberov** | Import a prehliadanie lokálnych klipov. |
| **Publikovanie** | Read-only Buffer náhľad, synchronizácia stavov a plánovanie. |
| **Pipeline a história** | Kroky behov, logy, chyby a výstupné súbory. |
| **Ďalšie nástroje** | Staršie nástroje, metriky, audit, automatizácia a nastavenia sú zbalené mimo hlavnej navigácie. |

Ak je priečinok klon z GitHubu, panel pred dávkou stiahne novinky a po nej pošle `strategy/` späť, takže projekt v Claude vidí všetko bez kopírovania.

**Pre projekt v Claude a skripty**
- `strategy/dotazy.csv`: otázky na používateľa (`id, vytvorene, zdroj, otazka, preco, typ, stav, odpoved, odpovedane`; `typ` = `text`, `subor` alebo `ano_nie`). Zo skriptu `dotazy.pridaj(...)`, z projektu stačí dopísať riadok a pushnúť. Odpovede ostávajú v súbore, nahraté súbory sú v `strategy/odpovede/`.
- `strategy/dennik.csv` (`cas, typ, udalost, detail, vysledok`) a `strategy/dennik-report.md` (zdravie a súhrn za 7 dní, prepisuje sa pri každom zázname) slúžia na reporty. Zápis: `dennik.zapis("model", "Čo sa zmenilo", "detail")`.
- Screenshoty metrík: `strategy/metriky-screenshoty/<dátum>_<video_id>_….png`.
- Schválenie videí: `output/<pieseň>/schvalenie.json`; `lavide.py publish <pieseň> --confirm --len-schvalene` zverejní len ÁNO.
- `tyzden.bat` (aj naplánovaný) už videá nezverejňuje sám: vyrobí dávku a tá čaká na ÁNO v paneli (`lavide.py tyzden --bez-zverejnenia`).

Nižšie je pôvodný postup cez príkazy, panel volá presne tie isté.

---


Jeden príkaz vyrobí 10–15 krátkych videí 9:16 k piesni a pripraví ich do zložky na zverejnenie: video, popis, hashtagy a čas. Ty ich zverejníš z mobilu (cca 1 min na video a platformu). Zadarmo, bez Postizu.
Všetko beží na tvojom počítači, bez Claude a bez tokenov. Žiadne AI zábery, žiadne boty.

**Čo sa deje automaticky**

1. Whisper nájde, kedy sa spieva ktoré slovo (zarovná `lyrics.txt` s nahrávkou).
2. Vyberú sa háčiky zo `strategy/hooky.csv` a texty, popisy, hashtagy, niky a časy zo `strategy/captions.csv` a `strategy/posting_slots.csv` (pripravené v projekte). Ak pieseň v týchto súboroch nie je, skript vezme refrén a začiatok piesne sám. Každý úryvok má cca 13 s.
3. Vyberú sa zábery z už zaevidovanej lokálnej knižnice `footage/library/`. Záložné zdroje sa použijú len ak sú v katalógu a konfigurácii povolené. Render nikdy sám nespúšťa sťahovanie ani import.
4. FFmpeg poskladá videá: úryvok × viacero záberov × text na obrazovke × štýl. Autocut plánuje strihy podľa dĺžky úryvku a hudobnej analýzy. Text je biely s obrysom (veta hore, verš dole), bez karaoke a bez emoji.
5. Videá a popisy pre TikTok, Instagram Reels a YouTube Shorts idú do zložky na zverejnenie s plánom (časy podľa `posting_slots.csv`, max. 2 denne). Pred publikovaním ich skontroluješ.
6. Každé video sa zapíše do `strategy/videa-log.csv` (pieseň, úryvok, formát, zdroj záberu, čas). Týždenný beh nájde zverejnené príspevky a stiahne metriky do `strategy/metriky.csv`.

### Aktualizácia panela (sama)
Panel si pri štarte a potom každých 10 minút stiahne novú verziu z GitHubu (vetva `main`) a keď sa zmenil kód
a nič nebeží, sám sa reštartuje (okno ostane otvorené a obnoví sa). Posúva sa len dopredu: tvoje neuložené zmeny
(napr. `config.yaml`), zábery, výstupy ani `.env` neprepíše; keď by niečo prepísal, nič nezmení a dôvod je v karte
**Stav** (vetva, čas poslednej kontroly, výsledok). Ručne: dvojklik na `aktualizuj.bat` (`python aktualizacia.py teraz`).

## Inštalácia (raz, cca 15 minút)

1. Nainštaluj **Python 3.10+** (python.org, pri inštalácii zaškrtni „Add to PATH“) a **FFmpeg**:
   - Windows: `winget install Gyan.FFmpeg`
   - Mac: `brew install ffmpeg`
2. Otvor tento priečinok vo VS Code a v termináli (Ctrl+`):
   ```
   python -m venv .venv
   .venv\Scripts\activate        (Mac/Linux: source .venv/bin/activate)
   pip install -r requirements.txt
   ```
3. Skopíruj `.env.example` ako `.env` a doplň kľúče:
   - `PEXELS_API_KEY`: zadarmo na pexels.com/api (licencia Pexels dovoľuje použitie na sociálnych sieťach bez uvedenia autora)
   - `PIXABAY_API_KEY` (voliteľné, viac záberov): zadarmo na pixabay.com/api/docs
   - `YOUTUBE_API_KEY` a `IG_ACCESS_TOKEN` (voliteľné, na automatické metriky): postup nižšie v časti [Metriky zadarmo](#metriky-zadarmo).
4. Nastav synchronizovaný priečinok, aby si videá mal v mobile (časť [Zverejňovanie zadarmo](#zverejňovanie-zadarmo-bez-postizu)).

Prvé spustenie Whisperu stiahne model (cca 3 GB pri `large-v3`). Na slabšom počítači daj v `config.yaml` `model: medium`.

## Pri každom vydaní (2 kroky, pár minút)

1. Vytvor priečinok `songs/<nazov>/` a daj doň `audio.wav` alebo `audio.mp3` (master) a `lyrics.txt` (text; akordy a nadpisy ako „Refrén“ sa ignorujú) a `song.yaml` (názov a počet videí, pozri `songs/spaky/song.yaml`). Ak máš z projektu nové `hooky.csv` a `captions.csv`, prepíš nimi tie v `strategy/`.

   Pripravené: `songs/spaky` (text aj MP3), `songs/stavy`, `songs/inhalujem`, `songs/projekcie` (text; doplň `audio.mp3`).
2. Spusti `vydanie.bat <nazov>` (Mac/Linux: `./vydanie.sh <nazov>`). Potom v mobile otvor `PLAN.md` a zverejňuj podľa neho.

Chceš si videá najprv pozrieť bez publikovania? Spusti `python lavide.py render spaky -n 4`. Hotové MP4 sú v `output/`.

## Raz týždenne (automaticky)

`tyzden.bat` stiahne metriky a pripraví ďalšiu dávku pre pieseň v `config.yaml` → `weekly_song`. Nové kombinácie sa nikdy neopakujú, váhy háčikov berie z `strategy/hooky.csv`.

Naplánovanie na pondelok 9:00:
- Windows (cmd): `schtasks /create /sc weekly /d MON /tm 09:00 /tn LaVide /tr "C:\cesta\k\lavide-video\tyzden.bat"`
- Mac/Linux: `crontab -e` a riadok `0 9 * * 1 /cesta/k/lavide-video/tyzden.sh`

Potom nahraj `strategy/videa-log.csv` a `strategy/metriky.csv` do projektu v Claude. Analýza z nich prepočíta, ktoré háčiky a formáty vyhrávajú, a pošle nový `hooky.csv`, ktorý dáš späť do `strategy/`.


## Content generation – odložené

Experimentálny `content_engine.py` zostáva v zdrojovom kóde iba ako referencia. Nie je súčasťou aktívneho GUI ani automatického pipeline a nevyžaduje sa žiadny platený ChatGPT/OpenAI API kľúč. Ďalšia implementácia content generation sa navrhne samostatne podľa zvoleného bezplatného alebo lokálneho riešenia.

## Lokálna knižnica hotových klipov

Hotové krátke klipy ukladaj do `footage/library/`. Podpriečinky slúžia ako tagy, napríklad:

```text
footage/library/
  introvert/
    night/001.mp4
  city/
    rain/002.mp4
```

Zaevidovanie spustíš samostatne:

```bash
python zabery.py library-import
```

Import klipy **nestrihá, nepresúva ani neprekóduje**. Pomocou `ffprobe` načíta iba technické metadáta (dĺžku, rozmery a fps), vytvorí stabilné ID a zapíše ich do lokálneho SQLite katalógu. Nespúšťa obrazovú ani CLIP analýzu. Opakované spustenie nezmenený súbor preskočí; zmenený súbor aktualizuje pri zachovaní existujúceho ID a hlasovania. Zložka s klipmi aj databáza ostávajú lokálne a nie sú súčasťou Gitu.

Render používa len už zaevidovaný katalóg. Sťahovanie a príprava ďalších assetov sa spúšťajú samostatne cez `python zabery.py priprav`, `archive` alebo `stiahni`; nikdy sa nespustia skryto pri renderovaní.

## Formáty a A/B test

- `footage/library/`: hotové krátke klipy, ktoré systém používa ako hlavný lokálny zdroj.
- `footage/vlastne/`: dlhšie vlastné videá, ktoré možno samostatne narezať príkazom `python zabery.py import`.
- `footage/stock/` a `footage/archive/`: voliteľné záložné zdroje, ktoré sa pridávajú samostatnými príkazmi; render ich nesťahuje.
- Štýly (`render.styles`): od 2026-12-15 sú zapnuté len `rytmus-4` a `rytmus-6` (strih viacerých rôznych klipov do rytmu). Jednoklipové štýly (A-dennik, B-vers, veta-vers, len-veta, len-vers, karaoke-jemne) sú v configu vypnuté.

## Strih viacerých klipov do rytmu (testovacie ramená)

Štýly `rytmus-4` a `rytmus-6` (v `config.yaml`) poskladajú video zo 4, resp. 6 rôznych klipov zo stejného zdroja, prestrihaných na každú 4. dobu piesne (`beats.py`: ľahká detekcia dôb z ffmpeg + numpy, bez librosa; ak tempo nevyjde, pevné kroky). Prvý záber trvá ~3 s, aby sa háčik prečítal. Vzhľad a titulky sa aplikujú po spojení, takže sa nič neposunie; text a háčiky sa nemenia. Ramená sú v `strategy/fazy.csv` ako `caka` (mutácie A-dennik), takže ich do hry púšťa existujúci bandit z exploračnej rezervy a vyhodnocuje sa rovnako ako ostatné štýly (jednotka = video). Ak je klipov menej ako treba, video ostane z jedného klipu.

## TikTok a oficiálny zvuk (len pri Postize)

Pri ručnom zverejňovaní pridáš oficiálny zvuk priamo v appke (pozri nižšie). Toto platí len pre `publish.mode: postiz`: nastavené je `UPLOAD` (oficiálny zvuk). `content_posting_method: DIRECT_POST` by zverejnil video úplne automaticky. Zvuk sa ale na TikToku ukáže ako „original sound“, nie ako oficiálna pieseň z distribútora.
V režime UPLOAD TikTok zahodí popis, preto publish zapíše `strategy/tiktok-popisy.md` (čas, video, popis na skopírovanie; týždenný beh ho pushne, takže ho otvoríš aj na mobile v GitHub appke). TikTok drží najviac 5 nedokončených konceptov za 24 h.
`UPLOAD` pošle video do schránky v TikTok appke. Tam pridáš oficiálny zvuk LaVide (pôvodný zvuk stíš) a zverejníš, cca 30 s na video. Videá ostatných ľudí sa potom zbierajú pod jednu stránku zvuku.

## Pravidlá, ktoré skript dodržiava

- Jeden skutočný účet na platformu. Zverejňuješ ty v oficiálnych appkách; skript iba číta metriky cez oficiálne API.
- Žiadne automatické lajky, sledovania, komentáre ani správy.
- Každé video je iné (úryvok, záber, text alebo štýl). Rovnaká kombinácia sa nikdy nepošle dvakrát.
- Max. 2 videá denne na platformu (plán v `PLAN.md`).

## Príkazy

| Príkaz | Čo robí |
| --- | --- |
| `python zabery.py library-import` | zaeviduje hotové klipy z lokálnej knižnice bez ich úpravy |
| `python zabery.py priprav` | voliteľne a explicitne spustí staré získavanie a prípravu ďalších záberov |
| `python lavide.py release <piesen> --confirm` | zarovnanie + háčiky + render + zložka na zverejnenie |
| `python lavide.py render <piesen> -n 20` | len vyrobí videá |
| `python lavide.py publish <piesen> --start 2027-01-10 --confirm` | naplánuje od dátumu |
| `python lavide.py metrics` | spáruje zverejnené príspevky a stiahne metriky |
| `python lavide.py channels` | vypíše ID kanálov v Postize (len pri `publish.mode: postiz`) |

Ak Whisper zle trafí text, daj do priečinka piesne `lyrics.lrc` (synchronizovaný text) a Whisper sa preskočí. Alebo vpíš presné časy do `hooky.csv` (`cas_od`, `cas_do` v sekundách).


## Prepojenie s GitHubom a týždenná rutina (Windows)

Priečinok `strategy/` je jediný zdroj pravdy. Projekt v Claude ho číta z GitHubu, takže nič nekopíruješ ručne.

**Raz (cca 5 minút)**
1. Nainštaluj git: `winget install Git.Git`, potom zavri a znova otvor terminál.
2. Nastav meno: `git config --global user.name "Tvoje Meno"` a `git config --global user.email "tvoj@email"`.
3. Prihlás sa do GitHubu: `winget install GitHub.cli`, potom `gh auth login` (GitHub.com, HTTPS, prehliadač) a `gh auth setup-git`.
4. Priečinok `lavide-video` musí byť klon repozitára (`git clone https://github.com/somebodyeasdfsadfsadf-a11y/lavide-video.git`). Súbor `.env` a MP3 sa nikdy nenahrávajú (sú v `.gitignore`).

**Každý pondelok**
1. Stiahni export zo Spotify for Artists (jediné, čo zostáva ručné, Spotify na to nemá API) a nahraj ho do projektu v Claude.
2. Dvojklik na `tyzden.bat` (Mac/Linux `./tyzden.sh`). Sám: `git pull`, stiahne metriky, prepočíta váhy háčikov (Thompson sampling, bez tokenov), vyrobí a naplánuje videá a pushne `videa-log.csv`, `metriky.csv` a `hooky.csv`.
3. Počas týždňa zverejňuj podľa `PLAN.md` a v pondelok doplň čísla z TikToku do `strategy/metriky-rucne.csv` (pozri nižšie).

Prepočet váh: úspech videa = nadpriemerný súčet zdieľaní a uložení na 1 000 zhliadnutí; prvé 2 týždne rovnaké váhy; háčik bez úspechu po 6 videách vypadne (`vaha` = 0). Ručne ho môžeš vrátiť zmenou `vaha` v `hooky.csv`. Ručný prepočet: `python lavide.py weights`. Test: `python -m unittest discover -s tests`.
Ak git nie je nastavený alebo zlyhá, týždenný beh pokračuje a len vypíše upozornenie, nič sa nestratí.

## Dávky (T01, R01 …)

Každý render je jedna dávka: `T01, T02 …` = test (`python lavide.py render spaky -n 3`), `R01, R02 …` = vydanie (`release` a týždenný beh, alebo `render --release`). ID je v názve súboru (`output/spaky/T01_spaky-SP-L1-ab12cd.mp4`), v `variants-T01.json`, vo výpise a v `strategy/videa-log.csv` (stĺpce `batch`, `typ`), `strategy/metriky.csv` (`batch`) a `strategy/batches.csv` (zoznam dávok).
Whisper sa nespúšťa zbytočne: `release` použije `songs/<pieseň>/build/aligned.json`, ak je novší ako audio a text. Nové zarovnanie vynúti `python lavide.py release spaky --realign`.
Týždenný beh píše `strategy/tyzden-sumar.md` (čo sa zmenilo vo váhách, ako sa darí hákom a nikám).

## Jemné karaoke a rýchlosť

- Štýl `karaoke-jemne` (slová sa rozsvecujú z 55 % na 100 %) je v kóde, ale v `config.yaml` je vypnutý (zapneš ho vrátením do `render.styles`).
- `python lavide.py render spaky --preview`: rýchly náhľad (540x960, prvých 6 s, ultrafast), ukladá do `output/<pieseň>/preview/`, nezapisuje do logu ani dávok.
- Kódovanie: `render.encoder: auto` použije grafickú kartu (NVENC), ak ju ffmpeg aj karta zvládnu, inak CPU. Vynútiť môžeš `cpu` alebo `nvenc`. Pri zlyhaní NVENC sa automaticky kóduje na CPU.

## Skúmanie a nová pieseň

- Pevných 20 % videí ide vždy rovnomerne na všetky živé háčiky bez ohľadu na váhy (`weights.explore` v `config.yaml`), aby sa neuviazlo v lokálnom optime.
- Každá pieseň začína s rovnakými váhami a dvojtýždňový warm-up sa počíta od jej prvého videa. Víťazi z iných piesní sa nededia, sú len východiskom v `strategy/vitazi.md`.

## Týždenná štatistická analýza

`tyzden.bat` po metrikách a váhach spustí `python tools/analyza.py` (bez tokenov, len štandardná knižnica). Píše `strategy/model-prehlad.md` (parameter, odhad, 95 % interval, n), `strategy/tyzden-analyza.md` (čo sa zmenilo, čo je významné, čo dáta nepodporia, čo vyžaduje interpretáciu) a `strategy/model-historia.csv`. Zahŕňa save rate piesní (Wilson), trend štartu (Spearman, exaktný permutačný test), konverziu fanúšikov a zdvih, a pri TikTok/Reels/Shorts rozdiely podľa háčika, formátu a niky. Platformy sa spájajú: kreatíva = `video_id`, metriky sa normalizujú v rámci platformy (log vzhľadom na medián), poolujú sa len metriky dostupné na všetkých platformách, zdieľania/uloženia len TikTok+IG, efekt háčika sa čiastočne zmenšuje (k = 3), efekt platformy je osobitne a report je aj po platformách (testy na úrovni kreatív, min. 5 na skupinu a 100 zhliadnutí). Váhy háčikov (Thompson) berú dáta z TikToku (váha 1) a Instagramu (0,5). Spustiť ručne: `python tools/analyza.py`.

## Popisy a hashtagy (tools/captions_bandit.py)
Týždenný beh pred renderom prepočíta váhy štýlov popisu (`strategy/caption-styly.csv`) a sád hashtagov (`strategy/hashtag-sady.csv`) Thompson samplingom (prvých 14 dní rovnako, 20 % vždy na skúmanie) a doplní do `captions.csv` toľko nových riadkov, koľko má dávka videí. Generuje sa bez tokenov zo šablón v `strategy/caption-sablony.csv`, úryvkov v `hooky.csv` a nik v `hook-niky.csv`. Ručne: `python tools/captions_bandit.py gen "Špaky" 10 --dry`. Do `videa-log.csv` sa zapisuje `caption_styl`, `tag_set`, `caption_tpl`, `screen_tpl` a `tools/analyza.py` ich porovnáva (n, bootstrap interval, permutačný test).

## Zverejňovanie zadarmo (bez Postizu)

Prečo nie automaticky: TikTok aj YouTube cez API zverejnia video od neovereného vývojárskeho projektu len ako súkromné. Odomknutie vyžaduje audit aplikácie (web, zásady ochrany súkromia, podmienky, video ukážka), čo pre jednu kapelu nemá zmysel. Platí to aj pre vlastný (self-hosted) Postiz, ktorý potrebuje tie isté vlastné vývojárske aplikácie. Navyše oficiálny zvuk LaVide na TikTok aj tak pridáš len v appke. Preto skript všetko pripraví a ty len zverejníš.

**Raz**
1. V `config.yaml` → `publish.folder` daj synchronizovaný priečinok, napr. `C:/Users/<ty>/Google Drive/LaVide` (Google Drive pre počítač, OneDrive alebo Dropbox, verzia zadarmo stačí). V mobile si nainštaluj tú istú appku.
2. Nechaj `publish.mode: manual` a v `publish.platforms` nechaj len platformy, kde chceš zverejňovať.

**Po každom vydaní / týždennom behu** sa v zložke objaví:
- `RRRR-MM-DD/ČČMM_<video>.mp4`: video,
- `RRRR-MM-DD/ČČMM_<video>.txt`: popis pre TikTok a Instagram, nadpis a popis pre YouTube,
- `PLAN.md`: čo a kedy zverejniť. Ten istý plán je aj v `strategy/na-zverejnenie.md` (týždenný beh ho pushne, takže ho vidíš aj v GitHub appke).

**V mobile (cca 1 min na video a platformu)**
1. TikTok: + → nahraj video → Zvuk: pôvodný zvuk na 0, pridaj oficiálny zvuk LaVide (ten istý úsek) → vlož popis → zverejni (alebo naplánuj v TikTok Studio).
2. Instagram: + → Reel → vlož popis → zdieľaj.
3. YouTube: + → Short → nahraj → nadpis z `.txt` (to je prvý riadok popisu + `#shorts`), popis vlož → nahraj.

Nič netreba zapisovať. Metriky si príspevok nájdu samé podľa času (±3 dni od plánu) a podobnosti popisu, preto popis nemeň viac, než treba. Ak sa niečo nespáruje, vpíš odkaz do stĺpca `url` v `strategy/metriky-rucne.csv`.

## Automatické zverejňovanie cez Buffer (zadarmo)

Buffer má schválený prístup k API TikToku, Instagramu aj YouTube, takže videá sa v naplánovanom čase zverejnia samé, **verejne**, bez mobilu. Zložka na zverejnenie ostáva ako záloha.

**Nastavenie (raz):** v paneli karta **Nastavenie** (otvorí sa sama, kým nie je hotové). Kroky po jednom s odkazmi, každý kľúč sa hneď overí:
1. Kľúč Pixabay (Pexels je voliteľný, momentálne nevydáva nové kľúče; bez kľúča idú zábery z Wikimedia Commons a tvojich videí). 2. Buffer: účet, pripojiť 3 TikTok účty, API kľúč (účty sa v `config.yaml` priradia samé podľa poradia v Bufferi; zoznam: `python tools/buffer_fronta.py --kanaly`). 3.–4. Nepovinné: TikTok aplikácia v Sandboxe (Login Kit; ak portál ponúkne v Scopes → Add scopes `video.list`) a pripojenie účtov (`TIKTOK_REFRESH_TOKEN_TT_NOC` atď.). 5. Zložka na mobil (nepovinné). 6. **Skúšobný beh** (`python tools/skuska.py`): prejde celý reťazec bez zverejnenia a vypíše, čo chýba.

**Metriky** chodia samé z Buffera (`python lavide.py metrics`): pre každý príspevok, ktorý sme naplánovali, Buffer API vráti zhliadnutia, reakcie, komentáre a zdieľania zo všetkých účtov, priradené k videu podľa `.buffer.json` (bez hádania). Buffer čísla obnovuje 30 dní po zverejnení, čo modelu stačí. Ak je pripojená aj TikTok aplikácia, jej čísla sa použijú len pre videá, ktoré Buffer nepokryl. Uloženia sú nepovinné, dajú sa vložiť v karte Metriky (text alebo screenshot z TikTok Studia).

**Ako to beží:** po „Pripraviť schválené“ sa videá naplánujú v Bufferi. Frontu doplníš automaticky podľa existujúceho plánu alebo ručne tlačidlom **Doplniť frontu teraz** v karte **Buffer**. V tej istej karte je aj **Náhľad plánu** (read-only, nič nenahráva ani nevytvára) a **Obnoviť stavy** (číta stavy známych príspevkov z Bufferu a aktualizuje len lokálny manifest). Všetky tri akcie majú vlastné reporty v karte **Pipeline**. Záznam je v `<zložka>/.buffer.json`; audit zmien stavov v `<zložka>/publishing-events.jsonl`. Podrobnosti: [docs/PUBLISHING-ENGINE.md](docs/PUBLISHING-ENGINE.md).

**TikTok a zvuk:** video cez API má zvuk „original sound“ vášho účtu. Zhliadnutia sa **nepripočítajú k oficiálnej skladbe LaVide** v TikTok knižnici (rozhodnutie 14. 12. 2026: plne automaticky). Kto chce oficiálny zvuk, vyhodí TikTok účty z `ucty` a použije tlačidlo „Do TikTok schránky“.

**Viac účtov (`publish.buffer.ucty`):** každý účet má vlastnú sieť a zoznam nik (voliteľne aj štýlov). Každé video ide na danej sieti **len na jeden účet**, podľa niky. Nika, ktorá nie je pri žiadnom účte, sa na tej sieti nezverejní (skript to vypíše). Ak sedí viac účtov, video dostane ten s menej videami. Jedno video sa môže zverejniť na TikToku aj Instagrame, nikdy na dvoch TikTok účtoch.

**Hranica počtu účtov:**
- Buffer Free: **3 kanály spolu** (napr. 3 TikToky, alebo TikTok + Instagram + YouTube). Každý ďalší kanál v pláne Essentials ~$6 mesačne (od 11. kanála lacnejšie). Skript upozorní, keď je účtov viac ako 3.
- Buffer API Free: 600 požiadaviek denne, 1 000 na kanál za 30 dní; jedno video = 1 nahratie + 1 požiadavka na účet, takže limit nie je problém.
- TikTok: cez všetky nástroje spolu najviac ~15 príspevkov za deň na účet. Rozumné je 1–3 denne na účet.

**Pravidlá TikToku proti spamu (aby účty nespadli):**
- Zakázané sú siete účtov s podobným obsahom a účty prevádzkované „hromadne“ alebo neoprávnenou automatizáciou. Buffer je oficiálne schválený nástroj, to je v poriadku. Účty však musia byť **naozaj odlišné**: iná nika, iný text na obrazovke a popisy, ideálne aj iný štýl a zábery. Rovnaké video na dvoch účtoch skript nikdy nepošle.
- Každý účet má vlastný profil (meno, fotka, bio), ktorý pravdivo hovorí, že ide o LaVide. Žiadne vydávanie sa za fanúšikov, žiadne vzájomné lajkovanie či komentovanie medzi vlastnými účtami.
- Nepridávať účty rýchlo za sebou; nový účet nech pár dní normálne používa človek (pozerá, lajkuje) predtým, než naň pôjdu videá.
- Ak účet dostane varovanie alebo dosah spadne na nulu, zastav ho (vyhoď z `ucty`) a nepokračuj s ostatnými rovnakým tempom.

## Metriky zadarmo

`python lavide.py metrics` (beží aj v `tyzden.bat`) zapíše všetko do `strategy/metriky.csv` v rovnakom formáte ako predtým, takže analýza a váhy fungujú bez zmeny.

| Platforma | Odkiaľ | Čo musíš doplniť |
| --- | --- | --- |
| YouTube Shorts | YouTube Data API v3 (zadarmo, 10 000 jednotiek denne, beh spotrebuje cca 5) | `YOUTUBE_API_KEY` do `.env`, `youtube_channel_id` do `config.yaml` |
| Instagram Reels | Instagram API s prihlásením cez Instagram (zadarmo) | `IG_ACCESS_TOKEN` do `.env` |
| TikTok | TikTok Display API cez vlastnú aplikáciu v režime Sandbox (zadarmo, bez auditu): zhliadnutia, lajky, komentáre, zdieľania | raz pripojiť (nižšie), potom nič; bez pripojenia čísla ručne do `strategy/metriky-rucne.csv` (uloženia nepovinné) |

Bez kľúča pre YouTube, Instagram alebo TikTok sa tá platforma presunie do `metriky-rucne.csv` (celá). Pri pripojenom TikToku má prednosť číslo z API, z ručného súboru sa berú len chýbajúce (napr. uloženia, ak ich chceš vpisovať).

**YouTube API kľúč (raz, 5 min)**
1. console.cloud.google.com → vytvor projekt (napr. „lavide“).
2. APIs & Services → Library → „YouTube Data API v3“ → Enable.
3. APIs & Services → Credentials → Create credentials → API key. Obmedz ho na YouTube Data API v3 a vlož do `.env` ako `YOUTUBE_API_KEY=`.
4. ID kanála: YouTube Studio → Nastavenia → Kanál → Rozšírené nastavenia (začína `UC`), vpíš do `config.yaml` → `publish.youtube_channel_id`.
API kľúč číta len verejné čísla (zhliadnutia, lajky, komentáre). Nič nezverejňuje.

**Instagram token (raz, cca 15 min)**
1. Instagram účet kapely musí byť profesionálny (Tvorca alebo Firma): Nastavenia → Typ účtu.
2. developers.facebook.com → My Apps → Create app → typ Business. Pridaj produkt „Instagram“ → „API setup with Instagram login“.
3. V časti „Generate access tokens“ pridaj účet kapely (Add account, prihlás sa, povoľ `instagram_business_basic` a `instagram_business_manage_insights`) a klikni Generate token.
4. Token vlož do `.env` ako `IG_ACCESS_TOKEN=`. Aplikácia môže ostať v režime vývoja, App Review netreba, lebo ide o tvoj vlastný účet s rolou v aplikácii.
Token platí 60 dní. Týždenný beh ho sám obnoví a zapíše do `.env`. Ak počítač nebeží viac ako 60 dní, zopakuj krok 3.

**TikTok automaticky (raz, cca 15 min)**
1. developers.tiktok.com → prihlás sa → Manage apps → Connect an app (typ Desktop). Názov napr. „LaVide metriky“; ak pýta web, stačí profil kapely.
2. Hore prepni na **Sandbox** (Create sandbox). Sandbox nepotrebuje audit ani schválenie, stačí na vlastné účty (max. 10).
3. Products → Add products → pridaj **Login Kit** (platforma Desktop, Redirect URI `http://127.0.0.1:3455/callback/`). Samostatný produkt Display API už v portáli nie je (stav dec. 2026): v časti **Scopes** je `user.info.basic` „Included in Login Kit“ a cez **Add scopes** pridaj `video.list` (`user.info.stats` nepovinne). **Save**; ak pýta App review, v Sandboxe stačí krátky popis. **Content Posting API** (scope `video.upload`) pridaj len pre tlačidlo „Do TikTok schránky“, pri Bufferi netreba.
4. Sandbox settings → Target users → pridaj TikTok účet kapely (môže to trvať do hodiny).
5. Ovládací panel → Model → Nastavenia → vlož Client key a Client secret → **Pripojiť TikTok** (alebo `python tools/tiktok_login.py`). Otvorí sa prehliadač, prihlás sa účtom kapely a povoľ prístup.
Do `.env` sa uložia `TIKTOK_CLIENT_KEY`, `TIKTOK_CLIENT_SECRET` a `TIKTOK_REFRESH_TOKEN` (platí 365 dní, týždenný beh ho obnovuje). Overenie: `python tools/tiktok_login.py --test`.
Videá sa k `video_id` priradia podľa času a popisu (alebo podľa odkazu v `metriky-rucne.csv`). API vracia len verejné videá a nedáva uloženia, priemerný čas pozerania, dopozeranie ani zdroje návštevnosti; uloženia sú nepovinné (panel sa na ne nepýta).

**Uloženia sú nepovinné.** Úspech videa sa meria ako (zdieľania + uloženia) na 1000 zhliadnutí, ale uloženia sa na platforme započítajú len vtedy, keď ich má každé jej video. Inak sa vynechajú všetkým (aby video s vyplnenými uloženiami nebolo zvýhodnené) a úspech je zo zdieľaní. Instagram uloženia vracia sám, TikTok nie.
Export „Stiahnuť tvoje údaje“ (Nastavenia → Účet → Stiahnuť tvoje údaje) na metriky nepomôže: pri vlastných príspevkoch obsahuje len počet lajkov, nie zhliadnutia, zdieľania ani uloženia.

**TikTok schránka (voliteľné, bez prenosu videa do mobilu)**
Hotové video pošle cez oficiálne Content Posting API (Upload) ako **koncept** do TikTok schránky. Nič sa nezverejní samo: v appke otvoríš upozornenie, pridáš oficiálny zvuk LaVide (pôvodný stíš), vložíš popis (tlačidlo Kopírovať v paneli) a zverejníš verejne ako doteraz.
1. V tej istej Sandbox aplikácii pridaj produkt **Content Posting API** a scope `video.upload`.
2. V paneli (Model → Nastavenia) zaškrtni „aj posielanie videí do TikTok schránky“ a znova klikni **Pripojiť TikTok**.
3. V karte **Na mobil** má každé video tlačidlo **Do TikTok schránky** (posiela sa len po tvojom kliku). Ručne: `python tools/tiktok_schranka.py <zložka>/<deň>/<video>.mp4`.
TikTok drží najviac 5 konceptov za 24 h. Ak to Sandbox na tvojom účte nepovolí, panel vypíše chybu a ostáva zložka na mobil.

Prečo nie priame zverejnenie (Direct Post) ako súkromné a potom prepnúť: neoverená aplikácia smie zverejňovať len ako SELF_ONLY a **celý účet musí byť v čase zverejnenia súkromný** (Sandbox priame verejné príspevky vôbec nepovoľuje). Kapela by musela účet stále prepínať na súkromný, čo vypne dosah. Navyše API nevie pridať oficiálny zvuk a po zverejnení sa zvuk už zmeniť nedá. Koncept v schránke má rovnaký výsledok bez týchto problémov.

**TikTok (ručne)**
Týždenný beh pridá do `strategy/metriky-rucne.csv` riadok pre každé TikTok video, ktoré už malo byť zverejnené. V TikTok Studiu (appka: Profil → ☰ → TikTok Studio → Analytika → príspevok) prepíš zhliadnutia, lajky, komentáre, zdieľania a uloženia do stĺpcov `views, likes, comments, shares, saves` (napr. `1,2k` sa prepočíta na 1200). Stačí raz, cca 7 dní po zverejnení; neskoršie prepísanie sa uloží ako nová snímka. Prázdne riadky sa preskočia. Otvoríš ho v Exceli alebo Google Tabuľkách, ukladaj ako CSV (UTF-8).

## Iné cesty (nie sú nastavené)

- **Instagram automaticky cez API (zadarmo):** oficiálne API vie zverejniť Reel z vlastného profesionálneho účtu bez App Review, ale video musí byť na verejnej HTTPS adrese (Meta si ho stiahne). Vyžadovalo by to verejné úložisko videí. Úspora je ~1 min na video, preto to zatiaľ nie je zapnuté; dá sa doplniť, ak bude ručné zverejňovanie zdržovať.
- **TikTok priame zverejnenie (Direct Post)**: verejné príspevky vyžadujú audit (web, zásady ochrany súkromia, demo video) a Sandbox ich nepovoľuje; súkromné len pri súkromnom účte. Neoplatí sa. Metriky (Display API) a koncepty do schránky (Upload) idú aj v Sandboxe, pozri vyššie.
- **Postiz** (cloud je platený; self-host je zadarmo, ale potrebuje server a tie isté vlastné aplikácie s auditom): kód ostáva, zapneš ho `publish.mode: postiz` a `POSTIZ_API_KEY`.

## Audit (karta v paneli)

Raz týždenne (pondelok) Claude v projekte prejde celý projekt a zapíše `strategy/audit/<dátum>.md` a návrhy do `strategy/audit-navrhy.csv`. Panel ich každé 3 hodiny stiahne z GitHubu (aj tlačidlom **Stiahnuť novinky**) a pri novom audite ukáže odznak na karte **Audit**. Každý návrh má zdôvodnenie, čo sa stane, a tlačidlá **Použiť zmenu** (napr. prepne hodnotu v `config.yaml`) a **Zamietnuť**. Rozhodnutie sa hneď pošle na GitHub. Úlohy, ktoré vie urobiť len kapela (smart link, bio účtov, pitch singla, kliky), sú v okne **Čo potrebujem od teba**. Karta ukazuje aj cieľ na 6 mesiacov (`strategy/ciel.csv`) s aktuálnym stavom zo Spotify dát.

- **Rozdelenie medzi účty:** `publish.buffer.krizovy_podiel` (0 až 1) pošle daný podiel videí každej niky na iný TikTok účet, aby sa dal oddeliť efekt niky od efektu účtu.
- **TikTok -> Spotify:** `odkazy.smart_link` + `tools/odkazy.py`: odkaz pre každý účet (utm_campaign = názov účtu), týždenné kliky do `strategy/kliky.csv`, prehľad `strategy/odkazy-prehlad.md` (kliky na 1 000 zhliadnutí). Spúšťa ho týždenný beh.
- **Pitch:** `dalsie_vydanie` v `config.yaml`; panel 4 týždne pred vydaním pripomenie pitch (najneskôr 7 dní vopred).

## Vstup záberov: dlhé video -> klipy 5–10 s (2026-12-15)

Hoď dlhé video (napr. 4-minútový klip) do `footage/vstup/kapelove/` (kapela, nástroje) alebo `footage/vstup/ambientne/` (izba, ulica, noc), alebo ich nahraj v paneli (karta Dotazy / Zábery). Pri ďalšej dávke (týždenný beh, `lavide.py render`) sa samo nareže na klipy 5–10 s na výšku 1080x1920 (bez strihov, tmy a rozmazaných kúskov) + 2 varianty (iný výrez a rýchlosť), uloží sa do katalógu (`footage/katalog/`) a originál sa presunie do `vstup/spracovane/`. Nastavenie: `vstup:` v `config.yaml`.

Pravidlá výberu (`zabery.py`):
- Všetky videá majú len štýly so strihom viacerých rôznych klipov do rytmu (`rytmus-4`, `rytmus-6`); keď nie je dosť rôznych záberov, video sa nevyrobí. Znižuje to riziko vyradenia ako neoriginálny obsah, negarantuje ho.
- Na jednom TikTok účte sa ten istý kúsok (aj jeho variant) nepoužije znova (`zabery.ucet_znovu_po_dni: 0` = nikdy); keď nie sú čerstvé zábery, radšej menej videí. Panel ukazuje, koľko čerstvých záberov na účet ostáva.
- Pri nedostatku čerstvých záberov sa cez oficiálne API (Pixabay/Pexels, kľúč v `.env`) stiahnu nové stock klipy (`zabery.dopln_stock`). Vlastné zábery majú prednosť (`zabery.vlastne_podiel`).
- Kapelové zábery len pri hudobných nikách (`zabery.kapelove_niky`), texty ostávajú z pohľadu poslucháča.

## Čistenie disku (cistenie.py)

Raz denne (automatika „Čistenie disku“, 4:30; v Linuxe cez panel) sa zmažú nepotrebné súbory: testovacie vzorky `output/<pieseň>/T*.mp4` a náhľady staršie než 2 dni, zamietnuté videá, neplatné a nepoužité zostrihy (`footage/katalog/montaze`), staré logy a záznamy `stav-beh`. Limity sú v `config.yaml` v sekcii `cleanup`.
Nikdy sa nemaže: schválené, čakajúce na schválenie, naplánované a zverejnené videá, zložka na zverejnenie, katalóg záberov (klipy, hlasy), modely CLIP, `.env`, vlastné zábery, vstup, archív a piesne (kontrolujú to testy).

    python cistenie.py --ukaz    # len vypíše, čo by sa zmazalo (dry-run)
    python cistenie.py           # zmaže a vypíše, koľko miesta sa uvoľnilo

Posledné čistenie a uvoľnené miesto je v paneli v karte Stav (tam sú aj tlačidlá „Vyčistiť teraz“ a „Len ukáž“).
