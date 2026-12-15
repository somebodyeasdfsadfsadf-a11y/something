#!/usr/bin/env python3
"""Denný zber verejných čísel zo Spotify cez Apify (aktér trakk/spotify-scraper), bez ručného exportu.

  python tools/spotify_zber.py        # jeden zber, výsledok sa pripíše do strategy/data/spotify_denne.csv

Vracia VEREJNÉ čísla (celkový počet prehratí piesne, mesační poslucháči, followeri). Súkromné čísla zo Spotify for Artists
(uloženia, poslucháči piesne, retencia) tadiaľto nejdú, tie ostávajú v ručnom CSV exporte.
Denné streamy = rozdiel celkových prehratí medzi dňami (prirastky()). Prvý deň nemá rozdiel.

Token: APIFY_TOKEN v .env (alebo v prostredí). Odkazy: SPOTIFY_URLS v .env (čiarkou oddelené odkazy na umelca a/alebo piesne).
Token sa nikdy nevypisuje, ani v chybách (maskuj()).
"""
from __future__ import annotations

import csv
import datetime as dt
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "strategy" / "data" / "spotify_denne.csv"
FIELDS = ["datum", "pieseň", "prehratia_spolu", "mesacni_posluchaci", "followeri"]
ACTOR = "trakk~spotify-scraper"
API = f"https://api.apify.com/v2/acts/{ACTOR}/run-sync-get-dataset-items"


def maskuj(token: str) -> str:
    """Maskovaná podoba tokenu pre UI a logy: len posledné 4 znaky."""
    t = (token or "").strip()
    return "" if not t else ("…" + t[-4:] if len(t) > 8 else "…")


def bez_tokenu(text: str, token: str) -> str:
    return text.replace(token, "***") if token else text


def nacitaj_env(f: Path | None = None) -> dict[str, str]:
    f = f or ROOT / ".env"
    out: dict[str, str] = {}
    if f.exists():
        for ln in f.read_text(encoding="utf-8").splitlines():
            if "=" in ln and not ln.lstrip().startswith("#"):
                k, v = ln.split("=", 1)
                out[k.strip()] = v.strip().strip('"').strip("'")
    return out | {k: v for k, v in os.environ.items() if k in ("APIFY_TOKEN", "SPOTIFY_URLS") and v}


def riadky(items: list[dict], datum: str) -> list[dict]:
    """Z výstupu aktéra urobí riadky CSV: piesne (track) a súhrn umelca (artist: poslucháči, followeri, top piesne)."""
    out, lis, fol = [], "", ""
    for it in items:
        if it.get("type") == "artist":
            lis, fol = str(it.get("monthlyListeners", "")), str(it.get("followers", ""))
            for t in it.get("topTracks") or []:
                if t.get("name") and t.get("playcount") is not None:
                    out.append({"datum": datum, "pieseň": t["name"], "prehratia_spolu": int(t["playcount"])})
        elif it.get("type") == "track" and it.get("name") and it.get("playcount") is not None:
            out.append({"datum": datum, "pieseň": it["name"], "prehratia_spolu": int(it["playcount"])})
    seen, res = set(), []
    for r in out:  # track z odkazu má prednosť pred top piesňou (rovnaký názov, to isté číslo)
        if r["pieseň"] not in seen:
            seen.add(r["pieseň"])
            res.append(r)
    for r in res:
        r["mesacni_posluchaci"], r["followeri"] = lis, fol
    if not res and (lis or fol):
        res.append({"datum": datum, "pieseň": "", "prehratia_spolu": "", "mesacni_posluchaci": lis, "followeri": fol})
    return res


def pripis(rows: list[dict], f: Path | None = None) -> int:
    """Pripíše riadky; ten istý deň a pieseň prepíše (opakovaný zber v ten deň nerobí duplikáty)."""
    f = f or OUT
    f.parent.mkdir(parents=True, exist_ok=True)
    cur = []
    if f.exists():
        with f.open(encoding="utf-8", newline="") as fh:
            cur = list(csv.DictReader(fh))
    kluce = {(r["datum"], r["pieseň"]) for r in rows}
    cur = [r for r in cur if (r["datum"], r["pieseň"]) not in kluce] + rows
    cur.sort(key=lambda r: (r["datum"], r["pieseň"]))
    with f.open("w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, FIELDS, extrasaction="ignore")
        w.writeheader()
        w.writerows(cur)
    return len(rows)


def prirastky(f: Path | None = None) -> list[dict]:
    """Denné streamy piesne = prehratia_spolu dnes − predchádzajúce zmeranie (pri vynechaných dňoch súčet za obdobie)."""
    f = f or OUT
    if not f.exists():
        return []
    with f.open(encoding="utf-8", newline="") as fh:
        rows = [r for r in csv.DictReader(fh) if r["pieseň"] and r["prehratia_spolu"]]
    prev: dict[str, int] = {}
    out = []
    for r in sorted(rows, key=lambda r: r["datum"]):
        n = int(r["prehratia_spolu"])
        if r["pieseň"] in prev:
            out.append({"datum": r["datum"], "pieseň": r["pieseň"], "streamy": n - prev[r["pieseň"]]})
        prev[r["pieseň"]] = n
    return out


def zber(rq, token: str, urls: list[str], datum: str | None = None, f: Path | None = None) -> tuple[bool, str]:
    """Jeden zber. Vráti (ok, text); text nikdy neobsahuje token."""
    if not token:
        return False, "chýba Apify token (vlož ho v paneli, Prvé nastavenie)"
    if not urls:
        return False, "chýba odkaz na umelca alebo piesne na Spotify (vlož ho v paneli, Prvé nastavenie)"
    try:
        r = rq.post(API, headers={"Authorization": f"Bearer {token}"}, json={"spotifyUrls": urls}, timeout=300)
    except rq.RequestException as e:
        return False, "Apify nedostupný: " + bez_tokenu(str(e), token)
    if r.status_code in (401, 403):
        return False, "Apify token nefunguje (skopíruj ho celý z console.apify.com → Settings → API & Integrations)"
    if r.status_code >= 400:
        return False, f"Apify: chyba {r.status_code}"
    try:
        items = r.json()
    except ValueError:
        return False, "Apify vrátil nečitateľnú odpoveď"
    rows = riadky(items if isinstance(items, list) else [], datum or dt.date.today().isoformat())
    if not rows:
        return False, "Apify nevrátil žiadne čísla (skontroluj odkazy na Spotify)"
    n = pripis(rows, f)
    return True, f"Zapísaných {n} riadkov do strategy/data/spotify_denne.csv"


def main() -> int:
    import requests
    env = nacitaj_env()
    urls = [u.strip() for u in env.get("SPOTIFY_URLS", "").split(",") if u.strip()]
    ok, text = zber(requests, env.get("APIFY_TOKEN", ""), urls)
    print(text)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
