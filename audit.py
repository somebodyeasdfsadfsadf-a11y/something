"""Karta „Audit“ v ovládacom paneli: týždenný audit projektu a návrhy na jedno kliknutie.

Claude v projekte raz týždenne zapíše:
  strategy/audit/<dátum>.md      celý audit (panel ukáže najnovší a históriu)
  strategy/audit-navrhy.csv      návrhy: id, datum, nazov, preco, dosledok, typ, kluc, hodnota, stav, vybavene
    typ config = „Použiť“ prepíše jednu hodnotu v config.yaml (kluc = názov kľúča, je v súbore jedinečný)
    typ info   = len na vedomie, „Použiť“ znamená súhlas (Claude ho zapracuje pri ďalšom behu)
    stav: navrh | prijate | zamietnute
Panel sa synchronizuje s GitHubom, takže rozhodnutie uvidí aj Claude.
"""
from __future__ import annotations

import csv
import datetime as dt
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent
NAVRHY = ROOT / "strategy" / "audit-navrhy.csv"
AUDITY = ROOT / "strategy" / "audit"
CONFIG = ROOT / "config.yaml"
VIDENE = ROOT / ".audit-videne"  # lokálne: posledný audit, ktorý si otvoril (pre odznak)
FIELDS = ["id", "datum", "nazov", "preco", "dosledok", "typ", "kluc", "hodnota", "stav", "vybavene"]


def citaj(f: Path | None = None) -> list[dict]:
    f = f or NAVRHY
    if not f.exists():
        return []
    with open(f, encoding="utf-8-sig", newline="") as fh:
        rows = list(csv.DictReader(fh))
    for r in rows:
        for k in FIELDS:
            r[k] = r.get(k) or ""
        r["stav"] = r["stav"] or "navrh"
    return rows


def zapis(rows: list[dict], f: Path | None = None) -> None:
    f = f or NAVRHY
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=FIELDS, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
    tmp.replace(f)


def nastav_kluc(text: str, kluc: str, hodnota: str) -> str:
    """Prepíše `kluc: hodnota` (prvý výskyt, akékoľvek odsadenie) a zachová komentár za hodnotou."""
    if not re.fullmatch(r"[A-Za-z_][\w]*", kluc):
        raise ValueError(f"zlý kľúč {kluc!r}")
    pat = re.compile(rf"^([ \t]*{re.escape(kluc)}:[ \t]*)([^#\n]*?)([ \t]*#.*)?$", re.M)
    if not pat.search(text):
        raise ValueError(f"kľúč {kluc} v config.yaml nie je")
    val = hodnota if re.fullmatch(r"-?\d+(\.\d+)?|true|false", hodnota) else json.dumps(hodnota, ensure_ascii=False)
    return pat.sub(lambda m: m.group(1) + val + (m.group(3) or ""), text, count=1)


def rozhodni(id_: str, prijat: bool, f: Path | None = None, config: Path | None = None) -> dict:
    """Použiť / Zamietnuť návrh. Pri typ config a Použiť prepíše hodnotu v config.yaml."""
    rows = citaj(f)
    r = next((x for x in rows if x["id"] == id_), None)
    if r is None:
        raise KeyError(id_)
    if r["stav"] != "navrh":
        return r
    if prijat and r["typ"] == "config":
        cf = config or CONFIG
        cf.write_text(nastav_kluc(cf.read_text(encoding="utf-8"), r["kluc"], r["hodnota"]), encoding="utf-8")
    r["stav"] = "prijate" if prijat else "zamietnute"
    r["vybavene"] = dt.datetime.now().isoformat(timespec="minutes")
    zapis(rows, f)
    return r


def audity(d: Path | None = None) -> list[dict]:
    d = d or AUDITY
    out = []
    for p in sorted(d.glob("*.md"), reverse=True) if d.exists() else []:
        out.append({"datum": p.stem, "text": p.read_text(encoding="utf-8")})
    return out


def stav(f: Path | None = None, d: Path | None = None, videne: Path | None = None) -> dict:
    """Pre panel: návrhy, audity a koľko je nového (odznak)."""
    nav = citaj(f)
    au = audity(d)
    vf = videne or VIDENE
    seen = vf.read_text(encoding="utf-8").strip() if vf.exists() else ""
    novy = bool(au) and au[0]["datum"] > seen
    caka = sum(r["stav"] == "navrh" for r in nav)
    return {"navrhy": nav, "audity": au, "novy_audit": novy, "caka": caka, "odznak": caka + (1 if novy and not caka else 0)}


def videl(datum: str, videne: Path | None = None) -> None:
    (videne or VIDENE).write_text(datum, encoding="utf-8")
