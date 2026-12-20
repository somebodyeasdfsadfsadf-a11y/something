"""Local caption candidate generation and moderation for LaVide.

Generation uses the existing offline template/bandit generator in tools/captions_bandit.py.
Candidates are stored separately until an explicit approval appends them to strategy/captions.csv,
which is the only caption file read by the video renderer.
"""
from __future__ import annotations

import csv
import datetime as dt
import importlib.util
import io
import json
import os
import sqlite3
import tempfile
import uuid
from pathlib import Path
from typing import Any

MAX_GENERATE = 500
MAX_BULK_ACTION = 1000
MAX_IMPORT_ROWS = 5000
STATUSES = {"pending", "approved", "rejected"}


class CaptionReviewError(ValueError):
    """An expected caption moderation or generation error."""


def _paths(root: Path) -> tuple[Path, Path, Path]:
    strategy = Path(root) / "strategy"
    return strategy, strategy / "caption-review.sqlite3", strategy / "captions.csv"


def _connect(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(db_path, timeout=20)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA busy_timeout=20000")
    con.execute("PRAGMA journal_mode=WAL")
    con.executescript("""
        CREATE TABLE IF NOT EXISTS caption_candidates (
            candidate_id TEXT PRIMARY KEY,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            song TEXT NOT NULL,
            niche TEXT NOT NULL DEFAULT '',
            hook_id TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL CHECK(status IN ('pending','approved','rejected')),
            row_json TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_caption_candidates_song_status_created
            ON caption_candidates(song, status, created_at DESC);
        CREATE INDEX IF NOT EXISTS idx_caption_candidates_status_created
            ON caption_candidates(status, created_at DESC);
    """)
    return con


def _read_csv(path: Path) -> tuple[list[dict[str, str]], list[str]]:
    if not path.exists():
        return [], []
    with path.open("r", encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        return list(reader), list(reader.fieldnames or [])


def _generator(root: Path):
    """Load a project-local captions_bandit module with all paths anchored at root."""
    path = Path(root) / "tools" / "captions_bandit.py"
    if not path.is_file():
        raise CaptionReviewError("Chýba tools/captions_bandit.py; lokálny generátor captionov sa nenašiel.")
    name = f"lavide_captions_bandit_{abs(hash(str(path.resolve())))}"
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise CaptionReviewError("Lokálny generátor captionov sa nepodarilo načítať.")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    strategy = Path(root) / "strategy"
    module.ROOT = Path(root)
    module.S = strategy
    module.CAPS = strategy / "captions.csv"
    module.HOOKS = strategy / "hooky.csv"
    module.LOG = strategy / "videa-log.csv"
    module.METRICS = strategy / "metriky.csv"
    module.TPL = strategy / "caption-sablony.csv"
    module.STYLY = strategy / "caption-styly.csv"
    module.SADY = strategy / "hashtag-sady.csv"
    module.NTAGY = strategy / "niky-tagy.csv"
    module.HNIKY = strategy / "hook-niky.csv"
    module.FAZY = strategy / "fazy.csv"
    module.DOSAH = strategy / "dosah.csv"

    def local_niche_filter():
        state_path = strategy / "fazy.csv"
        if not state_path.exists():
            return None
        try:
            with state_path.open("r", encoding="utf-8-sig", newline="") as fh:
                rows = list(csv.DictReader(fh))
            active = {r.get("id", "") for r in rows
                      if r.get("dim") == "nika" and r.get("stav") == "aktivne" and r.get("id")}
            return active or None
        except OSError:
            return None

    module.niche_filter = local_niche_filter
    return module


def _all_existing_rows(root: Path, con: sqlite3.Connection, song: str) -> list[dict]:
    strategy, _db, captions_path = _paths(root)
    live, _fields = _read_csv(captions_path)
    rows = list(live)
    for item in con.execute("SELECT row_json FROM caption_candidates WHERE song=?", (song,)):
        try:
            value = json.loads(item["row_json"])
            if isinstance(value, dict):
                rows.append(value)
        except (ValueError, TypeError):
            continue
    return rows


def generate_candidates(root: Path, song: str, count: int, seed: str | None = None) -> dict:
    """Generate offline template-based candidates into the moderation DB, never the active CSV."""
    song = str(song or "").strip()
    if not song:
        raise CaptionReviewError("Nie je vybraná pieseň.")
    try:
        count = int(count)
    except (TypeError, ValueError):
        raise CaptionReviewError("Počet návrhov musí byť celé číslo.") from None
    if not 1 <= count <= MAX_GENERATE:
        raise CaptionReviewError(f"Počet návrhov musí byť 1 až {MAX_GENERATE}.")

    strategy, db_path, captions_path = _paths(root)
    required = [strategy / "hooky.csv", strategy / "caption-sablony.csv",
                strategy / "caption-styly.csv", strategy / "hashtag-sady.csv"]
    missing = [p.name for p in required if not p.is_file()]
    if missing:
        raise CaptionReviewError("Chýbajú podklady generátora: " + ", ".join(missing))

    con = _connect(db_path)
    try:
        existing = _all_existing_rows(root, con, song)
        gen = _generator(Path(root))
        try:
            rows = gen.generate(song, count, seed=seed or uuid.uuid4().hex[:12], existing_rows=existing)
        except SystemExit as exc:
            raise CaptionReviewError(str(exc)) from None
        except (KeyError, ValueError, OSError) as exc:
            raise CaptionReviewError(f"Lokálny generátor nedokázal vytvoriť návrhy: {exc}") from None
        if not rows:
            raise CaptionReviewError(
                f"Pre pieseň „{song}“ už lokálne šablóny nevytvorili novú kombináciu. "
                "Tento offline generátor má konečný počet kombinácií; pridaj ďalšie riadky do "
                "strategy/caption-sablony.csv alebo importuj väčší CSV balík na moderovanie."
            )
        now = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
        inserted = 0
        con.execute("BEGIN IMMEDIATE")
        for row in rows:
            candidate_id = uuid.uuid4().hex
            con.execute("""INSERT INTO caption_candidates
                (candidate_id,created_at,updated_at,song,niche,hook_id,status,row_json)
                VALUES(?,?,?,?,?,?,?,?)""",
                (candidate_id, now, now, song, str(row.get("niche") or ""),
                 str(row.get("hook_id") or ""), "pending",
                 json.dumps(row, ensure_ascii=False, separators=(",", ":"))))
            inserted += 1
        con.commit()
        return {"created": inserted, "requested": count, "song": song,
                "message": f"Vytvorených {inserted} lokálnych návrhov. Zatiaľ nie sú aktívne; čakajú na moderovanie."}
    except Exception:
        if con.in_transaction:
            con.rollback()
        raise
    finally:
        con.close()


def list_candidates(root: Path, song: str = "", status: str = "pending", query: str = "",
                    niche: str = "", page: int = 1, per_page: int = 50) -> dict:
    """Paginated server-side list and status summary, suitable for thousands of candidates."""
    if status not in {"pending", "approved", "rejected", "all"}:
        status = "pending"
    try:
        page = max(1, int(page))
        per_page = min(100, max(10, int(per_page)))
    except (TypeError, ValueError):
        page, per_page = 1, 50
    _strategy, db_path, captions_path = _paths(root)
    con = _connect(db_path)
    try:
        where, params = [], []
        if song:
            where.append("song=?"); params.append(song)
        if status != "all":
            where.append("status=?"); params.append(status)
        if niche:
            where.append("niche=?"); params.append(niche)
        if query.strip():
            where.append("(row_json LIKE ? OR hook_id LIKE ? OR niche LIKE ?)")
            like = f"%{query.strip()}%"; params.extend([like, like, like])
        clause = " WHERE " + " AND ".join(where) if where else ""
        total = int(con.execute(f"SELECT COUNT(*) FROM caption_candidates{clause}", params).fetchone()[0])
        offset = (page - 1) * per_page
        records = con.execute(
            f"SELECT candidate_id,created_at,updated_at,song,niche,hook_id,status,row_json "
            f"FROM caption_candidates{clause} ORDER BY created_at DESC,candidate_id DESC LIMIT ? OFFSET ?",
            [*params, per_page, offset]).fetchall()
        items = []
        for rec in records:
            try:
                row = json.loads(rec["row_json"])
            except (ValueError, TypeError):
                row = {}
            items.append({"candidate_id": rec["candidate_id"], "created_at": rec["created_at"],
                          "song": rec["song"], "niche": rec["niche"], "hook_id": rec["hook_id"],
                          "status": rec["status"], "row": row})
        summary_rows = con.execute(
            "SELECT status,COUNT(*) AS n FROM caption_candidates WHERE (?='' OR song=?) GROUP BY status",
            (song, song)).fetchall()
        summary = {k: 0 for k in STATUSES}
        summary.update({r["status"]: int(r["n"]) for r in summary_rows})
        live, _ = _read_csv(captions_path)
        live_count = sum(1 for r in live if not song or (r.get("song") or "") == song)
        niches = [r[0] for r in con.execute(
            "SELECT DISTINCT niche FROM caption_candidates WHERE (?='' OR song=?) AND niche<>'' ORDER BY niche",
            (song, song)).fetchall()]
        return {"items": items, "total": total, "page": page, "per_page": per_page,
                "pages": max(1, (total + per_page - 1) // per_page), "summary": summary,
                "active_captions": live_count, "niches": niches}
    finally:
        con.close()



def import_candidates_csv(root: Path, song: str, csv_text: str) -> dict:
    """Import a prepared CSV batch into pending moderation without touching active captions."""
    song = str(song or "").strip()
    if not song:
        raise CaptionReviewError("Vyber pieseň, ku ktorej patria importované captiony.")
    if not isinstance(csv_text, str) or not csv_text.strip():
        raise CaptionReviewError("CSV súbor je prázdny.")
    if len(csv_text.encode("utf-8")) > 4_500_000:
        raise CaptionReviewError("CSV je príliš veľké (limit približne 4,5 MB).")
    try:
        reader = csv.DictReader(io.StringIO(csv_text.lstrip("\ufeff")))
        if not reader.fieldnames:
            raise CaptionReviewError("CSV nemá hlavičku.")
        rows = list(reader)
    except csv.Error as exc:
        raise CaptionReviewError(f"CSV sa nepodarilo prečítať: {exc}") from None
    if not rows:
        raise CaptionReviewError("CSV neobsahuje žiadne riadky.")
    if len(rows) > MAX_IMPORT_ROWS:
        raise CaptionReviewError(f"Naraz možno importovať najviac {MAX_IMPORT_ROWS} riadkov.")

    strategy, db_path, captions_path = _paths(root)
    hooks_path = strategy / "hooky.csv"
    try:
        with hooks_path.open("r", encoding="utf-8-sig", newline="") as fh:
            valid_refs = set()
            for hook in csv.DictReader(fh):
                if (hook.get("piesen") or "").strip() != song:
                    continue
                try:
                    active = float((hook.get("vaha") or "1").strip()) > 0
                except (TypeError, ValueError):
                    active = False
                ref = (hook.get("lyric_ref") or "").strip()
                if active and ref:
                    valid_refs.add(ref)
    except OSError:
        valid_refs = set()
    if not valid_refs:
        raise CaptionReviewError(f"Pre pieseň „{song}“ chýbajú použiteľné hooky v strategy/hooky.csv.")

    normalized = []
    for index, raw in enumerate(rows, start=2):
        row = {str(k or "").strip(): str(v or "").strip() for k, v in raw.items() if k}
        caption = row.get("caption", "")
        screen = row.get("on_screen_text", "")
        lyric_ref = row.get("lyric_ref", "")
        if not caption or not screen:
            raise CaptionReviewError(f"Riadok {index}: chýba caption alebo on_screen_text.")
        if lyric_ref not in valid_refs:
            raise CaptionReviewError(f"Riadok {index}: lyric_ref „{lyric_ref or '—'}“ nepatrí medzi aktívne hooky piesne „{song}“. ")
        row["song"] = song
        if not row.get("hook_id"):
            row["hook_id"] = f"IMPORT-{uuid.uuid4().hex[:8].upper()}"
        if not row.get("niche"):
            row["niche"] = ""
        if not row.get("format"):
            row["format"] = "lyric_overlay"
        if not row.get("hashtags"):
            row["hashtags"] = ""
        if not row.get("slot"):
            row["slot"] = ""
        normalized.append(row)

    con = _connect(db_path)
    try:
        live, _ = _read_csv(captions_path)
        seen = {(song, str(r.get("on_screen_text") or ""), str(r.get("caption") or "")) for r in live}
        existing_rows = con.execute("SELECT row_json FROM caption_candidates WHERE song=?", (song,)).fetchall()
        for item in existing_rows:
            try:
                value = json.loads(item["row_json"])
                seen.add((song, str(value.get("on_screen_text") or ""), str(value.get("caption") or "")))
            except (ValueError, TypeError):
                pass
        now = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
        inserted = skipped = 0
        con.execute("BEGIN IMMEDIATE")
        for row in normalized:
            key = (song, row.get("on_screen_text", ""), row.get("caption", ""))
            if key in seen:
                skipped += 1
                continue
            seen.add(key)
            con.execute("""INSERT INTO caption_candidates
                (candidate_id,created_at,updated_at,song,niche,hook_id,status,row_json)
                VALUES(?,?,?,?,?,?,?,?)""",
                (uuid.uuid4().hex, now, now, song, row.get("niche", ""), row.get("hook_id", ""),
                 "pending", json.dumps(row, ensure_ascii=False, separators=(",", ":"))))
            inserted += 1
        con.commit()
        return {"created": inserted, "skipped": skipped, "requested": len(normalized),
                "message": f"Importované návrhy: {inserted}; duplicitné preskočené: {skipped}. Všetky nové riadky čakajú na moderovanie."}
    except Exception:
        if con.in_transaction:
            con.rollback()
        raise
    finally:
        con.close()


def select_filtered_candidates(root: Path, song: str = "", query: str = "", niche: str = "", limit: int = 1000) -> dict:
    """Return pending IDs matching current filters, capped for safe bulk moderation."""
    try:
        limit = min(MAX_BULK_ACTION, max(1, int(limit)))
    except (TypeError, ValueError):
        limit = MAX_BULK_ACTION
    _strategy, db_path, _captions_path = _paths(root)
    con = _connect(db_path)
    try:
        where = ["status='pending'"]
        params: list[str] = []
        if song:
            where.append("song=?"); params.append(song)
        if niche:
            where.append("niche=?"); params.append(niche)
        if query.strip():
            where.append("(row_json LIKE ? OR hook_id LIKE ? OR niche LIKE ?)")
            like = f"%{query.strip()}%"; params.extend([like, like, like])
        clause = " WHERE " + " AND ".join(where)
        total = int(con.execute(f"SELECT COUNT(*) FROM caption_candidates{clause}", params).fetchone()[0])
        rows = con.execute(
            f"SELECT candidate_id FROM caption_candidates{clause} ORDER BY created_at ASC,candidate_id ASC LIMIT ?",
            [*params, limit]).fetchall()
        ids = [r[0] for r in rows]
        return {"ids": ids, "total": total, "selected": len(ids), "truncated": total > len(ids),
                "message": (f"Vybraných {len(ids)} z {total} čakajúcich návrhov." if total > len(ids)
                            else f"Vybraných všetkých {len(ids)} čakajúcich návrhov.")}
    finally:
        con.close()


def moderate_mixed(root: Path, approve_ids: list[str], reject_ids: list[str]) -> dict:
    """Atomically approve/reject a mixed batch; approved rows enter captions.csv once."""
    if not isinstance(approve_ids, list) or not isinstance(reject_ids, list):
        raise CaptionReviewError("Zoznamy schválených a zamietnutých ID musia byť polia.")
    approve = list(dict.fromkeys(str(x) for x in approve_ids if str(x)))
    reject = list(dict.fromkeys(str(x) for x in reject_ids if str(x)))
    if set(approve) & set(reject):
        raise CaptionReviewError("Ten istý caption nemôže byť naraz schválený aj zamietnutý.")
    all_ids = approve + reject
    if not all_ids:
        raise CaptionReviewError("Nie sú pripravené žiadne rozhodnutia.")
    if len(all_ids) > MAX_BULK_ACTION:
        raise CaptionReviewError(f"V jednej dávke možno uložiť najviac {MAX_BULK_ACTION} rozhodnutí.")

    _strategy, db_path, captions_path = _paths(root)
    con = _connect(db_path)
    original_bytes = captions_path.read_bytes() if captions_path.exists() else None
    try:
        con.execute("BEGIN IMMEDIATE")
        placeholders = ",".join("?" for _ in all_ids)
        selected = con.execute(
            f"SELECT candidate_id,status,row_json FROM caption_candidates WHERE candidate_id IN ({placeholders})",
            all_ids).fetchall()
        pending = {r["candidate_id"]: r for r in selected if r["status"] == "pending"}
        approving = [pending[x] for x in approve if x in pending]
        rejecting = [pending[x] for x in reject if x in pending]

        appended = 0
        if approving:
            live, old_fields = _read_csv(captions_path)
            fields = list(dict.fromkeys([*old_fields, *getattr(_generator(Path(root)), "FIELDS", [])]))
            if not fields:
                fields = ["song", "hook_id", "niche", "format", "on_screen_text", "caption", "hashtags",
                          "slot", "lyric_ref", "cta_type", "screen_tpl", "caption_tpl", "caption_styl", "tag_set"]
            existing_keys = {(str(r.get("song") or ""), str(r.get("on_screen_text") or ""),
                              str(r.get("caption") or "")) for r in live}
            for rec in approving:
                row = json.loads(rec["row_json"])
                key = (str(row.get("song") or ""), str(row.get("on_screen_text") or ""),
                       str(row.get("caption") or ""))
                if key not in existing_keys:
                    live.append(row); existing_keys.add(key); appended += 1
            _write_csv_atomic(captions_path, live, fields)

        now = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
        if approving:
            con.executemany("UPDATE caption_candidates SET status='approved',updated_at=? WHERE candidate_id=? AND status='pending'",
                            [(now, r["candidate_id"]) for r in approving])
        if rejecting:
            con.executemany("UPDATE caption_candidates SET status='rejected',updated_at=? WHERE candidate_id=? AND status='pending'",
                            [(now, r["candidate_id"]) for r in rejecting])
        con.commit()
        changed = len(approving) + len(rejecting)
        skipped = len(all_ids) - changed
        return {"approved": len(approving), "rejected": len(rejecting), "changed": changed,
                "appended": appended, "skipped": skipped,
                "message": f"Uložené rozhodnutia: {len(approving)} schválených, {len(rejecting)} zamietnutých, {appended} pridaných do aktívnej captions.csv"}
    except Exception:
        if con.in_transaction:
            con.rollback()
        try:
            if original_bytes is None:
                captions_path.unlink(missing_ok=True)
            else:
                captions_path.write_bytes(original_bytes)
        except OSError:
            pass
        raise
    finally:
        con.close()

def _write_csv_atomic(path: Path, rows: list[dict], fields: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=path.stem + "-", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as fh:
            writer = csv.DictWriter(fh, fieldnames=fields, extrasaction="ignore")
            writer.writeheader()
            writer.writerows(rows)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(temp_name, path)
    finally:
        try:
            os.unlink(temp_name)
        except FileNotFoundError:
            pass


def moderate_candidates(root: Path, candidate_ids: list[str], action: str) -> dict:
    """Approve/reject pending candidates. Only approved rows enter captions.csv."""
    if action not in ("approve", "reject"):
        raise CaptionReviewError("Akcia musí byť approve alebo reject.")
    if not isinstance(candidate_ids, list) or not candidate_ids:
        raise CaptionReviewError("Najprv vyber aspoň jeden návrh.")
    ids = list(dict.fromkeys(str(x) for x in candidate_ids if str(x)))
    if len(ids) > MAX_BULK_ACTION:
        raise CaptionReviewError(f"Naraz možno spracovať najviac {MAX_BULK_ACTION} návrhov.")

    _strategy, db_path, captions_path = _paths(root)
    con = _connect(db_path)
    original_bytes = captions_path.read_bytes() if captions_path.exists() else None
    try:
        con.execute("BEGIN IMMEDIATE")
        placeholders = ",".join("?" for _ in ids)
        selected = con.execute(
            f"SELECT candidate_id,song,hook_id,status,row_json FROM caption_candidates "
            f"WHERE candidate_id IN ({placeholders})", ids).fetchall()
        pending = [r for r in selected if r["status"] == "pending"]
        if not pending:
            con.rollback()
            return {"changed": 0, "appended": 0, "skipped": len(ids),
                    "message": "Vybrané návrhy už boli spracované alebo sa nenašli."}

        appended = 0
        if action == "approve":
            live, old_fields = _read_csv(captions_path)
            fields = list(dict.fromkeys([*old_fields, *getattr(_generator(Path(root)), "FIELDS", [])]))
            if not fields:
                fields = ["song", "hook_id", "niche", "format", "on_screen_text", "caption", "hashtags",
                          "slot", "lyric_ref", "cta_type", "screen_tpl", "caption_tpl", "caption_styl", "tag_set"]
            existing_keys = {(str(r.get("song") or ""), str(r.get("on_screen_text") or ""),
                              str(r.get("caption") or "")) for r in live}
            for rec in pending:
                row = json.loads(rec["row_json"])
                key = (str(row.get("song") or ""), str(row.get("on_screen_text") or ""),
                       str(row.get("caption") or ""))
                if key in existing_keys:
                    continue
                live.append(row); existing_keys.add(key); appended += 1
            # Compensation restores the active CSV if anything fails before DB commit.
            _write_csv_atomic(captions_path, live, fields)

        new_status = "approved" if action == "approve" else "rejected"
        now = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
        con.executemany("UPDATE caption_candidates SET status=?,updated_at=? WHERE candidate_id=? AND status='pending'",
                        [(new_status, now, r["candidate_id"]) for r in pending])
        con.commit()
        return {"changed": len(pending), "appended": appended,
                "skipped": len(ids) - len(pending),
                "message": (f"Schválené: {len(pending)}; do aktívnej captions.csv pridané: {appended}."
                            if action == "approve" else f"Zamietnuté: {len(pending)}. Nepridali sa do aktívnych captions.")}
    except Exception:
        if con.in_transaction:
            con.rollback()
        if action == "approve":
            try:
                if original_bytes is None:
                    captions_path.unlink(missing_ok=True)
                else:
                    captions_path.write_bytes(original_bytes)
            except OSError:
                pass
        raise
    finally:
        con.close()
