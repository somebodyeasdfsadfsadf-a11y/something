"""LaVide Publishing Engine.

Small application-facing facade over the existing Buffer adapter.  It owns
read-only queue previews, status reconciliation and a stable UI snapshot;
the lower-level upload/scheduling rules remain in ``publikovanie.py`` and
``tools/buffer_fronta.py``.

No generative AI API is used here. Buffer calls happen only when the user
runs/polls publishing actions explicitly (or has Buffer automation enabled).
"""
from __future__ import annotations

import datetime as dt
import json
import sys
import time
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(ROOT / "tools"))

import pipeline_runs
import publikovanie as pub


def _imports():
    import lavide
    import buffer_fronta
    return lavide, buffer_fronta


def _parse_dt(value: str | None) -> dt.datetime | None:
    if not value:
        return None
    try:
        parsed = dt.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=dt.timezone.utc)


def _safe_int(value: Any, default: int = 0) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError, OverflowError):
        return default


def _bucket(channel: dict, now: dt.datetime) -> str:
    remote = str(channel.get("buffer_status") or "").lower()
    legacy = str(channel.get("stav") or "").lower()
    # Remote Buffer status is authoritative; legacy local flags are fallbacks only.
    if remote in ("sent", "published"):
        return "published"
    if remote in ("error", "failed"):
        return "error"
    if legacy == "ok":
        return "published"
    if legacy == "zlyhalo":
        return "error"
    if remote in ("sending", "publishing", "processing"):
        return "publishing"
    if remote in ("scheduled", "pending", "queued"):
        return "scheduled"
    due = _parse_dt(channel.get("due"))
    if channel.get("post_id") and due and due <= now:
        return "awaiting_status"
    if channel.get("post_id"):
        return "scheduled"
    return "draft"


def snapshot(cfg: dict, now: dt.datetime | None = None, limit: int = 80) -> dict:
    """Return a safe local view of the Buffer manifest. Does not call the network."""
    lavide, buffer_fronta = _imports()
    # GUI config is loaded with gui.load_cfg() and intentionally has no _dir;
    # CLI config from lavide.load_config() already carries it. Resolve both
    # consistently, including isolated GUI tests with a temporary ROOT.
    if not cfg.get("_dir"):
        gui_module = sys.modules.get("gui")
        base_dir = getattr(gui_module, "ROOT", ROOT)
        cfg = {**cfg, "_dir": Path(base_dir)}
    now = now or dt.datetime.now(dt.timezone.utc)
    folder = lavide.publish_folder(cfg)
    rec = pub.bf_record(folder)
    posts: list[dict] = []
    counts = {k: 0 for k in ("scheduled", "publishing", "published", "error", "awaiting_status", "draft")}
    accounts: dict[str, dict] = {}
    latest_check = ""
    for key, entry in rec.items():
        channels = entry.get("kanaly") if isinstance(entry, dict) else {}
        for account, ch in (channels or {}).items():
            if not isinstance(ch, dict):
                continue
            bucket = _bucket(ch, now)
            counts[bucket] = counts.get(bucket, 0) + 1
            platform = str(ch.get("siet") or account)
            due = str(ch.get("due") or "")
            checked = str(ch.get("status_checked_at") or "")
            latest_check = max(latest_check, checked)
            a = accounts.setdefault(str(account), {"nazov": str(account), "platforma": platform,
                                                   "scheduled": 0, "publishing": 0, "published": 0,
                                                   "error": 0, "awaiting_status": 0, "draft": 0})
            a[bucket] = a.get(bucket, 0) + 1
            posts.append({"kluc": str(key), "video_id": Path(str(key)).stem.split("_", 1)[-1],
                          "ucet": str(account), "platforma": platform, "due": due,
                          "stav": bucket, "buffer_status": str(ch.get("buffer_status") or ""),
                          "status_checked_at": checked, "pokusy": _safe_int(ch.get("pokus")),
                          "status_error": str(ch.get("status_error") or "")[:260],
                          "post_id": str(ch.get("post_id") or ""),
                          "has_post": bool(ch.get("post_id"))})
    posts.sort(key=lambda x: (x.get("due", ""), x.get("ucet", "")), reverse=True)
    return {"enabled": bool(buffer_fronta.buffer_cfg(cfg)["enabled"]),
            "configured": bool(buffer_fronta.api_key()),
            "folder_exists": folder.exists(), "folder": str(folder),
            "total": len(posts), "counts": counts,
            "accounts": sorted(accounts.values(), key=lambda x: x["nazov"].lower()),
            "posts": posts[:max(1, min(int(limit), 200))],
            "last_status_check": latest_check}


