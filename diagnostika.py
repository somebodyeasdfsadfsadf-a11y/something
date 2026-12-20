"""Read-only local diagnostics for LaVide's Test Center.

This module never performs network requests, never creates files and never reads
secret values into its report. It checks local prerequisites only; Buffer's
read-only API preview remains a separate, explicitly triggered action.
"""
from __future__ import annotations

import importlib.util
import os
import shutil
import sqlite3
import sys
from pathlib import Path
from typing import Any

VIDEO_EXTENSIONS = {".mp4", ".mov", ".m4v", ".webm", ".mkv", ".3gp"}
AUDIO_EXTENSIONS = (".mp3", ".wav", ".m4a", ".flac")


def _status(ok: bool, *, optional: bool = False) -> str:
    if ok:
        return "ok"
    return "warning" if optional else "error"


def _safe_relative(root: Path, path: Path) -> str:
    try:
        return str(path.resolve().relative_to(root.resolve()))
    except (OSError, ValueError):
        return str(path)


def _module_available(name: str) -> bool:
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError, ModuleNotFoundError):
        return False


def _library_counts(root: Path) -> tuple[int, int | None]:
    library = root / "footage" / "library"
    files = 0
    if library.exists():
        try:
            files = sum(1 for p in library.rglob("*") if p.is_file() and p.suffix.lower() in VIDEO_EXTENSIONS)
        except OSError:
            files = 0

    indexed: int | None = None
    db = root / "footage" / "katalog" / "katalog.sqlite"
    if db.is_file():
        try:
            # Open strictly read-only: diagnostics must not initialize or migrate the catalogue.
            uri = db.resolve().as_uri() + "?mode=ro"
            with sqlite3.connect(uri, uri=True, timeout=1) as con:
                row = con.execute("SELECT COUNT(*) FROM klipy WHERE zdroj='library'").fetchone()
                indexed = int(row[0] or 0)
        except (sqlite3.Error, OSError, ValueError):
            indexed = None
    return files, indexed


