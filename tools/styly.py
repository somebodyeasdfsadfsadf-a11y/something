#!/usr/bin/env python3
"""Ukážky troch štýlov videí (A Denník, B Verš, C Príbeh) na výber. Nemení lavide.py ani config.yaml.

  python tools/styly.py ukazky                 # po 1 videu na štýl -> output/styly/<A|B|C>-*.mp4
  python tools/styly.py ukazky --vsetky        # všetky ukážky zo styly/*.yaml
  python tools/styly.py ukazky --styl B        # len jeden štýl
  python tools/styly.py ukazky --zabery D:\\klipy # zábery z iného priečinka

Štýly sú v styly/A-dennik.yaml, styly/B-vers.yaml, styly/C-pribeh.yaml (vzhľad, rozloženie textu, ukážkové texty a popisy).
Videá sú BEZ ZVUKU: zvuk piesne sa pridáva až v TikToku (oficiálny zvuk LaVide).
Nezapisuje do strategy/videa-log.csv ani do batches.csv.
"""
from __future__ import annotations

import argparse
import re
import subprocess
import sys
import tempfile
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import lavide  # noqa: E402  (zdieľaný render: zábery, vzhľad "phone", kódovanie)

STYLY = ROOT / "styly"
W, H = 1080, 1920


def esc(t: str) -> str:
    return re.sub(r"\s+", " ", lavide.EMOJI.sub("", lavide.ass_escape(t))).strip()


def head(styles: list[str]) -> str:
    return ("[Script Info]\nScriptType: v4.00+\nPlayResX: 1080\nPlayResY: 1920\nWrapStyle: 2\nScaledBorderAndShadow: yes\n\n"
            "[V4+ Styles]\nFormat: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, "
            "Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
            + "\n".join(styles) + "\n\n[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n")


def style_line(name, font, size, bold, outline, shadow, align, ml, mr, mv, primary="&H00FFFFFF", back="&H96000000"):
    return (f"Style: {name},{font},{size},{primary},{primary},&H00000000,{back},{-1 if bold else 0},0,0,0,100,100,0,0,1,"
            f"{outline},{shadow},{align},{ml},{mr},{mv},1")


def ass_dennik(s: dict, u: dict, dur: float, font: str) -> str:
    """A: malý čas/deň + jedna veta, vľavo hore, tenké písmo, od prvej snímky."""
    tx = s["text"]
    x, y = tx.get("x", 110), tx.get("y", 360)
    a = tx.get("stamp_alpha", "60")
    st = [style_line("Stamp", font, tx.get("stamp_size", 38), False, 2, 1, 7, x, 190, y, primary=f"&H{a}E6E6E6"),
          style_line("Note", font, tx.get("size", 58), tx.get("bold", False), 3, 2, 7, x, 190, y + int(tx.get("stamp_size", 38) * 1.5))]
    t0 = lavide.ass_time(tx.get("appear_s", 0.0))
    ev = []
    if u.get("stamp"):
        ev.append(f"Dialogue: 1,{t0},{lavide.ass_time(dur)},Stamp,,0,0,0,,{esc(u['stamp'])}")
    ev.append(f"Dialogue: 2,{t0},{lavide.ass_time(dur)},Note,,0,0,0,,"
              f"{lavide.wrap(esc(u['text']).lower(), tx.get('chars_per_line', 26))}")
    return head(st) + "\n".join(ev) + "\n"


def ass_vers(s: dict, u: dict, dur: float, font: str) -> str:
    """B: len verš v strede, riadky sa pomaly objavujú po sebe a ostanú. Bez obrysu, mäkký tieň."""
    tx = s["text"]
    size, chars = tx.get("size", 54), tx.get("chars_per_line", 28)
    lines = []
    for part in [p.strip() for p in u["vers"].split("/") if p.strip()]:
        lines += lavide.wrap(esc(part), chars).split(r"\N")
    lh = int(size * 1.45)
    top = tx.get("y_center", 900) - lh * len(lines) // 2
    st = [style_line("Calm", font, size, tx.get("bold", False), 0, 3, 8, 130, 190, 0, back="&H64000000")]
    fade = int(tx.get("fade_ms", 900))
    ev = []
    for i, line in enumerate(lines):
        t = tx.get("first_s", 1.0) + i * tx.get("next_s", 2.2)
        ev.append(f"Dialogue: 1,{lavide.ass_time(t)},{lavide.ass_time(dur)},Calm,,0,0,0,,"
                  f"{{\\an8\\pos(540,{top + i * lh})\\fad({fade},400)}}{line}")
    return head(st) + "\n".join(ev) + "\n"