def preview(cfg: dict, rq, log=None) -> dict:
    """Read-only preflight: asks Buffer for connected channels, then runs bf_fill(dry=True).

    No asset upload, post creation, manifest write or delete is performed.
    """
    lavide, buffer_fronta = _imports()
    log_lines: list[str] = []
    emit = log or log_lines.append
    cfg_b = buffer_fronta.buffer_cfg(cfg)
    key = buffer_fronta.api_key()
    if not key:
        raise RuntimeError("Chýba BUFFER_API_KEY. Náhľad potrebuje iba read-only Buffer API prístup.")
    folder = lavide.publish_folder(cfg)
    if not folder.exists():
        raise RuntimeError(f"Zložka na publikovanie neexistuje: {folder}")
    tz = ZoneInfo((cfg.get("schedule") or {}).get("timezone", "Europe/Bratislava"))
    rows = lavide.read_log(cfg)
    meta = {r["video_id"]: {"nika": r.get("nika", ""), "styl": r.get("styl", "")}
            for r in rows if r.get("video_id")}
    res = pub.bf_fill(rq, key, folder, cfg_b["platforms"], tz, cfg_b["limit"],
                      log=emit, accounts=cfg_b["ucty"], meta=meta,
                      krizovy=cfg_b["krizovy"], vyrovnaj=cfg_b["vyrovnaj"], dry=True)
    return {"preview": True, "changes_made": False, "summary": res,
            "log": log_lines, "scheduled_candidates": sum(res.get("odoslane", {}).values())}


