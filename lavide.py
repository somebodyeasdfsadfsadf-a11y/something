#!/usr/bin/env python3
"""LaVide release pipeline: lyric alignment -> hook cuts -> 9:16 variants -> publish folder (or Postiz) -> metrics.

Subcommands (all read config.yaml):
  align    <song>   Whisper word timestamps aligned to the known lyrics (or a .lrc file)
  hooks    <song>   resolve hook time ranges (strategy/hooky.csv, else auto from the chorus)
  render   <song>   render N distinct 9:16 variants (hook x clip x on-screen text)
  publish  <song>   publish.mode manual: folder with MP4 + captions to post from the phone (free);
                    publish.mode postiz: upload to Postiz drafts. Appends to videa-log.csv
  metrics           manual: YouTube Data API + Instagram API + TikTok Display API + strategy/metriky-rucne.csv (zvyšok);
                    postiz: Postiz analytics. Writes strategy/metriky.csv
  stock    <song>   download portrait stock clips (Pexels/Pixabay official APIs) for faceless variants
  release  <song>   align + hooks + render + publish in one go

Compliance by design: one real account per platform, posting by hand in the official apps or via official APIs,
no likes/follows/comments/DMs, every variant differs in clip, hook or text.
"""
from __future__ import annotations

try:   # Windows: podprocesy bez cmd okien (bezokien.py); inde nerobí nič
    import bezokien
    bezokien.aplikuj()
except Exception:  # noqa: BLE001
    pass

import argparse
import csv
import datetime as dt
import difflib
import hashlib
import json
import math
import os
import random
import re
import subprocess
import sys
import time
import unicodedata
from pathlib import Path

import pipeline_runs
from zoneinfo import ZoneInfo

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
import pohyb  # noqa: E402  pulz na dobe, prechody, Ken Burns, úvodný záber
import bezpecnost  # noqa: E402  PR-bezpečnosť obsahu (bezpecnost.yaml)
import kamera  # noqa: E402  letterbox + filter kamery z 2000s + kontrola kvality klipu

ROOT = Path(__file__).resolve().parent
VIDEO_EXT = {".mp4", ".mov", ".m4v", ".webm", ".mkv"}
IMAGE_EXT = {".jpg", ".jpeg", ".png", ".webp"}

# --------------------------------------------------------------------------- utils


