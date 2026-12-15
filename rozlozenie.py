"""Rozloženie textu pre vybrané štýly videí (styly/*.yaml): A Denník, B Verš (C Príbeh len na ukážky).

lavide.build_ass sem odovzdá prácu, keď má štýl v config.yaml kľúč `layout` (dennik / vers / pribeh).
Parametre textu (veľkosti, polohy, časy) sa berú zo styly/<name>.yaml -> text, inak predvolené hodnoty nižšie.
"""
from __future__ import annotations

import hashlib
import re
from pathlib import Path

import yaml

from pohyb import safe_y, typo_for

ROOT = Path(__file__).resolve().parent
H = 1920
EMOJI = re.compile("[\U0001F000-\U0001FAFF☀-➿️‍]")

DNI_TYZDEN = ["pondelok", "utorok", "streda", "štvrtok", "piatok"]
# slot z captions.csv -> (dni, hodiny) pre časovú pečiatku v štýle Denník
SLOT_CAS = {
    "weekday_late": (DNI_TYZDEN, [22, 23, 23, 0]),
    "weekday_midday": (DNI_TYZDEN, [12, 13, 14]),
    "weekend_midday": (["sobota", "nedeľa"], [9, 10, 11]),
    "weekend_late": (["piatok", "sobota"], [23, 0, 1]),
}
NIKA_DEN = {"piatok_vecer": "piatok", "rano_po": "sobota", "silvester": "31. 12."}


def _t(t: float) -> str:
    t = max(0.0, t)
    h, rem = divmod(t, 3600)
    m, s = divmod(rem, 60)
    return f"{int(h)}:{int(m):02d}:{s:05.2f}"


def _esc(t: str) -> str:
    t = t.replace("\\", "").replace("{", "(").replace("}", ")")
    return re.sub(r"\s+", " ", EMOJI.sub("", t)).strip()


def _wrap(text: str, width: int) -> list[str]:
    out = []
    for part in [x.strip() for x in text.split("/") if x.strip()]:
        cur = ""
        for w in part.split():
            if len(cur) + len(w) + 1 > width and cur:
                out.append(cur)
                cur = w
            else:
                cur = f"{cur} {w}".strip()
        if cur:
            out.append(cur)
    return out


def params(name: str) -> dict:
    """text: blok zo styly/<name>.yaml (napr. styly/A-dennik.yaml)."""
    f = ROOT / "styly" / f"{name}.yaml"
    if f.exists():
        return (yaml.safe_load(f.read_text(encoding="utf-8")) or {}).get("text", {}) or {}
    return {}


def _head(styles: list[str]) -> str:
    return ("[Script Info]\nScriptType: v4.00+\nPlayResX: 1080\nPlayResY: 1920\nWrapStyle: 2\nScaledBorderAndShadow: yes\n\n"
            "[V4+ Styles]\nFormat: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, "
            "Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
            + "\n".join(styles) + "\n\n[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n")


def _style(name, font, size, bold, outline, shadow, align, ml, mr, mv, primary="&H00FFFFFF", back="&H96000000"):
    return (f"Style: {name},{font},{size},{primary},{primary},&H00000000,{back},{-1 if bold else 0},0,0,0,100,100,0,0,1,"
            f"{outline},{shadow},{align},{ml},{mr},{mv},1")


def stamp_for(v: dict) -> str:
    """Pečiatka ako v appke Poznámky ("piatok, 23:48"): deň a hodina podľa niky/slotu, minúty podľa videa (stabilné)."""
    row = v.get("caption_row") or {}
    if (row.get("stamp") or "").strip():
        return row["stamp"].strip()
    h = int(hashlib.sha1(str(v.get("video_id", "")).encode()).hexdigest(), 16)
    dni, hod = SLOT_CAS.get((row.get("slot") or "").strip(), SLOT_CAS["weekday_late"])
    den = NIKA_DEN.get((row.get("niche") or "").strip()) or dni[h % len(dni)]
    if den == "sobota" and (row.get("niche") or "").strip() == "rano_po":
        hod = [9, 10, 11]
    return f"{den}, {hod[(h // 7) % len(hod)]}:{(h // 101) % 60:02d}"


def sung_lines(al: dict, v: dict, k: int = 2) -> str:
    """Prvé k spievané riadky v úryvku (keď captions.csv nemá verš)."""
    seen = []
    for w in al.get("words", []):
        if w["end"] > v["start"] and w["start"] < v["end"] and w["line"] not in seen:
            seen.append(w["line"])
    return " / ".join(al["lines"][i] for i in seen[:k]) if seen else (v.get("uryvok_text") or "")


def forma_for(v: dict, tx: dict) -> str:
    """Forma textu v štýle A podľa stĺpca format v captions.csv: pov -> "pov: ...", lyric_overlay/mood -> citát verša,
    inak obyčajná veta. Zoznam povolených foriem: styly/A-dennik.yaml -> text.formy."""
    row = v.get("caption_row") or {}
    f = (row.get("forma") or "").strip() or {"pov": "pov", "lyric_overlay": "citat", "mood": "citat"}.get(
        (row.get("format") or "").strip(), "veta")
    formy = tx.get("formy", ["veta", "pov", "citat"])
    return f if f in formy else (formy[0] if formy else "veta")


def a_text(top: str, verse: str, forma: str) -> str:
    """Text pre štýl A v danej forme."""
    first = verse.split("/")[0].strip() if verse else ""
    if forma == "citat" and first:
        lines = [x.strip() for x in verse.split("/") if x.strip()][:2]
        return "„" + " / ".join(lines).rstrip(".,") + "“"
    t = top or first
    if forma == "pov" and t and not t.lower().startswith("pov"):
        return f"pov: {t}"
    return t


