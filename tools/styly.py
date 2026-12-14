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
import subprocess
import sys
import tempfile
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import lavide  # noqa: E402  (zdieľaný render: zábery, vzhľad "phone", kódovanie)

import rozlozenie  # noqa: E402  (rovnaké rozloženie textu ako v týždennej dávke)

STYLY = ROOT / "styly"


def ass_for(letter: str, s: dict, u: dict, dur: float, font: str) -> str:
    tx = s.get("text", {})
    if letter == "A":
        return rozlozenie.dennik(u.get("text", ""), u.get("stamp", ""), dur, font, tx)
    if letter == "B":
        return rozlozenie.vers(u.get("vers", ""), dur, font, tx)
    return rozlozenie.pribeh(u.get("kroky", []), u.get("vers", ""), dur, font, tx)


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
                ass_text = ass_for(letter, s, u, dur, font)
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
