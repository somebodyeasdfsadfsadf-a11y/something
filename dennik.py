"""Denník a postup: čo systém robil a zlepšil, aby si to vedel skontrolovať bez otázok.

strategy/dennik.csv        chronologický záznam (cas, typ, udalost, detail, vysledok); píše ho ovládací panel,
                           týždenný beh (lavide.py tyzden) a môže doň písať aj projekt v Claude
strategy/dennik-report.md  súhrn za posledných 7 dní + kontrola zdravia; prepisuje sa pri každom zázname,
                           číta ho koordinátor projektu na report

typ: davka | zverejnenie | metriky | model | zabery | nastavenie | oprava | chyba | projekt
vysledok: ok | chyba | info
"""
from __future__ import annotations

import csv
import datetime as dt
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SUBOR = ROOT / "strategy" / "dennik.csv"
REPORT = ROOT / "strategy" / "dennik-report.md"
FIELDS = ["cas", "typ", "udalost", "detail", "vysledok"]
NAZVY = {"davka": "Dávky videí", "zverejnenie": "Príprava na mobil", "metriky": "Metriky", "model": "Model",
         "zabery": "Zábery", "nastavenie": "Nastavenia", "oprava": "Opravy", "chyba": "Chyby", "projekt": "Projekt"}


def citaj(f: Path | None = None) -> list[dict]:
    f = f or SUBOR
    if not f.exists():
        return []
    with open(f, encoding="utf-8-sig", newline="") as fh:
        return [{k: r.get(k) or "" for k in FIELDS} for r in csv.DictReader(fh)]


def zapis(typ: str, udalost: str, detail: str = "", vysledok: str = "ok", f: Path | None = None,
          report: Path | None = None, now: dt.datetime | None = None) -> dict:
    f = f or SUBOR
    row = {"cas": (now or dt.datetime.now()).isoformat(timespec="minutes"), "typ": typ, "udalost": udalost.strip(),
           "detail": " ".join(detail.split())[:600], "vysledok": vysledok}
    f.parent.mkdir(parents=True, exist_ok=True)
    new = not f.exists()
    with open(f, "a", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=FIELDS)
        if new:
            w.writeheader()
        w.writerow(row)
    try:
        napis_report(citaj(f), report or (REPORT if f == SUBOR else f.with_name("dennik-report.md")), now)
    except OSError:
        pass
    return row


def _t(r: dict) -> dt.datetime | None:
    try:
        return dt.datetime.fromisoformat(r["cas"])
    except (KeyError, ValueError):
        return None


def tyzden(rows: list[dict], now: dt.datetime | None = None, dni: int = 7) -> list[dict]:
    now = now or dt.datetime.now()
    return [r for r in rows if (t := _t(r)) and t >= now - dt.timedelta(days=dni)]


def suhrn(rows: list[dict], now: dt.datetime | None = None) -> list[str]:
    """Súhrn za 7 dní v pár vetách."""
    w = tyzden(rows, now)
    if not w:
        return ["Za posledných 7 dní sa nič nezaznamenalo."]
    by: dict[str, list[dict]] = {}
    for r in w:
        by.setdefault(r["typ"], []).append(r)
    out = [f"Záznamy za posledných 7 dní: {len(w)}, chyby: {sum(r['vysledok'] == 'chyba' for r in w)}."]
    for typ, rs in by.items():
        last = rs[-1]
        out.append(f"{NAZVY.get(typ, typ)}: {len(rs)}×, naposledy {last['cas'].replace('T', ' ')} – {last['udalost']}"
                   + (f" ({last['detail'][:120]})" if last["detail"] else ""))
    return out


def zdravie(rows: list[dict], now: dt.datetime | None = None) -> list[dict]:
    """Kontrola zdravia: [{stav: ok|pozor|chyba, text}]."""
    now = now or dt.datetime.now()
    out = []
    davky = [r for r in rows if r["typ"] == "davka" and r["vysledok"] == "ok"]
    last = _t(davky[-1]) if davky else None
    if not last:
        out.append({"stav": "pozor", "text": "Ešte nebola vyrobená žiadna týždenná dávka."})
    elif now - last > dt.timedelta(days=8):
        out.append({"stav": "pozor", "text": f"Posledná dávka je z {last:%d.%m.}, teda staršia ako týždeň."})
    else:
        out.append({"stav": "ok", "text": f"Posledná dávka: {last:%d.%m. %H:%M}."})
    met = [r for r in rows if r["typ"] == "metriky" and r["vysledok"] == "ok"]
    lm = _t(met[-1]) if met else None
    out.append({"stav": "ok", "text": f"Metriky naposledy: {lm:%d.%m.}."} if lm and now - lm <= dt.timedelta(days=8)
               else {"stav": "pozor", "text": "Metriky sa viac ako týždeň nespracovali." if lm else "Metriky sa ešte nespracovali."})
    recent = tyzden(rows, now)
    errs = [r for r in recent if r["vysledok"] == "chyba"]
    fixed = [e for e in errs if any(r["udalost"] == e["udalost"] and r["vysledok"] == "ok" and r["cas"] > e["cas"] for r in recent)]
    open_errs = [e for e in errs if e not in fixed]
    if open_errs:
        e = open_errs[-1]
        out.append({"stav": "chyba", "text": f"Neopravená chyba: {e['udalost']} ({e['cas'].replace('T', ' ')}): {e['detail'][:160]}"})
    elif fixed:
        out.append({"stav": "ok", "text": f"{len(fixed)} chýb za týždeň sa pri ďalšom pokuse opravilo."})
    else:
        out.append({"stav": "ok", "text": "Za posledný týždeň bez chýb."})
    return out


def napis_report(rows: list[dict], f: Path | None = None, now: dt.datetime | None = None) -> None:
    f = f or REPORT
    now = now or dt.datetime.now()
    icon = {"ok": "✅", "pozor": "⚠️", "chyba": "❌"}
    L = ["# Denník – report", "", f"_Automaticky z `dennik.py`, {now:%Y-%m-%d %H:%M}. Zdroj: `strategy/dennik.csv`._", "",
         "## Zdravie", ""] + [f"- {icon[z['stav']]} {z['text']}" for z in zdravie(rows, now)]
    L += ["", "## Posledných 7 dní", ""] + [f"- {s}" for s in suhrn(rows, now)]
    L += ["", "## Posledné záznamy", "", "| čas | typ | udalosť | výsledok | detail |", "|---|---|---|---|---|"]
    for r in reversed(rows[-30:]):
        L.append(f"| {r['cas'].replace('T', ' ')} | {r['typ']} | {r['udalost']} | {r['vysledok']} | {r['detail'][:140].replace('|', '/')} |")
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text("\n".join(L) + "\n", encoding="utf-8")
