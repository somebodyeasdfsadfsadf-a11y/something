"""Song beat grid editor helpers for LaVide.

Stores optional BPM, the absolute first-beat anchor and hand-marked beat times
in songs/<slug>/song.yaml. No network/API dependency.
"""
from __future__ import annotations

import math
import re
import subprocess
from pathlib import Path
from typing import Any

AUDIO_EXTS = {".mp3", ".wav", ".m4a", ".flac", ".aac", ".ogg"}
SONG_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,80}$")
MAX_MANUAL_MARKERS = 1200


class BeatEditorError(ValueError):
    pass


def _song_root(root: Path, cfg: dict) -> Path:
    raw = Path(str(((cfg.get("paths") or {}).get("songs") or "songs"))).expanduser()
    return raw.resolve() if raw.is_absolute() else (root / raw).resolve()


def song_dir(root: Path, cfg: dict, song_id: str) -> Path:
    song_id = str(song_id or "").strip()
    if not SONG_ID_RE.fullmatch(song_id) or song_id in {".", ".."}:
        raise BeatEditorError("Neplatný identifikátor piesne.")
    base = _song_root(root, cfg)
    folder = (base / song_id).resolve()
    if folder.parent != base or not folder.is_dir():
        raise BeatEditorError("Priečinok piesne sa nenašiel.")
    return folder


def audio_path(root: Path, cfg: dict, song_id: str) -> Path:
    folder = song_dir(root, cfg, song_id)
    candidates = sorted((p for p in folder.iterdir() if p.is_file() and p.suffix.lower() in AUDIO_EXTS),
                        key=lambda p: (p.name.casefold() not in {f"audio{x}" for x in AUDIO_EXTS}, p.name.casefold()))
    if not candidates:
        raise BeatEditorError("Pieseň nemá audio súbor. Pridaj MP3, WAV, M4A alebo FLAC.")
    return candidates[0]


def _load_meta(folder: Path) -> dict:
    meta_file = folder / "song.yaml"
    if not meta_file.exists():
        return {}
    try:
        import yaml
        data = yaml.safe_load(meta_file.read_text(encoding="utf-8-sig")) or {}
    except Exception as exc:  # noqa: BLE001
        raise BeatEditorError(f"song.yaml sa nedá načítať: {exc}") from exc
    if not isinstance(data, dict):
        raise BeatEditorError("song.yaml musí obsahovať YAML objekt.")
    return data


def _duration(audio: Path) -> float:
    try:
        p = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=noprint_wrappers=1:nokey=1", str(audio)],
            capture_output=True, text=True, timeout=30, check=True,
        )
        value = float((p.stdout or "").strip())
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        raise BeatEditorError(f"Nepodarilo sa zistiť dĺžku audia cez FFprobe: {exc}") from exc
    if not math.isfinite(value) or value <= 0:
        raise BeatEditorError("Audio súbor nemá platnú dĺžku.")
    return value


