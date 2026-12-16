"""Strih do rytmu: ľahká detekcia dôb (ffmpeg + numpy) a plán strihov pre video z viacerých klipov.

Bez librosa/numba. Ak tempo nevyjde spoľahlivo, použije sa pevný krok (deterministicky).
"""
from __future__ import annotations

import subprocess

import numpy as np

SR = 11025
HOP = 256  # ~23 ms


def onset_envelope(audio, start: float, dur: float) -> np.ndarray:
    raw = subprocess.run(
        ["ffmpeg", "-v", "error", "-ss", f"{start:.3f}", "-t", f"{dur:.3f}", "-i", str(audio),
         "-ac", "1", "-ar", str(SR), "-f", "f32le", "-"], capture_output=True, check=True).stdout
    x = np.frombuffer(raw, dtype=np.float32)
    n = (len(x) - 1024) // HOP
    if n < 20:
        return np.zeros(0)
    win = np.hanning(1024)
    spec = np.abs(np.stack([np.fft.rfft(x[i * HOP:i * HOP + 1024] * win) for i in range(n)]))
    spec = np.log1p(10 * spec)
    flux = np.maximum(np.diff(spec, axis=0), 0).sum(axis=1)
    flux = np.concatenate([[0.0], flux])
    flux -= np.convolve(flux, np.ones(21) / 21, mode="same")  # odstráni pomalý trend
    return np.maximum(flux, 0)


def estimate_beats(env: np.ndarray, dur: float, bpm_lo=70, bpm_hi=170) -> tuple[list[float], float] | None:
    """Doby (s od začiatku úryvku) a istota 0..1; None ak tempo nie je spoľahlivé."""
    if len(env) < 60 or env.max() <= 0:
        return None
    fps = SR / HOP
    ac = np.correlate(env, env, mode="full")[len(env) - 1:]
    lo, hi = int(fps * 60 / bpm_hi), int(fps * 60 / bpm_lo)
    seg = ac[lo:hi + 1]
    if len(seg) < 3:
        return None
    lag = lo + int(np.argmax(seg))
    conf = float(seg.max() / (ac[0] + 1e-9))
    if conf < 0.08:
        return None
    period = lag / fps
    best, phase = -1.0, 0.0
    for ph in np.arange(0, period, 0.01):
        idx = ((np.arange(ph, len(env) / fps, period)) * fps).astype(int)
        idx = idx[idx < len(env)]
        s = float(env[idx].sum())
        if s > best:
            best, phase = s, float(ph)
    beats = [phase + k * period for k in range(int((dur - phase) / period) + 1)]
    return [b for b in beats if b < dur], conf


def grid_from_bpm(bpm: float, first_beat_s: float, start: float, dur: float) -> list[float]:
    """Mriežka dôb zo zadaného tempa (song.yaml: bpm, prvy_doch_s); časy sú relatívne k začiatku úryvku."""
    if bpm <= 0:
        return []
    per = 60.0 / bpm
    k0 = int(np.ceil((start - first_beat_s) / per - 1e-9))
    k0 += (-k0) % 8  # mriežka začína na hranici taktu (4 aj 8 dôb), aby `every` sedelo na takt
    t = first_beat_s + k0 * per - start
    out = []
    while t < dur:
        out.append(round(t, 4))
        t += per
    return out


def beats_per_cut(bpm: float | None) -> int:
    """LV-1: strih po takte (4 doby); pri rýchlej piesni (>160 BPM) po 8 dobách, aby záber nebol kratší ako ~3 s."""
    return 8 if bpm and bpm > 160 else 4


def plan_cuts(dur: float, n_clips: int, beats: list[float] | None, every: int = 4,
              first_min: float = 3.0, min_seg: float = 1.2, tail_s: float = 1.5) -> list[float]:
    """Časy strihov (n_clips-1) na osi videa. Prvý záber je dlhší (háčik sa musí prečítať).
    Strihy na každú `every`-tú dobu; bez dôb pevné, rovnomerné kroky."""
    k = max(n_clips - 1, 0)
    if k == 0:
        return []
    last = dur - max(min_seg, tail_s)  # LV-1: posledných tail_s sa nestrihá (doznie posledné slovo, dá sa zacykliť)
    targets = [first_min + (last - first_min) * i / max(k, 1) for i in range(k)]
    if not beats:
        return [round(t, 3) for t in targets]
    cand = [b for i, b in enumerate(beats) if i % every == 0] or beats
    cand = [c for c in cand if first_min - 0.4 <= c <= last]
    cuts: list[float] = []
    for t in targets:
        free = [c for c in cand if all(abs(c - x) >= min_seg for x in cuts) and c >= (cuts[-1] if cuts else 0) + min_seg]
        if not free:
            break
        cuts.append(min(free, key=lambda c: abs(c - t)))
    if len(cuts) < k:  # nedostatok kandidátov na dobe: dopln pevnými krokmi
        return [round(t, 3) for t in targets]
    return [round(c, 3) for c in sorted(cuts)]


def segments(dur: float, cuts: list[float]) -> list[float]:
    edges = [0.0, *cuts, dur]
    return [round(b - a, 3) for a, b in zip(edges, edges[1:])]