def preflight(root: Path, config: dict[str, Any] | None = None,
              env: dict[str, str] | None = None) -> dict[str, Any]:
    """Return a safe, local-only readiness report for the active LaVide folder."""
    root = Path(root).resolve()
    config = config or {}
    env = env or {}
    checks: list[dict[str, str]] = []

    def add(check_id: str, group: str, title: str, status: str, message: str,
            fix: str = "", detail: str = "") -> None:
        checks.append({"id": check_id, "group": group, "title": title, "status": status,
                       "message": message, "fix": fix, "detail": detail})

    # Runtime and core dependencies.
    python_ok = sys.version_info >= (3, 10)
    add("python", "runtime", "Python", _status(python_ok),
        f"Python {sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}",
        "Použi Python 3.10 alebo novší." if not python_ok else "")

    required_modules = (("yaml", "PyYAML"), ("requests", "requests"), ("PIL", "Pillow"), ("numpy", "NumPy"))
    missing = [label for module, label in required_modules if not _module_available(module)]
    add("python_deps", "runtime", "Základné Python knižnice", _status(not missing),
        "Všetky základné knižnice sú dostupné." if not missing else "Chýbajú: " + ", ".join(missing),
        "Spusti aktualizáciu závislostí (pip install -r requirements.txt)." if missing else "")
    whisper_ok = _module_available("faster_whisper")
    add("whisper", "runtime", "Whisper", "ok" if whisper_ok else "warning",
        "Faster-Whisper je dostupný." if whisper_ok else "Faster-Whisper nie je nainštalovaný; prepis audia nebude dostupný.",
        "Nainštaluj requirements.txt, ak chceš používať automatický prepis." if not whisper_ok else "")

    ffmpeg = shutil.which("ffmpeg")
    add("ffmpeg", "runtime", "FFmpeg", _status(bool(ffmpeg)),
        f"Nájdený: {ffmpeg}" if ffmpeg else "FFmpeg sa nenašiel v PATH.",
        "Nainštaluj FFmpeg a reštartuj LaVide." if not ffmpeg else "")

    required_files = ("gui.py", "lavide.py", "zabery.py", "zostrih.py", "pipeline_runs.py", "publishing_engine.py")
    missing_files = [name for name in required_files if not (root / name).is_file()]
    add("project_files", "project", "Hlavné súbory projektu", _status(not missing_files),
        "Hlavné moduly sú na mieste." if not missing_files else "Chýbajú: " + ", ".join(missing_files),
        "Skontroluj, či bol celý ZIP rozbalený do jedného priečinka." if missing_files else "")

    cfg_file = root / "config.yaml"
    cfg_ok = cfg_file.is_file() and isinstance(config, dict) and bool(config)
    add("config", "project", "Konfigurácia", _status(cfg_ok),
        "config.yaml sa načítal." if cfg_ok else "config.yaml chýba alebo sa nepodarilo načítať.",
        "Obnov config.yaml zo zálohy alebo skontroluj jeho YAML syntax." if not cfg_ok else "")

    # Song selected for test renders.
    song_id = str(config.get("weekly_song") or "").strip()
    songs_root = root / "songs"
    if not song_id:
        add("song", "inputs", "Pieseň pre testovací render", "warning",
            "Nie je nastavená weekly_song.", "V Create vyber pieseň alebo nastav weekly_song v config.yaml.")
    else:
        song_dir = songs_root / song_id
        lyrics = song_dir / "lyrics.txt"
        audio = next((song_dir / f"audio{ext}" for ext in AUDIO_EXTENSIONS if (song_dir / f"audio{ext}").is_file()), None)
        if not song_dir.is_dir() or not lyrics.is_file():
            add("song", "inputs", "Pieseň pre testovací render", "error",
                f"Pieseň '{song_id}' nemá priečinok alebo lyrics.txt.", "Skontroluj songs/<id>/lyrics.txt.")
        elif audio is None:
            add("song", "inputs", "Pieseň pre testovací render", "warning",
                f"Text piesne '{song_id}' existuje, ale chýba audio súbor.",
                f"Pridaj audio{AUDIO_EXTENSIONS[0]} (alebo WAV/M4A/FLAC) do songs/{song_id}/.")
        else:
            add("song", "inputs", "Pieseň pre testovací render", "ok",
                f"'{song_id}' má lyrics.txt aj audio súbor ({audio.name}).")

    # Curated local footage. Compare physical files with the read-only SQLite index when available.
    library_files, indexed = _library_counts(root)
    if library_files == 0 and (indexed is None or indexed == 0):
        add("footage", "inputs", "Lokálna footage knižnica", "warning",
            "V footage/library zatiaľ nie sú žiadne videá.",
            "Vlož klipy do footage/library/ a v Library klikni Importovať / obnoviť knižnicu.")
    elif indexed is None:
        add("footage", "inputs", "Lokálna footage knižnica", "warning",
            f"Nájdených {library_files} video súborov; stav katalógového indexu sa nedá overiť.",
            "V Library spusti Importovať / obnoviť knižnicu.")
    elif indexed < library_files:
        add("footage", "inputs", "Lokálna footage knižnica", "warning",
            f"V priečinku je {library_files} klipov, v katalógu je zaevidovaných {indexed}.",
            "V Library klikni Importovať / obnoviť knižnicu.")
    else:
        add("footage", "inputs", "Lokálna footage knižnica", "ok",
            f"Klipy v priečinku: {library_files}; zaevidované v katalógu: {indexed}.")

    # Local paths are checked without creating directories or probe files.
    output_cfg = (config.get("paths") or {}).get("output", "output")
    output_path = Path(os.path.expandvars(os.path.expanduser(str(output_cfg))))
    if not output_path.is_absolute():
        output_path = root / output_path
    parent = output_path if output_path.exists() else output_path.parent
    output_ok = parent.exists() and os.access(parent, os.W_OK)
    add("output", "project", "Výstupný priečinok", _status(output_ok, optional=True),
        f"Priečinok: {_safe_relative(root, output_path)}" + (" (zapisovateľný)" if output_ok else " (zatiaľ neexistuje alebo nie je zapisovateľný)"),
        "Skontroluj paths.output a oprávnenia priečinka." if not output_ok else "")

    runs_dir = root / "stav-beh" / "pipeline-runs"
    runs_parent = runs_dir if runs_dir.exists() else runs_dir.parent
    runs_ok = runs_parent.exists() and os.access(runs_parent, os.W_OK)
    add("pipeline_store", "project", "Ukladanie behov Pipeline", _status(runs_ok, optional=True),
        "Priečinok na históriu behov je zapisovateľný." if runs_ok else "Priečinok na históriu behov zatiaľ neexistuje alebo nie je zapisovateľný.",
        "Skontroluj oprávnenia projektu." if not runs_ok else "")

    buffer_cfg = ((config.get("publish") or {}).get("buffer") or {})
    buffer_enabled = bool(buffer_cfg.get("enabled", False))
    buffer_key = bool(str(env.get("BUFFER_API_KEY") or "").strip())
    if not buffer_enabled:
        add("buffer", "publishing", "Buffer publishing", "skipped",
            "Buffer je vypnutý. Lokálne generovanie a testovanie tým nie je blokované.",
            "Zapni ho iba vtedy, keď chceš používať Buffer.")
    elif buffer_key:
        add("buffer", "publishing", "Buffer publishing", "warning",
            "Buffer kľúč je nastavený; pripojenie zatiaľ nebolo otestované.",
            "V Publishing spusti read-only Náhľad plánu na overenie API.")
    else:
        add("buffer", "publishing", "Buffer publishing", "error",
            "Buffer je zapnutý, ale BUFFER_API_KEY chýba.",
            "V Settings nastav Buffer kľúč alebo Buffer vypni, ak ho zatiaľ nepoužívaš.")

    add("content_api", "optional", "Externý Content API", "skipped",
        "Nie je potrebný na lokálnu footage knižnicu, autocut ani testovací render.",
        "Content Studio je samostatná experimentálna funkcia a nie je súčasťou tohto testu.")
    add("stock_api", "optional", "Stock API", "skipped",
        "Pixabay/Pexels nie sú potrebné pre lokálnu knižnicu.",
        "Použi ich iba vtedy, keď sa vedome vrátiš k externému získavaniu footage.")

    summary = {k: sum(1 for c in checks if c["status"] == k)
               for k in ("ok", "warning", "error", "skipped")}
    core_failures = [c for c in checks if c["status"] == "error" and c["id"] not in ("buffer",)]
    summary_text = (f"{summary['ok']} OK · {summary['warning']} upozornení · "
                    f"{summary['error']} problémov · {summary['skipped']} preskočených")
    ready = not core_failures
    return {"ready": ready, "checks": checks, "summary": summary,
            "summary_text": summary_text,
            "note": "Kontrola je lokálna a read-only. Nevolá žiadne API a nemení súbory.",
            "tested_at": __import__("datetime").datetime.now().astimezone().isoformat(timespec="seconds")}
