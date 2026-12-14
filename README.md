# LaVide – automatické videá k vydaniu

Jeden príkaz vyrobí 10–15 krátkych videí 9:16 k piesni a pošle ich do plánovača Postiz. Ty ich tam len schváliš.
Všetko beží na tvojom počítači, bez Claude a bez tokenov. Žiadne AI zábery, žiadne boty.

**Čo sa deje automaticky**

1. Whisper nájde, kedy sa spieva ktoré slovo (zarovná `lyrics.txt` s nahrávkou).
2. Vyberú sa háčiky zo `strategy/hooky.csv` a texty, popisy, hashtagy, niky a časy zo `strategy/captions.csv` a `strategy/posting_slots.csv` (pripravené v projekte). Ak pieseň v týchto súboroch nie je, skript vezme refrén a začiatok piesne sám. Každý úryvok má cca 13 s.
3. Stiahnu sa skutočné stock zábery z Pexels/Pixabay podľa textu piesne (vlak, dážď, auto, noc …). Hľadajú sa „surové“ zábery z ruky (POV, handheld, phone) a vyradia sa drony, timelapse a reklamné zábery.
4. FFmpeg poskladá videá: úryvok × záber × text na obrazovke × štýl. Stock dostane „mobilný“ vzhľad (zrnitosť, jemné chvenie, tlmené farby, vinetácia), aby nevyzeral ako reklama. Text sa vysvieti slovo po slove ako karaoke.
5. Videá idú do Postizu ako koncepty na TikTok, Instagram Reels a YouTube Shorts, 2 denne (17:30 a 20:30).
6. Každé video sa zapíše do `strategy/videa-log.csv` (pieseň, úryvok, formát, zdroj záberu, čas). Týždenný beh stiahne metriky do `strategy/metriky.csv`.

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
   - `POSTIZ_API_KEY`: v Postize (postiz.com, cloud alebo vlastný server) Settings → Public API
4. V Postize pripoj kanály TikTok, Instagram (profesionálny účet) a YouTube. Potom spusti
   `python lavide.py channels` a ID kanálov vpíš do `config.yaml` (sekcia `postiz.platforms`).

Prvé spustenie Whisperu stiahne model (cca 3 GB pri `large-v3`). Na slabšom počítači daj v `config.yaml` `model: medium`.

## Pri každom vydaní (2 kroky, pár minút)

1. Vytvor priečinok `songs/<nazov>/` a daj doň `audio.wav` alebo `audio.mp3` (master) a `lyrics.txt` (text; akordy a nadpisy ako „Refrén“ sa ignorujú) a `song.yaml` (názov a počet videí, pozri `songs/spaky/song.yaml`). Ak máš z projektu nové `hooky.csv` a `captions.csv`, prepíš nimi tie v `strategy/`.

   Pripravené: `songs/spaky` (text aj MP3), `songs/stavy`, `songs/inhalujem`, `songs/projekcie` (text; doplň `audio.mp3`).
2. Spusti `vydanie.bat <nazov>` (Mac/Linux: `./vydanie.sh <nazov>`). Potom otvor Postiz a schváľ koncepty.

Chceš si videá najprv pozrieť bez nahrávania? `python lavide.py stock spaky` a `python lavide.py release spaky` (bez `--confirm`). Hotové MP4 sú v `output/`.

## Raz týždenne (automaticky)

`tyzden.bat` stiahne metriky a vyrobí ďalšiu dávku pre pieseň v `config.yaml` → `weekly_song`. Nové kombinácie sa nikdy neopakujú, váhy háčikov berie z `strategy/hooky.csv`.

Naplánovanie na pondelok 9:00:
- Windows (cmd): `schtasks /create /sc weekly /d MON /tm 09:00 /tn LaVide /tr "C:\cesta\k\lavide-video\tyzden.bat"`
- Mac/Linux: `crontab -e` a riadok `0 9 * * 1 /cesta/k/lavide-video/tyzden.sh`