def _waveform(audio: Path, duration: float, bins: int = 1200) -> list[float]:
    """Small peak waveform for the UI; decode at 200 Hz, no browser upload or network."""
    import numpy as np
    try:
        p = subprocess.run(
            ["ffmpeg", "-v", "error", "-i", str(audio), "-vn", "-ac", "1", "-ar", "200", "-f", "f32le", "-"],
            capture_output=True, timeout=90, check=True,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise BeatEditorError(f"Nepodarilo sa načítať waveform: {exc}") from exc
    samples = np.frombuffer(p.stdout, dtype=np.float32)
    if samples.size == 0:
        return []
    bins = max(100, min(int(bins), 1600, int(duration * 200) or 100))
    step = max(1, int(math.ceil(samples.size / bins)))
    out = []
    for i in range(0, samples.size, step):
        chunk = samples[i:i + step]
        if chunk.size:
            out.append(float(np.sqrt(np.mean(np.square(chunk), dtype=np.float64))))
    peak = max(out, default=0.0) or 1.0
    return [round(max(0.0, min(1.0, x / peak)), 4) for x in out[:bins]]


def get_state(root: Path, cfg: dict, song_id: str, include_waveform: bool = True) -> dict:
    folder = song_dir(root, cfg, song_id)
    audio = audio_path(root, cfg, song_id)
    duration = _duration(audio)
    meta = _load_meta(folder)
    bpm = _num(meta.get("bpm"))
    first = _num(meta.get("prvy_doch_s", meta.get("first_beat_s")))
    markers_raw = meta.get("manual_beat_markers_s") or []
    if not isinstance(markers_raw, list):
        markers_raw = []
    markers = sorted({round(float(x), 3) for x in markers_raw if _valid_marker(x, duration)})
    od, do = _num(meta.get("pouzit_od_s")), _num(meta.get("pouzit_do_s"))
    hooks, vyradene, stale = _hooks_info(folder, od, do, duration)
    result = {
        "cutoff_od_s": od, "cutoff_do_s": do, "hooks": hooks, "hooks_vyradene": vyradene, "hooks_stale": stale,
        "ok": True, "song": song_id, "audio_name": audio.name,
        "audio_url": f"/audio?song={song_id}", "duration_s": round(duration, 3),
        "bpm": bpm, "first_beat_s": first, "manual_markers_s": markers,
        "has_manual_markers": bool(markers),
    }
    if include_waveform:
        result["waveform"] = _waveform(audio, duration)
    return result


def _hooks_info(folder: Path, od: float | None, do: float | None, duration: float) -> tuple[list, list, bool]:
    """Úryvky (háčiky) z build/hooks.json na zobrazenie vo waveforme, vyradené háčiky a či treba prepočet."""
    import json
    build = folder / "build"
    try:
        hooks = [{"hook_id": h.get("hook_id"), "start": h.get("start"), "end": h.get("end"),
                  "text": (h.get("uryvok_text") or "")[:80]} for h in json.loads((build / "hooks.json").read_text(encoding="utf-8"))]
    except (OSError, ValueError, AttributeError):
        return [], [], False
    try:
        meta = json.loads((build / "hooks-meta.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        meta = {}
    teraz = [round(max(0.0, od or 0.0), 3), round(min(duration, do) if do and do > (od or 0) else duration, 3)]
    ulozene = meta.get("cutoff")
    stale = (ulozene != teraz) if ulozene else bool(od or do)
    return hooks, meta.get("vyradene") or [], bool(stale)


def _num(value: Any) -> float | None:
    try:
        x = float(value)
        return x if math.isfinite(x) else None
    except (TypeError, ValueError):
        return None


def _valid_marker(value: Any, duration: float) -> bool:
    x = _num(value)
    return x is not None and 0 <= x <= duration


def _music_start(audio: Path) -> float:
    """Čas, kde začína hudba (prvé miesto, kde hlasitosť prekročí 15 % maxima), aby návrh prvej doby nebol v tichu."""
    import numpy as np
    try:
        p = subprocess.run(["ffmpeg", "-v", "error", "-i", str(audio), "-vn", "-ac", "1", "-ar", "200", "-f", "f32le", "-"],
                           capture_output=True, timeout=90, check=True)
    except (OSError, subprocess.SubprocessError):
        return 0.0
    x = np.abs(np.frombuffer(p.stdout, dtype=np.float32))
    if x.size < 20:
        return 0.0
    env = np.convolve(x, np.ones(10) / 10, mode="same")
    idx = np.nonzero(env >= 0.15 * float(env.max()))[0]
    return float(idx[0]) / 200.0 if idx.size else 0.0


def auto_detect(root: Path, cfg: dict, song_id: str, bpm_hint: Any = None) -> dict:
    """Odhad tempa a NÁVRH prvej doby (celá pieseň, beats.song_grid). Návrh sa neukladá sám: používateľ ho
    potvrdí posluchom s klikmi a prípadne posunie o celú dobu, aby sedel na 1. dobu taktu."""
    song_dir(root, cfg, song_id)
    audio = audio_path(root, cfg, song_id)
    hint = _num(bpm_hint)
    meta = {"bpm": hint} if hint and 30 <= hint <= 240 else {}
    try:
        import beats
        g = beats.song_grid(audio, meta)
    except Exception as exc:  # noqa: BLE001
        raise BeatEditorError(f"Automatická detekcia zlyhala: {exc}") from exc
    if not g:
        raise BeatEditorError("Nenašiel som dostatočne spoľahlivý rytmus. Zadaj BPM alebo použi ručné ťukanie.")
    period = g["perioda_s"]
    start = _music_start(audio)
    first = g["prvy_s"] + max(0, math.ceil((start - g["prvy_s"]) / period - 0.25)) * period
    return {"ok": True, "bpm": round(60.0 / period, 2), "confidence": round(float(g["istota"]), 3),
            "first_beat_s": None, "suggested_first_beat_s": round(first, 3), "detected_phase_s": round(g["prvy_s"], 3),
            "music_start_s": round(start, 3), "bpm_from_user": bool(meta),
            "note": ("Prvá doba je len návrh (prvý úder po začiatku hudby). Prehraj ukážku s klikmi; ak klik nepadá na "
                     "1. dobu taktu, posuň ho tlačidlami ±1 doba. Potom ulož.")}


def click_preview(root: Path, cfg: dict, song_id: str, start: float, bpm: Any = None, first: Any = None,
                  markers: list | None = None, dur: float = 12.0) -> bytes:
    """WAV ukážka: úsek piesne od `start` zmiešaný s klikmi (1. doba taktu vyšší tón). Kliky sa vyrábajú na serveri,
    takže sú počuť vždy, keď počuť pieseň (nezávisí od Web Audio v prehliadači)."""
    import numpy as np
    audio = audio_path(root, cfg, song_id)
    total = _duration(audio)
    start = max(0.0, min(float(start or 0.0), max(0.0, total - 1.0)))
    dur = max(2.0, min(float(dur), 30.0, total - start))
    sr = 44100
    try:
        p = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{start:.3f}", "-t", f"{dur:.3f}", "-i", str(audio),
                            "-vn", "-ac", "1", "-ar", str(sr), "-f", "f32le", "-"], capture_output=True, timeout=90, check=True)
    except (OSError, subprocess.SubprocessError) as exc:
        raise BeatEditorError(f"Ukážku sa nepodarilo pripraviť: {exc}") from exc
    song = np.frombuffer(p.stdout, dtype=np.float32).copy()
    times: list[tuple[float, bool]] = []
    mk = sorted(x for x in (_num(v) for v in (markers or [])) if x is not None)
    b, f = _num(bpm), _num(first)
    if f is None and mk and len(mk) < 3:
        f = mk[0]   # BPM + jedna ručne označená doba stačí
    if len(mk) >= 3:
        times = [(t - start, i % 4 == 0) for i, t in enumerate(mk) if start <= t < start + dur]
    elif b and 30 <= b <= 240 and f is not None:
        per = 60.0 / b
        k = max(0, math.ceil((start - f) / per))
        while f + k * per < start + dur:
            times.append((f + k * per - start, k % 4 == 0))
            k += 1
    else:
        raise BeatEditorError("Na ukážku s klikmi treba BPM a prvý beat (alebo aspoň 3 ručné beaty).")
    n = int(0.05 * sr)
    tt = np.arange(n) / sr
    env = np.exp(-tt / 0.012)
    clicks = np.zeros_like(song)
    for t, acc in times:
        i = int(round(t * sr))
        if 0 <= i < len(clicks):
            c = np.sign(np.sin(2 * np.pi * (2000 if acc else 1300) * tt)) * env * (0.9 if acc else 0.6)
            j = min(len(clicks), i + n)
            clicks[i:j] += c[:j - i].astype(np.float32)
    mix = np.clip(song * 0.6 + clicks, -1, 1)
    import io
    import wave
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes((mix * 32000).astype("<i2").tobytes())
    return buf.getvalue()


def _format_number(value: float) -> str:
    return f"{value:.4f}".rstrip("0").rstrip(".")


def save_state(root: Path, cfg: dict, payload: dict) -> dict:
    song_id = str(payload.get("song") or "")
    folder = song_dir(root, cfg, song_id)
    audio = audio_path(root, cfg, song_id)
    duration = _duration(audio)

    bpm = _num(payload.get("bpm"))
    if bpm is not None and not 30 <= bpm <= 240:
        raise BeatEditorError("BPM musí byť v rozsahu 30 až 240, alebo nechaj pole prázdne.")
    first = _num(payload.get("first_beat_s"))
    if first is not None and not 0 <= first < duration:
        raise BeatEditorError(f"Prvý beat musí byť medzi 0 a {duration:.2f} sekundami.")
    markers_raw = payload.get("manual_markers_s") or []
    if not isinstance(markers_raw, list) or len(markers_raw) > MAX_MANUAL_MARKERS:
        raise BeatEditorError(f"Ručne označ najviac {MAX_MANUAL_MARKERS} beatov.")
    markers = []
    for raw in markers_raw:
        value = _num(raw)
        if value is None or value < 0 or value >= duration:
            raise BeatEditorError("Jeden z ručných beat markerov je mimo dĺžky piesne.")
        markers.append(round(value, 3))
    markers = sorted(set(markers))
    if any(b - a < 0.04 for a, b in zip(markers, markers[1:])):
        raise BeatEditorError("Dva beat markery sú príliš blízko pri sebe (menej než 40 ms).")
    old_meta = _load_meta(folder)
    # Cutoff: chýbajúci kľúč = ponechať uloženú hodnotu (staršia stránka ho neposiela), null = zmazať.
    od = _num(payload["cutoff_od_s"]) if "cutoff_od_s" in payload else _num(old_meta.get("pouzit_od_s"))
    do = _num(payload["cutoff_do_s"]) if "cutoff_do_s" in payload else _num(old_meta.get("pouzit_do_s"))
    if od is not None and not 0 <= od < duration:
        raise BeatEditorError(f"Začiatok cutoffu musí byť medzi 0 a {duration:.2f} s.")
    if do is not None and not 0 < do <= duration + 0.001:
        raise BeatEditorError(f"Koniec cutoffu musí byť medzi 0 a {duration:.2f} s.")
    if od is not None and do is not None and do - od < 8.0:
        raise BeatEditorError("Medzi začiatkom a koncom cutoffu musí byť aspoň 8 s (najkratší úryvok).")

    meta_file = folder / "song.yaml"
    original = meta_file.read_text(encoding="utf-8-sig") if meta_file.exists() else f"title: {song_id}\n"
    remove_keys = {"bpm", "prvy_doch_s", "first_beat_s", "manual_beat_markers_s", "pouzit_od_s", "pouzit_do_s"}
    lines = original.splitlines()
    filtered: list[str] = []
    skip_block = False
    for line in lines:
        if skip_block:
            if not line.strip() or line[:1].isspace() or line.lstrip().startswith("#"):
                continue
            skip_block = False
        m = re.match(r"^([A-Za-z_][A-Za-z0-9_-]*):(?:\s|$)", line)
        if m and m.group(1) in remove_keys:
            if m.group(1) == "manual_beat_markers_s" and line.rstrip().endswith(":"):
                skip_block = True
            continue
        filtered.append(line)

    # Do not accumulate our own previous note on repeated saves.
    filtered = [line for line in filtered if line.strip() !=
                "# Beat grid edited in LaVide: BPM + first beat anchor and optional exact manual beat markers."]
    block = ["", "# Beat grid edited in LaVide: BPM + first beat anchor and optional exact manual beat markers."]
    if bpm is not None:
        block.append(f"bpm: {_format_number(bpm)}")
    if first is not None:
        # Legacy field name is kept because the renderer already understands it.
        block.append(f"prvy_doch_s: {_format_number(first)}")
    if od is not None:
        block.append(f"pouzit_od_s: {_format_number(od)}   # cutoff: začiatok použiteľnej časti piesne")
    if do is not None:
        block.append(f"pouzit_do_s: {_format_number(do)}   # cutoff: koniec použiteľnej časti piesne")
    if markers:
        block.append("manual_beat_markers_s:")
        block.extend(f"  - {_format_number(x)}" for x in markers)
    text = "\n".join(filtered).rstrip() + "\n" + "\n".join(block).rstrip() + "\n"
    temp = meta_file.with_suffix(".yaml.tmp")
    temp.write_text(text, encoding="utf-8")
    temp.replace(meta_file)
    return {"ok": True, "song": song_id, "bpm": bpm, "first_beat_s": first, "cutoff_od_s": od, "cutoff_do_s": do,
            "manual_markers_s": markers, "message": "Nastavenie rytmu uložené do song.yaml."}
