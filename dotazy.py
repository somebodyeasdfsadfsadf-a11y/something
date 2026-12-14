"""Okno „Čo potrebujem od teba“: otázky modelu, skriptov a vlákien v projekte na používateľa.

Zápis je v strategy/dotazy.csv (ide na GitHub spolu so strategy/, takže ho vidí aj projekt v Claude).
Ovládací panel (gui.py) ich ukáže s krátkym „prečo“ a jednoduchou odpoveďou:
  typ text     = pole na odpoveď
  typ subor    = nahratie súboru (uloží sa do strategy/odpovede/)
  typ ano_nie  = dve tlačidlá ÁNO / NIE

Pridať otázku zo skriptu:
    import dotazy
    dotazy.pridaj("tiktok-hashtagy", "Pošli screenshot hashtagov z TikTok Studia", "Model nevie, ktoré sady hashtagov fungujú.",
                  typ="subor", zdroj="analyza")
Pridať otázku z projektu v Claude: dopísať riadok do strategy/dotazy.csv a pushnúť (panel si ho stiahne pri ďalšom behu).
Rovnaké id sa nepridá dvakrát. Odpovedané otázky ostávajú v súbore (stav zodpovedane), aby ich model vedel prečítať.
"""
from __future__ import annotations

import csv
import datetime as dt
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SUBOR = ROOT / "strategy" / "dotazy.csv"
ODPOVEDE = ROOT / "strategy" / "odpovede"
FIELDS = ["id", "vytvorene", "zdroj", "otazka", "preco", "typ", "stav", "odpoved", "odpovedane"]
TYPY = ("text", "subor", "ano_nie")


def _now() -> str:
    return dt.datetime.now().isoformat(timespec="minutes")


def citaj(f: Path | None = None) -> list[dict]:
    f = f or SUBOR
    if not f.exists():
        return []
    with open(f, encoding="utf-8-sig", newline="") as fh:
        rows = list(csv.DictReader(fh))
    for r in rows:
        for k in FIELDS:
            r[k] = r.get(k) or ""
        if r["typ"] not in TYPY:
            r["typ"] = "text"
        r["stav"] = r["stav"] or "otvorene"
    return rows


def zapis(rows: list[dict], f: Path | None = None) -> None:
    f = f or SUBOR
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=FIELDS, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
    tmp.replace(f)


def bezpecne_id(s: str) -> str:
    s = re.sub(r"[^A-Za-z0-9_-]+", "-", s or "").strip("-")
    return s[:60] or "dotaz"


def pridaj(id: str, otazka: str, preco: str = "", typ: str = "text", zdroj: str = "", f: Path | None = None) -> bool:
    """Pridá otázku, ak ešte nie je (podľa id). Vráti True, ak pribudla."""
    rows = citaj(f)
    id = bezpecne_id(id)
    if any(r["id"] == id for r in rows):
        return False
    rows.append({"id": id, "vytvorene": _now(), "zdroj": zdroj, "otazka": otazka, "preco": preco,
                 "typ": typ if typ in TYPY else "text", "stav": "otvorene", "odpoved": "", "odpovedane": ""})
    zapis(rows, f)
    return True


def otvorene(f: Path | None = None) -> list[dict]:
    return [r for r in citaj(f) if r["stav"] == "otvorene"]


def odpovedz(id: str, odpoved: str, f: Path | None = None) -> bool:
    rows = citaj(f)
    for r in rows:
        if r["id"] == id:
            r.update({"odpoved": odpoved, "stav": "zodpovedane", "odpovedane": _now()})
            zapis(rows, f)
            return True
    return False


def zrus(id: str, f: Path | None = None) -> bool:
    rows = citaj(f)
    for r in rows:
        if r["id"] == id:
            r.update({"stav": "zrusene", "odpovedane": _now()})
            zapis(rows, f)
            return True
    return False