def _append_event(folder: Path, event: dict) -> None:
    """Append a compact audit event; credentials and request headers are never accepted here."""
    path = folder / "publishing-events.jsonl"
    folder.mkdir(parents=True, exist_ok=True)
    row = {"ts": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), **event}
    with open(path, "a", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n")


def sync_statuses(cfg: dict, rq, *, folder: Path | None = None, now: dt.datetime | None = None,
                  max_posts: int = 60, min_interval_min: int = 15, force: bool = False,
                  log=print) -> dict:
    """Refresh Buffer status for known post IDs. Read-only remotely; only local status metadata changes."""
    _, buffer_fronta = _imports()
    key = buffer_fronta.api_key()
    if not key:
        raise RuntimeError("Chýba BUFFER_API_KEY.")
    if folder is None:
        lavide, _ = _imports()
        folder = lavide.publish_folder(cfg)
    now = now or dt.datetime.now(dt.timezone.utc)
    rec = pub.bf_record(folder)
    targets: list[tuple[str, str, dict]] = []
    for key_path, entry in rec.items():
        for account, channel in ((entry.get("kanaly") or {}).items() if isinstance(entry, dict) else []):
            if not isinstance(channel, dict) or not channel.get("post_id"):
                continue
            checked = _parse_dt(channel.get("status_checked_at"))
            remote = str(channel.get("buffer_status") or "").lower()
            if not force and checked and (now - checked).total_seconds() < min_interval_min * 60:
                continue
            if not force and remote == "sent" and checked and (now - checked).total_seconds() < 24 * 3600:
                continue
            targets.append((str(key_path), str(account), channel))
    targets.sort(key=lambda row: (str(row[2].get("due") or ""), row[0]), reverse=True)
    targets = targets[:max(1, min(int(max_posts), 120))]
    result = {"checked": 0, "changed": 0, "errors": 0, "skipped": 0, "items": []}
    tracker, owns_run = pipeline_runs.current_run("Publishing Engine – Buffer status sync", {
        "engine": "publishing", "provider": "buffer", "mode": "status_sync", "limit": len(targets)
    })
    stage_id = tracker.stage_start("buffer_status_sync", "Obnovujem stavy príspevkov", f"Kandidáti: {len(targets)}")
    started = time.monotonic()
    try:
        for key_path, account, channel in targets:
            post_id = str(channel.get("post_id") or "")
            previous = str(channel.get("buffer_status") or "unknown")
            try:
                current = pub.bf_post_status(rq, key, post_id) or "unknown"
                channel["buffer_status"] = current
                channel["status_checked_at"] = now.isoformat(timespec="seconds")
                channel.pop("status_error", None)
                if current in ("sent", "published"):
                    channel["stav"] = "ok"  # zachováva kompatibilitu so starším retry mechanizmom
                elif current in ("error", "failed"):
                    # Prázdny legacy stav umožní existujúcemu retry mechanizmu jeden pokus.
                    if channel.get("stav") in ("ok", "zlyhalo"):
                        channel["stav"] = ""
                elif current in ("scheduled", "pending", "queued", "sending", "publishing", "processing"):
                    if channel.get("stav") in ("ok", "zlyhalo"):
                        channel["stav"] = "scheduled"
                result["checked"] += 1
                changed = current != previous
                result["changed"] += int(changed)
                item = {"video": key_path, "account": account, "from": previous, "to": current}
                result["items"].append(item)
                if changed:
                    _append_event(folder, {"event": "status_changed", **item})
                    log(f"  {account} · {Path(key_path).name}: {previous} → {current}")
            except Exception as exc:  # noqa: BLE001 – jeden chybný post nesmie blokovať ostatné
                result["errors"] += 1
                error_text = pipeline_runs.redact(exc, 260)
                channel["status_error"] = error_text
                channel["status_checked_at"] = now.isoformat(timespec="seconds")
                _append_event(folder, {"event": "status_sync_error", "video": key_path,
                                       "account": account, "error": error_text})
                log(f"  ! {account} · {Path(key_path).name}: {pipeline_runs.redact(exc, 220)}")
        pub.bf_save(folder, rec)
        tracker.stage_finish(stage_id, "warning" if result["errors"] else "ok",
                             f"Skontrolované: {result['checked']}; zmenené: {result['changed']}; chyby: {result['errors']}.",
                             time.monotonic() - started)
        tracker.log(f"Buffer status sync: {result['checked']} checked, {result['changed']} changed, {result['errors']} errors.",
                    "warning" if result["errors"] else "info", "Publishing Engine")
        tracker.artifact(folder / pub.BF_ZAZNAM, "publishing_manifest", "Buffer queue manifest")
        tracker.artifact(folder / "publishing-events.jsonl", "publishing_audit", "Publishing events")
        if owns_run:
            tracker.finish("warning" if result["errors"] else "ok",
                           f"Skontrolované {result['checked']}, zmenené {result['changed']}, chyby {result['errors']}.")
        return result
    except BaseException as exc:
        tracker.stage_finish(stage_id, "error", f"{type(exc).__name__}: {exc}", time.monotonic() - started)
        if owns_run:
            tracker.finish("error", f"{type(exc).__name__}: {exc}")
        raise


def run(cfg: dict, rq, log=print) -> dict:
    """Application-facing entry point. Scheduling implementation stays in the Buffer adapter."""
    _, buffer_fronta = _imports()
    return buffer_fronta.run(cfg, rq, log=log)


def main(argv: list[str] | None = None) -> int:
    import requests
    import lavide
    args = list(sys.argv[1:] if argv is None else argv)
    action = args[0] if args else "run"
    cfg = lavide.load_config(ROOT / "config.yaml")
    if action == "snapshot":
        print(json.dumps(snapshot(cfg), ensure_ascii=False, indent=2))
        return 0
    if action == "preview":
        tracker, owner = pipeline_runs.current_run("Publishing Engine – Preview", {"mode": "preview", "provider": "buffer"})
        started = time.monotonic()
        sid = tracker.stage_start("buffer_preview", "Náhľad plánu", "Read-only; bez uploadu a vytvárania postov")
        try:
            result = preview(cfg, requests, log=tracker.log)
            for line in result["log"]:
                print(line)
            tracker.stage_finish(sid, "ok", f"Potenciálne naplánovateľné: {result['scheduled_candidates']}.", time.monotonic() - started)
            tracker.log(f"Read-only náhľad: {result['scheduled_candidates']} kandidátov.")
            if owner:
                tracker.finish("ok", f"Náhľad hotový, kandidáti: {result['scheduled_candidates']}; nič sa nezmenilo.")
            print(f"-> Náhľad hotový. Kandidáti: {result['scheduled_candidates']}. Nič sa nenahrávalo ani nemenilo.")
            return 0
        except Exception as exc:
            tracker.stage_finish(sid, "error", f"{type(exc).__name__}: {exc}", time.monotonic() - started)
            if owner:
                tracker.finish("error", f"{type(exc).__name__}: {exc}")
            raise
    if action == "sync-status":
        result = sync_statuses(cfg, requests, log=print, force="--force" in args)
        print(f"-> Skontrolované: {result['checked']}; zmenené: {result['changed']}; chyby: {result['errors']}.")
        return 0
    if action == "run":
        result = run(cfg, requests, log=print)
        sent = sum(result.get("odoslane", {}).values())
        q = ", ".join(f"{account} {count}" for account, count in result.get("vo_fronte", {}).items())
        print(f"-> Publishing Engine: {sent} nových príspevkov naplánovaných. Vo fronte: {q}.")
        return 0
    raise SystemExit("Použitie: publishing_engine.py [run|preview|sync-status|snapshot]")


if __name__ == "__main__":
    raise SystemExit(main())
