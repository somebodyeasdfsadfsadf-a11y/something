"""Zostrih videa z viacerých záberov (2026-12-16): rýchle strihy do rytmu, jeden pomer strán, zjednotená farba,
kontrola zlých prestrihov na hotovom zostrihu.

Čo rieši (pripomienky používateľa 2026-12-16):
- strihy boli pomalé (4 až 6 záberov na 13 s, rovnaké dĺžky mimo rytmu) -> záber ~1,3 až 1,6 s, strih na dobe hudby,
  prvý záber dlhší (háčik), posledný doznie;
- zábery boli „vyosené“ (iný pomer strán v jednom videu, čierne okraje vnútri obrazu) -> všetky zábery sa orežú
  na spoločný pomer strán prvého záberu, bez pruhov medzi zábermi;
- farby nesedeli -> každý záber sa farebne dorovná k spoločnému cieľu (zisk na kanál R, G, B + gama na jas),
  záber, ktorý ani po dorovnaní nesedí (iná scéna, iné svetlo), sa do videa nedá;
- náhodné a zlé prestrihy -> poradie záberov podľa podobnosti farby a jasu (žiadny skok tma -> svetlo),
  hotový zostrih sa premeria (detekcia strihov a čiernych snímok) a záber, ktorý má strih alebo čiernu vnútri,
  sa vyhodí a zostrih sa zloží znova.
"""
from __future__ import annotations

import math
import subprocess
from pathlib import Path

# Predvolené hodnoty; prepisujú sa v config.yaml -> zostrih
DEFAULTS = {
    "zaber_s": 1.4,        # cieľová dĺžka záberu (s); štýl môže mať vlastnú (styles[].strih_s)
    "prvy_s": 2.0,         # prvý záber (háčik sa musí prečítať)
    "min_zaberov": 4,      # menej záberov (strihov) = video sa nevyrobí (radšej nič ako pomalý strih)
    "min_klipov": 4,       # najmenej rôznych klipov; každý klip (a každý úsek filmu) je vo videu najviac raz
    "max_zaberov": 12,
    "max_farba": 0.35,     # najväčšia vzdialenosť farby záberu od stredu videa (po dorovnaní); viac = záber nepatrí
    "max_jas": 0.30,       # najväčší rozdiel jasu záberu od mediánu videa (0-1)
    "max_zisk": 1.25,      # dorovnanie farby: zisk kanála najviac 1.25x (a najmenej 1/1.25)
}


def nastavenie(cfg: dict | None) -> dict:
    n = dict(DEFAULTS)
    n.update({k: v for k, v in ((cfg or {}).get("zostrih") or {}).items() if k in DEFAULTS and v is not None})
    return n


# --------------------------------------------------------------------------- plán strihov do rytmu


def plan_strihov(dur: float, zaber_s: float = 1.4, prvy_s: float = 2.0, doby: list[float] | None = None,
                 max_zaberov: int = 12) -> list[float]:
    """Dĺžky záberov (súčet = dur). Prvý záber ~prvy_s (háčik), ostatné rovnomerne ~zaber_s, každý strih pritiahnutý
    na najbližšiu dobu hudby (ak sú doby). Počet záberov najviac max_zaberov; pri menšom počte sú zábery dlhšie,
    ale rovnomerne po celom úryvku (nie jeden dlhý na konci)."""
    if dur <= prvy_s + 0.8:
        return [round(dur, 3)]
    n = 1 + max(1, round((dur - prvy_s) / zaber_s))
    n = max(2, min(max_zaberov, n))
    rest = (dur - prvy_s) / (n - 1)
    ciele = [prvy_s + j * rest for j in range(n - 1)]
    cuts: list[float] = []
    if doby:
        for t in ciele:
            od = (cuts[-1] if cuts else 0.0) + 0.6 * rest
            kand = [b for b in doby if od <= b <= dur - 0.6 * rest and abs(b - t) <= 0.5 * rest]
            cuts.append(min(kand, key=lambda b: abs(b - t)) if kand else t)
    else:
        cuts = ciele
    cuts = sorted(set(round(c, 3) for c in cuts))
    edges = [0.0, *cuts, dur]
    return [round(b - a, 3) for a, b in zip(edges, edges[1:])]