def ass_pribeh(s: dict, u: dict, dur: float, font: str) -> str:
    """C: 2 vety príbehu hore (vymenia sa), potom verš dole, ktorý to uzavrie."""
    tx = s["text"]
    beats = tx.get("beat_s", [0.0, 3.2, 6.6])
    chars, fade = tx.get("chars_per_line", 26), int(tx.get("fade_ms", 220))
    st = [style_line("Story", font, tx.get("size", 62), tx.get("bold", True), 4, 3, 8, 130, 190, tx.get("top_y", 360)),
          style_line("Verse", font, tx.get("verse_size", 52), False, 3, 2, 2, 130, 190, H - tx.get("verse_bottom_y", 1350))]
    ev = []
    kroky = [k for k in u.get("kroky", []) if k.strip()]
    for i, k in enumerate(kroky):
        t0 = beats[i] if i < len(beats) else beats[-1]
        t1 = beats[i + 1] if i + 1 < len(kroky) and i + 1 < len(beats) else dur
        ev.append(f"Dialogue: 2,{lavide.ass_time(t0)},{lavide.ass_time(t1)},Story,,0,0,0,,"
                  f"{{\\fad({0 if i == 0 else fade},{fade})}}{lavide.wrap(esc(k).lower(), chars)}")
    if u.get("vers"):
        tv = beats[len(kroky)] if len(kroky) < len(beats) else beats[-1]
        verse = r"\N".join(lavide.wrap(esc(x), chars + 4) for x in u["vers"].split("/") if x.strip())
        ev.append(f"Dialogue: 1,{lavide.ass_time(tv)},{lavide.ass_time(dur)},Verse,,0,0,0,,{{\\fad(400,300)}}{verse}")
    return head(st) + "\n".join(ev) + "\n"


BUILDERS = {"A": ass_dennik, "B": ass_vers, "C": ass_pribeh}


def load_styles(only: str | None) -> list[tuple[str, Path, dict]]:
    out = []
    for f in sorted(STYLY.glob("[A-Z]-*.yaml")):
        letter = f.name[0]
        if only and letter != only.upper():
            continue
        out.append((letter, f, yaml.safe_load(f.read_text(encoding="utf-8"))))
    if not out:
        sys.exit("V styly/ nie je žiadny štýl" + (f" {only}" if only else ""))
    return out


def find_clips(dirs: list[Path]) -> list[Path]:
    out = []
    for d in dirs:
        if d.exists():
            out += [f for f in sorted(d.rglob("*")) if f.suffix.lower() in lavide.VIDEO_EXT | lavide.IMAGE_EXT
                    and "output" not in f.parts]
    return out


def cmd_ukazky(args) -> None:
    cfg = lavide.load_config(Path(args.config))
    zdir = [Path(args.zabery)] if args.zabery else [lavide.p(cfg, "footage")]
    clips = find_clips(zdir)
    if not clips:
        sys.exit(f"Nie je žiadny záber v {zdir[0]}. Spusti tools/archive_fetch.py alebo daj videá do footage/vlastne.")
    out_dir = lavide.p(cfg, "output") / "styly"
    out_dir.mkdir(parents=True, exist_ok=True)
    font = cfg.get("render", {}).get("font", "Inter")
    dur = float(args.dlzka)
    with tempfile.TemporaryDirectory() as tmp:
        silent = Path(tmp) / "ticho.wav"  # render_one potrebuje audio vstup; výsledok sa aj tak uloží bez zvuku
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo",
                        "-t", f"{dur + 1:.1f}", str(silent)], check=True)
        n = 0
        for letter, f, s in load_styles(args.styl):
            ukazky = s.get("ukazky", []) if args.vsetky else s.get("ukazky", [])[:1]
            for i, u in enumerate(ukazky, 1):
                named = [c for c in clips if u.get("zaber") and c.name == u["zaber"]]
                clip = named[0] if named else clips[(n + i) % len(clips)]
                ass_text = BUILDERS[letter](s, u, dur, font)
                v = {"start": 0.0, "end": dur, "title": "", "overlay": "", "clip": str(clip), "zdroj": "",
                     "video_id": f"{letter}{i}-{clip.stem}",
                     "style": {"name": f.stem, "look": s.get("look", ""), "dim": s.get("dim", 0.25),
                               "saturation": s.get("saturation", 1.0)}}
                lavide.build_ass = lambda *a, _t=ass_text, **k: _t  # rozloženie textu podľa štýlu (len v tomto behu)
                tmp_out = Path(tmp) / f"{letter}{i}.mp4"
                final = out_dir / f"{f.stem}-{i}.mp4"
                lavide.render_one(cfg, {"words": [], "lines": []}, v, silent, tmp_out, preview=args.nahlad)
                subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(tmp_out), "-map", "0:v", "-c", "copy",
                                "-an", "-movflags", "+faststart", str(final)], check=True)
                print(f"  {letter} {s.get('nazov', f.stem)} #{i}: {final.name}  (záber {clip.name})")
                print(f"      popis: {u.get('popis', '')}  {u.get('hashtagy', '')}")
            n += 1
    print(f"-> {out_dir}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", default=str(ROOT / "config.yaml"))
    sub = ap.add_subparsers(dest="cmd", required=True)
    u = sub.add_parser("ukazky", help="vyrobí ukážkové videá štýlov")
    u.add_argument("--styl", help="A, B alebo C (predvolene všetky)")
    u.add_argument("--vsetky", action="store_true", help="všetky ukážky, nie len prvú")
    u.add_argument("--zabery", help="priečinok so zábermi (predvolene footage/)")
    u.add_argument("--dlzka", default=11, type=float, help="dĺžka v sekundách (7–15 s)")
    u.add_argument("--nahlad", action="store_true", help="540x960, rýchlo")
    args = ap.parse_args()
    lavide.load_env(ROOT / ".env")
    if args.cmd == "ukazky":
        cmd_ukazky(args)


if __name__ == "__main__":
    main()
