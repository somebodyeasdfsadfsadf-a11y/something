#!/usr/bin/env python3
"""Zlúči ručné exporty zo Spotify for Artists (strategy/data/raw/*.csv) do strategy/data/master_denne.csv.

  python tools/spotify_import.py

Rozpozná dva tvary (podľa hlavičky), ostatné súbory preskočí:
  - date,listeners,monthly listeners,...  (Audience, celý účet)  -> stĺpce ucet_*
  - date,streams  (pieseň po dňoch, názov súboru "<Pieseň>-timeline.csv", môže mať predponu RRRR-MM-DD_) -> streamy_<pieseň>
Zlučovanie je podľa dátumu: ten istý deň sa prepíše novšou hodnotou (bez duplicít), nové dni sa pridajú. Idempotentné.
"""
from __future__ import annotations

import csv
import datetime as dt
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "strategy" / "data"
MASTER = DATA / "master_denne.csv"
UCET = {"listeners": "ucet_posluchaci", "monthly listeners": "ucet_mesacni_posluchaci",
        "monthly active listeners": "ucet_mesacni_aktivni", "super listeners": "ucet_super_posluchaci",
        "streams": "ucet_streamy", "playlist adds": "ucet_pridania_do_playlistov", "saves": "ucet_ulozenia",
        "followers": "ucet_followeri"}
DEN = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]


def _citaj(f: Path) -> tuple[list[str], list[dict]]:
    with f.open(encoding="utf-8-sig", newline="") as fh:
        r = csv.DictReader(fh)
        return [c.strip().lower() for c in (r.fieldnames or [])], [{k.strip().lower(): v for k, v in row.items() if k} for row in r]


def piesen_z_nazvu(name: str) -> str:
    n = re.sub(r"^\d{4}-\d{2}-\d{2}_", "", name)
    n = re.sub(r"\(\d+\)", "", n)
    return re.sub(r"-timeline\.csv$", "", n, flags=re.I).strip()


def hodnoty(f: Path) -> dict[str, dict[str, str]]:
    """{datum: {stlpec_masteru: hodnota}} z jedného exportu; {} ak tvar nepoznáme."""
    try:
        hl, rows = _citaj(f)
    except (OSError, UnicodeDecodeError, csv.Error):
        return {}
    out: dict[str, dict[str, str]] = {}
    if hl and hl[0] == "date" and "monthly listeners" in hl:
        for r in rows:
            if re.fullmatch(r"\d{4}-\d{2}-\d{2}", r.get("date", "")):
                out[r["date"]] = {UCET[k]: v for k, v in r.items() if k in UCET and v != ""}
    elif hl == ["date", "streams"] and f.name.lower().endswith("-timeline.csv"):
        col = "streamy_" + piesen_z_nazvu(f.name)
        for r in rows:
            if re.fullmatch(r"\d{4}-\d{2}-\d{2}", r.get("date", "")) and r.get("streams", "") != "":
                out[r["date"]] = {col: r["streams"]}
    return out


def zluc(master: Path | None = None, raw: Path | None = None) -> int:
    """Vráti počet zmenených hodnôt (0 = nič nové)."""
    master, raw = master or MASTER, raw or DATA / "raw"
    with master.open(encoding="utf-8", newline="") as fh:
        rd = csv.DictReader(fh)
        cols, dni = list(rd.fieldnames or []), {r["datum"]: r for r in rd}
    zmien = 0
    for f in sorted(raw.glob("*.csv"), key=lambda p: (re.match(r"\d{4}-\d{2}-\d{2}_", p.name) is not None, p.name)):
        for datum, vals in hodnoty(f).items():
            for k in vals:
                if k not in cols:
                    cols.append(k)
            row = dni.setdefault(datum, {"datum": datum, "den_v_tyzdni": DEN[dt.date.fromisoformat(datum).weekday()]})
            for k, v in vals.items():
                if row.get(k) != v:
                    row[k] = v
                    zmien += 1
    if zmien:
        with master.open("w", encoding="utf-8", newline="") as fh:
            w = csv.DictWriter(fh, cols, restval="")
            w.writeheader()
            w.writerows(dni[d] for d in sorted(dni))
    return zmien


def main() -> int:
    n = zluc()
    print(f"Zlúčených zmien v master_denne.csv: {n}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
