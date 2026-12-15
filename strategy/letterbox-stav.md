# Letterbox + filtre kamery z 2000s: stav (2026-12-15)

**Fáza 1 je zapnutá** (`config.yaml` -> `render.letterbox.enabled: true`, vypnutie = `false`).

- Zdroj sa ukáže celý v čiernom 1080x1920, bez orezu, zväčšenie max 2x (archívny 640x480 = 1,7x). Obraz je mierne nad stredom, text ostáva v pruhoch.
- Filter kamery podľa účtu, v plnom rozlíšení, zrno max 9: `tt-vnutro` handycam (teplé vyblednuté, vinetácia), `tt-noc` vhs (jemný posun farieb, pruhy), `tt-hudba` kompakt (živšie, doostrené). Vymyslený dátum v rohu, ostrý, mimo spodných 300 px.
- Pred renderom sa klip preskočí, ak má výšku pod 480 px, zväčšenie nad 2x, jas pod 35 alebo ostrosť pod 1,2. Výsledok je v `output/.kvalita-klipov.json`.
- Výstup H.264 1080x1920, CRF 18, max 12 Mb/s, AAC 192 kb/s.
- Bez zmeny: obrázky (statický vizuál) majú pôvodný Ken Burns, farebné palety a nové koncepty zatiaľ nie, orez na výšku sa vráti vypnutím.

**Čo je odhad:** prahy kvality (TikTok číselný prah nezverejňuje). Po prvom spustení treba pozrieť, koľko klipov sa preskočí (riadky „klip ... preskočený" v konzole); ak je pool príliš malý, `min_sharp` (1,2) a `min_bright` (35) v configu znížiť.
**Nie je zavedené:** chvenie handycamu (pri letterboxe by bolo zbytočné riziko), vlastný filter pre obrázky.