def dennik(top: str, stamp: str, dur: float, font: str, tx: dict) -> str:
    """A: jedna veta / POV / citát v 1. osobe, vľavo hore, tenké písmo, od prvej snímky. Bez verša.
    Čas ako v Poznámkach ("piatok, 23:48") je voliteľný: text.stamp: true v styly/A-dennik.yaml."""
    x, y = tx.get("x", 110), tx.get("y", 360)
    font = tx.get("font", font)
    size = tx.get("size", 58)
    lines = _wrap(_esc(top).lower(), tx.get("chars_per_line", 26)) if top else []
    y = safe_y(y, len(lines) + (1 if tx.get("stamp", False) else 0), size)  # mimo spodných ~300 px (UI TikToku)
    center = tx.get("align") == "center"
    ss = tx.get("stamp_size", 38)
    stamp = stamp if tx.get("stamp", False) else ""
    st = [_style("Stamp", font, ss, False, 2, 1, 8 if center else 7, x, 190 if not center else x, y, primary=f"&H{tx.get('stamp_alpha', '60')}E6E6E6"),
          _style("Note", font, size, tx.get("bold", False), tx.get("outline", 3), 2, 8 if center else 7, x, 190 if not center else x,
                 y + (int(ss * 1.5) if stamp else 0))]
    t0, ev = _t(tx.get("appear_s", 0.0)), []
    if stamp:
        ev.append(f"Dialogue: 1,{t0},{_t(dur)},Stamp,,0,0,0,,{_esc(stamp)}")
    if top:
        ev.append(f"Dialogue: 2,{t0},{_t(dur)},Note,,0,0,0,," + r"\N".join(lines))
    return _head(st) + "\n".join(ev) + "\n"


def vers(verse: str, dur: float, font: str, tx: dict) -> str:
    """B: len verš v strede, riadky sa pomaly objavia po sebe a ostanú. Bez obrysu, mäkký tieň."""
    size = tx.get("size", 60)
    lines = _wrap(_esc(verse), tx.get("chars_per_line", 28))[:4]
    lh = int(size * 1.45)
    top = tx.get("y_center", 900) - lh * len(lines) // 2
    fade, ev = int(tx.get("fade_ms", 900)), []
    for i, line in enumerate(lines):
        t = min(tx.get("first_s", 1.0) + i * tx.get("next_s", 2.2), max(0.0, dur - 1.5))
        ev.append(f"Dialogue: 1,{_t(t)},{_t(dur)},Calm,,0,0,0,,{{\\an8\\pos(540,{top + i * lh})\\fad({fade},400)}}{line}")
    st = [_style("Calm", font, size, tx.get("bold", False), 0, 3, 8, 130, 190, 0, back="&H64000000")]
    return _head(st) + "\n".join(ev) + "\n"


def pribeh(kroky: list[str], verse: str, dur: float, font: str, tx: dict) -> str:
    """C: 2 vety príbehu hore (vymenia sa), potom verš dole. (Nevybrané, len na ukážky.)"""
    beats = tx.get("beat_s", [0.0, 3.2, 6.6])
    chars, fade = tx.get("chars_per_line", 26), int(tx.get("fade_ms", 220))
    st = [_style("Story", font, tx.get("size", 62), tx.get("bold", True), 4, 3, 8, 130, 190, tx.get("top_y", 360)),
          _style("Verse", font, tx.get("verse_size", 52), False, 3, 2, 2, 130, 190, H - tx.get("verse_bottom_y", 1350))]
    kroky, ev = [k for k in kroky if k.strip()], []
    for i, k in enumerate(kroky):
        t0 = beats[min(i, len(beats) - 1)]
        t1 = beats[i + 1] if i + 1 < len(kroky) and i + 1 < len(beats) else dur
        ev.append(f"Dialogue: 2,{_t(t0)},{_t(t1)},Story,,0,0,0,,{{\\fad({0 if i == 0 else fade},{fade})}}"
                  + r"\N".join(_wrap(_esc(k).lower(), chars)))
    if verse:
        tv = beats[min(len(kroky), len(beats) - 1)]
        ev.append(f"Dialogue: 1,{_t(tv)},{_t(dur)},Verse,,0,0,0,,{{\\fad(400,300)}}" + r"\N".join(_wrap(_esc(verse), chars + 4)))
    return _head(st) + "\n".join(ev) + "\n"


def build(al: dict, v: dict, overlay: str, cfg: dict, style: dict) -> str | None:
    """ASS pre štýl s `layout`; None = štýl nemá layout, použije sa pôvodné rozloženie v lavide.py."""
    layout = style.get("layout")
    if layout not in {"dennik", "vers", "pribeh"}:
        return None
    font = cfg.get("render", {}).get("font", "Inter")
    tx = {**params(style.get("name", "")), **typo_for(cfg, ((v.get("caption_row") or {}).get("niche") or "").strip())}
    dur = v["end"] - v["start"]
    steps = [x.strip() for x in (overlay or "").split("|")]
    top = steps[0] if steps else ""
    verse = steps[1] if len(steps) > 1 else ""
    if layout == "dennik":
        return dennik(a_text(top, verse, forma_for(v, tx)), stamp_for(v), dur, font, tx)
    if layout == "vers":
        return vers(verse or sung_lines(al, v), dur, font, tx)
    return pribeh([top], verse or sung_lines(al, v), dur, font, tx)
