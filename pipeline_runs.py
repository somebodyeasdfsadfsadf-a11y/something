"""Persistent, inspectable execution history for LaVide.

Each run is an append-only JSONL event stream under ``stav-beh/pipeline-runs``.
The append-only format allows the GUI process and worker subprocesses to add
records to the same run without overwriting each other's state.
No environment variables or raw command arguments are recorded.
"""
from __future__ import annotations

import contextlib
import datetime as dt
import json
import os
import re
import sys
import time
import uuid
from pathlib import Path
from typing import Any, Iterator

ROOT = Path(__file__).resolve().parent
RUNS_DIR = ROOT / "stav-beh" / "pipeline-runs"
_RUN_ID_RE = re.compile(r"^[A-Za-z0-9_-]{8,80}$")
_SECRET_RE = re.compile(
    r"(?i)(\b(?:api[_ -]?key|access[_ -]?token|refresh[_ -]?token|client[_ -]?secret|token|secret|authorization)\b\s*[:=]\s*)(?:Bearer\s+)?([^\s,;]+)"
)
_TOKEN_RE = re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9_]{20,}|sk-[A-Za-z0-9_-]{20,})\b")
_BEARER_RE = re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/-]{8,}={0,2}")


def _now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="milliseconds")


def redact(value: Any, limit: int = 1200) -> str:
    """Convert arbitrary log text to a bounded, credential-redacted string."""
    text = str(value if value is not None else "")
    text = _SECRET_RE.sub(r"\1[REDACTED]", text)
    text = _BEARER_RE.sub("Bearer [REDACTED]", text)
    text = _TOKEN_RE.sub("[REDACTED_TOKEN]", text)
    return text[:limit]


def _clean_context(context: dict | None) -> dict:
    out: dict[str, Any] = {}
    for key, value in (context or {}).items():
        k = re.sub(r"[^a-zA-Z0-9_.-]", "_", str(key))[:60]
        if any(s in k.lower() for s in ("key", "token", "secret", "password", "authorization")):
            out[k] = "[REDACTED]"
        elif isinstance(value, (str, int, float, bool)) or value is None:
            out[k] = redact(value, 300) if isinstance(value, str) else value
        elif isinstance(value, (list, tuple)):
            out[k] = [redact(x, 160) for x in value[:20]]
        else:
            out[k] = redact(value, 300)
    return out


