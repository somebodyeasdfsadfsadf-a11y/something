# Úprava textu na videách (pravidlá z tiktok-captions-pravidla.md)

Pre Claude Code v priečinku `lavide-video`: zapracuj tieto zmeny do existujúceho `lavide.py` a `config.yaml`. Lokálne úpravy, ktoré tam už sú, zachovaj. Referenčný diff voči pôvodnej verzii zo zipu je v `text-layout.patch`. Ak sa nedá aplikovať čisto, sprav zmeny ručne podľa bodov nižšie.

## lavide.py

1. **Nahraď celú funkciu `build_ass(...)`** (podpis ostáva rovnaký) verziou z patchu. Nová funkcia:
   - pridá nad ňu konštantu `EMOJI = re.compile("[\U0001F000-\U0001FAFF☀-➿️‍]")`;
   - má len 2 ASS štýly, oba biele (`&H00FFFFFF`), outline 4, tieň 3, bez farebného zvýraznenia:
     - `Top`: Alignment 8 (hore v strede), MarginV = `render.text.top_y` (330), veľkosť 62;
     - `Verse`: Alignment 2 (dole v strede), MarginV = 1920 − `verse_bottom_y` (1350), teda 570, veľkosť 58;
     - MarginL = 130, MarginR = 190 (rezerva vpravo kvôli tlačidlám TikToku);
   - `on_screen_text` je „veta|verš“. Veta ide hore, od 0 s, malými písmenami, celé video (alebo `top_hold_s` sekúnd), `\fad(0,200)`.
   - Verš (za `|`, „/“ = nový riadok, max 2 riadky) sa zobrazí celý naraz od 0,3 s do konca, `\fad(250,250)`.
   - Ak verš chýba, zobrazia sa spievané riadky z `aligned.json` po 2 riadkoch, každá dvojica naraz s fade. **Žiadne `\k`/`\kf` karaoke.**
   - Z textu sa odstránia emoji. Riadok „{title} · LaVide“ (názov piesne) sa už nepridáva.
   - Štýl variantu riadia kľúče `top: false` (bez vety) a `verse: false` (bez verša).
2. Nič iné netreba meniť. `render_one`, `wrap`, `ass_escape` a `ass_time` ostávajú.

## config.yaml (sekcia `render`)

Odstráň staré `styles` (text-hore / len-text / karaoke) a pridaj:

```yaml
  text:
    top_y: 330             # pásmo 300–600 px
    top_size: 62
    top_hold_s: 0          # 0 = veta celé video
    lowercase_top: true
    verse_bottom_y: 1350   # pásmo 1000–1350 px, pod tým nič
    verse_size: 58
    verse_start_s: 0.3
    verse_fade_ms: 250
    margin_left: 130
    margin_right: 190
    chars_per_line: 30
  styles:
    - name: veta-vers
    - name: len-veta
      verse: false
    - name: len-vers
      top: false
      dim: 0.35
```

## Kontrola

1. `python lavide.py render spaky -n 3` a pozri MP4 v `output/spaky/`: veta hore, verš v strede dole, biele písmo, žiadne karaoke.
2. Pixely bezpečnej zóny sú neoficiálne. Jedno video nahraj na TikTok ako **súkromné** a pozri v appke, či text nezakrýva popis ani tlačidlá. Ak áno, posuň `top_y`, `verse_bottom_y` alebo `margin_right` v `config.yaml`.


## Pravidlo publikovania (2026-12-16, výskum: strategy/tiktok-detekcia-spamu.md)
Publikuje sa len natívne v aplikácii TikTok / TikTok Studio alebo cez schválený plánovač (Buffer). Žiadne neoficiálne
boty, emulátory ani automatizácia prihlásenia (TikTok trestá "unauthorized automation"). Texty sa nesmú opakovať medzi
účtami (`python bezpecnost.py kontrola` hlási duplicity). Nikdy nevytvárať nový účet po bane.