def doby_hudby(audio: Path | None, start: float, dur: float, meta: dict | None = None) -> list[float] | None:
    """Časy dôb v úryvku. Poradie zdrojov: ručné markery, BPM + prvý beat, automatická detekcia."""
    try:
        import beats
        meta = meta or {}
        manual = beats.grid_from_markers(meta.get("manual_beat_markers_s"), start, dur)
        if len(manual) >= 3:
            return manual
        bpm = float(meta.get("bpm") or 0)
        first = meta.get("prvy_doch_s", meta.get("first_beat_s"))
        if bpm > 0 and first is not None:
            grid = beats.grid_from_bpm(bpm, float(first), start, dur)
            if grid:
                return grid
        if not audio or not Path(audio).exists():
            return None
        result = beats.estimate_beats(beats.onset_envelope(audio, start, dur), dur)
        return result[0] if result else None
    except Exception:  # noqa: BLE001  detekcia nikdy nesmie zhodiť render
        return None


# --------------------------------------------------------------------------- farba a pomer strán


def pomer_skupina(w: int, h: int) -> str:
    """Rodina pomeru strán: 4:3 (staré filmy), 16:9 (širokouhlé), široké (2:1+), zvislé."""
    if not w or not h:
        return "?"
    r = w / h
    if r < 1:
        return "zvisle"
    if r < 1.5:
        return "4:3"
    if r < 1.95:
        return "16:9"
    return "siroke"