Potom nahraj `strategy/videa-log.csv` a `strategy/metriky.csv` do projektu v Claude. Analýza z nich prepočíta, ktoré háčiky a formáty vyhrávajú, a pošle nový `hooky.csv`, ktorý dáš späť do `strategy/`.

## Formáty a A/B test

- `footage/stock/`: faceless zábery (sťahujú sa samy).
- `footage/vlastne/`: tvoje zábery, napr. mobil pri bicích, keď hráš pieseň, alebo staré videá z koncertov a skúšok. Dlhé videá netreba strihať: skript si z nich zakaždým vyberie iný úsek.
- Pomer nastavíš v `config.yaml` → `render.footage_mix` (napr. `stock: 0.5, vlastne: 0.5`). V logu je to stĺpec `zdroj_zaberu`, takže analýza vie porovnať faceless a vlastné zábery.
- Štýly (`render.styles`): `text-hore` (háčik hore + karaoke), `len-text` (veľký POV text), `karaoke` (iba spievaný text). Striedajú sa automaticky.

## TikTok a oficiálny zvuk

Nastavené je `UPLOAD` (oficiálny zvuk). `content_posting_method: DIRECT_POST` by zverejnil video úplne automaticky. Zvuk sa ale na TikToku ukáže ako „original sound“, nie ako oficiálna pieseň z distribútora.
V režime UPLOAD TikTok zahodí popis, preto publish zapíše `strategy/tiktok-popisy.md` (čas, video, popis na skopírovanie; týždenný beh ho pushne, takže ho otvoríš aj na mobile v GitHub appke). TikTok drží najviac 5 nedokončených konceptov za 24 h.
`UPLOAD` pošle video do schránky v TikTok appke. Tam pridáš oficiálny zvuk LaVide (pôvodný zvuk stíš) a zverejníš, cca 30 s na video. Videá ostatných ľudí sa potom zbierajú pod jednu stránku zvuku.

## Pravidlá, ktoré skript dodržiava

- Jeden skutočný účet na platformu, publikovanie len cez oficiálne API (cez Postiz).
- Žiadne automatické lajky, sledovania, komentáre ani správy.
- Každé video je iné (úryvok, záber, text alebo štýl). Rovnaká kombinácia sa nikdy nepošle dvakrát.
- Max. 2 videá denne na platformu. Postiz API má limit 30 požiadaviek za hodinu, skript na to sám počká.

## Príkazy

| Príkaz | Čo robí |
| --- | --- |
| `python lavide.py stock <piesen>` | stiahne stock zábery podľa textu |
| `python lavide.py release <piesen> --confirm` | zarovnanie + háčiky + render + Postiz |
| `python lavide.py render <piesen> -n 20` | len vyrobí videá |
| `python lavide.py publish <piesen> --start 2027-01-10 --confirm` | naplánuje od dátumu |
| `python lavide.py metrics` | stiahne metriky |
| `python lavide.py channels` | vypíše ID kanálov v Postize |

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
3. V Postize schváľ front.

Prepočet váh: úspech videa = nadpriemerný súčet zdieľaní a uložení na 1 000 zhliadnutí; prvé 2 týždne rovnaké váhy; háčik bez úspechu po 6 videách vypadne (`vaha` = 0). Ručne ho môžeš vrátiť zmenou `vaha` v `hooky.csv`. Ručný prepočet: `python lavide.py weights`. Test: `python -m unittest discover -s tests`.
Ak git nie je nastavený alebo zlyhá, týždenný beh pokračuje a len vypíše upozornenie, nič sa nestratí.

## Dávky (T01, R01 …)