def load_env(path: Path) -> None:
    """Minimal .env reader (KEY=value lines); real environment variables win."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def ff_path(f) -> str:
    """Path usable inside an FFmpeg filter string (Windows drive letters need escaping)."""
    return Path(f).resolve().as_posix().replace(":", "\\:").replace("'", "\\'")


def load_config(path: Path) -> dict:
    with open(path, encoding="utf-8") as f:
        cfg = yaml.safe_load(f)
    cfg["_dir"] = path.resolve().parent
    return cfg


def p(cfg: dict, key: str) -> Path:
    """Resolve a path from config relative to the config file."""
    v = Path(os.path.expandvars(cfg["paths"][key]))
    return v if v.is_absolute() else (cfg["_dir"] / v).resolve()


def norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", s.lower())
    s = "".join(c for c in s if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9 ]+", "", s).strip()


def song_dir(cfg: dict, song: str) -> Path:
    d = p(cfg, "songs") / song
    if not d.exists():
        sys.exit(f"Chýba priečinok piesne: {d}")
    return d


def song_meta(cfg: dict, song: str) -> dict:
    meta = {"title": song, "slug": song}
    f = song_dir(cfg, song) / "song.yaml"
    if f.exists():
        meta.update(yaml.safe_load(f.read_text(encoding="utf-8")) or {})
    return meta


def find_audio(d: Path) -> Path:
    for name in ("audio.wav", "audio.mp3", "audio.flac", "audio.m4a"):
        if (d / name).exists():
            return d / name
    cands = [f for f in d.iterdir() if f.suffix.lower() in {".wav", ".mp3", ".flac", ".m4a"}]
    if not cands:
        sys.exit(f"V {d} chýba audio (audio.wav)")
    return cands[0]


def run(cmd: list[str]) -> None:
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        sys.stderr.write(r.stderr[-3000:])
        raise SystemExit(f"Príkaz zlyhal: {' '.join(cmd[:4])} ...")


def probe_duration(f: Path) -> float:
    r = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(f)],
        capture_output=True, text=True,
    )
    try:
        return float(r.stdout.strip())
    except ValueError:
        return 0.0


def read_lyrics(d: Path) -> list[str]:
    """Lyric lines, without chord lines, section labels or empty lines."""
    f = d / "lyrics.txt"
    if not f.exists():
        sys.exit(f"Chýba {f}")
    chord = re.compile(r"^[A-H][#b]?(m|maj|min|sus|dim|aug|add)?\d*(sus\d*)?(/[A-H][#b]?\w*)?$")
    lines = []
    for raw in f.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.endswith(":") or re.match(r"^(téma|tema|citát|citat|text|hudba|pozn[aá]mka)\s*:", line.lower()):
            continue
        if len(line.split()) <= 4 and re.match(r"^(intro|sloha|strofa|refr[eé]n|predrefr[eé]n|pre-?chorus|post.?chorus|chorus|verse|bridge|most|outro|medzihra|hook|druh[yý] kr[aá]t)\b", line.lower()):
            continue
        toks = [t for t in re.split(r"[\s,\-]+", line) if t]
        if toks and all(chord.match(t) or re.fullmatch(r"\d+x", t) for t in toks):
            continue
        toks2 = [t for t in toks if not re.fullmatch(r"\d+x", t)]
        if toks2 and all(chord.match(t) for t in toks2):
            continue
        lines.append(line)
    return lines


# --------------------------------------------------------------------------- align


def whisper_words(audio: Path, lyrics: list[str], cfg: dict) -> list[dict]:
    from faster_whisper import WhisperModel  # heavy import only when needed

    wc = cfg.get("whisper", {})
    prompt = " ".join(lyrics)[:800]
    # Dekódovanie cez ffmpeg (16 kHz mono float32) – nezávisí od verzie PyAV
    import numpy as np
    raw = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-i", str(audio), "-f", "f32le",
                          "-ac", "1", "-ar", "16000", "-"], capture_output=True, check=True).stdout
    samples = np.frombuffer(raw, dtype=np.float32)

    def run(device: str) -> list[dict]:
        model = WhisperModel(wc.get("model", "large-v3"), device=device,
                             compute_type=wc.get("compute_type", "int8"))
        segs, _ = model.transcribe(samples, language=wc.get("language", "sk"), word_timestamps=True,
                                   initial_prompt=prompt, vad_filter=False, condition_on_previous_text=False)
        out = []
        for s in segs:
            for w in s.words or []:
                out.append({"w": w.word.strip(), "start": float(w.start), "end": float(w.end)})
        return out

    device = wc.get("device", "auto")
    try:
        return run(device)
    except RuntimeError as e:
        # "auto" zvolí GPU, aj keď chýbajú knižnice CUDA (cublas/cudnn) – skúsime CPU
        if device == "cpu" or not re.search(r"cuda|cublas|cudnn", str(e), re.I):
            raise
        print(f"  GPU nedostupné ({e}); prepínam Whisper na CPU ...")
        return run("cpu")


def lrc_words(lrc: Path, lyrics: list[str], duration: float) -> list[dict]:
    """Line-level .lrc timing; words spread evenly inside each line."""
    stamps = []
    for raw in lrc.read_text(encoding="utf-8").splitlines():
        for m in re.finditer(r"\[(\d+):(\d+(?:\.\d+)?)\]", raw):
            text = re.sub(r"\[[^\]]*\]", "", raw).strip()
            if text:
                stamps.append((int(m.group(1)) * 60 + float(m.group(2)), text))
    stamps.sort()
    out = []
    for i, (t, text) in enumerate(stamps):
        nxt = stamps[i + 1][0] if i + 1 < len(stamps) else min(t + 6, duration)
        words = text.split()
        span = max(0.3, (nxt - t) * 0.92)
        for j, w in enumerate(words):
            out.append({"w": w, "start": t + span * j / len(words), "end": t + span * (j + 1) / len(words)})
    return out


def align_to_lyrics(heard: list[dict], lyrics: list[str]) -> list[dict]:
    """Map the known lyric words onto heard word timestamps; interpolate the gaps."""
    ref = [(li, w) for li, line in enumerate(lyrics) for w in line.split()]
    a = [norm(w) for _, w in ref]
    b = [norm(h["w"]) for h in heard]
    times: list[tuple[float, float] | None] = [None] * len(ref)
    sm = difflib.SequenceMatcher(a=a, b=b, autojunk=False)
    for blk in sm.get_matching_blocks():
        for k in range(blk.size):
            h = heard[blk.b + k]
            times[blk.a + k] = (h["start"], h["end"])
    # fuzzy second pass inside unmatched windows
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "replace":
            for i in range(i1, i2):
                best, score = None, 0.0
                for j in range(j1, j2):
                    r = difflib.SequenceMatcher(a=a[i], b=b[j]).ratio()
                    if r > score:
                        best, score = j, r
                if best is not None and score >= 0.6:
                    times[i] = (heard[best]["start"], heard[best]["end"])
    known = [i for i, t in enumerate(times) if t]
    if not known:
        raise SystemExit("Zarovnanie zlyhalo: žiadne slovo z textu sa nenašlo v nahrávke.")
    for i in range(len(times)):
        if times[i]:
            continue
        prev = max((k for k in known if k < i), default=None)
        nxt = min((k for k in known if k > i), default=None)
        if prev is None:
            t = times[nxt][0] - 0.3 * (nxt - i)
        elif nxt is None:
            t = times[prev][1] + 0.3 * (i - prev)
        else:
            frac = (i - prev) / (nxt - prev)
            t = times[prev][1] + frac * (times[nxt][0] - times[prev][1])
        times[i] = (max(0.0, t), max(0.0, t) + 0.25)
    # monotonic clean-up
    out, last = [], 0.0
    for (li, w), (s, e) in zip(ref, times):
        s = max(s, last)
        e = max(e, s + 0.08)
        out.append({"line": li, "w": w, "start": round(s, 3), "end": round(e, 3)})
        last = s
    matched = len(known) / len(ref)
    print(f"  zarovnaných slov: {len(known)}/{len(ref)} ({matched:.0%})")
    return out


def cmd_align(cfg: dict, song: str) -> Path:
    d = song_dir(cfg, song)
    lyrics = read_lyrics(d)
    audio = find_audio(d)
    lrc = d / "lyrics.lrc"
    if lrc.exists():
        print("  používam lyrics.lrc (bez Whisperu)")
        heard = lrc_words(lrc, lyrics, probe_duration(audio))
    else:
        print("  Whisper prepisuje nahrávku ...")
        heard = whisper_words(audio, lyrics, cfg)
    words = align_to_lyrics(heard, lyrics)
    out = d / "build" / "aligned.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"lines": lyrics, "words": words}, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"  -> {out}")
    return out


def ensure_aligned(cfg: dict, song: str, force: bool = False) -> None:
    d = song_dir(cfg, song)
    al = d / "build" / "aligned.json"
    srcs = [find_audio(d), d / "lyrics.txt", d / "lyrics.lrc"]
    newest = max((x.stat().st_mtime for x in srcs if x.exists()), default=0)
    if not force and al.exists() and al.stat().st_mtime >= newest:
        print("  aligned.json je aktuálny, Whisper preskakujem (--realign vynúti nový)")
        return
    cmd_align(cfg, song)


# --------------------------------------------------------------------------- hooks


def load_aligned(cfg: dict, song: str) -> dict:
    f = song_dir(cfg, song) / "build" / "aligned.json"
    if not f.exists():
        cmd_align(cfg, song)
    return json.loads(f.read_text(encoding="utf-8"))


def find_line(lines: list[str], text: str) -> int | None:
    t = norm(text.split("/")[0])
    best, score = None, 0.0
    for i, line in enumerate(lines):
        n = norm(line)
        r = 1.0 if t and t in n else difflib.SequenceMatcher(a=t, b=n).ratio()
        if r > score:
            best, score = i, r
    return best if score >= 0.55 else None


def cutoff(meta: dict, song_len: float) -> tuple[float, float]:
    """Použiteľná časť piesne zo song.yaml (pouzit_od_s / pouzit_do_s, nastavuje editor rytmu). Bez nich celá pieseň."""
    def num(x):
        try:
            v = float(str(x).replace(",", "."))
            return v if math.isfinite(v) else None
        except (TypeError, ValueError):
            return None
    od, do = num(meta.get("pouzit_od_s")), num(meta.get("pouzit_do_s"))
    od = max(0.0, min(od, song_len)) if od is not None else 0.0
    do = min(song_len, do) if do is not None and do > od else song_len
    return round(od, 3), round(do, 3)


def hook_window(al: dict, line_idx: int, cfg: dict, song_len: float, od: float = 0.0,
                do: float | None = None) -> tuple[float, float] | None:
    """Úsek háčika: od prvého slova riadku (s predstihom) po koniec riadku najbližšie k cieľovej dĺžke.
    S cutoffom (od, do): háčik nesmie začať pred `od` a končí na konci riadku pred `do`; ak sa to nedá
    (začiatok pred cutoffom, alebo by bol kratší ako min_s), vráti None a háčik sa nepoužije."""
    hc = cfg.get("hooks", {})
    pre = hc.get("preroll_s", 0.25)
    target = hc.get("length_s", 13)
    lo, hi = hc.get("min_s", 8), hc.get("max_s", 20)
    do = song_len if do is None else do
    ws = [w for w in al["words"] if w["line"] >= line_idx]
    start = max(0.0, ws[0]["start"] - pre)
    if start < od - 1e-6:
        return None
    # end on a line boundary closest to the target length
    ends = {}
    for w in ws:
        ends[w["line"]] = w["end"]
    kand = [e for e in ends.values() if e <= do + 1e-6]
    if not kand:
        return None
    best = min(kand, key=lambda e: abs((e - start) - target) if lo <= e - start <= hi else 999 + abs(e - start - target))
    end = min(song_len, do, best + 0.6)
    if end - start < lo - 1e-6 and do < song_len:
        return None
    return round(start, 2), round(end, 2)


def load_hooks(cfg: dict, song: str) -> list[dict]:
    """Háčiky z build/hooks.json; keď sa od ich výpočtu zmenil cutoff v song.yaml, prepočítajú sa."""
    d = song_dir(cfg, song)
    hf = d / "build" / "hooks.json"
    if hf.exists():
        try:
            ulozene = json.loads((d / "build" / "hooks-meta.json").read_text(encoding="utf-8")).get("cutoff")
        except (OSError, ValueError):
            ulozene = None
        teraz = list(cutoff(song_meta(cfg, song), probe_duration(find_audio(d))))
        if ulozene == teraz or (ulozene is None and teraz[0] == 0.0 and not song_meta(cfg, song).get("pouzit_do_s")):
            return json.loads(hf.read_text(encoding="utf-8"))
        print(f"  cutoff piesne sa zmenil ({ulozene} -> {teraz}), háčiky prepočítavam")
    return cmd_hooks(cfg, song)


def auto_hooks(al: dict) -> list[dict]:
    """No hooky.csv rows: chorus first line (most repeated), first line, and the last chorus line."""
    counts: dict[str, int] = {}
    for line in al["lines"]:
        counts[norm(line)] = counts.get(norm(line), 0) + 1
    rep = [l for l in al["lines"] if counts[norm(l)] > 1]
    picks = []
    if rep:
        picks.append(rep[0])
        if len(rep) > 3:
            picks.append(rep[3])
    picks.append(al["lines"][0])
    seen, out = set(), []
    for t in picks:
        if norm(t) not in seen:
            seen.add(norm(t))
            out.append({"uryvok_text": t, "format": "", "vaha": 1.0, "text_na_obrazovke": ""})
    return out


def cmd_hooks(cfg: dict, song: str) -> list[dict]:
    d = song_dir(cfg, song)
    meta = song_meta(cfg, song)
    al = load_aligned(cfg, song)
    song_len = probe_duration(find_audio(d))
    od, do = cutoff(meta, song_len)
    if (od, do) != (0.0, round(song_len, 3)):
        print(f"  cutoff piesne: {od:.2f} s až {do:.2f} s (mimo neho sa úryvky neberú)")
    vyradene: list[dict] = []
    rows = []
    hf = p(cfg, "hooks_csv")
    if hf.exists():
        with open(hf, encoding="utf-8-sig") as f:
            for r in csv.DictReader(f):
                if norm(r.get("piesen", "")) in {norm(song), norm(meta["title"])} and (r.get("stav") or "").strip().lower() not in {"vyradeny", "vyradený", "off", "stop"}:
                    rows.append(r)
    if not rows:
        print("  v hooky.csv nie sú háčiky pre túto pieseň, beriem automaticky z refrénu")
        rows = auto_hooks(al)
    rows = [r for r in rows if (r.get("uryvok_text") or "").strip() or (r.get("cas_od") and r.get("cas_do"))]
    cf = p(cfg, "captions_csv") if "captions_csv" in cfg["paths"] else None
    if cf and cf.exists():
        with open(cf, encoding="utf-8-sig") as fh:
            for c in csv.DictReader(fh):
                if norm(c.get("song", "")) not in {norm(song), norm(meta["title"])}:
                    continue
                lyr = caption_lyric(c)
                if lyr and "{LYRIC}" not in lyr and not any(same_lyric(lyr, r.get("uryvok_text", "")) for r in rows):
                    ref = (c.get("lyric_ref") or "").strip()
                    if any((r.get("lyric_ref") or "") == ref for r in rows):
                        ref = f"{ref}-{c.get('hook_id', '')}".strip("-")
                    rows.append({"lyric_ref": ref, "uryvok_text": lyr, "vaha": "1"})
    if not rows:
        print("  háčiky pre túto pieseň ešte nemajú text, beriem automaticky z refrénu")
        rows = auto_hooks(al)
    hooks = []
    for i, r in enumerate(rows):
        try:
            s, e = float(r.get("cas_od") or ""), float(r.get("cas_do") or "")
            if s < od - 1e-6 or e > do + 1e-6:
                dovod = f"úsek {s:.2f}-{e:.2f} s je mimo cutoffu {od:.2f}-{do:.2f} s"
                print(f"  ! {r.get('lyric_ref') or r.get('uryvok_text', '')[:40]}: {dovod}, preskakujem")
                vyradene.append({"hook_id": (r.get("lyric_ref") or "").strip() or f"h{i + 1}", "start": s, "end": e,
                                 "uryvok_text": (r.get("uryvok_text") or "").strip(), "dovod": dovod})
                continue
        except ValueError:
            li = find_line(al["lines"], r["uryvok_text"])
            if li is None:
                print(f"  ! nenašiel som v texte: {r['uryvok_text']!r}, preskakujem")
                continue
            w = hook_window(al, li, cfg, song_len, od, do)
            if w is None:
                bez = hook_window(al, li, cfg, song_len)
                dovod = (f"riadok začína pred cutoffom ({od:.2f} s)" if bez and bez[0] < od
                         else f"po cutoffe ({do:.2f} s) by bol kratší ako minimum")
                print(f"  ! {r['uryvok_text'][:50]!r}: {dovod}, preskakujem")
                vyradene.append({"hook_id": (r.get("lyric_ref") or "").strip() or f"h{i + 1}",
                                 "start": bez[0] if bez else None, "end": bez[1] if bez else None,
                                 "uryvok_text": r["uryvok_text"].strip(), "dovod": dovod})
                continue
            s, e = w
        hooks.append({
            "hook_id": (r.get("lyric_ref") or "").strip() or f"h{i + 1}",
            "uryvok_text": r["uryvok_text"].strip(),
            "start": s, "end": e,
            "format": (r.get("format") or "").strip(),
            "vaha": float(str(r.get("vaha") or 1.0).replace(",", ".")),
            "text_na_obrazovke": (r.get("text_na_obrazovke") or "").strip() or format_overlay(r.get("format") or ""),
        })
        print(f"  {hooks[-1]['hook_id']}: {s:6.2f}-{e:6.2f}s  {r['uryvok_text'][:60]}")
    out = d / "build" / "hooks.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(hooks, ensure_ascii=False, indent=1), encoding="utf-8")
    (d / "build" / "hooks-meta.json").write_text(json.dumps({"cutoff": [od, do], "vyradene": vyradene},
                                                            ensure_ascii=False, indent=1), encoding="utf-8")
    if not hooks and vyradene:
        print(f"  ! všetky háčiky sú mimo cutoffu {od:.2f}-{do:.2f} s; uprav cutoff v editore rytmu")
    return hooks


# --------------------------------------------------------------------------- render


def ass_time(t: float) -> str:
    t = max(0.0, t)
    h, rem = divmod(t, 3600)
    m, s = divmod(rem, 60)
    return f"{int(h)}:{int(m):02d}:{s:05.2f}"


def ass_escape(s: str) -> str:
    return s.replace("\\", "").replace("{", "(").replace("}", ")")


def wrap(text: str, width: int) -> str:
    if "/" in text:  # "/" in captions.csv = explicit new line
        return r"\N".join(wrap(part.strip(), width) for part in text.split("/") if part.strip())
    words = text.split()
    if len(text) <= width or len(words) < 2:
        return text
    # balanced lines (no single orphan word on the last line), like text typed on a phone
    n = -(-len(text) // width)
    if n == 2:  # best split point: short longest line, prefer breaking after a comma or colon
        def score(i):
            a, b = " ".join(words[:i]), " ".join(words[i:])
            return max(len(a), len(b)) - (6 if a[-1] in ",:;—–-" else 0)
        i = min(range(1, len(words)), key=score)
        return " ".join(words[:i]) + r"\N" + " ".join(words[i:])
    target = len(text) / n
    lines, cur = [], ""
    for w in words:
        if cur and len(lines) < n - 1 and len(cur) + 1 + len(w) / 2 > target:
            lines.append(cur)
            cur = w
        else:
            cur = f"{cur} {w}".strip()
    if cur:
        lines.append(cur)
    return r"\N".join(lines)


def format_overlay(fmt: str) -> str:
    """Text na obrazovku zo stĺpca format v hooky.csv, napr. 'text: "označ kamaráta"'."""
    m = re.search(r'text(?:\s+na\s+obrazovke)?\s*:\s*["“„]([^"“”„]+)["”“]', fmt, re.I)
    return m.group(1).strip() if m else ""


EMOJI = re.compile("[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0F\u200D]")


def build_ass(al: dict, hook: dict, overlay: str, title: str, cfg: dict, style: dict) -> str:
    """Text layout from strategy/tiktok-captions-pravidla.md:
    top = one first-person sentence, lowercase, y ~300-600 px, shown from 0 s;
    bottom = one verse (1-2 lines) at once with a fade, band y ~1000-1350 px, ~75 % width;
    white text with outline and shadow, no karaoke, no colour, no emoji, no song title.
    Safe-zone pixels are unofficial: check with one private upload."""
    if style.get("layout"):  # vybrané štýly A Denník / B Verš (styly/*.yaml, rozlozenie.py)
        import rozlozenie
        out = rozlozenie.build(al, hook, overlay, cfg, style)
        if out is not None:
            return out
    rc = cfg.get("render", {})
    tx = rc.get("text", {})
    font = rc.get("font", "Inter")
    W, H = 1080, 1920
    dur = hook["end"] - hook["start"]
    ml, mr = tx.get("margin_left", 130), tx.get("margin_right", 190)  # right edge has TikTok buttons
    top_y = tx.get("top_y", 330)               # top of the sentence block
    verse_bottom = tx.get("verse_bottom_y", 1350)  # bottom of the verse block
    # civil typography: semibold sentence, regular verse, thin outline + soft shadow (no heavy "template" stroke)
    top_font = tx.get("top_font", f"{font} SemiBold")
    verse_font = tx.get("verse_font", font)
    ol, sh = tx.get("outline", 1.6), tx.get("shadow", 1.2)
    head = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {W}
PlayResY: {H}
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Top,{top_font},{tx.get('top_size', 56)},&H00FFFFFF,&H00FFFFFF,&H50000000,&HA0000000,0,0,0,0,100,100,0,0,1,{ol},{sh},8,{ml},{mr},{top_y},1
Style: Verse,{verse_font},{tx.get('verse_size', 50)},&H10FFFFFF,&H10FFFFFF,&H50000000,&HA0000000,0,0,0,0,100,100,0,0,1,{ol},{sh},2,{ml},{mr},{H - verse_bottom},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    chars = tx.get("chars_per_line", 26)

    def clean(t: str) -> str:
        return re.sub(r"\s+", " ", EMOJI.sub("", ass_escape(t))).strip()

    def vclean(t: str) -> str:  # verse in lowercase too, so it reads like a note, not a lyric video
        t = clean(t)
        return t.lower() if tx.get("lowercase_verse", True) else t

    ev = []
    steps = [x.strip() for x in (overlay or "").split("|")]
    top = clean(steps[0]) if steps and steps[0] else ""
    verse = vclean(steps[1]) if len(steps) > 1 and steps[1] else ""
    if top and style.get("top", True):
        if tx.get("lowercase_top", True):
            top = top.lower()
        hold = tx.get("top_hold_s", 0) or dur  # 0 = whole video
        ev.append(f"Dialogue: 2,{ass_time(0)},{ass_time(min(dur, hold))},Top,,0,0,0,,{{\\fad(0,200)}}{wrap(top, chars)}")
    if style.get("verse", True):
        fade = int(tx.get("verse_fade_ms", 250))
        if style.get("karaoke"):
            # jemné karaoke: biely text, slová sa rozsvecujú z ~55 % na 100 % nepriehľadnosti, bez farby a skákania
            a0 = int(tx.get("karaoke_start_alpha", 0x73))  # 0x73 = 55 % nepriehľadnosť
            ramp = int(tx.get("karaoke_ramp_ms", 180))
            by_line = {}
            for w in al["words"]:
                if w["end"] > hook["start"] and w["start"] < hook["end"]:
                    by_line.setdefault(w["line"], []).append(w)
            keys = sorted(by_line)
            for i in range(0, len(keys), 2):
                grp = keys[i:i + 2]
                s0 = max(0.0, by_line[grp[0]][0]["start"] - hook["start"] - 0.15)
                nxt = keys[i + 2] if i + 2 < len(keys) else None
                e0 = dur if nxt is None else max(s0 + 0.5, by_line[nxt][0]["start"] - hook["start"] - 0.15)
                rows = []
                for k in grp:
                    cur, n = [], 0
                    for w in by_line[k]:
                        t = vclean(w["w"])
                        if not t:
                            continue
                        if n + len(t) > chars and cur:
                            rows.append(cur); cur, n = [], 0
                        ms = max(0, int((w["start"] - hook["start"] - s0) * 1000))
                        cur.append(f"{{\\alpha&H{a0:02X}&\\t({ms},{ms + ramp},\\alpha&H00&)}}{t}")
                        n += len(t) + 1
                    if cur:
                        rows.append(cur)
                text = (chr(92) + "N").join(" ".join(r) for r in rows)
                ev.append(f"Dialogue: 1,{ass_time(s0)},{ass_time(min(dur, e0))},Verse,,0,0,0,,{{\\fad({fade},{fade})}}{text}")
        elif verse:
            # the verse from captions.csv ("/" = new line), shown at once
            lines = [x.strip() for x in verse.split("/") if x.strip()][:2]
            ev.append(f"Dialogue: 1,{ass_time(tx.get('verse_start_s', 0.3))},{ass_time(dur)},Verse,,0,0,0,,"
                      f"{{\\fad({fade},{fade})}}{(chr(92) + 'N').join(wrap(l, chars) for l in lines)}")
        else:
            # no verse in captions: the sung lines, one verse (2 lines) at a time, with a fade
            by_line: dict[int, list[dict]] = {}
            for w in al["words"]:
                if w["end"] > hook["start"] and w["start"] < hook["end"]:
                    by_line.setdefault(w["line"], []).append(w)
            keys = sorted(by_line)
            for i in range(0, len(keys), 2):
                grp = keys[i:i + 2]
                s0 = max(0.0, by_line[grp[0]][0]["start"] - hook["start"] - 0.15)
                nxt = keys[i + 2] if i + 2 < len(keys) else None
                e0 = dur if nxt is None else max(s0 + 0.5, by_line[nxt][0]["start"] - hook["start"] - 0.15)
                text = (chr(92) + "N").join(wrap(vclean(al["lines"][k]), chars) for k in grp)
                ev.append(f"Dialogue: 1,{ass_time(s0)},{ass_time(min(dur, e0))},Verse,,0,0,0,,{{\\fad({fade},{fade})}}{text}")
    return head + "\n".join(ev) + "\n"


def clip_source(f: Path) -> str:
    """Footage category = first folder under footage/ (kapela, stock, ...)."""
    parts = [x.lower() for x in f.parts]
    for i, x in enumerate(parts):
        if x == "footage" and i + 2 < len(parts):
            return parts[i + 1]
    return "obal" if f.stem.lower() in {"cover", "obal"} else "ine"


def list_clips(cfg: dict, song: str, kontrola: bool = True) -> dict[str, list[Path]]:
    """Clips grouped by category: footage/vlastne/*, footage/stock/<song or common>/* ...
    kontrola=False: bez kontroly kvality (plán videí; zábery aj tak vyberá a kontroluje katalóg, zabery.apply_to_variants).
    Jediná vrstva kontroly kvality je kamera.kvalita_ok, meraná raz na klip (cache) a uložená v katalógu."""
    dirs = [song_dir(cfg, song) / "footage", p(cfg, "footage")]
    groups: dict[str, list[Path]] = {}
    # render.exclude_clips: names of clips that look like ads (drone, timelapse, CGI) or are off-topic
    excl = {x.lower() for x in cfg.get("render", {}).get("exclude_clips", []) or []}
    stock_on = bool((cfg.get("zabery") or {}).get("stock", False))
    seen: set[str] = set()  # the same stock clip is often saved under several search folders
    try:  # zamietnuté zábery (hlas NIE v katalógu) sa nepoužijú nikdy, nech ich plán vyberie z ktoréhokoľvek priečinka
        import zabery
        excl |= zabery.zamietnute_z_db(p(cfg, "footage") / "katalog" / "katalog.sqlite",
                                      float((cfg.get("zabery") or {}).get("ludia_max", zabery.LUDIA_MAX)))
    except ImportError:
        pass
    for d in dirs:
        if d.exists():
            for f in sorted(d.rglob("*")):
                if f.suffix.lower() not in VIDEO_EXT | IMAGE_EXT:
                    continue
                key = f.stem.lower()
                if not stock_on and (clip_source(f) == "stock" or "internet" in [x.lower() for x in f.parts[-3:-1]]):
                    continue  # stock (Pixabay/Pexels) je vypnutý prepínačom zabery.stock (predvolene false)
                if "montaze" in {x.lower() for x in f.parts}:
                    continue  # hotové montáže nie sú zdroj: obsahujú nezistené zábery
                if key in excl or (clip_source(f) == "stock" and key in seen):
                    continue
                seen.add(key)
                groups.setdefault(clip_source(f), []).append(f)
    if kontrola:
        groups = filter_kvalita(cfg, groups)
    if not groups:
        cover = [f for f in song_dir(cfg, song).iterdir() if f.stem.lower() in {"cover", "obal"} and f.suffix.lower() in IMAGE_EXT]
        if cover:
            groups["obal"] = cover
    if not groups:
        sys.exit("Nie je žiadny záber: pridaj videá do footage/vlastne, spusti 'stock' alebo daj cover.jpg do priečinka piesne.")
    return groups


def caption_lyric(r: dict) -> str:
    """Lyric part of on_screen_text ("hook|lyric")."""
    parts = (r.get("on_screen_text") or "").split("|")
    return parts[1].strip() if len(parts) > 1 else ""


def same_lyric(a: str, b: str) -> bool:
    """Do two lyric snippets point at the same place in the song (first line decides)?"""
    x, y = norm(" ".join(a.split("/")[:2])), norm(" ".join(b.split("/")[:2]))
    if not x or not y:
        return False
    fa, fb = norm(a.split("/")[0]), norm(b.split("/")[0])
    if (len(fa) > 8 and fa in norm(b)) or (len(fb) > 8 and fb in norm(a)):
        return True
    k = min(len(x), len(y))
    return difflib.SequenceMatcher(a=x[:k], b=y[:k]).ratio() >= 0.85


def fazy_aktivne(cfg: dict, dim: str) -> set[str] | None:
    """Aktívne ramená dimenzie zo strategy/fazy.csv (tools/fazy.py). None = súbor chýba, nič sa neobmedzuje."""
    f = p(cfg, "log_csv").with_name("fazy.csv")
    if not f.exists():
        return None
    with open(f, encoding="utf-8-sig", newline="") as fh:
        act = {r.get("id", "") for r in csv.DictReader(fh) if r.get("dim") == dim and r.get("stav") == "aktivne"}
    return act or None


def load_captions(cfg: dict, song: str, hook: dict) -> list[dict]:
    """Rows of strategy/captions.csv (song, hook_id, niche, on_screen_text, caption, hashtags) for this hook.
    hook_id may be h1/h2..., the lyric text of the hook, or empty (= every hook of the song)."""
    f = p(cfg, "captions_csv") if "captions_csv" in cfg["paths"] else None
    if not f or not f.exists():
        return []
    meta = song_meta(cfg, song)
    niky = fazy_aktivne(cfg, "nika")
    out = []
    with open(f, encoding="utf-8-sig") as fh:
        for r in csv.DictReader(fh):
            if norm(r.get("song", "")) not in {norm(song), norm(meta["title"])}:
                continue
            if niky is not None and (r.get("niche") or "").strip() and r["niche"].strip() not in niky:
                continue  # nika ešte nie je v hre (fázy modelu)
            ref = (r.get("lyric_ref") or "").strip()
            lyr = caption_lyric(r)
            if lyr and "{LYRIC}" not in lyr:
                if not same_lyric(lyr, hook["uryvok_text"]):
                    continue
            elif ref and ref != hook["hook_id"]:
                continue
            r = dict(r)
            band = {**cfg.get("band", {}), **meta.get("band", {})}
            ok = True
            for k in ("on_screen_text", "caption"):
                t = (r.get(k) or "").replace("{LYRIC}", hook["uryvok_text"]).replace("{title}", meta["title"])
                for name, val in band.items():
                    if val:
                        t = t.replace(f"[{name}]", str(val))
                if re.search(r"\[[a-zá-ž_ ]+\]", t):
                    ok = False  # unfilled placeholder such as [mesto]
                r[k] = t
            if ok:
                out.append(r)
    return out


def filter_kvalita(cfg: dict, groups: dict[str, list[Path]]) -> dict[str, list[Path]]:
    """Pri zapnutom letterboxe preskočí videoklipy s nízkym rozlíšením, veľkým zväčšením, tmavé a rozmazané.
    Obrázky sa nekontrolujú. Výsledok sa pamätá v output/.kvalita-klipov.json."""
    if not kamera.aktivne(cfg):
        return groups
    nast = kamera.nastavenie(cfg)
    cf = p(cfg, "output") / ".kvalita-klipov.json"
    cache = kamera.nacitaj_cache(cf)
    n0 = len(cache)
    out: dict[str, list[Path]] = {}
    for src, fl in groups.items():
        keep = []
        for f in fl:
            if f.suffix.lower() not in VIDEO_EXT:
                keep.append(f)
                continue
            ok, why = kamera.kvalita_ok(f, nast, cache=cache)
            if ok:
                keep.append(f)
            else:
                print(f"  ! klip {f.name} preskočený: {why}")
        if keep:
            out[src] = keep
    if len(cache) != n0:
        kamera.uloz_cache(cf, cache)
    return out


def pick_clip(clips: list[Path], prefer: list[str], uses: dict[str, int]) -> Path:
    """Least used clip, among those that fit the niche if there are any (order of clips = tie-break)."""
    fit = [c for c in clips if c.stem.lower() in prefer or c.parent.name.lower() in prefer] or clips
    best = min(fit, key=lambda c: uses.get(str(c), 0))
    uses[str(best)] = uses.get(str(best), 0) + 1
    return best


def rejected_history(cfg: dict, song: str) -> tuple[set[str], set[tuple[str, str]]]:
    """Zábery a (háčik, text) z videí, ktoré dostali v paneli NIE: do ďalších dávok sa už nedostanú."""
    ap = load_approval(cfg, song)
    bad = {k for k, h in ap.items() if h == 0}
    clips, texts = set(), set()
    if not bad:
        return clips, texts
    outdir = p(cfg, "output") / song
    for f in [outdir / "variants.json", *outdir.glob("variants-*.json")]:
        try:
            for v in json.loads(f.read_text(encoding="utf-8")):
                if v.get("video_id") in bad:
                    clips.add(str(v.get("clip", "")))
                    texts.add((v.get("hook_id", ""), v.get("overlay", "")))
        except (OSError, ValueError, AttributeError):
            pass
    return clips, texts


def season_ok(cfg: dict, niche: str, today: dt.date | None = None, horizon: int = 7) -> bool:
    """Sezónna nika (config: seasonal) sa vyrába len, ak jej sezóna padne do najbližších `horizon` dní."""
    rng = (cfg.get("seasonal") or {}).get(niche)
    if not rng:
        return True
    today = today or dt.date.today()
    (am, ad), (bm, bd) = (tuple(map(int, x.split("-"))) for x in rng)
    for i in range(horizon + 1):
        md = ((today + dt.timedelta(days=i)).month, (today + dt.timedelta(days=i)).day)
        if ((am, ad) <= md <= (bm, bd)) if (am, ad) <= (bm, bd) else (md >= (am, ad) or md <= (bm, bd)):
            return True
    return False


def plan_variants_ucty(cfg: dict, song: str, live: list[dict], texts: dict, accs: list[str], by_niche: dict[str, str],
                       n: int, groups: dict, src_seq: list, used: dict, niche_clips: dict, styles: list, meta: dict) -> list[dict]:
    """Dávka pre viac TikTok účtov: každý účet dostane rovnaký počet videí a len texty zo svojich ník
    (účty sú samostatné niky, nič sa medzi nimi nepresúva). Texty bez niky sa nevyrábajú."""
    pool: dict[str, dict[str, list]] = {}
    for h in live:
        for text, row in texts[h["hook_id"]]:
            niche = (row or {}).get("niche", "")
            a = by_niche.get(niche)
            if a and season_ok(cfg, niche):
                pool.setdefault(h["hook_id"], {}).setdefault(a, []).append((text, row))
    only = cfg.get("_len_ucty")  # dorobenie dávky len pre vybrané účty (napr. nový účet po zapnutí niky)
    have = [a for a in accs if any(a in d for d in pool.values()) and (not only or a in only)]
    if not have:
        raise SystemExit("Žiadny text nepatrí niky žiadneho účtu: doplň strategy/captions.csv (stĺpec niche).")
    for a in accs:
        if a not in have:
            print(f"  ! účet {a} nemá žiadny text svojej niky (strategy/captions.csv), dostane 0 videí")
    byid = {h["hook_id"]: h for h in live}
    w = {hid: max(byid[hid]["vaha"], 0.01) for hid in pool}
    score = {hid: 0.0 for hid in pool}
    ptr: dict[tuple[str, str], int] = {}
    uses: dict[str, int] = {}
    variants = []
    for ci in range(n):
        a = have[ci % len(have)]
        cand = [hid for hid in pool if a in pool[hid]]
        for hid in cand:
            score[hid] += w[hid]
        hid = max(cand, key=score.get)
        score[hid] -= sum(w[x] for x in cand)
        lst = pool[hid][a]
        k = ptr.get((hid, a), 0)
        ptr[(hid, a)] = k + 1
        overlay, crow = lst[k % len(lst)]
        h, rep_round = byid[hid], k // len(lst)
        st = styles[(ci + rep_round) % len(styles)]
        src = src_seq[ci % len(src_seq)]
        clip = pick_clip(groups[src], niche_clips.get((crow or {}).get("niche", ""), []), uses)
        used[src] += 1
        v = {"song": song, "title": meta["title"], "hook_id": hid, "uryvok_text": h["uryvok_text"],
             "start": h["start"], "end": h["end"],
             "format": f"{src}|{st.get('name', 'lyric')}" + (f"|{crow['format']}" if crow and crow.get("format") else ""),
             "zdroj": src, "overlay": overlay, "caption_row": crow, "clip": str(clip), "style": st, "ucet": a}
        key = f"{song}|{hid}|{v['clip']}|{overlay}|{st.get('name')}"
        v["video_id"] = f"{song}-{hid}-{hashlib.sha1(key.encode()).hexdigest()[:6]}"
        variants.append(v)
    return variants


def plan_variants(cfg: dict, song: str, hooks: list[dict], n: int, seed: str, quiet: bool = False) -> list[dict]:
    """Balanced design: hooks get shares by weight, clips and overlay texts rotate without repeats."""
    rng = random.Random(seed)
    groups = list_clips(cfg, song, kontrola=False)   # len zástupné zábery plánu; skutočné vyberie katalóg (jedna kontrola)
    bad_clips, bad_texts = rejected_history(cfg, song)
    for k in list(groups):
        keep = [c for c in groups[k] if str(c) not in bad_clips]
        if keep:  # keď by nezostalo nič, radšej starý záber ako žiadne video
            groups[k] = keep
    for g in groups.values():
        rng.shuffle(g)
    mix = {k: w for k, w in (cfg.get("render", {}).get("footage_mix") or {}).items() if groups.get(k)}
    if not mix:
        mix = {k: 1.0 for k in groups}
    # deterministic weighted rotation of sources, e.g. stock, kapela, stock, kapela ...
    src_seq, acc = [], {k: 0.0 for k in mix}
    for _ in range(max(n, 1)):
        for k in acc:
            acc[k] += mix[k]
        pick = max(acc, key=acc.get)
        acc[pick] -= sum(mix.values())
        src_seq.append(pick)
    used = {k: 0 for k in groups}
    # render.footage_niky: niche -> clip names that fit its mood (introvert = room, piatok = street ...)
    niche_clips = {k: [x.lower() for x in v] for k, v in (cfg.get("render", {}).get("footage_niky") or {}).items()}
    clip_uses: dict[str, int] = {}
    styles = cfg.get("render", {}).get("styles", [{"name": "default"}])
    meta = song_meta(cfg, song)
    # texts per hook: captions.csv rows first, then song.yaml overlays
    texts: dict[str, list[tuple[str, dict | None]]] = {}
    for h in hooks:
        caps = [c for c in load_captions(cfg, song, h) if (c.get("on_screen_text") or "").strip()]
        t = [(c["on_screen_text"].strip(), c) for c in caps]
        extra = ([h["text_na_obrazovke"]] if h["text_na_obrazovke"] else []) + list(meta.get("overlays", {}).get(h["hook_id"], []))
        if not t:
            extra += [o.format(title=meta["title"]) for o in meta.get("overlays_all", [])]
        t += [(o, None) for o in extra]
        t = [x for x in t if (h["hook_id"], x[0]) not in bad_texts] or t
        t = bezpecnost.filtruj_texty(h["hook_id"], t, log=not quiet)  # PR-bezpečnosť: tvrdé pravidlo, nie váha
        texts[h["hook_id"]] = t or [("", None)]
    live = [h for h in hooks if h["vaha"] > 0] or hooks
    accs, by_niche = tiktok_accounts(cfg)
    if len(accs) > 1 and by_niche:
        return plan_variants_ucty(cfg, song, live, texts, accs, by_niche, n, groups, src_seq, used, niche_clips, styles, meta)
    # smooth weighted round robin: weight = hook weight x number of its texts, so every caption gets used
    wts = {h["hook_id"]: max(h["vaha"], 0.01) * len(texts[h["hook_id"]]) for h in live}
    acc = {k: 0.0 for k in wts}
    ptr = {k: 0 for k in wts}
    byid = {h["hook_id"]: h for h in live}
    variants = []
    for ci in range(n):
        for k in acc:
            acc[k] += wts[k]
        hid = max(acc, key=acc.get)
        acc[hid] -= sum(wts.values())
        h = byid[hid]
        overlay, crow = texts[hid][ptr[hid] % len(texts[hid])]
        rep_round = ptr[hid] // len(texts[hid])
        ptr[hid] += 1
        st = styles[(ci + rep_round) % len(styles)]
        src = src_seq[ci % len(src_seq)]
        clip = pick_clip(groups[src], niche_clips.get((crow or {}).get("niche", ""), []), clip_uses)
        used[src] += 1
        v = {
            "song": song,
            "title": meta["title"],
            "hook_id": hid,
            "uryvok_text": h["uryvok_text"],
            "start": h["start"], "end": h["end"],
            "format": f"{src}|{st.get('name', 'lyric')}" + (f"|{crow['format']}" if crow and crow.get("format") else ""),
            "zdroj": src,
            "overlay": overlay,
            "caption_row": crow,
            "clip": str(clip),
            "style": st,
        }
        key = f"{song}|{hid}|{v['clip']}|{overlay}|{st.get('name')}"
        v["video_id"] = f"{song}-{hid}-{hashlib.sha1(key.encode()).hexdigest()[:6]}"
        variants.append(v)
    ids = [v["video_id"] for v in variants]
    dup = {i for i in ids if ids.count(i) > 1}
    if dup and not quiet:
        print(f"  ! {len(dup)} variant(y) by boli rovnaké (málo záberov alebo textov). Pridaj zábery do footage/.")
        seen, uniq = set(), []
        for v in variants:
            if v["video_id"] not in seen:
                seen.add(v["video_id"])
                uniq.append(v)
        variants = uniq
    return variants


_NVENC: bool | None = None


def have_nvenc() -> bool:
    """True, ak ffmpeg vie h264_nvenc a grafická karta ho naozaj spustí (test na 1 snímke)."""
    global _NVENC
    if _NVENC is None:
        try:
            r = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i",
                                "color=c=black:s=256x256:d=0.1", "-frames:v", "1", "-c:v", "h264_nvenc",
                                "-f", "null", "-"], capture_output=True, text=True, timeout=30)
            _NVENC = r.returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            _NVENC = False
    return _NVENC


def video_codec_args(rc: dict, preview: bool, gpu: bool) -> list[str]:
    if gpu:
        return ["-c:v", "h264_nvenc", "-preset", "p4" if preview else "p5", "-rc", "vbr",
                "-cq", "26" if preview else str(rc.get("nvenc_cq", 24)),
                "-b:v", "0", "-maxrate", str(rc.get("maxrate", "8M")), "-bufsize", str(rc.get("bufsize", "16M")),
                "-profile:v", "high"]
    preset = "ultrafast" if preview else rc.get("preset", "medium")
    return ["-c:v", "libx264", "-preset", preset, "-crf", str(30 if preview else rc.get("crf", 23)),
            "-maxrate", str(rc.get("maxrate", "8M")), "-bufsize", str(rc.get("bufsize", "16M")), "-profile:v", "high"]


def check_free_space(cfg: dict) -> None:
    """Pod render.min_free_gb (predvolene 2 GB) voľného miesta render zastaví s jasnou správou."""
    import shutil
    need = float((cfg.get("render") or {}).get("min_free_gb", 2))
    d = p(cfg, "output")
    d.mkdir(parents=True, exist_ok=True)
    free = shutil.disk_usage(d).free / 1024 ** 3
    if free < need:
        sys.exit(f"Málo miesta na disku: voľné {free:.1f} GB, treba aspoň {need:g} GB. Render sa zastavil. "
                 f"Uvoľni miesto (stará dávka v {d}) alebo spusti `python lavide.py vycisti`.")


def video_scores(cfg: dict) -> dict[str, float]:
    """Skóre výkonu videa z metrík (zhliadnutia + 20 × zdieľania + 10 × uloženia) a hlasov: ÁNO = +500."""
    scores: dict[str, float] = {}
    mf = p(cfg, "metrics_csv")
    if mf.exists():
        with open(mf, encoding="utf-8-sig", newline="") as fh:
            for vid, t in video_totals(read_log(cfg), drop_noisy(list(csv.DictReader(fh)))).items():
                scores[vid] = t["views"] + 20 * t["shares"] + 10 * t["saves"]
    out = p(cfg, "output")
    if out.exists():
        for sd in out.iterdir():
            if sd.is_dir():
                for vid, h in load_approval(cfg, sd.name).items():
                    if h == 1:
                        scores[vid] = scores.get(vid, 0.0) + 500
    return scores


def cleanup_output(cfg: dict, now: dt.datetime | None = None, log=print, free_gb: float | None = None) -> int:
    """Uvoľní miesto zmazaním MP4, ale len keď voľné miesto klesne pod cleanup.reserve_gb (predvolene 10 GB).
    Maže sa od najstaršieho, len videá už nahraté do Buffera (záznam .buffer.json s príspevkom).
    Nikdy sa nemaže: video, ktoré v Bufferi nie je (čaká na ÁNO/NIE alebo ešte nešlo von), posledné
    `cleanup.keep_batches` dávky (2) a `cleanup.keep_top` (20) videí s najvyšším skóre výkonu.
    Kandidáti: kópie v zložke na zverejnenie (všetky príspevky už v minulosti) a output/<pieseň>/<dávka>_*.mp4."""
    import shutil
    import publikovanie as pub
    cc = cfg.get("cleanup") or {}
    if cc.get("enabled", True) is False:
        return 0
    keep = max(int(cc.get("keep_batches", 2)), 1)
    top_n = int(cc.get("keep_top", 20))
    reserve = float(cc.get("reserve_gb", 10)) * 1024 ** 3
    now = now or dt.datetime.now(dt.timezone.utc)
    out = p(cfg, "output")
    out.mkdir(parents=True, exist_ok=True)
    free = shutil.disk_usage(out).free if free_gb is None else free_gb * 1024 ** 3
    if free >= reserve:
        return 0
    folder = publish_folder(cfg)
    rec = pub.bf_record(folder)
    scores = video_scores(cfg)
    protected = set(sorted(scores, key=scores.get, reverse=True)[:top_n]) if top_n > 0 else set()
    cands: list[tuple[float, Path, str]] = []  # (čas súboru, súbor, video_id)
    sent_vids: set[str] = set()
    for kluc, e in rec.items():
        kanaly = e.get("kanaly") or {}
        if not kanaly:
            continue
        vid = Path(kluc).stem.split("_", 1)[-1]
        sent_vids.add(vid)
        try:  # 3 dni po termíne ešte súbor drž: Buffer môže príspevok vrátiť s chybou a znova ho nahrať treba z neho
            past = all(dt.datetime.fromisoformat(x["due"]) < now - dt.timedelta(days=3) for x in kanaly.values())
        except (KeyError, ValueError):
            continue
        f = folder / kluc
        if past and f.exists():
            cands.append((f.stat().st_mtime, f, vid))
    for sd in out.iterdir():
        if not sd.is_dir() or sd == folder:
            continue
        files = [f for f in sd.glob("*.mp4") if "_" in f.stem]
        batches: dict[str, float] = {}
        for f in files:
            b = f.stem.split("_", 1)[0]
            batches[b] = max(batches.get(b, 0), f.stat().st_mtime)
        recent = set(sorted(batches, key=batches.get, reverse=True)[:keep])
        for f in files:
            b, vid = f.stem.split("_", 1)
            if b not in recent and vid in sent_vids:
                cands.append((f.stat().st_mtime, f, vid))
    freed = 0
    for _t, f, vid in sorted(cands, key=lambda c: c[0]):
        if free + freed >= reserve:
            break
        if vid in protected:
            continue
        try:
            size = f.stat().st_size
            f.unlink()
            freed += size
        except OSError:
            pass
    if freed:
        log(f"  i voľné miesto pod rezervou, zmazané staré nahraté videá: {freed / 1024 ** 2:.0f} MB "
            f"(ostáva top {top_n} podľa výkonu, posledné {keep} dávky a všetko nenahraté)")
    return freed


class NedostZaberov(Exception):
    """Štýl so strihom do rytmu nemá dosť rôznych záberov: video sa radšej nevyrobí, než by bolo z jedného klipu."""


def plan_rhythm_cut(cfg: dict, v: dict, audio: Path, dur: float) -> list[tuple[Path, float, float]] | None:
    """Strih do rytmu: N rôznych videí zo stejného zdroja, strihy na každú 4. dobu (3 s prvý záber kvôli háčiku).
    Vráti [(klip, ss, trvanie)] alebo None (potom sa použije jeden klip)."""
    import beats
    n = int(v["style"]["strih_klipy"])
    rng = random.Random(v["video_id"] + "|strih")
    pool = [f for f in list_clips(cfg, v["song"]).get(v.get("zdroj", ""), [])
            if f.suffix.lower() in VIDEO_EXT and str(f) != v["clip"]]
    rng.shuffle(pool)
    if len(pool) < n - 1:
        print(f"  ! strih do rytmu: málo klipov ({len(pool) + 1}), video ostane z jedného klipu")
        return None
    try:
        meta = song_meta(cfg, v["song"])
    except (KeyError, SystemExit):  # bez priečinka piesne (napr. test): detekcia dôb
        meta = {}
    bpm = float(meta.get("bpm") or 0)
    import zostrih
    doby = zostrih.doby_hudby(audio, v["start"], dur, meta)   # jediné miesto výberu dôb (celá pieseň, nie úryvok)
    if doby and getattr(doby, "index0", None) is None:   # ručné markery: presné časy, strih na ktoromkoľvek
        r, every, beat_index_offset = (list(doby), 1.0), 1, 0
    elif doby:
        r, every, beat_index_offset = (list(doby), 1.0), beats.beats_per_cut(doby.bpm or bpm), doby.index0
    else:
        print("  ! strih do rytmu: doby sa nepodarilo zistiť, strihy budú mimo rytmu")
        r, every, beat_index_offset = None, beats.beats_per_cut(bpm), 0
    cuts = beats.plan_cuts(dur, n, r[0] if r else None, every=every, beat_index_offset=beat_index_offset)
    out = []
    for c, d0 in zip([Path(v["clip"]), *pool[:n - 1]], beats.segments(dur, cuts)):
        ln = probe_duration(c)
        out.append((c, rng.uniform(0, ln - d0 - 0.5) if ln > d0 + 1 else 0.0, d0))
    if pohyb.settings(cfg)["uvod_podla_skore"]:  # prvá sekunda rozhoduje: najlepší klip (jas, ostrosť, kontrast) ide prvý
        out = pohyb.best_first(out)
    return out


def render_one(cfg: dict, al: dict, v: dict, audio: Path, out: Path, preview: bool = False) -> None:
    rc = cfg.get("render", {})
    if preview:  # krátky náhľad: prvých pár sekúnd
        v = {**v, "end": min(v["end"], v["start"] + rc.get("preview_s", 6))}
    dur = v["end"] - v["start"]
    work = out.with_suffix("")
    ass = work.with_suffix(".ass")
    ass.write_text(build_ass(al, v, v["overlay"], v["title"], cfg, v["style"]), encoding="utf-8")
    clip = Path(v["clip"])
    fps = rc.get("fps", 30)
    W, H = (540, 960) if preview else (1080, 1920)
    multi = None  # strih do rytmu: [(klip, ss, trvanie)] pri style.strih_klipy > 1
    lbn = kamera.nastavenie(cfg)
    lb = kamera.aktivne(cfg) and clip.suffix.lower() not in IMAGE_EXT  # obrázky ostávajú v pôvodnom štýle
    kam = kamera.filter_pre(lbn, v.get("ucet"))
    lb_dole = 0
    if clip.suffix.lower() in IMAGE_EXT:
        vin = ["-loop", "1", "-framerate", str(fps), "-t", f"{dur:.2f}", "-i", str(clip)]
        vf = pohyb.kenburns(W, H, fps, dur, v["video_id"])  # pomalý Ken Burns, smer podľa video_id
    else:
        clip_len = probe_duration(clip)
        ss = 0.0
        if clip_len > dur + 1:
            ss = random.Random(v["video_id"]).uniform(0, clip_len - dur - 0.5)
        vin = ["-stream_loop", "-1", "-ss", f"{ss:.2f}", "-i", str(clip)]
        vf = f"scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},fps={fps},"
        if lb:
            sw, sh = kamera.rozmer(clip)
            ch, lb_dole = kamera.retazec(sw, sh, W, H, lbn, kam, v["video_id"])
            vf = f"{ch},fps={fps},"
        if v.get("strih") == "rytmus":   # zostrih sa nikdy neopakuje dokola; keby bol o zlomok kratší, podrží posledný obraz
            vin = ["-i", str(clip)]
            vf = "tpad=stop_mode=clone:stop_duration=5," + vf
        nk = int(v["style"].get("strih_klipy", 1))
        if nk > 1 and not preview and (v.get("strih") == "rytmus"
                                       or len({x for x in str(v.get("klipy", "")).split(",") if x}) >= nk):
            pass  # katalóg už spojil nk rôznych záberov do jedného klipu (zabery.apply_to_variants)
        elif nk > 1 and not preview:
            multi = plan_rhythm_cut(cfg, v, audio, dur)
            if not multi:
                raise NedostZaberov(f"strih do rytmu vyžaduje {nk} rôznych klipov")
            if multi:
                vin = []
                for c, s0, d0 in multi:
                    vin += ["-stream_loop", "-1", "-ss", f"{s0:.2f}", "-t", f"{d0 + 0.1:.3f}", "-i", str(c)]
                vf = ""
                if lb:
                    lb_dole = kamera.retazec(*kamera.rozmer(multi[0][0]), W, H, lbn, kam, v["video_id"])[1]
    pz = pohyb.settings(cfg)
    if lb:
        # letterbox = zdroj bez orezu: pulz by obraz priblížil a orezal; záblesk/zoom/rozmazanie na strihu pôsobia na celý rám
        # vrátane čiernych pruhov (pruhy by na chvíľu zošedli = náhodný preblik), preto len tvrdý strih ako z mobilu
        pz = {**pz, "pulz": False, "prechody": False}
    if pz["pulz"] or (pz["prechody"] and multi):
        grid = None
        if pz["pulz"]:
            try:
                import beats
                try:
                    meta = song_meta(cfg, v["song"])
                except (KeyError, SystemExit):
                    meta = {}
                import zostrih
                beat_times = zostrih.doby_hudby(audio, v["start"], dur, meta)
                grid = pohyb.beat_grid(beat_times)
            except Exception as e:  # noqa: BLE001  pohyb nikdy nesmie zhodiť render
                print(f"  ! detekcia dôb pre pohyb zlyhala ({e}), bez pulzu")
        cuts = pohyb.cut_times([m[2] for m in multi], fps) if multi else []
        kinds = pohyb.plan_transitions(len(cuts), v["video_id"], pz["prechod_pravdep"]) if pz["prechody"] else [None] * len(cuts)
        vf += pohyb.motion_filters(W, H, grid, cuts, kinds, pz)  # pri multi sa vf obalí za concat, takže sedí aj tam
    look = v["style"].get("look") or rc.get("looks", {}).get(v.get("zdroj", ""), "")
    if lb:
        look = ""  # letterbox používa vlastný filter kamery, žiadny orez ani chvenie
    if look == "phone":
        # raw phone feel: handheld drift, softer focus, muted warm colour, grain, vignette
        vf += ("crop=iw*0.94:ih*0.94:(iw-iw*0.94)/2+sin(t*1.3)*iw*0.012+sin(t*3.1)*iw*0.004:"
               "(ih-ih*0.94)/2+cos(t*1.1)*ih*0.010+sin(t*2.7)*ih*0.003,"
               f"scale={W}:{H},gblur=sigma=0.8,eq=contrast=0.94:saturation=0.78:gamma=1.04,"
               "colorbalance=rs=0.04:bs=-0.04:rh=0.03:bh=-0.03,noise=alls=14:allf=t,vignette=PI/4.5,")
    if lb:
        font = ff_path(cfg["_dir"] / (rc.get("fonts_dir") or "fonts") / "Inter-Bold.otf")
        pec = kamera.peciatka(kam, v["video_id"], W, H, lbn, lb_dole, font)
        vf += pec + "," if pec else ""
    dim = v["style"].get("dim", 0.25)
    fontsdir = rc.get("fonts_dir")
    sub = f"ass='{ff_path(ass)}'" + (f":fontsdir='{ff_path(cfg['_dir'] / fontsdir)}'" if fontsdir else "")
    vf += f"eq=brightness={-dim * 0.3:.3f}:saturation={v['style'].get('saturation', 1.0)},{sub},format=yuv420p"
    if multi:
        # segmenty sa zrežú presne na snímky a spoja PRED vzhľadom a titulkami, takže strihy ich neposunú
        def _seg_in(c: Path) -> str:
            if not lb:
                return f"scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H}"
            sw, sh = kamera.rozmer(c)
            return kamera.retazec(sw, sh, W, H, lbn, kam, v["video_id"])[0]
        seg = ";".join(
            f"[{i}:v]{_seg_in(c)},fps={fps},setsar=1,"
            f"trim=end_frame={max(1, round(d0 * fps))},setpts=PTS-STARTPTS[s{i}]"
            for i, (c, _s, d0) in enumerate(multi))
        vf = seg + ";" + "".join(f"[s{i}]" for i in range(len(multi))) + f"concat=n={len(multi)}:v=1:a=0[vc];[vc]" + vf.rstrip(",") + "[vout]"
    fade_out = min(0.6, dur / 4)
    af = f"afade=t=in:st=0:d=0.05,afade=t=out:st={dur - fade_out:.2f}:d={fade_out:.2f},loudnorm=I=-14:TP=-1.0:LRA=11"
    cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", *vin,
           "-ss", f"{v['start']:.3f}", "-t", f"{dur:.3f}", "-i", str(audio),
           *(["-filter_complex", vf, "-map", "[vout]"] if multi else ["-map", "0:v", "-vf", vf]),
           "-map", f"{len(multi) if multi else 1}:a", "-af", af, "-t", f"{dur:.3f}",
           "@VCODEC@", "-c:a", "aac", "-b:a", "192k", "-ar", "44100",
           "-movflags", "+faststart", str(out)]
    enc = rc.get("encoder", "auto")  # auto = NVENC ak sa dá, inak CPU; cpu / nvenc vynúti
    gpu = enc == "nvenc" or (enc == "auto" and have_nvenc())
    i = cmd.index("@VCODEC@")
    if gpu:
        try:
            run(cmd[:i] + video_codec_args(rc, preview, True) + cmd[i + 1:])
            return
        except SystemExit:
            print("  NVENC zlyhal, kódujem na CPU")
    run(cmd[:i] + video_codec_args(rc, preview, False) + cmd[i + 1:])


BATCH_FIELDS = ["batch", "typ", "piesen", "datum", "videi"]


def next_batch_id(cfg: dict, typ: str) -> str:
    """T01, T02 ... pre testy, R01 ... pre vydania. Evidencia v strategy/batches.csv (ide aj do gitu)."""
    f = p(cfg, "batches_csv") if "batches_csv" in cfg["paths"] else p(cfg, "log_csv").with_name("batches.csv")
    letter = "T" if typ == "test" else "R"
    nums = [0]
    if f.exists():
        with open(f, encoding="utf-8-sig", newline="") as fh:
            nums += [int(r["batch"][1:]) for r in csv.DictReader(fh) if r["batch"][:1] == letter and r["batch"][1:].isdigit()]
    for r in read_log(cfg):
        b = r.get("batch") or ""
        if b[:1] == letter and b[1:].isdigit():
            nums.append(int(b[1:]))
    return f"{letter}{max(nums) + 1:02d}"


def register_batch(cfg: dict, batch: str, typ: str, song: str, n: int) -> None:
    f = p(cfg, "batches_csv") if "batches_csv" in cfg["paths"] else p(cfg, "log_csv").with_name("batches.csv")
    f.parent.mkdir(parents=True, exist_ok=True)
    new = not f.exists()
    with open(f, "a", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=BATCH_FIELDS)
        if new:
            w.writeheader()
        w.writerow({"batch": batch, "typ": typ, "piesen": song, "datum": dt.date.today().isoformat(), "videi": n})


def phase_cfg(cfg: dict) -> dict:
    """Štýly a zdroje záberov obmedzené na aktívne fázy modelu (tools/fazy.py)."""
    rc = cfg.get("render", {})
    sty, mix = fazy_aktivne(cfg, "styl_videa"), fazy_aktivne(cfg, "zaber")
    if sty and any(s.get("name") in sty for s in rc.get("styles") or []):
        rc = {**rc, "styles": [s for s in rc["styles"] if s.get("name") in sty]}
    if mix and any(k in mix for k in rc.get("footage_mix") or {}):
        rc = {**rc, "footage_mix": {k: w for k, w in rc["footage_mix"].items() if k in mix}}
    return {**cfg, "render": rc}


def pick_replacement(rejected: dict, candidates: list[dict], taken_ids: set[str], bad_clips: set[str],
                     bad_texts: set[tuple[str, str]], batch_clips: set[str]) -> dict | None:
    """Náhrada za zamietnuté video: nové video_id, iný záber, iná kombinácia háčik + text.
    Prednosť má rovnaký háčik (úryvok) a záber, ktorý ešte nie je v dávke."""
    ok = [c for c in candidates if c["video_id"] not in taken_ids and c["clip"] not in bad_clips
          and (c["hook_id"], c["overlay"]) not in bad_texts]
    if not ok:
        return None
    # 1. text z captions.csv (osobná veta aj popis), 2. rovnaký háčik, 3. záber, ktorý ešte nie je v dávke
    return min(ok, key=lambda c: (not (c.get("caption_row") and (c.get("overlay") or "").strip()),
                                  c["hook_id"] != rejected.get("hook_id"), c["clip"] in batch_clips))


def cmd_nahrad(cfg: dict, song: str) -> list[dict]:
    """Za každé video z poslednej dávky s NIE v paneli vyrobí jedno náhradné (iný záber alebo variant).
    Zamietnutý záber a kombinácia háčik + text sa v náhradách už nepoužijú. Náhrada sa pridá do variants.json."""
    outdir = p(cfg, "output") / song
    vf = outdir / "variants.json"
    if not vf.exists():
        sys.exit("Najprv vyrob dávku.")
    variants = json.loads(vf.read_text(encoding="utf-8"))
    ap = load_approval(cfg, song)
    rejected = [v for v in variants if ap.get(v["video_id"]) == 0]
    done = {v.get("nahrada_za") for v in variants}
    pending = [v for v in rejected if v["video_id"] not in done]
    if not pending:
        print("Žiadne zamietnuté video nečaká na náhradu.")
        return []
    check_free_space(cfg)
    d = song_dir(cfg, song)
    al = load_aligned(cfg, song)
    hooks = load_hooks(cfg, song)
    live = [h for h in hooks if h.get("vaha", 1) > 0] or hooks
    rcfg = phase_cfg(cfg)
    taken = {v["video_id"] for v in variants} | {r.get("video_id") for r in read_log(cfg)}
    for f in outdir.glob("variants-*.json"):
        try:
            taken |= {v["video_id"] for v in json.loads(f.read_text(encoding="utf-8"))}
        except (OSError, ValueError, KeyError):
            pass
    bad_clips = {v["clip"] for v in rejected}
    bad_texts = {(v["hook_id"], v["overlay"]) for v in rejected}
    audio = find_audio(d)
    new = []
    print(f"=== náhrady za {len(pending)} zamietnuté video(á) · {song} ===")
    for i, rv in enumerate(pending, 1):
        batch_clips = {v["clip"] for v in variants if ap.get(v["video_id"]) != 0}
        cands, seen_ids = [], set()  # viac osív = viac rôznych záberov pre ten istý text
        for k in range(8):
            for c in plan_variants(rcfg, song, live, 3 * len(live), seed=f"{song}-nahrada-{rv['video_id']}-{k}", quiet=True):
                if c["video_id"] not in seen_ids:
                    seen_ids.add(c["video_id"])
                    cands.append(c)
        zab = None
        try:
            import zabery as zab
            raw = cands
            cands = zab.apply_to_variants(rcfg, raw, record=False, build=False)
        except ImportError:
            pass
        bad_ids = {k for x in rejected for k in (x.get("klipy") or "").split(",") if k}
        if bad_ids:
            cands = [c for c in cands if not bad_ids & set((c.get("klipy") or "").split(","))]
        v = pick_replacement(rv, cands, taken, bad_clips, bad_texts, batch_clips)
        if not v:
            print(f"  ! {rv['video_id']}: nie je iný záber ani text. Pridaj zábery (karta Zábery) a skús znova.")
            continue
        if zab and not Path(v["clip"]).exists():  # montáž z katalógu sa vyrobí až pre vybranú náhradu
            built = zab.apply_to_variants(rcfg, raw, record=False, build=True)
            v = next((b for b in built if b["video_id"] == v["video_id"]), v)
            if not Path(v["clip"]).exists():
                print(f"  ! {rv['video_id']}: záber sa nepodarilo pripraviť, skús znova.")
                continue
        v["batch"], v["typ"], v["nahrada_za"] = rv.get("batch", "T00"), rv.get("typ", "test"), rv["video_id"]
        out = outdir / f"{v['batch']}_{v['video_id']}.mp4"
        v["file"] = str(out)
        print(f"  [{i}/{len(pending)}] {out.name}  za {rv['video_id']} · {Path(v['clip']).name} · {v['overlay'][:40]}")
        if not out.exists():
            render_one(rcfg, al, v, audio, out)
            if out.exists():
                import report_videa
                report_videa.zapis(out, v)
        taken.add(v["video_id"])
        variants.append(v)
        new.append(v)
        txt = json.dumps(variants, ensure_ascii=False, indent=1)  # po každom videu, nech sa pri chybe nič nestratí
        vf.write_text(txt, encoding="utf-8")
        bf = outdir / f"variants-{v['batch']}.json"
        if bf.exists():
            try:
                bv = json.loads(bf.read_text(encoding="utf-8"))
                bf.write_text(json.dumps(bv + [v], ensure_ascii=False, indent=1), encoding="utf-8")
            except (OSError, ValueError):
                pass
    print(f"  -> {len(new)} náhradných videí, čakajú na ÁNO/NIE v karte Videá")
    return new


def _beh_krok(text: str, faza: str | None = None) -> None:
    try:
        import beh
        beh.krok(text, faza)
    except ImportError:
        pass


def _beh_pokrok(i: int, n: int, text: str) -> None:
    try:
        import beh
        beh.pokrok(i - 1, n, text, min_s=0)  # i-ty video sa práve robí, hotových je i-1
    except ImportError:
        pass


def vyber_vzorku(variants: list[dict], k: int) -> list[dict]:
    """K videí z plánu, ktoré sú čo najrôznejšie: najprv nové účty, potom nové témy (nika), potom nové háčiky. Pri zhode poradie plánu."""
    chosen, ucty, temy, hooky = [], set(), set(), set()
    tema = lambda v: (v.get("caption_row") or {}).get("niche") or v.get("hook_id")  # noqa: E731
    pool = list(enumerate(variants))
    while pool and len(chosen) < k:
        i, v = max(pool, key=lambda iv: (iv[1].get("ucet") not in ucty, tema(iv[1]) not in temy, iv[1].get("hook_id") not in hooky, -iv[0]))
        pool.remove((i, v))
        chosen.append((i, v))
        ucty.add(v.get("ucet")); temy.add(tema(v)); hooky.add(v.get("hook_id"))
    return [v for _, v in sorted(chosen)]


def zapni_len_archiv(cfg: dict) -> dict:
    """Režim „len archív“ pre celý beh (aj pre zabery.py, ktorý si config číta sám)."""
    import zabery
    os.environ[zabery.LEN_ARCHIV_ENV] = "1"
    print("  režim: len zábery z Internet Archive (bez Pixabay/Pexels a vlastných), letterbox, rýchly strih")
    return zabery.len_archiv(cfg)


def najdi_plan_zvysku(cfg: dict, song: str) -> str:
    """Posledná dávka, ktorej zvyšok sa ešte nerenderoval (output/<pieseň>/plan-<dávka>.json), alebo ''."""
    plany = sorted((p(cfg, "output") / song).glob("plan-*.json"), key=lambda f: f.stat().st_mtime)
    return plany[-1].stem.removeprefix("plan-") if plany else ""


def _cmd_render_impl(cfg: dict, song: str, n: int | None = None, typ: str = "test", preview: bool = False,
                     vzorka: int | None = None, pokracuj: str | None = None, _tracker=None) -> list[dict]:
    """Interná implementácia renderu; ``_tracker`` zapisuje pozorovateľné kroky pipeline."""
    with pipeline_runs.track(_tracker, "prepare", "Príprava piesne a plánu", f"Pieseň: {song}"):
        d = song_dir(cfg, song)
        al = load_aligned(cfg, song)
        hooks = load_hooks(cfg, song)
        if not hooks:
            sys.exit("Žiadne háčiky na render (ak je nastavený cutoff piesne, všetky môžu byť mimo neho).")
        n = n or (3 if preview else song_meta(cfg, song).get("videos", cfg.get("render", {}).get("videos_per_song", 15)))
        batch = pokracuj or ("P" if preview else next_batch_id(cfg, typ))
        cfg = phase_cfg(cfg)
        planf = p(cfg, "output") / song / f"plan-{batch}.json"
        hotove: list[dict] = []
        if pokracuj:
            if not planf.exists():
                sys.exit(f"Dávka {batch} nemá nič na dorenderovanie.")
            variants = json.loads(planf.read_text(encoding="utf-8"))
            vf = p(cfg, "output") / song / f"variants-{batch}.json"
            hotove = json.loads(vf.read_text(encoding="utf-8")) if vf.exists() else []
            typ = (hotove[0].get("typ") if hotove else None) or typ
        else:
            variants = plan_variants(cfg, song, hooks, n, seed=f"{song}-{batch}")
            if vzorka and not preview and vzorka < len(variants):
                vz = vyber_vzorku(variants, vzorka)
                ids = {v["video_id"] for v in vz}
                planf.parent.mkdir(parents=True, exist_ok=True)
                planf.write_text(json.dumps([v for v in variants if v["video_id"] not in ids], ensure_ascii=False, indent=1), encoding="utf-8")
                print(f"  skúšobná vzorka: {len(vz)} z {len(variants)} videí (zvyšok čaká na „Dorenderovať zvyšok dávky“)")
                variants = vz

    with pipeline_runs.track(_tracker, "footage", "Výber záberov z knižnice", f"Kandidáti pred výberom: {len(variants)}"):
        try:  # render používa iba hotový katalóg; import a sťahovanie sú samostatné príkazy
            import zabery
            chcel = len(variants)
            variants = zabery.apply_to_variants(cfg, variants, record=not preview)
            if vzorka and not preview and not pokracuj and len(variants) < chcel and planf.exists():
                # video zo vzorky sa nevyrobí (málo záberov k jeho téme): nahradí ho ďalšie z plánu, nech je vzorka úplná
                zvysok = json.loads(planf.read_text(encoding="utf-8"))
                for _ in range(3):
                    if len(variants) >= chcel or not zvysok:
                        break
                    skus, zvysok = zvysok[:chcel - len(variants)], zvysok[chcel - len(variants):]
                    variants += zabery.apply_to_variants(cfg, skus, record=True, uz_v_davke=variants)
                planf.write_text(json.dumps(zvysok, ensure_ascii=False, indent=1), encoding="utf-8")
        except ImportError:
            _tracker.log("Modul zabery sa nepodarilo importovať; render pokračuje bez automatického výberu.", "warning")

    print(f"=== dávka {batch} ({'NÁHĽAD 540x960' if preview else 'TEST' if typ == 'test' else 'VYDANIE'}) · {song} ===")
    outdir = p(cfg, "output") / song / ("preview" if preview else "")
    outdir.mkdir(parents=True, exist_ok=True)
    audio = find_audio(d)
    for i, v in enumerate(variants, 1):
        v["batch"], v["typ"] = batch, typ
        out = outdir / f"{batch}_{v['video_id']}.mp4"
        v["file"] = str(out)
        if out.exists():
            print(f"  [{i}/{len(variants)}] {out.name} (už existuje)")
            _tracker.artifact(out, "video", f"{out.name} (už existuje)")
            continue
        _beh_pokrok(i, len(variants), f"render {batch}: video {i}/{len(variants)}")
        print(f"  [{i}/{len(variants)}] {out.name}  {v['hook_id']} · {Path(v['clip']).name} · {v['overlay'][:40]}")
        video_started = time.monotonic()
        video_stage = _tracker.stage_start("render_video", f"Video {i}/{len(variants)} · {v['video_id']}",
                                           f"Záber: {Path(v.get('clip', '')).name}; hook: {v.get('hook_id', '')}")
        try:
            render_one(cfg, al, v, audio, out, preview)
            if out.exists():
                _tracker.artifact(out, "video", out.name)
                import report_videa
                rep_md = report_videa.zapis(out, v)
                if rep_md:
                    _tracker.artifact(rep_md, "report", rep_md.name)
            _tracker.stage_finish(video_stage, "ok", duration_s=time.monotonic() - video_started)
        except NedostZaberov as e:
            print(f"  ! video sa nevyrobí: {e}")
            _tracker.log(f"Video {v.get('video_id', '')} preskočené: {e}", "warning", "autocut")
            _tracker.stage_finish(video_stage, "warning", str(e), time.monotonic() - video_started)
            out.with_suffix(".ass").unlink(missing_ok=True)
            v["preskocene"] = True
        except BaseException as e:
            _tracker.stage_finish(video_stage, "error", f"{type(e).__name__}: {e}", time.monotonic() - video_started)
            raise
    if not preview:
        variants = [v for v in variants if not v.get("preskocene")]
        if not variants and not pokracuj:
            sys.exit("Nevyrobilo sa ani jedno video: v katalógu nie je dosť k sebe patriacich záberov "
                     "(pozri riadky s „!“ vyššie). Skús „Nájsť nové zábery“ v karte Zábery a potom znova.")
    if preview:
        print(f"  -> náhľad {len(variants)} videí v {outdir} (nezapisuje sa do logu ani dávok)")
        for v in variants:
            if Path(v.get("file", "")).exists():
                _tracker.artifact(v["file"], "preview", Path(v["file"]).name)
        return variants
    with pipeline_runs.track(_tracker, "save_manifest", "Uloženie dávky a metadát", f"Počet výstupov: {len(variants)}"):
        if pokracuj:
            planf.unlink(missing_ok=True)
            variants = hotove + variants
        txt = json.dumps(variants, ensure_ascii=False, indent=1)
        manifest = outdir / f"variants-{batch}.json"
        manifest.write_text(txt, encoding="utf-8")
        (outdir / "variants.json").write_text(txt, encoding="utf-8")  # posledná dávka, z nej berie publish
        _tracker.artifact(manifest, "manifest", manifest.name)
        if not pokracuj:
            register_batch(cfg, batch, typ, song, len(variants))
    print(f"  -> dávka {batch}: {len(variants)} videí v {outdir} (súbory {batch}_*.mp4)")
    return variants


def cmd_render(cfg: dict, song: str, n: int | None = None, typ: str = "test", preview: bool = False,
               vzorka: int | None = None, pokracuj: str | None = None) -> list[dict]:
    """Pozorovateľný vstup render pipeline; pripája sa k behu GUI, alebo vytvorí CLI report."""
    tracker, owner = pipeline_runs.current_run("Render videí", {"song": song, "typ": typ, "preview": preview,
                                                                  "vzorka": vzorka, "pokracuj": pokracuj})
    tracker.record("operation", operation="render", song=song, preview=bool(preview), typ=typ)
    try:
        result = _cmd_render_impl(cfg, song, n, typ, preview, vzorka, pokracuj, _tracker=tracker)
        if owner:
            tracker.finish("ok" if result else "warning", f"Vytvorených výstupov: {len(result)}; pieseň: {song}")
        return result
    except BaseException as exc:
        tracker.log(f"Render zlyhal: {type(exc).__name__}: {exc}", "error", "render")
        if owner:
            tracker.finish("error", f"{type(exc).__name__}: {exc}")
        raise


# --------------------------------------------------------------------------- schedule + publish

LOG_FIELDS = ["datum", "platforma", "piesen", "uryvok_text", "format", "video_url",
              "video_id", "hook_id", "caption_id", "zdroj_zaberu", "styl", "nika", "cta_type", "slot", "text_na_obrazovke", "klip", "cas_od", "cas_do",
              "popis", "postiz_post_id", "stav", "vytvorene", "batch", "typ",
              "screen_tpl", "caption_tpl", "caption_styl", "tag_set"]


def read_log(cfg: dict) -> list[dict]:
    f = p(cfg, "log_csv")
    if not f.exists():
        return []
    with open(f, encoding="utf-8-sig") as fh:
        return list(csv.DictReader(fh))


def write_log(cfg: dict, rows: list[dict]) -> None:
    f = p(cfg, "log_csv")
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix(".tmp")
    with open(tmp, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=LOG_FIELDS, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
    tmp.replace(f)


DAYS = {"mon": 0, "tue": 1, "wed": 2, "thu": 3, "fri": 4, "sat": 5, "sun": 6}


def load_slot_defs(cfg: dict) -> dict:
    f = p(cfg, "slots_csv") if "slots_csv" in cfg["paths"] else None
    if not f or not f.exists():
        return {}
    defs = {}
    with open(f, encoding="utf-8-sig") as fh:
        for r in csv.DictReader(fh):
            a, _, b = r["days"].lower().partition("-")
            lo, hi = DAYS[a[:3]], DAYS[(b or a)[:3]]
            days = set(range(lo, hi + 1)) if lo <= hi else set(range(lo, 7)) | set(range(0, hi + 1))
            defs[r["slot"]] = (days, dt.time.fromisoformat(r["time_local"]), r.get("timezone") or "Europe/Bratislava")
    return defs


def tiktok_accounts(cfg: dict) -> tuple[list[str], dict[str, str]]:
    """(TikTok účty v poradí z publish.buffer.ucty, nika -> účet). Bez účtov = jeden účet „tiktok“."""
    names, by_niche = [], {}
    for u in ((cfg.get("publish") or {}).get("buffer") or {}).get("ucty") or []:
        if str(u.get("siet", "")).lower() == "tiktok":
            nm = str(u.get("nazov") or "tiktok")
            if nm not in names:
                names.append(nm)
            for n in u.get("niky") or []:
                by_niche.setdefault(str(n), nm)
    return names or ["tiktok"], by_niche


def rozbeh_start(cfg: dict, today: dt.date | None = None, ulozit: bool = False) -> dt.date:
    """Prvý deň rozbehu účtov: schedule.rozbeh.zaciatok (YYYY-MM-DD), inak sa zapíše do strategy/rozbeh.json pri prvom
    plánovaní (automaticky, bez ručného zásahu)."""
    rb = (cfg.get("schedule") or {}).get("rozbeh") or {}
    today = today or dt.date.today()
    if rb.get("zaciatok"):
        return dt.date.fromisoformat(str(rb["zaciatok"]))
    f = Path(cfg["_dir"]) / "strategy" / "rozbeh.json" if cfg.get("_dir") else None
    if f and f.exists():
        try:
            return dt.date.fromisoformat(json.loads(f.read_text(encoding="utf-8"))["zaciatok"])
        except (ValueError, KeyError, OSError):
            pass
    if f and ulozit:
        try:
            f.write_text(json.dumps({"zaciatok": today.isoformat()}), encoding="utf-8")
        except OSError:
            pass
    return today


def limit_uctu(cfg: dict, day: dt.date, idx: int, n_acc: int, zaciatok: dt.date) -> int:
    """Koľko videí smie ten deň zverejniť účet s poradím idx. Zahriatie nových účtov (schedule.rozbeh):
    prvé rozbeh_dni dní len start_spolu videí denne spolu na všetky účty (1–2 na účet, účet s 2 videami sa strieda),
    potom po_rozbehu_na_ucet a každé krok_dni dní o 1 viac na účet, až do na_ucet_denne. Bez rozbehu = na_ucet_denne."""
    sc = cfg.get("schedule") or {}
    cil = int(sc.get("na_ucet_denne") or 0)
    rb = sc.get("rozbeh") or {}
    if not rb or not cil:
        return cil
    k = max(0, (day - zaciatok).days)
    dni = int(rb.get("rozbeh_dni", 7))
    if k < dni:
        spolu = int(rb.get("start_spolu", 4))
        base, extra = divmod(spolu, n_acc)
        return min(cil, base + (1 if (idx - k) % n_acc < extra else 0))
    krok = max(1, int(rb.get("krok_dni", 2)))
    return min(cil, int(rb.get("po_rozbehu_na_ucet", 2)) + (k - dni) // krok)


def weekly_count(cfg: dict, song: str) -> int:
    """Veľkosť týždennej dávky: súčet denných limitov účtov na 7 dní (schedule.na_ucet_denne, s rozbehom), inak song.yaml videos."""
    pa = int((cfg.get("schedule") or {}).get("na_ucet_denne") or 0)
    if pa:
        n = len(tiktok_accounts(cfg)[0])
        z = rozbeh_start(cfg)
        d0 = max(dt.date.today(), z)
        return sum(limit_uctu(cfg, d0 + dt.timedelta(days=i), a, n, z) for i in range(7) for a in range(n))
    return song_meta(cfg, song).get("videos", cfg.get("render", {}).get("videos_per_song", 15))


def assign_times(cfg: dict, order: list[dict], start: dt.date | None, taken: set[str],
                 taken_niches: dict[str, str] | None = None) -> list[dt.datetime]:
    """Each video gets the earliest free time of its caption's slot (posting_slots.csv); max per_day a day.
    S schedule.na_ucet_denne: každý TikTok účet má vlastný limit za deň a časy casy_uctov (+ posun_uctov_min
    podľa poradia účtu, nech sa účty nepostujú v tú istú minútu); sloty popisov sa vtedy nepoužijú."""
    defs = load_slot_defs(cfg)
    sc = cfg["schedule"]
    tz = ZoneInfo(sc.get("timezone", "Europe/Bratislava"))
    now = dt.datetime.now(tz)
    day0 = start or now.date()  # bez --start: už dnes, ak je čas aspoň predstih_min dopredu
    earliest = None if start else now + dt.timedelta(minutes=int(sc.get("predstih_min", 90)))
    per_acc = int(sc.get("na_ucet_denne") or 0)
    per_day = per_acc or sc.get("per_day", 2)
    accs, by_niche = tiktok_accounts(cfg)
    shift = int(sc.get("posun_uctov_min", 15))
    zaciatok = rozbeh_start(cfg, day0, ulozit=True) if per_acc else day0
    acc_times = [dt.time.fromisoformat(t) for t in sc.get("casy_uctov") or sc.get("times", ["18:00"])]

    def key(d: dt.date, niche: str):
        return (d, by_niche.get(niche, accs[0])) if per_acc else d

    jit = int(sc.get("jitter_min", 0))  # náhodný (deterministický podľa videa) posun ±jitter_min, nech to nevyzerá ako stroj

    def jitter(video_id: str, t: dt.datetime) -> dt.datetime:
        if jit <= 0:
            return t
        h = int(hashlib.sha1(f"{video_id}|{t.date()}".encode()).hexdigest(), 16)
        return t + dt.timedelta(minutes=h % (2 * jit + 1) - jit)

    def acc_of_time(t: dt.datetime) -> str | None:
        """Účet naplánovaného videa bez niky podľa posunu jeho času (každý účet má časy + posun_uctov_min, ±jitter_min)."""
        for i, a in enumerate(accs):
            base = dt.datetime.combine(t.date(), dt.time(), tzinfo=t.tzinfo)
            for at in acc_times:
                c = base.replace(hour=at.hour, minute=at.minute) + dt.timedelta(minutes=shift * i)
                if abs((t - c).total_seconds()) <= jit * 60:
                    return a
        return None

    used = set(taken)
    used_dt = []
    for t in taken:
        try:
            used_dt.append(dt.datetime.fromisoformat(t))
        except ValueError:
            pass
    per: dict = {}
    for t in taken:
        try:
            d = dt.datetime.fromisoformat(t).date()
        except ValueError:
            continue
        n = (taken_niches or {}).get(t, "")
        k = key(d, n)
        if per_acc and not n:
            k = (d, acc_of_time(dt.datetime.fromisoformat(t)) or accs[0])
        per[k] = per.get(k, 0) + 1
    default = [dt.time.fromisoformat(t) for t in sc.get("times", ["18:00"])]
    out = []
    seasons = {}
    for niche, (a, b) in (cfg.get("seasonal") or {}).items():
        seasons[niche] = (tuple(map(int, a.split("-"))), tuple(map(int, b.split("-"))))

    def in_season(niche: str, d: dt.date) -> bool:
        if niche not in seasons:
            return True
        (am, ad), (bm, bd) = seasons[niche]
        md = (d.month, d.day)
        return (am, ad) <= md <= (bm, bd) if (am, ad) <= (bm, bd) else md >= (am, ad) or md <= (bm, bd)

    for v in order:
        slot = (v.get("caption_row") or {}).get("slot", "")
        niche = (v.get("caption_row") or {}).get("niche", "")
        day = day0
        while True:
            if (day - day0).days > 400:
                raise SystemExit(f"Nenašiel som termín pre {v['video_id']} (nika {niche}).")
            if per_acc and in_season(niche, day):
                # video bez niky: účet s najmenej videami v ten deň (Buffer ho dá na najmenej vyťažený účet)
                opts = [by_niche.get(niche, accs[0])] if niche else sorted(accs, key=lambda a: per.get((day, a), 0))
                hit = None
                for acc in opts:
                    if per.get((day, acc), 0) >= limit_uctu(cfg, day, accs.index(acc), len(accs), zaciatok):
                        continue
                    off = dt.timedelta(minutes=shift * accs.index(acc))
                    free = [c for c in (dt.datetime.combine(day, tm, tzinfo=tz) + off for tm in acc_times[:per_acc])
                            if not any(abs((c - u).total_seconds()) <= jit * 60 for u in used_dt)
                            and (earliest is None or jitter(v["video_id"], c) > earliest)]
                    if free:
                        hit = (acc, jitter(v["video_id"], free[0]))
                        break
                if hit:
                    out.append(hit[1])
                    used.add(hit[1].isoformat())
                    used_dt.append(hit[1])
                    per[(day, hit[0])] = per.get((day, hit[0]), 0) + 1
                    break
            elif not per_acc and per.get(key(day, niche), 0) < per_day and in_season(niche, day):
                if slot in defs:
                    days, tm, zone = defs[slot]
                    cands = [dt.datetime.combine(day, tm, tzinfo=ZoneInfo(zone))] if day.weekday() in days else []
                else:
                    cands = [dt.datetime.combine(day, tm, tzinfo=tz) for tm in default]
                free = [c for c in cands if c.isoformat() not in used and (earliest is None or c > earliest)]
                if free:
                    out.append(free[0])
                    used.add(free[0].isoformat())
                    per[key(day, niche)] = per.get(key(day, niche), 0) + 1
                    break
            day += dt.timedelta(days=1)
    return out


def caption(cfg: dict, v: dict, i: int) -> str:
    """Popis + hashtagy; čo neprejde PR-bezpečnosťou (bezpecnost.yaml), nahradí sa bezpečným."""
    return bezpecnost.oprav_popis(cfg, v, _caption(cfg, v, i), i)


def _caption(cfg: dict, v: dict, i: int) -> str:
    cr = v.get("caption_row")
    if cr and (cr.get("caption") or "").strip():
        tags = (cr.get("hashtags") or "").strip()
        return (cr["caption"].strip().format(title=v["title"], uryvok=v["uryvok_text"]) + ("\n\n" + tags if tags else "")).strip()
    meta = song_meta(cfg, v["song"])
    tpls = meta.get("captions") or cfg.get("captions") or ["{title} – LaVide"]
    tags = meta.get("hashtags") or cfg.get("hashtags") or ""
    return (tpls[i % len(tpls)].format(title=v["title"], uryvok=v["uryvok_text"]) + ("\n\n" + tags if tags else "")).strip()


class Postiz:
    def __init__(self, cfg: dict):
        import requests

        self.rq = requests
        pc = cfg["postiz"]
        self.base = pc.get("base_url", "https://api.postiz.com/public/v1").rstrip("/")
        self.key = os.environ.get("POSTIZ_API_KEY") or sys.exit("Chýba POSTIZ_API_KEY (premenná prostredia).")
        self.per_hour = pc.get("requests_per_hour", 30)
        self.calls: list[float] = []

    def _wait(self):
        now = time.time()
        self.calls = [c for c in self.calls if now - c < 3600]
        if len(self.calls) >= self.per_hour:
            pause = 3600 - (now - self.calls[0]) + 2
            print(f"  limit API {self.per_hour}/h: čakám {pause / 60:.0f} min ...")
            time.sleep(pause)
        self.calls.append(time.time())

    def req(self, method: str, path: str, **kw):
        self._wait()
        r = self.rq.request(method, self.base + path, headers={"Authorization": self.key}, timeout=300, **kw)
        if r.status_code >= 400:
            raise SystemExit(f"Postiz {method} {path}: {r.status_code} {r.text[:400]}")
        return r.json() if r.text else {}

    def integrations(self):
        return self.req("GET", "/integrations")

    def upload(self, f: Path) -> dict:
        with open(f, "rb") as fh:
            return self.req("POST", "/upload", files={"file": (f.name, fh, "video/mp4")})

    def post(self, body: dict):
        return self.req("POST", "/posts", json=body)

    def post_analytics(self, post_id: str, days: int):
        return self.req("GET", f"/analytics/post/{post_id}", params={"date": days})


def platform_settings(cfg: dict, platform: str, v: dict, cap: str) -> dict:
    pc = cfg["postiz"]["platforms"][platform]
    t = pc["type"]
    if t == "tiktok":
        return {"__type": "tiktok", "title": cap[:90],
                "privacy_level": pc.get("privacy_level", "PUBLIC_TO_EVERYONE"),
                "duet": True, "stitch": True, "comment": True, "autoAddMusic": "no",
                "brand_content_toggle": False, "brand_organic_toggle": False,
                "video_made_with_ai": False,
                "content_posting_method": pc.get("content_posting_method", "UPLOAD")}
    if t in {"instagram", "instagram-standalone"}:
        return {"__type": t, "post_type": "post", "collaborators": []}
    if t == "youtube":
        top = (v.get("overlay") or "").split("|")[0].strip().lower()
        title = f"{top} · {v['title']}" if top else f"{v['title']} · LaVide"
        return {"__type": "youtube", "title": title[:100], "type": pc.get("visibility", "public"),
                "selfDeclaredMadeForKids": "no", "tags": [{"value": "LaVide", "label": "LaVide"}]}
    return {"__type": t}


def publish_mode(cfg: dict) -> str:
    """manual = bezplatná zložka na zverejnenie z mobilu; postiz = pôvodný plánovač. Bez sekcie publish ostáva postiz."""
    return (cfg.get("publish") or {}).get("mode", "postiz" if "postiz" in cfg else "manual")


def enabled_platforms(cfg: dict) -> list[str]:
    if publish_mode(cfg) == "manual":
        return list((cfg.get("publish") or {}).get("platforms") or ["tiktok", "instagram", "youtube"])
    return [k for k, v in cfg["postiz"]["platforms"].items() if v.get("enabled", True)]


def is_planned(r: dict) -> bool:
    return bool(r.get("postiz_post_id")) or r.get("stav") in ("rucne", "publikovane")


def log_row(v: dict, t: dt.datetime, pl: str, cap: str, pid: str, stav: str, stamp: str) -> dict:
    cr = v.get("caption_row") or {}
    return {"datum": t.isoformat(), "platforma": pl, "piesen": v["title"], "uryvok_text": v["uryvok_text"],
            "format": v["format"], "video_url": "", "video_id": v["video_id"], "hook_id": v["hook_id"],
            "zdroj_zaberu": v.get("zdroj", ""), "styl": v["style"].get("name", ""),
            "nika": cr.get("niche", ""), "caption_id": cr.get("hook_id", ""),
            "cta_type": cr.get("cta_type", ""), "slot": cr.get("slot", ""),
            **{k: cr.get(k, "") for k in ("screen_tpl", "caption_tpl", "caption_styl", "tag_set")},
            "text_na_obrazovke": v["overlay"], "klip": Path(v["clip"]).name,
            "cas_od": v["start"], "cas_do": v["end"], "popis": cap.replace("\n", " "),
            "postiz_post_id": pid, "stav": stav, "vytvorene": stamp,
            "batch": v.get("batch", ""), "typ": v.get("typ", "")}


def publish_folder(cfg: dict) -> Path:
    v = Path(os.path.expandvars(os.path.expanduser((cfg.get("publish") or {}).get("folder") or "output/na-publikovanie")))
    return v if v.is_absolute() else (cfg["_dir"] / v).resolve()


def load_approval(cfg: dict, song: str) -> dict[str, int]:
    """Schválenie videí z ovládacieho panela (gui.py): output/<pieseň>/schvalenie.json -> {video_id: 1 ÁNO | 0 NIE}."""
    f = p(cfg, "output") / song / "schvalenie.json"
    try:
        return {k: int(v) for k, v in (json.loads(f.read_text(encoding="utf-8")).get("hlasy") or {}).items()}
    except (OSError, ValueError, AttributeError):
        return {}


def set_votes(cfg: dict, song: str, votes: dict[str, int]) -> None:
    f = p(cfg, "output") / song / "schvalenie.json"
    try:
        d = json.loads(f.read_text(encoding="utf-8"))
        if not isinstance(d.get("hlasy"), dict):
            d = {"hlasy": {}}
    except (OSError, ValueError, AttributeError):
        d = {"hlasy": {}}
    d["hlasy"].update(votes)
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")


def approval_mode(cfg: dict) -> tuple[str, float]:
    """(režim, okno na veto v h): auto = video bez hlasu ide von po okne (NIE ho zastaví), ano = len s ÁNO."""
    pc = cfg.get("publish") or {}
    mode = str(pc.get("schvalovanie") or "ano").lower()  # predvolene len po ÁNO
    return ("auto" if mode == "auto" else "ano"), float(pc.get("veto_okno_h", 20))


def made_at(v: dict) -> dt.datetime | None:
    try:
        return dt.datetime.fromtimestamp(Path(v.get("file", "")).stat().st_mtime)
    except (OSError, ValueError):
        return None


def publishable(cfg: dict, variants: list[dict], ap: dict[str, int], only_approved: bool,
                now: dt.datetime | None = None) -> tuple[list[dict], int]:
    """(videá na zverejnenie, koľko ešte čaká v okne na veto). NIE sa nezverejní nikdy.
    only_approved (panel, automatika) podľa režimu: ano = len ÁNO; auto = ÁNO + bez hlasu po uplynutí okna."""
    if not only_approved:
        return [v for v in variants if ap.get(v["video_id"]) != 0], 0
    mode, okno = approval_mode(cfg)
    now = now or dt.datetime.now()
    out, waiting = [], 0
    for v in variants:
        h = ap.get(v["video_id"])
        if h == 1:
            out.append(v)
        elif h is None and mode == "auto":
            t = made_at(v)
            if t and now - t >= dt.timedelta(hours=okno):
                out.append(v)
            else:
                waiting += 1
    return out, waiting


def cmd_publish(cfg: dict, song: str, start: str | None, confirm: bool, only_approved: bool = False) -> None:
    outdir = p(cfg, "output") / song
    vf = outdir / "variants.json"
    if not vf.exists():
        sys.exit("Najprv spusti render.")
    variants = json.loads(vf.read_text(encoding="utf-8"))
    ap = load_approval(cfg, song)
    unsafe = [v for v in variants if ap.get(v["video_id"]) != 0 and bezpecnost.video_ok(v)]
    if unsafe:  # text na obrazovke alebo nika neprejde: ako NIE (automatika stiahne z plánu a vyrobí náhradu)
        set_votes(cfg, song, {v["video_id"]: 0 for v in unsafe})
        ap = load_approval(cfg, song)
        print(f"  ! PR-bezpečnosť: {len(unsafe)} videí sa nezverejní (dôvod v karte Bezpečnosť), vyrobí sa náhrada")
    accs_, by_niche_ = tiktok_accounts(cfg)
    if len(accs_) > 1 and by_niche_:  # každý účet má svoju niku: video bez niky účtu sa nezverejní nikde
        stray = [v for v in variants if (v.get("caption_row") or {}).get("niche", "") not in by_niche_]
        if stray:
            print(f"  ! {len(stray)} videí nepatrí do niky žiadneho účtu, nezverejnia sa (účty zostávajú samostatné)")
            variants = [v for v in variants if v not in stray]
    before = len(variants)
    variants, waiting = publishable(cfg, variants, ap, only_approved)
    if before != len(variants):
        print(f"  schválenie: {len(variants)} z {before} videí ide na zverejnenie"
              + (f", {waiting} ešte čaká v okne na veto ({approval_mode(cfg)[1]:.0f} h od výroby)" if waiting else ""))
    log = read_log(cfg)
    done = {(r["video_id"], r["platforma"]) for r in log if is_planned(r)}
    manual = publish_mode(cfg) == "manual"
    platforms = enabled_platforms(cfg)
    todo = [v for v in variants if any((v["video_id"], pl) not in done for pl in platforms)]
    if not todo:
        print("  všetko už je v pláne")
        return
    order = interleave(todo)
    taken = {r["datum"] for r in log if r.get("datum")}
    taken_niches = {r["datum"]: r.get("nika", "") for r in log if r.get("datum")}
    when = assign_times(cfg, order, dt.date.fromisoformat(start) if start else None, taken, taken_niches)
    pairs = sorted(zip(when, order), key=lambda x: x[0])
    when, order = [w for w, _ in pairs], [o for _, o in pairs]
    acc_n = bezpecnost.ucet_niky(cfg)
    dup = bezpecnost.over_popisy_planu(cfg, [(acc_n[n], caption(cfg, v, i)) for i, v in enumerate(order)
                                             if (n := (v.get("caption_row") or {}).get("niche", "")) in acc_n])
    if dup:  # rovnaký popis na dvoch účtoch = signál spamu: chyba, nie varovanie
        sys.exit("Rovnaký popis na viacerých účtoch (každý účet musí mať vlastný):\n"
                 + "\n".join(f"  {d['text']}  [{', '.join(d['ucty'])}]" for d in dup))
    mode = "rucne" if manual else cfg["postiz"].get("post_type", "draft")
    print(f"  dávka {todo[0].get('batch', '?')}: {len(order)} videí × {len(platforms)} platformy, "
          + ("zverejníš z mobilu (zložka na publikovanie)" if manual else f"režim Postiz: {mode}"))
    for v, t in zip(order, when):
        print(f"   {t:%a %d.%m. %H:%M}  {v.get('batch', '')} {v['video_id']}  {v['overlay'][:40]}")
    if not confirm:
        print("\n  Suchý beh. Pridaj --confirm, keď chceš " + ("pripraviť zložku na zverejnenie." if manual else "nahrať do Postizu."))
        return
    if manual:
        publish_manual(cfg, order, when, platforms, done, log)
        return
    missing = [pl for pl in platforms if str(cfg["postiz"]["platforms"][pl].get("integration_id", "")).upper().startswith("DOPLN")]
    if missing:
        sys.exit(f"V config.yaml chýba integration_id pre: {', '.join(missing)}. Spusti `python lavide.py channels` "
                 "a ID vpíš do postiz.platforms, alebo platformu vypni (enabled: false).")
    pz = Postiz(cfg)
    stamp = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    for i, (v, t) in enumerate(zip(order, when)):
        media = pz.upload(Path(v["file"]))
        cap = caption(cfg, v, i)
        posts, pls = [], []
        for pl in platforms:
            if (v["video_id"], pl) in done:
                continue
            posts.append({"integration": {"id": cfg["postiz"]["platforms"][pl]["integration_id"]},
                          "value": [{"content": cap, "image": [{"id": media["id"], "path": media["path"]}]}],
                          "settings": platform_settings(cfg, pl, v, cap)})
            pls.append(pl)
        body = {"type": mode, "date": t.astimezone(dt.timezone.utc).isoformat().replace("+00:00", "Z"),
                "shortLink": False, "tags": [], "posts": posts}
        res = pz.post(body)
        ids = extract_post_ids(res, len(pls))
        for pl, pid in zip(pls, ids):
            log.append(log_row(v, t, pl, cap, pid, mode, stamp))
        write_log(cfg, log)  # after every video, so a crash loses nothing
        print(f"  ✓ {v['video_id']} -> {', '.join(pls)}")
    print(f"  -> log: {p(cfg, 'log_csv')}")
    write_tiktok_captions(cfg, log)


def cmd_zrus(cfg: dict, song: str, rq=None) -> int:
    """Zamietnuté (NIE) videá, ktoré už sú v pláne a ešte nevyšli: zmaže ich z Buffera, zo zložky na zverejnenie
    aj z logu (uvoľní termín pre náhradu). Vráti počet zrušených."""
    import publikovanie as pub

    rejected = {k for k, h in load_approval(cfg, song).items() if h == 0}
    if not rejected:
        print("  žiadne zamietnuté video v pláne")
        return 0
    key = ""
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent / "tools"))
        from buffer_fronta import api_key
        key = api_key()
    except Exception:  # noqa: BLE001
        pass
    if rq is None:
        import requests as rq
    tz = ZoneInfo(cfg["schedule"].get("timezone", "Europe/Bratislava"))
    folder = publish_folder(cfg)
    gone, errs = pub.zrus_videa(folder, rejected, tz, rq, key)
    for e in errs:
        print(f"  ! {e}")
    if gone:
        now = dt.datetime.now(tz)
        log = read_log(cfg)

        def future(r: dict) -> bool:
            try:
                return dt.datetime.fromisoformat(r["datum"]) > now
            except (KeyError, ValueError):
                return False
        keep = [r for r in log if not (r.get("video_id") in gone and future(r) and r.get("stav") != "publikovane")]
        write_log(cfg, keep)
        n = pub.write_plan(folder / "PLAN.md", keep, skip=pub.bf_done_keys(folder))
        pub.write_plan(p(cfg, "log_csv").with_name("na-zverejnenie.md"), keep, skip=pub.bf_done_keys(folder))
        print(f"  zrušené z plánu: {', '.join(sorted(gone))} (v pláne ostáva {n})")
    else:
        print("  zamietnuté videá nie sú v pláne (alebo už vyšli)")
    if errs:
        raise SystemExit(1)
    return len(gone)


def publish_manual(cfg: dict, order: list[dict], when: list[dt.datetime], platforms: list[str],
                   done: set, log: list[dict]) -> None:
    """Bezplatná cesta: MP4 + popisy do zložky na zverejnenie (synchronizuj ju do mobilu), plán do PLAN.md
    a strategy/na-zverejnenie.md (týždenný beh ho pushne, otvoríš ho aj v GitHub appke)."""
    import publikovanie as pub

    folder = publish_folder(cfg)
    stamp = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    items = []
    for i, (v, t) in enumerate(zip(order, when)):
        cap = caption(cfg, v, i)
        pls = [pl for pl in platforms if (v["video_id"], pl) not in done]
        items.append({"when": t, "video_id": v["video_id"], "file": v["file"], "caption": cap,
                      "title": v["title"], "overlay": v["overlay"]})
        for pl in pls:
            log.append(log_row(v, t, pl, cap, "", "rucne", stamp))
    pub.prepare_folder(folder, items, platforms)
    write_log(cfg, log)
    skip = pub.bf_done_keys(folder)
    n = pub.write_plan(folder / "PLAN.md", log, skip=skip)
    pub.write_plan(p(cfg, "log_csv").with_name("na-zverejnenie.md"), log, skip=skip)
    print(f"  -> {len(items)} videí v {folder} ({n} čaká na zverejnenie, prehľad v PLAN.md)")
    print(f"  -> log: {p(cfg, 'log_csv')}")
    publish_buffer(cfg)


def publish_buffer(cfg: dict) -> None:
    """publish.buffer.enabled: hneď doplní frontu Buffera (zverejní sa samo). Chyba Buffera nezastaví prípravu zložky."""
    sys.path.insert(0, str(Path(__file__).resolve().parent / "tools"))
    import buffer_fronta
    import requests

    if not buffer_fronta.buffer_cfg(cfg)["enabled"]:
        return
    if not buffer_fronta.api_key():
        print("  ! Buffer je zapnutý, ale chýba BUFFER_API_KEY v .env. Videá ostávajú v zložke na ručné zverejnenie.")
        return
    try:
        res = buffer_fronta.run(cfg, requests)
    except (RuntimeError, KeyError, requests.RequestException) as e:
        print(f"  ! Buffer: {e} (videá ostávajú v zložke, skús znova tlačidlom v karte Buffer)")
        return
    print(f"  -> Buffer: {sum(res['odoslane'].values())} naplánovaných, vo fronte: "
          + ", ".join(f"{k} {v}" for k, v in res["vo_fronte"].items()))
    try:
        cleanup_output(cfg)
    except OSError as e:
        print(f"  ! čistenie výstupov: {e}")


def write_tiktok_captions(cfg: dict, log: list[dict], now: dt.datetime | None = None) -> None:
    """Pri TikTok UPLOAD príde video do schránky bez popisu (TikTok ho v tomto režime zahodí).
    Zapíše strategy/tiktok-popisy.md: čas, video a popis na skopírovanie v appke (týždenný beh ho pushne na GitHub)."""
    if publish_mode(cfg) == "manual":
        return  # popisy sú v zložke na zverejnenie
    tc = cfg["postiz"]["platforms"].get("tiktok", {})
    if not tc.get("enabled", True) or tc.get("content_posting_method", "UPLOAD") != "UPLOAD":
        return
    now = now or dt.datetime.now(dt.timezone.utc)
    rows = []
    for r in log:
        if r.get("platforma") != "tiktok" or not r.get("datum"):
            continue
        try:
            t = dt.datetime.fromisoformat(r["datum"])
        except ValueError:
            continue
        if t.tzinfo is None:
            t = t.replace(tzinfo=dt.timezone.utc)
        if t >= now - dt.timedelta(days=1):
            rows.append((t, r))
    L = ["# TikTok popisy na skopírovanie", "",
         "Video príde do TikTok schránky bez popisu. V appke: otvor koncept, vlož popis, pridaj oficiálny zvuk LaVide, zverejni.",
         "TikTok drží najviac 5 nedokončených konceptov za 24 h a koncept zahodí po 24 h.", ""]
    for t, r in sorted(rows, key=lambda x: x[0]):
        L += [f"## {t:%a %d.%m. %H:%M} · {r.get('video_id', '')}", "",
              f"Text vo videu: {r.get('text_na_obrazovke', '')}", "", "```", r.get("popis", ""), "```", ""]
    f = p(cfg, "log_csv").with_name("tiktok-popisy.md")
    f.write_text("\n".join(L), encoding="utf-8")
    print(f"  -> {f} ({len(rows)} popisov)")


def interleave(vs: list[dict]) -> list[dict]:
    """Alternate hooks so consecutive posts differ (clean A/B comparison over time)."""
    by: dict[str, list[dict]] = {}
    for v in vs:
        by.setdefault(v["hook_id"], []).append(v)
    out = []
    while any(by.values()):
        for k in sorted(by, key=lambda k: -len(by[k])):
            if by[k]:
                out.append(by[k].pop(0))
    return out


def extract_post_ids(res, n: int) -> list[str]:
    items = res if isinstance(res, list) else res.get("posts") or res.get("data") or [res]
    ids = [str(x.get("postId") or x.get("id") or "") for x in items if isinstance(x, dict)]
    return (ids + [""] * n)[:n]


# --------------------------------------------------------------------------- stock footage


# Slovak lyric word stems -> English stock search themes (raw, phone-like phrasing)
THEMES = {
    "vlak": "train window", "stanic": "train station platform", "meska": "train station waiting",
    "dazd": "rain window", "prsi": "rain street", "auto": "car interior night", "jazd": "driving pov night",
    "brzd": "car dashboard night", "batoh": "backpack walking", "noc": "city night walk", "mesto": "city street night",
    "tvar": "person silhouette window", "pohlad": "looking out window", "kava": "coffee table",
    "izb": "bedroom lamp", "posta": "bed messy room", "skusk": "student desk notes", "kalendar": "notebook desk",
    "harmonogram": "desk planner", "telefon": "phone screen dark", "sprav": "texting phone night",
    "more": "sea shore", "lete": "summer evening", "zim": "snow street night", "sneh": "snow falling streetlight",
    "piat": "friday night city", "vecer": "evening street lights", "noci": "night street walk",
    "rano": "morning window light", "vlasy": "hair wind slow", "hudb": "headphones walking", "dusi": "lonely room night",
    "klavir": "piano keys", "gitar": "acoustic guitar", "bubn": "drum kit", "koncert": "small concert crowd",
    "rodin": "family house window", "dom": "house window night", "cest": "road trip", "les": "forest walk",
}
DEFAULT_THEMES = ["rain window", "city night walk", "car interior night", "train window"]
RAW_SUFFIX = ["pov", "handheld", "phone", "night"]
# kept out of the footage on purpose (smoking and alcohol close-ups)
AVOID = {"cigarette", "smoking", "smoke", "vape", "alcohol", "beer", "wine", "vodka", "whisky", "whiskey",
         "cocktail", "shot glass", "drunk", "drinking", "bar counter", "ashtray", "tobacco"}
GLOSSY = {"drone", "aerial", "timelapse", "time lapse", "cinematic", "studio", "green screen", "animation",
          "3d", "render", "slow motion", "business", "corporate", "model", "fashion", "ai generated", "abstract"}


def lyric_queries(cfg: dict, song: str, k: int = 6) -> list[str]:
    try:
        lines = read_lyrics(song_dir(cfg, song))
    except SystemExit:
        lines = []
    text = norm(" ".join(lines))
    hits: dict[str, int] = {}
    for stem, q in THEMES.items():
        c = text.count(stem)
        if c:
            hits[q] = hits.get(q, 0) + c
    qs = sorted(hits, key=lambda q: -hits[q])[:k]
    for q in DEFAULT_THEMES:
        if len(qs) >= k:
            break
        if q not in qs:
            qs.append(q)
    # rotate raw modifiers so results look like phone footage, not ads
    return [f"{q} {RAW_SUFFIX[i % len(RAW_SUFFIX)]}" if RAW_SUFFIX[i % len(RAW_SUFFIX)] not in q else q for i, q in enumerate(qs)]


def is_glossy(*texts: str) -> bool:
    t = " ".join(texts).lower().replace("-", " ")
    return any(g in t for g in GLOSSY | AVOID)


def cmd_stock(cfg: dict, song: str, per_query: int) -> None:
    """Stock je predvolene vypnutý (zabery.stock: false). Download portrait stock clips via the official Pexels / Pixabay APIs (free license for social use).
    Queries come from songs/<song>/song.yaml: stock_queries, else config stock.queries."""
    if not (cfg.get("zabery") or {}).get("stock", False):
        print("  stock je vypnutý (zabery.stock: false v config.yaml): používa sa Internet Archive a vlastné zábery")
        return
    import requests

    meta = song_meta(cfg, song)
    queries = meta.get("stock_queries") or lyric_queries(cfg, song) or cfg.get("stock", {}).get("queries", [])
    print("  hľadám: " + "; ".join(queries))
    base = p(cfg, "footage") / "stock"
    credits = base / "zdroje.csv"
    base.mkdir(parents=True, exist_ok=True)
    have = set()
    if credits.exists():
        with open(credits, encoding="utf-8") as fh:
            have = {r["subor"] for r in csv.DictReader(fh)}
    rows = []
    pex, pix = os.environ.get("PEXELS_API_KEY"), os.environ.get("PIXABAY_API_KEY")
    if not (pex or pix):
        sys.exit("Chýba PIXABAY_API_KEY (zadarmo, kľúč hneď po prihlásení na pixabay.com/api/docs). "
                 "Pexels je voliteľný. Bez kľúča: python tools/archive_fetch.py run (Wikimedia Commons).")
    for q in queries:
        folder = base / re.sub(r"[^a-z0-9]+", "-", norm(q)).strip("-")
        folder.mkdir(exist_ok=True)
        found = []
        if pex:
            r = requests.get("https://api.pexels.com/videos/search", headers={"Authorization": pex}, timeout=60,
                             params={"query": q, "orientation": "portrait", "size": "medium", "per_page": per_query * 2})
            r.raise_for_status()
            for vid in r.json().get("videos", []):
                files = [f for f in vid.get("video_files", []) if f.get("file_type") == "video/mp4"
                         and (f.get("height") or 0) >= 1280 and (f.get("height") or 0) > (f.get("width") or 0)]
                if files and 5 <= vid.get("duration", 0) <= 60 and not is_glossy(vid.get("url", ""), " ".join(t if isinstance(t, str) else "" for t in vid.get("tags", []))):
                    f = min(files, key=lambda f: abs(f["height"] - 1920))
                    found.append(("pexels", vid["id"], f["link"], vid.get("url", ""), vid.get("user", {}).get("name", "")))
        if pix and len(found) < per_query:
            r = requests.get("https://pixabay.com/api/videos/", timeout=60,
                             params={"key": pix, "q": q, "per_page": max(3, per_query * 2), "safesearch": "true"})
            r.raise_for_status()
            for h in r.json().get("hits", []):
                v = h.get("videos", {}).get("large") or h.get("videos", {}).get("medium") or {}
                if v.get("url") and 5 <= h.get("duration", 0) <= 60 and not is_glossy(h.get("tags", ""), h.get("pageURL", "")) \
                        and (v.get("height") or 0) >= (v.get("width") or 1) * 0.5:
                    found.append(("pixabay", h["id"], v["url"], h.get("pageURL", ""), h.get("user", "")))
        for src, vid_id, link, page, author in found[:per_query]:
            out = folder / f"{src}-{vid_id}.mp4"
            rel = str(out.relative_to(base))
            if rel in have or out.exists():
                continue
            print(f"  ↓ {q}: {out.name}")
            with requests.get(link, stream=True, timeout=300) as r:
                r.raise_for_status()
                with open(out, "wb") as fh:
                    for chunk in r.iter_content(1 << 20):
                        fh.write(chunk)
            rows.append({"subor": rel, "zdroj": src, "stranka": page, "autor": author, "hladanie": q,
                         "stiahnute": dt.date.today().isoformat()})
    new = not credits.exists()
    with open(credits, "a", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=["subor", "zdroj", "stranka", "autor", "hladanie", "stiahnute"])
        if new:
            w.writeheader()
        w.writerows(rows)
    print(f"  -> {len(rows)} nových klipov v {base}, licencie a autori v {credits.name}")


# --------------------------------------------------------------------------- metrics

METRIC_FIELDS = ["stiahnute", "batch", "video_id", "platforma", "postiz_post_id", "metrika", "hodnota", "sucet_za_obdobie"]


def cmd_metrics(cfg: dict, days: int) -> None:
    if publish_mode(cfg) == "manual":
        return cmd_metrics_free(cfg)
    log = read_log(cfg)
    rows = [r for r in log if r.get("postiz_post_id")]
    if not rows:
        print("  log je prázdny, nie je čo sťahovať")
        return
    pz = Postiz(cfg)
    stamp = dt.date.today().isoformat()
    out = p(cfg, "metrics_csv")
    if out.exists():  # starý súbor bez stĺpca batch: prepíš hlavičku
        with open(out, encoding="utf-8-sig", newline="") as fh:
            old = list(csv.DictReader(fh))
        if old and "batch" not in old[0]:
            bmap = {r["video_id"]: r.get("batch", "") for r in log}
            for r in old:
                r["batch"] = bmap.get(r["video_id"], "")
            with open(out, "w", newline="", encoding="utf-8") as fh:
                w = csv.DictWriter(fh, fieldnames=METRIC_FIELDS, extrasaction="ignore")
                w.writeheader()
                w.writerows(old)
    new = not out.exists()
    with open(out, "a", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=METRIC_FIELDS)
        if new:
            w.writeheader()
        for r in rows:
            try:
                data = pz.post_analytics(r["postiz_post_id"], days)
            except SystemExit as e:
                print(f"  ! {r['video_id']} {r['platforma']}: {e}")
                continue
            for m in data if isinstance(data, list) else []:
                total = sum(float(x.get("total") or 0) for x in m.get("data", [])) if m.get("data") else 0
                last = m["data"][-1].get("total") if m.get("data") else ""
                w.writerow({"stiahnute": stamp, "batch": r.get("batch", ""), "video_id": r["video_id"], "platforma": r["platforma"],
                            "postiz_post_id": r["postiz_post_id"], "metrika": m.get("label", ""),
                            "hodnota": last if last != "" else total, "sucet_za_obdobie": total})
    print(f"  -> {out}")


def append_metrics(cfg: dict, rows: list[dict]) -> None:
    out = p(cfg, "metrics_csv")
    new = not out.exists()
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "a", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=METRIC_FIELDS)
        if new:
            w.writeheader()
        w.writerows(rows)


def _past(iso: str, limit: dt.datetime) -> bool:
    try:
        t = dt.datetime.fromisoformat(iso)
    except ValueError:
        return False
    return (t if t.tzinfo else t.replace(tzinfo=dt.timezone.utc)) < limit


def cmd_metrics_free(cfg: dict) -> None:
    """Metriky bez Postizu: YouTube Data API (API kľúč), Instagram API (token), TikTok Display API (Sandbox aplikácia),
    zvyšok z strategy/metriky-rucne.csv (pri pripojenom TikToku z neho idú len čísla, ktoré API nedá, t. j. uloženia).
    Príspevky sa k video_id priradia podľa času a popisu; id a odkaz sa zapíšu do logu (stav publikovane)."""
    import requests

    import publikovanie as pub

    log = read_log(cfg)
    rows = [r for r in log if is_planned(r)]
    if not rows:
        print("  log je prázdny, nie je čo sťahovať")
        return
    pc = cfg.get("publish") or {}
    stamp = dt.date.today().isoformat()
    now = dt.datetime.now(dt.timezone.utc)
    out: list[dict] = []
    manual_pl = ["tiktok"]
    from_api: dict[tuple[str, str], set] = {}

    # 1) Buffer: čísla príspevkov, ktoré sme naplánovali (všetky účty, netreba TikTok aplikáciu)
    sys.path.insert(0, str(Path(__file__).resolve().parent / "tools"))
    import buffer_fronta
    bkey = buffer_fronta.api_key()
    from_buffer: set[tuple[str, str]] = set()
    if bkey and buffer_fronta.buffer_cfg(cfg)["enabled"]:
        try:
            bm = pub.bf_metrics(requests, bkey, publish_folder(cfg), now)
        except (RuntimeError, requests.RequestException) as e:
            print(f"  ! Buffer metriky: {e}")
            bm = []
        try:  # história účtov (všetky zverejnené TikToky) pre štartovací prah modelu, len čítanie
            import historia
            from zoneinfo import ZoneInfo
            hrows = historia.fetch(requests, bkey, cfg, ZoneInfo(cfg.get("schedule", {}).get("timezone", "Europe/Bratislava")))
            if hrows:
                historia.write(hrows)
                historia.write_report(hrows)
                print(f"  história účtov: {len(hrows)} TikTokov -> strategy/historia-prehlad.md")
        except Exception as e:  # noqa: BLE001 – história je len doplnok
            print(f"  ! história účtov: {e}")
        idx0 = {(r["platforma"], r["video_id"]): r for r in rows}
        for m in bm:
            r = idx0.get((m["platforma"], m["video_id"]))
            if r is None:
                continue
            if r.get("stav") == "rucne":
                r["stav"] = "publikovane"
            from_buffer.add((m["platforma"], m["video_id"]))
            for k, val in m["metrics"].items():
                from_api.setdefault((m["platforma"], m["video_id"]), set()).add(k)
                out.append({"stiahnute": stamp, "batch": r.get("batch", ""), "video_id": m["video_id"], "platforma": m["platforma"],
                            "postiz_post_id": r.get("postiz_post_id", ""), "metrika": k, "hodnota": val, "sucet_za_obdobie": val})
        print(f"  Buffer: čísla pre {len(from_buffer)} príspevkov")

    def apply(pl: str, posts: list[dict]) -> None:
        mine = [r for r in rows if r["platforma"] == pl]
        by_id = {po["id"]: po for po in posts}
        hit = {r["video_id"]: by_id[r["postiz_post_id"]] for r in mine if r.get("postiz_post_id") in by_id}
        rest = [r for r in mine if r["video_id"] not in hit and not r.get("postiz_post_id")]
        hit.update(pub.match_posts(rest, [po for po in posts if po["id"] not in {h["id"] for h in hit.values()}]))
        for r in mine:
            po = hit.get(r["video_id"])
            if not po:
                continue
            r.update({"postiz_post_id": po["id"], "video_url": po["url"], "stav": "publikovane"})
            if (pl, r["video_id"]) in from_buffer:
                continue  # čísla už prišli z Buffera, nezdvojovať
            for k, val in po["metrics"].items():
                if val not in (None, ""):
                    from_api.setdefault((pl, r["video_id"]), set()).add(k)
                    out.append({"stiahnute": stamp, "batch": r.get("batch", ""), "video_id": r["video_id"], "platforma": pl,
                                "postiz_post_id": po["id"], "metrika": k, "hodnota": val, "sucet_za_obdobie": val})
        due = [r for r in mine if r.get("stav") == "rucne" and _past(r.get("datum", ""), now - dt.timedelta(hours=6))]
        print(f"  {pl}: spárovaných {len(hit)} z {len(mine)}" + (f", {len(due)} zatiaľ nenájdených (nezverejnené?)" if due else ""))

    if "tiktok" in enabled_platforms(cfg):
        ck, cs = (os.environ.get(f"TIKTOK_{k}", "").strip() for k in ("CLIENT_KEY", "CLIENT_SECRET"))
        names = [str(u.get("nazov") or "") for u in (pc.get("buffer") or {}).get("ucty") or [] if u.get("siet") == "tiktok"]
        accs = pub.tiktok_accounts(dict(os.environ), names) if ck and cs else []
        posts: list[dict] = []
        for nazov, env_key, refresh in accs:  # všetky TikTok účty; každé video ide len na jeden, párovanie podľa času a popisu
            try:
                tok = pub.tiktok_access_token(requests, ck, cs, refresh, ROOT / ".env", env_key)
                got = pub.tiktok_posts(requests, tok)
                print(f"  tiktok {nazov}: {len(got)} videí")
                posts += got
            except (RuntimeError, requests.RequestException) as e:
                print(f"  ! TikTok {nazov}: {e} (ak token vypršal, pripoj účet znova v paneli: Nastavenie)")
        if posts:
            apply("tiktok", posts)
        elif not accs and not from_buffer:
            print("  TikTok: čísla idú z Buffera (kľúč v paneli → Nastavenie), inak ich vlož v karte Metriky")
    if "youtube" in enabled_platforms(cfg):
        key, ch = os.environ.get("YOUTUBE_API_KEY"), pc.get("youtube_channel_id") or os.environ.get("YOUTUBE_CHANNEL_ID")
        if key and ch and not str(ch).upper().startswith("DOPLN"):
            try:
                apply("youtube", pub.youtube_posts(requests, key, ch))
            except (RuntimeError, requests.RequestException) as e:
                print(f"  ! YouTube: {e}")
        else:
            print("  YouTube: chýba YOUTUBE_API_KEY alebo youtube_channel_id, čísla zapíš do metriky-rucne.csv")
            manual_pl.append("youtube")
    if "instagram" in enabled_platforms(cfg):
        tok = os.environ.get("IG_ACCESS_TOKEN")
        if tok:
            try:
                tok = pub.refresh_instagram_token(requests, tok, ROOT / ".env")
                apply("instagram", pub.instagram_posts(requests, tok, pc.get("instagram_api_version", "v23.0")))
            except (RuntimeError, requests.RequestException) as e:
                print(f"  ! Instagram: {e}")
        else:
            print("  Instagram: chýba IG_ACCESS_TOKEN, čísla zapíš do metriky-rucne.csv")
            manual_pl.append("instagram")
    mf = p(cfg, "log_csv").with_name("metriky-rucne.csv")
    man = pub.manual_metrics(pub.sync_manual(mf, rows, [x for x in manual_pl if x in enabled_platforms(cfg)], now))
    idx = {(r["platforma"], r["video_id"]): r for r in rows}
    for m in man:
        r = idx.get((m["platforma"], m["video_id"]))
        if r and m["url"]:
            r.update({"video_url": m["url"], "postiz_post_id": r.get("postiz_post_id") or m["post_id"], "stav": "publikovane"})
        for k, val in m["metrics"].items():
            if k in from_api.get((m["platforma"], m["video_id"]), ()):
                continue  # API dalo čerstvejšie číslo
            out.append({"stiahnute": stamp, "batch": (r or {}).get("batch", ""), "video_id": m["video_id"],
                        "platforma": m["platforma"], "postiz_post_id": (r or {}).get("postiz_post_id", "") or m["post_id"],
                        "metrika": k, "hodnota": val, "sucet_za_obdobie": val})
    print(f"  ručné metriky: {len(man)} vyplnených riadkov v {mf.name}")
    write_log(cfg, log)
    append_metrics(cfg, out)
    folder = publish_folder(cfg)
    if folder.exists():
        pub.write_plan(folder / "PLAN.md", log)
    pub.write_plan(p(cfg, "log_csv").with_name("na-zverejnenie.md"), log)
    print(f"  -> {len(out)} hodnôt do {p(cfg, 'metrics_csv')}")


# --------------------------------------------------------------------------- weights (Thompson sampling)

METRIC_ALIASES = {
    "views": ("views", "impressions", "plays", "video views", "zhliadnutia"),
    "shares": ("shares", "share", "zdielania", "zdieľania"),
    "saves": ("saves", "save", "bookmarks", "favorites", "ulozenia", "uloženia"),
}


PLATFORM_WEIGHT = {"tiktok": 1.0, "instagram": 0.5}  # zdieľania/uloženia majú len TikTok a IG; TikTok váži najviac


def consistent_saves(per: dict) -> dict:
    """Uloženia sú nepovinné. Na platforme, kde ich nemá každé video, sa vynechajú všetkým jej videám,
    aby videá s vyplnenými uloženiami neboli zvýhodnené. Úspech je potom len zo zdieľaní na 1000 zhliadnutí."""
    for pl in {p for _v, p in per}:
        cells = [c for (_v, p), c in per.items() if p == pl]
        if not all("saves" in c for c in cells):
            for c in cells:
                c.pop("saves", None)
    return per


def video_totals(log: list[dict], metrics: list[dict]) -> dict[str, dict]:
    """Per video_id: vážené views/shares/saves z platforiem, ktoré vracajú zdieľania alebo uloženia (YouTube nie,
    jeho zhliadnutia by riedili pomer). Z poslednej snímky každej metriky."""
    latest: dict[tuple, tuple[str, float]] = {}
    for m in metrics:
        try:
            val = float(m.get("hodnota") or 0)
        except ValueError:
            continue
        k = (m["video_id"], (m.get("platforma", "") or "").lower(), (m.get("metrika") or "").strip().lower())
        if k not in latest or m.get("stiahnute", "") >= latest[k][0]:
            latest[k] = (m.get("stiahnute", ""), val)
    per: dict[tuple, dict] = {}
    for (vid, plat, label), (_d, val) in latest.items():
        for key, names in METRIC_ALIASES.items():
            if label in names:
                per.setdefault((vid, plat), {})[key] = val
    consistent_saves(per)
    out: dict[str, dict] = {}
    for (vid, plat), c in per.items():
        if "shares" not in c and "saves" not in c:
            continue
        w = next((x for k, x in PLATFORM_WEIGHT.items() if k in plat), 0.0)
        if w <= 0:
            continue
        t = out.setdefault(vid, {"views": 0.0, "shares": 0.0, "saves": 0.0})
        for key in ("views", "shares", "saves"):
            t[key] += w * c.get(key, 0.0)
    return out


def recompute_weights(hooks: list[dict], log: list[dict], metrics: list[dict], today: dt.date,
                      warmup_days: int = 14, min_views: int = 100, drop_after: int = 6,
                      draws: int = 4000, floor: float = 0.1, seed: str = "", explore: float = 0.2,
                      report: dict | None = None) -> tuple[list[dict], list[str]]:
    """Thompson sampling over hooks (hooky.csv rows). Success of a video = shares+saves per 1000 views above
    the average of all measured videos. Returns (new hook rows, notes). Hooks with weight 0 stay 0."""
    notes: list[str] = []
    dates = [r["datum"][:10] for r in log if r.get("datum")]
    if not dates:
        return hooks, ["žiadne videá v logu, váhy ostávajú"]
    totals = video_totals(log, metrics)
    rates = {v: (t["shares"] + t["saves"]) / t["views"] * 1000 for v, t in totals.items() if t["views"] >= min_views}
    if not rates:
        return hooks, [f"žiadne video nemá aspoň {min_views} zhliadnutí, váhy ostávajú"]
    avg = sum(rates.values()) / len(rates)
    notes.append(f"priemer zdieľania+uloženia na 1000 zhliadnutí: {avg:.1f} ({len(rates)} videí)")
    vid_hook = {}
    for r in log:
        vid_hook[r.get("video_id")] = r.get("hook_id")
    stats: dict[str, list[int]] = {}  # hook_id -> [successes, failures]
    if report is not None:
        report.update({"avg": avg, "n_videos": len(rates), "stats": stats, "rates": rates, "vid_hook": vid_hook,
                       "before": {h["lyric_ref"]: h.get("vaha", "") for h in hooks}})
    for vid, rate in rates.items():
        hid = vid_hook.get(vid)
        if hid:
            s = stats.setdefault(hid, [0, 0])
            s[0 if rate > avg else 1] += 1
    rng = random.Random(f"{seed}{today.isoformat()}")
    by_song: dict[str, list[dict]] = {}
    for h in hooks:
        by_song.setdefault(h["piesen"], []).append(h)
    for song, rows in by_song.items():
        # každá pieseň začína s rovnakými váhami: warm-up sa počíta od jej prvého videa, nededí sa z iných piesní
        sd = [r["datum"][:10] for r in log if r.get("datum") and norm(r.get("piesen", "")) == norm(song)]
        if not sd:
            continue
        first = dt.date.fromisoformat(min(sd))
        if (today - first).days < warmup_days:
            notes.append(f"{song}: prvé {warmup_days} dní rovnaké váhy (od {first})")
            continue
        arms = [h for h in rows if float(h.get("vaha") or 0) > 0]
        for h in arms:
            s, f = stats.get(h["lyric_ref"], [0, 0])
            if s == 0 and s + f >= drop_after:
                h["vaha"] = "0"
                h["stav"] = (h.get("stav", "") + f" | vypadol po {s + f} videách bez úspechu ({today})").strip(" |")
                notes.append(f"{h['lyric_ref']}: vypadol ({s + f} videí, 0 úspechov)")
        arms = [h for h in arms if float(h["vaha"]) > 0]
        if len(arms) < 2:
            continue
        wins = {h["lyric_ref"]: 0 for h in arms}
        for _ in range(draws):
            draw = {h["lyric_ref"]: rng.betavariate(1 + stats.get(h["lyric_ref"], [0, 0])[0],
                                                    1 + stats.get(h["lyric_ref"], [0, 0])[1]) for h in arms}
            wins[max(draw, key=draw.get)] += 1
        raw = {k: max(floor / len(arms), w / draws) for k, w in wins.items()}
        tot = sum(raw.values())
        # pevný podiel na skúmanie: `explore` videí ide rovnomerne na všetky živé háčiky, nech sa neuviazne v lokálnom optime
        for h in arms:
            h["vaha"] = f"{((1 - explore) * raw[h['lyric_ref']] / tot + explore / len(arms)) * len(arms):.2f}"
            notes.append(f"{h['lyric_ref']}: váha {h['vaha']} (úspechy {stats.get(h['lyric_ref'], [0, 0])})")
    return hooks, notes


def write_summary(cfg: dict, hooks: list[dict], log: list[dict], notes: list[str], report: dict) -> None:
    """strategy/tyzden-sumar.md: čo sa zmenilo, pre analytické vlákno."""
    f = p(cfg, "log_csv").with_name("tyzden-sumar.md")
    L = [f"# Týždenný súhrn {dt.date.today()}", ""]
    L += [f"- {n}" for n in notes] + [""]
    if report:
        L += ["## Háčiky (vzorka = videá s aspoň minimom zhliadnutí)", "",
              "| háčik | pieseň | úspechy | neúspechy | váha predtým | váha teraz |", "|---|---|---|---|---|---|"]
        for h in hooks:
            s, fl = report["stats"].get(h["lyric_ref"], [0, 0])
            before = report["before"].get(h["lyric_ref"], "")
            mark = "" if before == h.get("vaha") else " ←"
            L.append(f"| {h['lyric_ref']} | {h['piesen']} | {s} | {fl} | {before} | {h.get('vaha', '')}{mark} |")
        niche = {r["video_id"]: r.get("nika", "") for r in log}
        agg: dict[str, list[float]] = {}
        for vid, rate in report["rates"].items():
            agg.setdefault(niche.get(vid) or "?", []).append(rate)
        L += ["", f"## Niky (priemer zdieľania+uložení na 1000 zhliadnutí; celkový priemer {report['avg']:.1f})", "",
              "| nika | videí | priemer |", "|---|---|---|"]
        for k, v in sorted(agg.items(), key=lambda x: -sum(x[1]) / len(x[1])):
            L.append(f"| {k} | {len(v)} | {sum(v) / len(v):.1f} |")
        bt: dict[str, int] = {}
        bm = {r["video_id"]: r.get("batch") or "?" for r in log}
        for vid in report["rates"]:
            bt[bm.get(vid, "?")] = bt.get(bm.get(vid, "?"), 0) + 1
        L += ["", "## Videá podľa dávky", ""] + [f"- {k}: {v}" for k, v in sorted(bt.items())]
    f.write_text("\n".join(L) + "\n", encoding="utf-8")
    print(f"  -> {f}")
    if report:
        top = sorted(report["stats"].items(), key=lambda x: -(x[1][0] + 1) / (sum(x[1]) + 2))[:5]
        V = [f"# Víťazi (automaticky, {dt.date.today()})", "",
             "Len východiskový bod pre nápady. Nová pieseň a jej váhy tým NIE sú ovplyvnené: každá pieseň začína s rovnakými váhami",
             "a 20 % videí ide vždy na skúmanie (config `weights.explore`), lebo žáner a publikum sa menia.", "",
             "| háčik | úspechy | neúspechy |", "|---|---|---|"] + [f"| {k} | {a} | {b} |" for k, (a, b) in top]
        (f.with_name("vitazi.md")).write_text("\n".join(V) + "\n", encoding="utf-8")


def drop_noisy(metrics: list[dict]) -> list[dict]:
    """Bez videí s podozrením na potlačený dosah (tools/dosah.py): nie sú výsledkom obsahu, model sa z nich neučí."""
    try:
        sys.path.insert(0, str(ROOT / "tools"))
        import dosah
        res = dosah.run()
    except Exception as e:  # noqa: BLE001 – váhy nesmú spadnúť kvôli dosahu
        print(f"  ! dosah: {e}")
        return metrics
    bad = dosah.noisy(res["videa"])
    if bad:
        print(f"  dosah: {len(bad)} videí s podozrením na potlačený dosah sa neučí (strategy/dosah-prehlad.md)")
    for a, s in res["ucty"].items():
        if s["stav"] != "ok":
            print(f"  ! účet {a}: {dosah.ODPORUCANIE[s['stav']]}")
    return [m for m in metrics if m.get("video_id") not in bad]


def cmd_weights(cfg: dict) -> None:
    hf = p(cfg, "hooks_csv")
    if not hf.exists():
        print("  hooky.csv chýba")
        return
    with open(hf, encoding="utf-8-sig", newline="") as fh:
        rd = csv.DictReader(fh)
        fields, hooks = rd.fieldnames, list(rd)
    mf = p(cfg, "metrics_csv")
    metrics = []
    if mf.exists():
        with open(mf, encoding="utf-8-sig", newline="") as fh:
            metrics = list(csv.DictReader(fh))
    log = read_log(cfg)
    metrics = drop_noisy(metrics)
    report: dict = {}
    hooks, notes = recompute_weights(hooks, log, metrics, dt.date.today(),
                                     explore=float((cfg.get("weights") or {}).get("explore", 0.2)), report=report)
    for n in notes:
        print("  " + n)
    write_summary(cfg, hooks, log, notes, report)
    tmp = hf.with_suffix(".tmp")
    with open(tmp, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        w.writerows(hooks)
    tmp.replace(hf)
    print(f"  -> {hf}")


def captions_batch(cfg: dict, song: str) -> None:
    """Never add new captions to production silently.

    New local candidates are generated and moderated in the GUI. Only explicitly
    approved rows are written to strategy/captions.csv, which the renderer reads.
    """
    cf = p(cfg, "captions_csv") if "captions_csv" in cfg.get("paths", {}) else None
    if not cf or not cf.exists():
        print("  captiony: zatiaľ nie sú schválené žiadne riadky; otvor Kontrola → Captiony")
        return
    try:
        with open(cf, encoding="utf-8-sig", newline="") as fh:
            count = sum(1 for row in csv.DictReader(fh) if norm(row.get("song", "")) == norm(song))
    except OSError:
        count = 0
    print(f"  captiony: používam {count} už schválených riadkov; nové návrhy sa moderujú v GUI")


# --------------------------------------------------------------------------- cli


def main() -> None:
    cmd = next((x for x in sys.argv[1:] if x in ("render", "release", "publish", "nahrad", "tyzden", "vzorka", "dorenderuj", "stock", "align", "hooks")), "")
    faza = {"render": "render", "release": "render", "nahrad": "render", "tyzden": "render", "vzorka": "render", "dorenderuj": "render",
            "publish": "planovanie",
            "stock": "stahovanie"}.get(cmd)
    if not faza:
        return _main()
    import beh
    with beh.beh(faza, f"lavide {cmd}"):
        _main()


def _main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", default=str(ROOT / "config.yaml"))
    sub = ap.add_subparsers(dest="cmd", required=True)
    for c in ("align", "hooks", "render", "publish", "release", "nahrad", "zrus"):
        s = sub.add_parser(c)
        s.add_argument("song")
        if c in ("render", "release"):
            s.add_argument("-n", type=int, help="počet videí")
        if c == "render":
            s.add_argument("--release", action="store_true", help="dávka je ostré vydanie (R01...), inak test (T01...)")
            s.add_argument("--preview", action="store_true", help="rýchly náhľad: 540x960, krátke, ultrafast, bez zápisu do logu")
        if c == "release":
            s.add_argument("--realign", action="store_true", help="znova spustiť Whisper aj keď je aligned.json aktuálny")
        if c in ("publish", "release"):
            s.add_argument("--start", help="prvý deň YYYY-MM-DD")
            s.add_argument("--confirm", action="store_true", help="naozaj pripraviť zložku na zverejnenie (alebo nahrať do Postizu)")
        if c == "publish":
            s.add_argument("--len-schvalene", action="store_true", help="len videá schválené v ovládacom paneli (ÁNO)")
    vz = sub.add_parser("vzorka", help="skúšobné videá: vyrenderuje len N rôznorodých videí z týždennej dávky, bez plánovania")
    vz.add_argument("--piesen"); vz.add_argument("-n", type=int, default=4)
    vz.add_argument("--len-archiv", action="store_true",
                    help="len zábery z Internet Archive (bez Pixabay/Pexels a vlastných), letterbox, rýchly strih")
    dr = sub.add_parser("dorenderuj", help="dorenderuje zvyšok dávky po schválení skúšobných videí")
    dr.add_argument("--piesen")
    sub.add_parser("vycisti", help="zmaže staré MP4 už nahraté do Buffera (ponechá posledné dávky)")
    st = sub.add_parser("stock", help="stiahne stock zábery (Pexels/Pixabay API)")
    st.add_argument("song")
    st.add_argument("--per-query", type=int, default=4)
    w = sub.add_parser("tyzden", help="týždenná údržba: metriky (a render ďalšej dávky, ak je pieseň v config weekly_song)")
    w.add_argument("--piesen", help="pieseň namiesto config weekly_song")
    w.add_argument("--bez-zverejnenia", action="store_true",
                   help="len vyrobí dávku; na zverejnenie ide až po schválení v ovládacom paneli (gui.py)")
    m = sub.add_parser("metrics")
    m.add_argument("--days", type=int, default=30)
    sub.add_parser("weights", help="prepočíta váhy háčikov v hooky.csv (Thompson sampling)")
    sub.add_parser("channels", help="vypíše ID kanálov v Postize")
    a = ap.parse_args()
    for stream in (sys.stdout, sys.stderr):  # Windows konzola (cp1252) nevie diakritiku
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    load_env(ROOT / ".env")
    config_path = Path(a.config).expanduser()
    if not config_path.is_file():
        sys.exit(
            f"Chýba konfiguračný súbor: {config_path}\n"
            "Spusť LaVide cez gui.bat v koreňovom priečinku projektu alebo obnov config.yaml zo zálohy."
        )
    cfg = load_config(config_path)
    if a.cmd == "align":
        cmd_align(cfg, a.song)
    elif a.cmd == "hooks":
        cmd_hooks(cfg, a.song)
    elif a.cmd == "nahrad":
        cmd_nahrad(cfg, a.song)
    elif a.cmd == "zrus":
        cmd_zrus(cfg, a.song)
    elif a.cmd == "render":
        cmd_render(cfg, a.song, a.n, typ="release" if a.release else "test", preview=a.preview)
    elif a.cmd == "publish":
        cmd_publish(cfg, a.song, a.start, a.confirm, a.len_schvalene)
    elif a.cmd == "release":
        print("1/4 zarovnanie textu"); _beh_krok("1/4 zarovnanie textu"); ensure_aligned(cfg, a.song, a.realign)
        print("2/4 háčiky"); cmd_hooks(cfg, a.song)
        print("3/4 render"); _beh_krok("3/4 render", "render"); cmd_render(cfg, a.song, a.n, typ="release")
        print("4/4 plán"); _beh_krok("4/4 plán zverejnenia", "planovanie"); cmd_publish(cfg, a.song, a.start, a.confirm)
    elif a.cmd == "vycisti":
        cleanup_output(cfg)
    elif a.cmd == "stock":
        cmd_stock(cfg, a.song, a.per_query)
    elif a.cmd == "tyzden":
        ws = a.piesen or cfg.get("weekly_song")
        print("1/4 metriky"); _beh_krok("1/4 metriky"); cmd_metrics(cfg, 30)
        print("2/4 váhy modelu"); _beh_krok("2/4 váhy modelu"); cmd_weights(cfg)
        if ws:
            print(f"3/4 popisy a háčiky pre {ws}"); _beh_krok("3/4 popisy a háčiky")
            captions_batch(cfg, ws)
            cmd_hooks(cfg, ws)
            print(f"4/4 videá pre {ws}"); _beh_krok("4/4 render videí", "render")
            cmd_render(cfg, ws, weekly_count(cfg, ws), typ="release")
            if a.bez_zverejnenia:
                print("  -> dávka čaká na schválenie v ovládacom paneli")
            else:
                cmd_publish(cfg, ws, None, confirm=True)
        if not os.environ.get("LAVIDE_GUI"):  # panel si zapisuje sám
            try:
                import dennik
                dennik.zapis("davka", "Týždenný beh (tyzden.bat)", f"pieseň {ws or '-'}", "ok")
            except OSError:
                pass
    elif a.cmd == "vzorka":
        ws = a.piesen or cfg.get("weekly_song")
        if not ws:
            sys.exit("Chýba pieseň (config weekly_song alebo --piesen).")
        print(f"1/2 popisy a háčiky pre {ws}"); _beh_krok("1/2 popisy a háčiky")
        captions_batch(cfg, ws)
        cmd_hooks(cfg, ws)
        if a.len_archiv:
            cfg = zapni_len_archiv(cfg)
        print(f"2/2 skúšobné videá pre {ws}"); _beh_krok("2/2 render skúšobných videí", "render")
        hotove = cmd_render(cfg, ws, weekly_count(cfg, ws), typ="release", vzorka=max(1, a.n))
        b = next((v.get("batch") for v in hotove or [] if v.get("batch")), "")
        if a.len_archiv and b and (p(cfg, "output") / ws / f"plan-{b}.json").exists():
            (p(cfg, "output") / ws / f"plan-{b}.len-archiv").write_text("1", encoding="utf-8")  # zvyšok dávky v tom istom režime
        print("  -> skúšobné videá čakajú na schválenie v ovládacom paneli")
    elif a.cmd == "dorenderuj":
        ws = a.piesen or cfg.get("weekly_song")
        if not ws:
            sys.exit("Chýba pieseň (config weekly_song alebo --piesen).")
        b = najdi_plan_zvysku(cfg, ws)
        if not b:
            sys.exit("Nie je čo dorenderovať: najprv vyrob skúšobné videá.")
        znacka = p(cfg, "output") / ws / f"plan-{b}.len-archiv"
        if znacka.exists():
            cfg = zapni_len_archiv(cfg)
        print(f"zvyšok dávky {b} pre {ws}"); _beh_krok("render zvyšku dávky", "render")
        cmd_render(cfg, ws, typ="release", pokracuj=b)
        znacka.unlink(missing_ok=True)
    elif a.cmd == "metrics":
        cmd_metrics(cfg, a.days)
    elif a.cmd == "weights":
        cmd_weights(cfg)
    elif a.cmd == "channels":
        if publish_mode(cfg) == "manual":
            sys.exit("channels je len pre Postiz (publish.mode: postiz).")
        for i in Postiz(cfg).integrations():
            print(f"  {i.get('identifier') or i.get('providerIdentifier')}: {i.get('name')}  id={i.get('id')}")


if __name__ == "__main__":
    main()