def profil(f: Path, od: float = 0.0, dlzka: float | None = None) -> dict | None:
    """Priemerná farba záberu (R, G, B 0-1 bez tmavých a prepálených pixelov), jas a kontrast z 3 snímok úseku."""
    import numpy as np
    w, h = 64, 36
    d = dlzka or 3.0
    cmd = ["ffmpeg", "-v", "error", "-ss", f"{od:.2f}", "-i", str(f), "-t", f"{d:.2f}", "-an",
           "-vf", f"fps={3 / max(d, 0.5):.3f},scale={w}:{h}", "-frames:v", "3", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"]
    try:
        raw = subprocess.run(cmd, capture_output=True, timeout=60).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    k = len(raw) // (w * h * 3)
    if not k:
        return None
    a = np.frombuffer(raw[:k * w * h * 3], dtype=np.uint8).reshape(k, h, w, 3).astype(np.float32) / 255
    lum = a @ np.array([0.299, 0.587, 0.114], dtype=np.float32)
    m = (lum > 0.08) & (lum < 0.95)
    if m.mean() < 0.05:
        m = lum >= 0
    rgb = [float(a[..., c][m].mean()) for c in range(3)]
    return {"r": rgb[0], "g": rgb[1], "b": rgb[2], "jas": float(lum.mean()), "kontrast": float(lum.std())}


def otlacok(f: Path, t: float = 0.5):
    """Malý šedý obraz snímky (32x18, normalizovaný) na porovnanie, či dva klipy nie sú ten istý záber."""
    import numpy as np
    w, h = 32, 18
    cmd = ["ffmpeg", "-v", "error", "-ss", f"{max(0.0, t):.2f}", "-i", str(f), "-an", "-vf", f"scale={w}:{h}",
           "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "gray", "-"]
    try:
        raw = subprocess.run(cmd, capture_output=True, timeout=60).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    if len(raw) < w * h:
        return None
    a = np.frombuffer(raw[:w * h], dtype=np.uint8).astype(np.float32)
    return (a - a.mean()) / (a.std() + 1e-3)


ROVNAKY_PRAH = 0.95   # korelácia dvoch snímok, nad ktorou ide o ten istý záber


def rovnaky_obraz(a, b) -> bool:
    if a is None or b is None:
        return False
    return float((a * b).mean()) >= ROVNAKY_PRAH


def chroma(p: dict) -> tuple[float, float]:
    s = p["r"] + p["g"] + p["b"] or 1e-6
    return p["r"] / s, p["b"] / s


def ciel(profily: list[dict]) -> dict:
    """Spoločný farebný cieľ videa: medián záberov, posunutý o tretinu k neutrálnej sivej (silný nádych starého filmu)."""
    def med(xs):
        xs = sorted(xs)
        return xs[len(xs) // 2]
    r, g, b = (med([p[c] for p in profily]) for c in "rgb")
    sivá = (r + g + b) / 3
    return {"r": r + (sivá - r) / 3, "g": g + (sivá - g) / 3, "b": b + (sivá - b) / 3,
            "jas": med([p["jas"] for p in profily])}


def zisky(p: dict, c: dict, max_zisk: float = 1.25) -> tuple[float, float, float]:
    lo = 1 / max_zisk
    return tuple(max(lo, min(max_zisk, c[k] / max(p[k], 1e-3))) for k in "rgb")


def vzdialenost(p: dict, c: dict, max_zisk: float = 1.25) -> tuple[float, float]:
    """(farba, jas) záberu po dorovnaní k cieľu: ako veľmi ostane iný. Farba = rozdiel chromatickosti x 10."""
    g = zisky(p, c, max_zisk)
    q = {"r": p["r"] * g[0], "g": p["g"] * g[1], "b": p["b"] * g[2]}
    (r1, b1), (r2, b2) = chroma(q), chroma(c)
    return math.hypot(r1 - r2, b1 - b2) * 10, abs(p["jas"] - c["jas"])


def filter_farby(p: dict, c: dict, max_zisk: float = 1.25) -> str:
    """ffmpeg filter, ktorý dorovná farbu a jas záberu k cieľu videa."""
    gr, gg, gb = zisky(p, c, max_zisk)
    jas = max(min(p["jas"], 0.95), 0.03)
    gam = 1.0
    if 0.03 < c["jas"] < 0.95:
        gam = max(0.7, min(1.5, math.log(jas) / math.log(c["jas"])))
    return f"colorchannelmixer=rr={gr:.3f}:gg={gg:.3f}:bb={gb:.3f},eq=gamma={gam:.3f},"


def _d(a: dict, b: dict) -> float:
    (r1, b1), (r2, b2) = chroma(a), chroma(b)
    return math.hypot(r1 - r2, b1 - b2) * 10 + abs(a["jas"] - b["jas"]) * 2


def zorad(profily: list[dict], prvy: int = 0, filmy: list[str] | None = None) -> list[int]:
    """Poradie záberov: od prvého (háčik) vždy k najpodobnejšiemu ďalšiemu (farba + jas), aby strih neskákal
    z tmy do svetla ani z teplej do studenej. S `filmy` ostanú zábery jedného filmu pokope (žiadne striedanie
    film A, film B, film A); filmy idú za sebou tak, aby prechod medzi nimi bol čo najplynulejší."""
    if not profily:
        return []
    filmy = filmy or ["" for _ in profily]
    zost = [i for i in range(len(profily)) if i != prvy]
    out = [prvy]
    while zost:
        rovnaky = [i for i in zost if filmy[i] == filmy[out[-1]]]
        kand = rovnaky or zost
        nxt = min(kand, key=lambda i: _d(profily[out[-1]], profily[i]))
        out.append(nxt)
        zost.remove(nxt)
    return out


def prelinacka(f: Path, od: float = 0.0, d: float | None = None, krok_s: float = 0.8) -> float:
    """Najsilnejšia prelínačka (dissolve) alebo stmievačka v úseku, 0 = žiadna. Prelínačku detekcia strihov nevidí
    (zmena je pomalá), ale vo videu pôsobí ako dva obrazy cez seba. Test: stredná snímka okna je takmer presne
    priemer krajných (lineárne miešanie dvoch obrazov), hoci sa krajné výrazne líšia. Pri pohybe kamery to neplatí."""
    import numpy as np
    w, h, fps = 64, 36, 10
    cmd = ["ffmpeg", "-v", "error", "-ss", f"{od:.2f}", "-i", str(f)] + (["-t", f"{d:.2f}"] if d else []) + \
          ["-an", "-vf", f"fps={fps},scale={w}:{h},format=gray", "-f", "rawvideo", "-"]
    try:
        raw = subprocess.run(cmd, capture_output=True, timeout=60).stdout
    except (OSError, subprocess.SubprocessError):
        return 0.0
    n = len(raw) // (w * h)
    k = max(2, int(krok_s * fps) // 2 * 2)
    if n <= k:
        return 0.0
    F = np.frombuffer(raw[:n * w * h], dtype=np.uint8).reshape(n, h, w).astype(np.float32) / 255
    best = 0.0
    for i in range(0, n - k):
        a, b, m = F[i], F[i + k], F[i + k // 2]
        D = float(np.abs(b - a).mean())
        if D < 0.06:
            continue
        E = float(np.abs(m - (a + b) / 2).mean())
        if E < 0.3 * D:
            best = max(best, D)
    return best


# --------------------------------------------------------------------------- zostrih a kontrola


def dlzka(f: Path) -> float:
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(f)],
                       capture_output=True, text=True)
    try:
        return float(r.stdout.strip())
    except ValueError:
        return 0.0


def okno(dlzka_klipu: float, d: float) -> float:
    """Začiatok úseku v klipe: stred (okraje klipu bývajú pri strihu vo filme a pri prelínačke)."""
    return max(0.0, (dlzka_klipu - d) / 2)


def montaz(zabery: list[tuple[Path, float, float, str]], out: Path, W: int, H: int, fps: int = 30) -> bool:
    """zabery = [(súbor, od, dĺžka, filter farby)]. Každý záber sa oreže na spoločný pomer W:H (bez pruhov, bez
    natiahnutia), dorovná farbu a zostrih sa spojí tvrdými strihmi presne na snímku. Bez slučky (klip sa neopakuje)."""
    out.parent.mkdir(parents=True, exist_ok=True)
    cmd = ["ffmpeg", "-y", "-v", "error"]
    for f, od, d, _ in zabery:
        cmd += ["-ss", f"{od:.3f}", "-t", f"{d + 0.2:.3f}", "-i", str(f)]
    ch = "".join(
        f"[{i}:v]scale={W}:{H}:force_original_aspect_ratio=increase:flags=lanczos,crop={W}:{H},setsar=1,{ff}"
        f"fps={fps},trim=end_frame={max(1, round(d * fps))},setpts=PTS-STARTPTS[v{i}];"
        for i, (_f, _od, d, ff) in enumerate(zabery))
    cmd += ["-filter_complex", ch + "".join(f"[v{i}]" for i in range(len(zabery))) + f"concat=n={len(zabery)}:v=1:a=0[o]",
            "-map", "[o]", "-an", "-c:v", "libx264", "-crf", "17", "-preset", "veryfast", "-pix_fmt", "yuv420p", str(out)]
    return subprocess.run(cmd).returncode == 0 and out.exists()


def zle_zabery(f: Path, dlzky: list[float], tol: float = 0.1) -> dict[int, str]:
    """Kontrola hotového zostrihu: {index záberu: dôvod} pre zábery so strihom alebo bliknutím vnútri (strih mimo
    plánovaných miest) a s čiernymi snímkami. Plánované strihy sú presne na hraniciach záberov."""
    import zabery as Z
    hran = []
    t = 0.0
    for d in dlzky:
        t += d
        hran.append(t)

    def ktory(x: float) -> int:
        for i, h in enumerate(hran):
            if x < h:
                return i
        return len(dlzky) - 1
    zle: dict[int, str] = {}
    for x in Z.scene_strihy(f, prah=0.3):
        if x < 0.12 or any(abs(x - h) <= tol for h in hran):
            continue
        zle.setdefault(ktory(x), f"strih vnútri záberu ({x:.2f} s)")
    cmd = ["ffmpeg", "-v", "info", "-i", str(f), "-vf", "blackdetect=d=0.08:pic_th=0.97:pix_th=0.08", "-an", "-f", "null", "-"]
    try:
        err = subprocess.run(cmd, capture_output=True, text=True, timeout=300).stderr
    except (OSError, subprocess.SubprocessError):
        err = ""
    import re
    for a, b in re.findall(r"black_start:([0-9.]+) black_end:([0-9.]+)", err):
        zle.setdefault(ktory((float(a) + float(b)) / 2), f"čierne snímky {float(a):.2f}-{float(b):.2f} s")
    return zle