Každý render je jedna dávka: `T01, T02 …` = test (`python lavide.py render spaky -n 3`), `R01, R02 …` = vydanie (`release` a týždenný beh, alebo `render --release`). ID je v názve súboru (`output/spaky/T01_spaky-SP-L1-ab12cd.mp4`), v `variants-T01.json`, vo výpise a v `strategy/videa-log.csv` (stĺpce `batch`, `typ`), `strategy/metriky.csv` (`batch`) a `strategy/batches.csv` (zoznam dávok).
Whisper sa nespúšťa zbytočne: `release` použije `songs/<pieseň>/build/aligned.json`, ak je novší ako audio a text. Nové zarovnanie vynúti `python lavide.py release spaky --realign`.
Týždenný beh píše `strategy/tyzden-sumar.md` (čo sa zmenilo vo váhách, ako sa darí hákom a nikám).

## Jemné karaoke a rýchlosť

- Štýl `karaoke-jemne` (v `config.yaml` → `render.styles`): biely text s obrysom, slová sa rozsvecujú z 55 % na 100 % nepriehľadnosti, bez farby. Je len jedným zo 4 striedajúcich sa štýlov. Vypneš ho zmazaním riadkov v `styles`.
- `python lavide.py render spaky --preview`: rýchly náhľad (540x960, prvých 6 s, ultrafast), ukladá do `output/<pieseň>/preview/`, nezapisuje do logu ani dávok.
- Kódovanie: `render.encoder: auto` použije grafickú kartu (NVENC), ak ju ffmpeg aj karta zvládnu, inak CPU. Vynútiť môžeš `cpu` alebo `nvenc`. Pri zlyhaní NVENC sa automaticky kóduje na CPU.

## Skúmanie a nová pieseň

- Pevných 20 % videí ide vždy rovnomerne na všetky živé háčiky bez ohľadu na váhy (`weights.explore` v `config.yaml`), aby sa neuviazlo v lokálnom optime.
- Každá pieseň začína s rovnakými váhami a dvojtýždňový warm-up sa počíta od jej prvého videa. Víťazi z iných piesní sa nededia, sú len východiskom v `strategy/vitazi.md`.

## Týždenná štatistická analýza

`tyzden.bat` po metrikách a váhach spustí `python tools/analyza.py` (bez tokenov, len štandardná knižnica). Píše `strategy/model-prehlad.md` (parameter, odhad, 95 % interval, n), `strategy/tyzden-analyza.md` (čo sa zmenilo, čo je významné, čo dáta nepodporia, čo vyžaduje interpretáciu) a `strategy/model-historia.csv`. Zahŕňa save rate piesní (Wilson), trend štartu (Spearman, exaktný permutačný test), konverziu fanúšikov a zdvih, a pri TikTok/Reels/Shorts rozdiely podľa háčika, formátu a niky. Platformy sa spájajú: kreatíva = `video_id`, metriky sa normalizujú v rámci platformy (log vzhľadom na medián), poolujú sa len metriky dostupné na všetkých platformách, zdieľania/uloženia len TikTok+IG, efekt háčika sa čiastočne zmenšuje (k = 3), efekt platformy je osobitne a report je aj po platformách (testy na úrovni kreatív, min. 5 na skupinu a 100 zhliadnutí). Váhy háčikov (Thompson) berú dáta z TikToku (váha 1) a Instagramu (0,5). Spustiť ručne: `python tools/analyza.py`.

## Popisy a hashtagy (tools/captions_bandit.py)
Týždenný beh pred renderom prepočíta váhy štýlov popisu (`strategy/caption-styly.csv`) a sád hashtagov (`strategy/hashtag-sady.csv`) Thompson samplingom (prvých 14 dní rovnako, 20 % vždy na skúmanie) a doplní do `captions.csv` toľko nových riadkov, koľko má dávka videí. Generuje sa bez tokenov zo šablón v `strategy/caption-sablony.csv`, úryvkov v `hooky.csv` a nik v `hook-niky.csv`. Ručne: `python tools/captions_bandit.py gen "Špaky" 10 --dry`. Do `videa-log.csv` sa zapisuje `caption_styl`, `tag_set`, `caption_tpl`, `screen_tpl` a `tools/analyza.py` ich porovnáva (n, bootstrap interval, permutačný test).
