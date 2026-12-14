# tools/archive_fetch.py
Knižnica surových záberov (Wikimedia Commons, voliteľne Internet Archive). Spúšťať na svojom PC.

    pip install -r requirements.txt
    python tools/archive_fetch.py run --target 80
    # ak skončí hláškou o limite: počkať ~15 min a spustiť ten istý príkaz znova (nadviaže, hotové nesťahuje)
    # pozri footage/archive/sheet-1.jpg; nechcené ID (napr. cm-12345-1) dopíš do footage/archive/rejected.txt a spusti `run` znova

Predvolene len CC0 / Public domain. `--allow-by` pridá CC BY; autori sa zapíšu do `footage/archive/ATTRIBUTION.txt` (uviesť v popise videa).
CC BY-SA/NC/ND sa nikdy nepoužijú. Wikimedia od 2026 obmedzuje klientov bez kontaktu v User-Agent na ~10 dotazov/min (preto doteraz padal na limite). Skript už posiela odkaz na repo; repo je súkromné, takže ak limit pretrváva, nastav `LAVIDE_CONTACT` na verejnú stránku kapely (napr. Instagram). E-mail sa neposiela nikdy, ani keď ho tam niekto zadá (skript ho ignoruje a použije odkaz na repo).
Stiahnuté klipy zaeviduje do katalógu a do hlasovania `python zabery.py sync` (pozri ZABERY.md).
Sťahuje sa po jednom, s pauzou, najprv menšie transkódy (nie originály), rešpektuje Retry-After.
Internet Archive (`--ia prelinger`) je len doplnok (licencie nahráva používateľ, väčšinou 4:3 480p).

# tools/fazy.py
Štart modelu na malej množine ramien (háčik, nika, popis, hashtagy, vizuálny preset, zábery) a postupné rozširovanie.
Beží samo v týždennom behu. Ručne: `python tools/fazy.py stav` (len výpis), `python tools/fazy.py krok`. Popis v `strategy/model-prehlad.md`.

# tools/tiktok_login.py
Jednorazové pripojenie TikTok účtu (Display API, Sandbox aplikácia) pre automatické metriky. Návod v README (Metriky → TikTok automaticky). `--test` vypíše posledné videá s číslami.

# tools/tiktok_schranka.py
Pošle hotové video ako koncept do TikTok schránky (Content Posting API, Upload). Nezverejňuje; zvuk a popis pridáš v appke. Len po kliku v paneli (Na mobil → Do TikTok schránky). Predpoklad: `tiktok_login.py --nahravanie`.
- `historia.py`: história TikTok účtov z Bufferu (len čítanie) -> `strategy/historia-tiktok.csv`, `historia-prehlad.md`; štartovací prah úspechu pre `fazy.py` (váha 5 videí, posledný rok) a základ účtu pre `dosah.py`. Obnoví sa pri každom sťahovaní metrík.
