"""Meranie TikTok -> Spotify: jeden smart link, pre každý účet vlastná značka (utm), kliky raz týždenne.

config.yaml -> odkazy.smart_link: smart link na pieseň/profil (napr. Feature.fm, Linkfire, DistroKid HyperFollow),
ktorý v štatistikách ukazuje kliky podľa utm_source/utm_campaign. Panel z neho urobí odkaz pre každý účet
(do bio) a raz týždenne sa spýta na kliky. Zápis: strategy/kliky.csv (tyzden, ucet, kliky).
Prehľad: strategy/odkazy-prehlad.md (kliky na účet a na 1 000 zhliadnutí TikToku za rovnaký týždeň).
"""
from __future__ import annotations

import csv
import datetime as dt
import re
from pathlib import Path
from urllib.parse import urlencode, urlparse

ROOT = Path(__file__).resolve().parent.parent
KLIKY = ROOT / "strategy" / "kliky.csv"
PREHLAD = ROOT / "strategy" / "odkazy-prehlad.md"
FIELDS = ["tyzden", "ucet", "kliky", "zapisane"]


def smart_link(cfg: dict) -> str:
    u = str((cfg.get("odkazy") or {}).get("smart_link") or "").strip()
    return u if urlparse(u).scheme in ("http", "https") else ""


def ucty(cfg: dict) -> list[str]:
    b = ((cfg.get("publish") or {}).get("buffer") or {}).get("ucty") or []
    return [str(u.get("nazov")) for u in b if u.get("siet", "tiktok") == "tiktok" and u.get("nazov")] or ["tiktok"]


def odkaz(base: str, ucet: str) -> str:
    q = urlencode({"utm_source": "tiktok", "utm_medium": "bio", "utm_campaign": ucet})
    return base + ("&" if urlparse(base).query else "?") + q


def odkazy(cfg: dict) -> dict[str, str]:
    base = smart_link(cfg)
    return {u: odkaz(base, u) for u in ucty(cfg)} if base else {}


def tyzden(d: dt.date | None = None) -> str:
    y, w, _ = (d or dt.date.today()).isocalendar()
    return f"{y}-W{w:02d}"


def citaj(f: Path | None = None) -> list[dict]:
    f = f or KLIKY
    if not f.exists():
        return []
    with open(f, encoding="utf-8-sig", newline="") as fh:
        return list(csv.DictReader(fh))


def rozober(text: str, names: list[str]) -> dict[str, int]:
    """„tt-noc 12, tt-vnutro 5“ alebo len „17“ (jeden účet) -> {účet: kliky}."""
    out = {}
    for u in names:
        m = re.search(rf"{re.escape(u)}\D{{0,5}}(\d+)", text, re.I)
        if m:
            out[u] = int(m.group(1))
    if not out and len(names) == 1 and re.fullmatch(r"\s*\d+\s*", text):
        out[names[0]] = int(text)
    return out


def zapis(kliky: dict[str, int], d: dt.date | None = None, f: Path | None = None) -> None:
    """Zapíše kliky za minulý týždeň (týždeň, ktorý sa práve skončil)."""
    f = f or KLIKY
    t = tyzden((d or dt.date.today()) - dt.timedelta(days=7))
    rows = [r for r in citaj(f) if not (r["tyzden"] == t and r["ucet"] in kliky)]
    now = dt.datetime.now().isoformat(timespec="minutes")
    rows += [{"tyzden": t, "ucet": u, "kliky": str(k), "zapisane": now} for u, k in kliky.items()]
    f.parent.mkdir(parents=True, exist_ok=True)
    with open(f, "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(sorted(rows, key=lambda r: (r["tyzden"], r["ucet"])))


def treba_kliky(cfg: dict, d: dt.date | None = None, f: Path | None = None) -> bool:
    """Pýtať sa na kliky, keď je smart link a za minulý týždeň ešte nie sú."""
    if not smart_link(cfg):
        return False
    t = tyzden((d or dt.date.today()) - dt.timedelta(days=7))
    return not any(r["tyzden"] == t for r in citaj(f))


def tiktok_views_by_week(metrics: list[dict], log: list[dict]) -> dict[str, float]:
    """Prírastok zhliadnutí TikToku po týždňoch (podľa dňa stiahnutia, posledná hodnota videa v týždni)."""
    tt = {r["video_id"] for r in log if r.get("platforma") == "tiktok"}
    last: dict[tuple[str, str], float] = {}
    for m in metrics:
        if m.get("video_id") not in tt or (m.get("metrika") or "").lower() not in ("views", "zhliadnutia"):
            continue
        try:
            w = tyzden(dt.date.fromisoformat((m.get("stiahnute") or "")[:10]))
            v = float(m.get("hodnota") or 0)
        except ValueError:
            continue
        last[(w, m["video_id"])] = max(v, last.get((w, m["video_id"]), 0.0))
    weeks = sorted({w for w, _ in last})
    out, prev = {}, {}
    for w in weeks:
        tot = 0.0
        for (ww, vid), v in last.items():
            if ww == w:
                tot += max(0.0, v - prev.get(vid, 0.0))
                prev[vid] = v
        out[w] = tot
    return out


def prehlad(metrics: list[dict], log: list[dict], f: Path | None = None, out: Path | None = None) -> str:
    rows = citaj(f)
    views = tiktok_views_by_week(metrics, log)
    L = ["# TikTok -> Spotify: kliky na smart link", "",
         "Kliky podľa účtu (utm_campaign) a na 1 000 nových zhliadnutí TikToku v tom istom týždni.", "",
         "| týždeň | účet | kliky | kliky / 1 000 zhliadnutí |", "|---|---|---|---|"]
    by_w: dict[str, int] = {}
    for r in rows:
        by_w[r["tyzden"]] = by_w.get(r["tyzden"], 0) + int(r["kliky"] or 0)
        L.append(f"| {r['tyzden']} | {r['ucet']} | {r['kliky']} | |")
    for w, k in sorted(by_w.items()):
        v = views.get(w, 0.0)
        L.append(f"| {w} | spolu | {k} | {k / v * 1000:.1f} |" if v else f"| {w} | spolu | {k} | – |")
    text = "\n".join(L) + "\n"
    (out or PREHLAD).write_text(text, encoding="utf-8")
    return text


if __name__ == "__main__":
    import sys
    sys.path.insert(0, str(ROOT))
    import lavide
    cfg = lavide.load_config(ROOT / "config.yaml")
    mf = lavide.p(cfg, "metrics_csv")
    met = list(csv.DictReader(open(mf, encoding="utf-8-sig"))) if mf.exists() else []
    prehlad(met, lavide.read_log(cfg))
    print(f"  -> {PREHLAD}")
