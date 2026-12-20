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
    result = {
        "ok": True, "song": song_id, "audio_name": audio.name,
        "audio_url": f"/audio?song={song_id}", "duration_s": round(duration, 3),
        "bpm": bpm, "first_beat_s": first, "manual_markers_s": markers,
        "has_manual_markers": bool(markers),
    }
    if include_waveform:
        result["waveform"] = _waveform(audio, duration)
    return result


def _num(value: Any) -> float | None:
    try:
        x = float(value)
        return x if math.isfinite(x) else None
    except (TypeError, ValueError):
        return None


def _valid_marker(value: Any, duration: float) -> bool:
    x = _num(value)
    return x is not None and 0 <= x <= duration


def auto_detect(root: Path, cfg: dict, song_id: str) -> dict:
    folder = song_dir(root, cfg, song_id)
    audio = audio_path(root, cfg, song_id)
    duration = _duration(audio)
    # The first 180 seconds are enough for a stable tempo suggestion and bound memory use.
    sample_duration = min(duration, 180.0)
    try:
        import beats
        env = beats.onset_envelope(audio, 0.0, sample_duration)
        result = beats.estimate_beats(env, sample_duration)
    except Exception as exc:  # noqa: BLE001
        raise BeatEditorError(f"Automatická detekcia zlyhala: {exc}") from exc
    if not result or len(result[0]) < 4:
        raise BeatEditorError("Nenašiel som dostatočne spoľahlivý rytmus. Zadaj BPM alebo použi ručné ťukanie.")
    beat_times, confidence = result
    intervals = [b - a for a, b in zip(beat_times, beat_times[1:]) if 0.25 <= b - a <= 1.2]
    if len(intervals) < 3:
        raise BeatEditorError("Detekovaných dôb je príliš málo na spoľahlivý odhad BPM.")
    import statistics
    period = statistics.median(intervals)
    bpm = 60.0 / period
    # The detector can find the periodic phase, but cannot reliably know where an intro ends.
    return {"ok": True, "bpm": round(bpm, 2), "confidence": round(float(confidence), 3),
            "first_beat_s": None, "detected_phase_s": round(float(beat_times[0]), 3),
            "note": "BPM je automatický odhad. Prvý skutočný beat nastav ručne na waveform-e; intro môže posunúť prvý beat."}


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

    meta_file = folder / "song.yaml"
    original = meta_file.read_text(encoding="utf-8-sig") if meta_file.exists() else f"title: {song_id}\n"
    remove_keys = {"bpm", "prvy_doch_s", "first_beat_s", "manual_beat_markers_s"}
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
    if markers:
        block.append("manual_beat_markers_s:")
        block.extend(f"  - {_format_number(x)}" for x in markers)
    text = "\n".join(filtered).rstrip() + "\n" + "\n".join(block).rstrip() + "\n"
    temp = meta_file.with_suffix(".yaml.tmp")
    temp.write_text(text, encoding="utf-8")
    temp.replace(meta_file)
    return {"ok": True, "song": song_id, "bpm": bpm, "first_beat_s": first,
            "manual_markers_s": markers, "message": "Nastavenie rytmu uložené do song.yaml."}