@contextlib.contextmanager
def _file_lock(path: Path) -> Iterator[None]:
    """Small cross-process lock (Windows + POSIX) for appending JSONL events."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a+b") as lock:
        if os.name == "nt":
            import msvcrt
            lock.seek(0)
            if os.fstat(lock.fileno()).st_size == 0:
                lock.write(b"0")
                lock.flush()
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
            try:
                yield
            finally:
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(lock.fileno(), fcntl.LOCK_UN)


class PipelineRun:
    def __init__(self, run_id: str, root: Path | None = None):
        if not _RUN_ID_RE.fullmatch(run_id or ""):
            raise ValueError("Neplatné ID behu pipeline.")
        self.run_id = run_id
        self.root = Path(root) if root is not None else RUNS_DIR
        self.path = self.root / f"{run_id}.jsonl"
        self.lock_path = self.root / f"{run_id}.lock"

    def record(self, event: str, **data: Any) -> None:
        row = {"ts": _now(), "event": event, "run_id": self.run_id}
        row.update(data)
        safe = json.dumps(row, ensure_ascii=False, separators=(",", ":"))
        self.root.mkdir(parents=True, exist_ok=True)
        with _file_lock(self.lock_path):
            with open(self.path, "a", encoding="utf-8", newline="\n") as fh:
                fh.write(safe + "\n")
                fh.flush()

    def log(self, text: Any, level: str = "info", source: str = "app") -> None:
        self.record("log", level=level if level in ("debug", "info", "warning", "error") else "info",
                    source=redact(source, 80), text=redact(text))

    def stage_start(self, stage: str, label: str, detail: str = "") -> str:
        stage_id = uuid.uuid4().hex[:12]
        self.record("stage_started", stage_id=stage_id, stage=redact(stage, 80), label=redact(label, 180),
                    detail=redact(detail, 500))
        return stage_id

    def stage_finish(self, stage_id: str, status: str = "ok", detail: str = "", duration_s: float | None = None) -> None:
        if status not in ("ok", "error", "warning", "skipped", "cancelled"):
            status = "error"
        self.record("stage_finished", stage_id=stage_id, status=status, detail=redact(detail, 700),
                    duration_s=round(max(0.0, float(duration_s)), 3) if duration_s is not None else None)

    @contextlib.contextmanager
    def stage(self, stage: str, label: str, detail: str = "") -> Iterator[str]:
        started = time.monotonic()
        stage_id = self.stage_start(stage, label, detail)
        try:
            yield stage_id
        except BaseException as exc:
            self.stage_finish(stage_id, "error", f"{type(exc).__name__}: {exc}", time.monotonic() - started)
            raise
        else:
            self.stage_finish(stage_id, "ok", duration_s=time.monotonic() - started)

    def track(self, stage: str, label: str, detail: str = "") -> "Stage":
        """Return a context manager for tracking one stage of this run.

        The instance method is intentionally provided because GUI/API handlers use
        ``with run.track(...):``.  The module-level ``track(run, ...)`` remains
        available for existing callers.
        """
        return Stage(self, stage, label, detail)

    def artifact(self, path: str | Path, kind: str = "file", label: str = "") -> None:
        p = Path(path)
        self.record("artifact", kind=redact(kind, 40), label=redact(label or p.name, 160),
                    path=redact(str(p), 700), exists=p.exists(), size=p.stat().st_size if p.is_file() else None)

    def finish(self, status: str, summary: str = "") -> None:
        if status not in ("ok", "error", "cancelled", "warning"):
            status = "error"
        self.record("run_finished", status=status, summary=redact(summary, 700))


class Stage:
    """Convenient context wrapper used by ``with run.track(...):``."""
    def __init__(self, run: PipelineRun, stage: str, label: str, detail: str = ""):
        self.run, self.stage, self.label, self.detail = run, stage, label, detail
        self.started = 0.0
        self.stage_id = ""

    def __enter__(self):
        self.started = time.monotonic()
        self.stage_id = self.run.stage_start(self.stage, self.label, self.detail)
        return self

    def __exit__(self, typ, value, tb):
        status = "error" if typ else "ok"
        detail = f"{typ.__name__}: {value}" if typ else ""
        self.run.stage_finish(self.stage_id, status, detail, time.monotonic() - self.started)
        return False


def track(run: PipelineRun, stage: str, label: str, detail: str = "") -> Stage:
    return Stage(run, stage, label, detail)


def start_run(name: str, context: dict | None = None, run_id: str | None = None,
              root: Path | None = None) -> PipelineRun:
    run_id = run_id or (dt.datetime.now().strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:8])
    run = PipelineRun(run_id, root)
    if not run.path.exists() or run.path.stat().st_size == 0:
        run.record("run_started", name=redact(name, 180), context=_clean_context(context), pid=os.getpid(),
                   cwd=redact(os.getcwd(), 500))
    return run


def current_run(name: str, context: dict | None = None, root: Path | None = None) -> tuple[PipelineRun, bool]:
    """Attach to GUI's run when launched as a worker; otherwise create a standalone run.

    Returns ``(tracker, owns_run)``. Only the owner should call ``finish``.
    """
    existing = os.environ.get("LAVIDE_PIPELINE_RUN_ID", "").strip()
    if existing and _RUN_ID_RE.fullmatch(existing):
        run = PipelineRun(existing, root)
        if run.path.exists():
            return run, False
    return start_run(name, context, root=root), True


def _read_events(path: Path) -> list[dict]:
    out = []
    try:
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                try:
                    obj = json.loads(line)
                    if isinstance(obj, dict):
                        out.append(obj)
                except ValueError:
                    continue  # torn/old final line must not make the entire run unreadable
    except OSError:
        return []
    return out


def _summarize(path: Path, events: list[dict]) -> dict:
    start = next((e for e in events if e.get("event") == "run_started"), {})
    finish = next((e for e in reversed(events) if e.get("event") == "run_finished"), {})
    active: dict[str, dict] = {}
    stages: list[dict] = []
    logs: list[dict] = []
    artifacts: list[dict] = []
    operations: list[dict] = []
    for e in events:
        ev = e.get("event")
        if ev == "stage_started":
            active[e.get("stage_id", "")] = dict(e)
        elif ev == "stage_finished":
            base = active.pop(e.get("stage_id", ""), {})
            stages.append({"stage_id": e.get("stage_id", ""), "stage": base.get("stage", ""),
                           "label": base.get("label", "Krok"), "detail": e.get("detail") or base.get("detail", ""),
                           "status": e.get("status", "error"), "duration_s": e.get("duration_s"),
                           "started_at": base.get("ts", ""), "finished_at": e.get("ts", "")})
        elif ev == "log":
            logs.append({"ts": e.get("ts", ""), "level": e.get("level", "info"),
                         "source": e.get("source", "app"), "text": e.get("text", "")})
        elif ev == "artifact":
            artifacts.append({"kind": e.get("kind", "file"), "label": e.get("label", ""),
                              "path": e.get("path", ""), "exists": bool(e.get("exists")), "size": e.get("size")})
        elif ev == "operation":
            operations.append({k: e[k] for k in ("operation", "song", "preview", "typ") if k in e})
    for sid, e in active.items():
        stages.append({"stage_id": sid, "stage": e.get("stage", ""), "label": e.get("label", "Krok"),
                       "detail": e.get("detail", ""), "status": "running", "duration_s": None,
                       "started_at": e.get("ts", ""), "finished_at": ""})
    stages.sort(key=lambda x: x.get("started_at", ""))
    status = finish.get("status") or ("running" if start else "unknown")
    if not finish and not start:
        status = "unknown"
    now = dt.datetime.now(dt.timezone.utc)
    try:
        began = dt.datetime.fromisoformat(start.get("ts", "").replace("Z", "+00:00"))
    except ValueError:
        began = None
    try:
        ended = dt.datetime.fromisoformat(finish.get("ts", "").replace("Z", "+00:00")) if finish else now
    except ValueError:
        ended = now
    duration = max(0.0, (ended - began).total_seconds()) if began else None
    current = next((s for s in reversed(stages) if s.get("status") == "running"), None)
    errors = [s for s in stages if s.get("status") == "error"]
    warnings = [s for s in stages if s.get("status") in ("warning", "skipped")]
    return {"id": start.get("run_id") or events[0].get("run_id", path.stem),
            "name": start.get("name", path.stem), "context": start.get("context", {}), "status": status,
            "started_at": start.get("ts", ""), "finished_at": finish.get("ts", ""),
            "duration_s": round(duration, 2) if duration is not None else None,
            "summary": finish.get("summary", ""), "current_stage": current.get("label", "") if current else "",
            "operations": operations, "stage_count": len(stages), "error_count": len(errors),
            "warning_count": len(warnings), "stages": stages,
            "logs": logs[-200:], "artifacts": artifacts[-40:], "event_count": len(events)}


def get_run(run_id: str, root: Path | None = None) -> dict | None:
    if not _RUN_ID_RE.fullmatch(run_id or ""):
        return None
    base = Path(root) if root is not None else RUNS_DIR
    path = base / f"{run_id}.jsonl"
    if not path.is_file():
        return None
    return _summarize(path, _read_events(path))


def list_runs(limit: int = 30, root: Path | None = None) -> list[dict]:
    base = Path(root) if root is not None else RUNS_DIR
    try:
        paths = sorted(base.glob("*.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True)
    except OSError:
        return []
    out = []
    for path in paths[:max(1, min(int(limit), 100))]:
        events = _read_events(path)
        if events:
            summary = _summarize(path, events)
            summary.pop("logs", None)
            summary.pop("artifacts", None)
            summary.pop("stages", None)
            out.append(summary)
    return out
