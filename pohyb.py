"""Pohyb, prechody a výber úvodného záberu (len ffmpeg + numpy, bez ďalších knižníc).

- jemný zoom na dobe piesne (pulz), rýchly zoom / krátke rozmazanie / záblesk na strihu (nie na každom),
- pomalý Ken Burns na statických záberoch,
- úvodný záber = klip s najlepším skóre (jas, ostrosť, kontrast),
- typografia na účet (jeden font a umiestnenie, mimo spodných ~300 px).
Všetko je deterministické podľa video_id a vypnuteľné v config.yaml -> render.pohyb.
"""
from __future__ import annotations

import random
import subprocess

import numpy as np

DEFAULTS = {
    "pulz": True,           # jemný zoom na dobe
    "pulz_sila": 0.018,     # o koľko sa obraz priblíži (1.8 %)
    "pulz_trvanie_s": 0.22,
    "prechody": True,
    "prechod_pravdep": 0.55,  # na akom podiele strihov je prechod (zvyšok je hrubý strih)
    "uvod_podla_skore": True,
}
SAFE_BOTTOM = 300  # spodných ~300 px zakrýva UI TikToku


def settings(cfg: dict) -> dict:
    return {**DEFAULTS, **(cfg.get("render", {}).get("pohyb") or {})}


# ---------- doby ----------

def beat_grid(beats: list[float] | None) -> tuple[float, float] | None:
    """(perióda, fáza) z odhadnutých dôb; None keď tempo nie je spoľahlivé."""
    if not beats or len(beats) < 3:
        return None
    period = float(np.median(np.diff(beats)))
    if not 0.25 <= period <= 1.2:
        return None
    return period, float(beats[0])


def pulse_expr(grid: tuple[float, float] | None, amp: float, decay: float) -> str:
    """Prírastok zoomu (výraz v t): krátky záblesk priblíženia, ktorý doznie. Pri rýchlom tempe len každá 2. doba."""
    if not grid or amp <= 0:
        return ""
    period, phase = grid
    if period < 0.6:
        period *= 2
    return (f"{amp:.4f}*gte(t,{phase:.3f})*pow(max(0,1-mod(t-{phase:.3f}+{period * 1000:.3f},{period:.3f})/{decay:.3f}),2)")


# ---------- prechody ----------

def plan_transitions(n_cuts: int, seed: str, prob: float = 0.55) -> list[str | None]:
    """Druh prechodu pre každý strih: 'zoom' | 'blur' | 'flash' | None (hrubý strih). Nie na každom, nikdy dva záblesky po sebe."""
    rng = random.Random(seed + "|prechody")
    out: list[str | None] = []
    for _ in range(n_cuts):
        if rng.random() >= prob:
            out.append(None)
            continue
        kind = rng.choices(["zoom", "blur", "flash"], weights=[5, 3, 2])[0]
        if kind == "flash" and out and out[-1] == "flash":
            kind = "zoom"
        out.append(kind)
    return out


def cut_times(durs: list[float], fps: float) -> list[float]:
    """Časy strihov v hotovom videu (segmenty sú zrezané na celé snímky)."""
    t, out = 0.0, []
    for d in durs[:-1]:
        t += max(1, round(d * fps)) / fps
        out.append(round(t, 4))
    return out


def motion_filters(W: int, H: int, grid, cuts: list[float], kinds: list[str | None], s: dict) -> str:
    """Reťazec ffmpeg filtrov (s koncovou čiarkou alebo prázdny): zoom (pulz + zoom na strihu), rozmazanie, záblesk."""
    terms = []
    p = pulse_expr(grid, s["pulz_sila"], s["pulz_trvanie_s"]) if s["pulz"] else ""
    if p:
        terms.append(p)
    blur, flash = [], []
    for c, k in zip(cuts, kinds):
        if k == "zoom":  # rýchly zoom: po strihu sa obraz z +9 % rýchlo vráti
            terms.append(f"0.09*gte(t,{c:.3f})*pow(max(0,1-(t-{c:.3f})/0.26),2)")
        elif k == "blur":
            blur.append(f"between(t,{c - 0.07:.3f},{c + 0.09:.3f})")
        elif k == "flash":
            flash.append(f"gte(t,{c:.3f})*max(0,1-(t-{c:.3f})/0.12)")
    out = ""
    if terms:
        z = "1+" + "+".join(terms)
        out += (f"scale=w='trunc({W}*({z})/2)*2':h='trunc({H}*({z})/2)*2':eval=frame,crop={W}:{H},")
    if blur:
        out += f"gblur=sigma=9:enable='{'+'.join(blur)}',"
    if flash:
        out += f"eq=brightness='0.22*({'+'.join(flash)})':eval=frame,"
    return out


