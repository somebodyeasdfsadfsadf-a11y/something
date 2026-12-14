# Dáta LaVide – prehľad

## Hlavné súbory (používaj tieto)
- `master_denne.csv` – 1 riadok = 1 deň (2024-01-01 až 2026-12-11): metriky celého účtu (poslucháči, mesační poslucháči, streamy, uloženia, pridania do playlistov, followeri) + denné streamy každej piesne (stĺpce `streamy_<pieseň>`).
- `piesne_suhrn.csv` – 1 riadok = 1 pieseň: dátum vydania, streamy za celé obdobie / rok / 28 dní / 7 dní, poslucháči a uloženia (pri „all“ ich Spotify neexportuje).
- `playlisty.csv` – zdroje streamov podľa playlistov (rok a 28 dní).
- `udalosti.csv` – ručný denník udalostí (vydania, koncerty, posty, reklamy, pitch). Doplňuje kapela.

## Priečinky
- `raw/` – pôvodné exporty zo Spotify for Artists (jedna kópia každého).
- `archiv/` – duplikáty a 1 poškodený súbor (audience-timeline(4) obsahoval chybu „no healthy upstream“). Nič nebolo zmazané.

## Chýbajúce dáta (podľa priority)
1. Denník udalostí (`udalosti.csv`) – bez neho sa nedajú vysvetliť nárazy (napr. máj 2025).
2. TikTok/Reels/Shorts po videách: zhliadnutia, priemerný čas pozerania, % dopozerania, zdieľania, uloženia, použitia zvuku, % z For You, krajiny divákov (TikTok Studio na webe → Analytics; inak snímka).
3. Spotify Audience → Location (krajiny, mestá) – mesačne snímka.
4. Spotify zdroj streamov pre pieseň (algoritmus / redakčné / playlisty poslucháčov / knižnica / profil) – snímka 7 a 28 dní po vydaní.
5. Spotify Audience → vek a pohlavie – snímka raz za štvrťrok.
6. Pre-save a kliknutia na smart link (DistroKid HyperFollow, Linkfire, Feature.fm) – konverzia p.
7. „Fans also like“ – zoznam podobných umelcov, snímka mesačne (ukáže, kam vás algoritmus zaradil).
Skip rate Spotify umelcom priamo nedáva; náhrada je streamy na poslucháča a uloženia na poslucháča.

## Dáta z automatizácie (nahráva kapela raz týždenne z PC)
- `strategy/videa-log.csv` – 1 riadok = 1 zverejnené video; kľúč `video_id`, háčik `hook_id` (= lyric_ref v hooky.csv), `format` = "zdroj|styl|format".
- `strategy/metriky.csv` – dlhý formát (YouTube API, Instagram API, `metriky-rucne.csv`; predtým Postiz): stiahnute,video_id,platforma,postiz_post_id,metrika,hodnota,sucet_za_obdobie. Join s logom cez video_id.
- Časy úryvkov (cas_od/cas_do) sú v logu, nie v hooky.csv. vaha 0 v hooky.csv = háčik sa nepoužije.