def kenburns(W: int, H: int, fps: int, dur: float, seed: str) -> str:
    """Pomalý Ken Burns na statickom zábere: zoom dnu alebo von a miernny posun, podľa seedu. Reťazec končí čiarkou."""
    rng = random.Random(seed + "|kb")
    frames = int(dur * fps) + 1
    zin = rng.random() < 0.6
    span = rng.uniform(0.08, 0.14)
    z = (f"1.0+{span:.3f}*on/{frames}" if zin else f"{1 + span:.3f}-{span:.3f}*on/{frames}")
    fx, fy = rng.uniform(0.3, 0.7), rng.uniform(0.3, 0.7)  # kam sa približuje (0..1)
    return (f"scale={W * 2}:{H * 2}:force_original_aspect_ratio=increase,crop={W * 2}:{H * 2},"
            f"zoompan=z='{z}':x='(iw-iw/zoom)*{fx:.2f}':y='(ih-ih/zoom)*{fy:.2f}':d={frames}:s={W}x{H}:fps={fps},")


# ---------- úvodný záber ----------

def frame_score(gray: np.ndarray) -> float:
    """0..1: stredný jas (ani tma, ani presvetlenie), ostrosť (energia hrán) a kontrast."""
    g = gray.astype(np.float32) / 255.0
    bright = 1.0 - min(1.0, abs(float(g.mean()) - 0.45) / 0.45)
    gx, gy = np.diff(g, axis=1), np.diff(g, axis=0)
    sharp = min(1.0, float((gx.var() + gy.var()) / 2) / 0.004)
    contrast = min(1.0, float(g.std()) / 0.25)
    return 0.3 * bright + 0.4 * sharp + 0.3 * contrast


def clip_score(path, ss: float, probe: float = 0.6) -> float:
    """Skóre snímky ~probe s po začiatku záberu; pri chybe 0 (klip sa len neuprednostní)."""
    w, h = 144, 256
    try:
        raw = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{ss + probe:.2f}", "-i", str(path), "-frames:v", "1",
                              "-vf", f"scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},format=gray",
                              "-f", "rawvideo", "-"], capture_output=True, timeout=30).stdout
        if len(raw) != w * h:
            return 0.0
        return frame_score(np.frombuffer(raw, dtype=np.uint8).reshape(h, w))
    except (OSError, subprocess.SubprocessError):
        return 0.0


def best_first(segs: list[tuple], scorer=None) -> list[tuple]:
    """Segmenty [(klip, ss, trvanie)]: klip s najlepším skóre ide prvý, trvania ostanú na svojich miestach
    (prvý záber je dlhší kvôli háčiku). Ostatné poradie sa nemení."""
    if len(segs) < 2:
        return segs
    scorer = scorer or (lambda s: clip_score(s[0], s[1]))
    i = max(range(len(segs)), key=lambda k: scorer(segs[k]))
    if i == 0:
        return segs
    durs = [s[2] for s in segs]
    order = [segs[i]] + [s for k, s in enumerate(segs) if k != i]
    return [(c, ss, d) for (c, ss, _), d in zip(order, durs)]


# ---------- typografia na účet ----------

def typo_for(cfg: dict, niche: str) -> dict:
    """Typografia účtu, ku ktorému patrí nika: config.yaml -> typografia: {<účet>: {font, size, x, y, align}}."""
    typ = cfg.get("typografia") or {}
    if not typ:
        return {}
    for a in (cfg.get("publish", {}).get("buffer", {}).get("ucty") or []):
        if niche and niche in (a.get("niky") or []) and a.get("nazov") in typ:
            return dict(typ[a["nazov"]])
    return dict(typ.get("_predvolene") or {})


def safe_y(y: int, n_lines: int, size: int, H: int = 1920, top_min: int = 300) -> int:
    """Posunie blok textu vyššie, aby jeho spodok nezasahoval do spodných ~300 px (UI TikToku)."""
    height = int(n_lines * size * 1.25)
    return max(top_min, min(y, H - SAFE_BOTTOM - height))
