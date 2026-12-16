#!/usr/bin/env python3
"""Internet Archive = hlavný zdroj záberov (verejná doména, bez kľúča, bez uvádzania autora).

  python iarchiv.py            # dotiahne ~24 nových klipov do katalógu (footage/katalog/), potom vypíše štatistiku
  python iarchiv.py -n 60      # viac klipov
  python iarchiv.py stav       # koľko filmov sa preskúmalo, koľko prešlo a prečo ostatné nie

Postup (všetko automaticky, len oficiálne API archive.org, pomalé tempo):
1. Dopyty podľa tém (noc, ulica, mesto, dážď, okno, retro) -> kandidáti z advancedsearch.
2. Licencia z metadát. Prejde len: (a) kolekcia Prelinger Archives (verejná doména) bez opačnej licencie,
   (b) položka s Public Domain / CC0 URL a rokom <= 1930 (používateľom zadanú licenciu bez roka neberieme).
   CC BY, SA, NC, ND, bez licencie, novšie ako 1930 = preskočené. Dôvod sa zapíše do tabuľky ia_filmy.
3. Filter: dĺžka filmu, rozlíšenie (výška >= 480), dátový tok, bez reklám, vojny, detí, alkoholu a pod.
4. Sťahuje sa jeden film, vyberú sa úseky bez strihu a tmy, každý sa orežie na 9:16 (1080x1920), s ľahkým
   odšumením a náhodným posunom výrezu (každý klip vyzerá inak). Zrno a farby pridá render (look "phone").
5. Zaeviduje sa do katalógu (zdroj "archive"); Picker potom nepoužije ten istý záber dvakrát na jednom účte.
"""
from __future__ import annotations

import argparse
import datetime as dt
import random
import re
import subprocess
import sys
import time
from pathlib import Path

import zabery as Z
import beh

IA_SEARCH, IA_META, IA_DL = "https://archive.org/advancedsearch.php", "https://archive.org/metadata/", "https://archive.org/download/"
TRUSTED = {"prelinger"}                      # kolekcie s kurátorsky overenou verejnou doménou
PD_URL = re.compile(r"creativecommons\.org/(licenses/publicdomain|publicdomain/(zero|mark))", re.I)
MAX_YEAR = 1930                              # používateľom zadaná PD licencia platí len pre staré filmy (v USA PD od 2026 do roku 1930)
MIN_H, MIN_DUR, MAX_MB, MIN_KBPS = 480, 40.0, 220, 250

# Slovenská téma -> anglické dopyty (archívne filmy ich majú v názve, popise a predmetoch)
THEMES = {
    "noc": ["night", "evening street", "after dark", "neon"],
    "ulica": ["street", "sidewalk", "traffic", "avenue"],
    "mesto": ["city", "downtown", "skyline", "bridge"],
    "dazd": ["rain", "storm", "wet street", "umbrella"],
    "okno": ["window", "train window", "curtain", "bus ride"],
    "retro": ["streetcar", "trolley", "subway", "railroad station"],
}
BAD = re.compile(
    r"advert|commercial|trailer|logo|brand|promo|sales|war\b|military|army|navy|soldier|nazi|bomb|atomic|propaganda|"
    r"nude|sex|venereal|alcohol|drunk|drinking|cigar|smok|beer|wine|liquor|child|kids?\b|baby|infant|school|church|"
    r"funeral|wedding|president|election|politic|police|crime|murder|accident|death|hospital|surg|disease|dental|"
    r"patient|medical|religio|zoo|animal|safety|first aid", re.I)

SCHEMA = "CREATE TABLE IF NOT EXISTS ia_filmy(id TEXT PRIMARY KEY, stav TEXT, dovod TEXT, klipov INTEGER, tema TEXT, cas TEXT)"


class Http:
    """Tenký obal nad requests (v testoch sa nahradí)."""

    def get(self, url: str, **kw):
        return Z.http_get(url, **kw)


def as_list(x) -> list[str]:
    return [str(i) for i in x] if isinstance(x, list) else ([str(x)] if x else [])


def meta_year(meta: dict) -> int | None:
    for k in ("year", "date"):
        m = re.match(r"\s*(\d{4})", str(meta.get(k, "")))
        if m:
            return int(m.group(1))
    return None


def licence_check(meta: dict) -> tuple[str, str, str] | None:
    """(úroveň, popis licencie, url) alebo None, keď záber nesmieme použiť."""
    lurl = str(meta.get("licenseurl", "") or "")
    cols = {c.lower() for c in as_list(meta.get("collection"))}
    if cols & TRUSTED and (not lurl or PD_URL.search(lurl)):
        return "kolekcia", "Public domain (Prelinger Archives)", lurl or "https://archive.org/details/prelinger"
    y = meta_year(meta)
    if PD_URL.search(lurl) and y is not None and y <= MAX_YEAR:
        return "pd-url", ("CC0" if "zero" in lurl else "Public domain") + f" ({y})", lurl
    return None


def bad_content(meta: dict) -> bool:
    txt = " ".join(as_list(meta.get("title")) + as_list(meta.get("subject")) + as_list(meta.get("description"))[:1]
                   + as_list(meta.get("creator")))
    return bool(BAD.search(txt))


def best_file(files: list[dict], min_h: int = MIN_H, max_mb: int = MAX_MB) -> dict | None:
    """Najlepšie rozlíšenie z mp4 (h.264/MPEG4); súbory bez rozmerov a príliš veľké sa preskočia."""
    ok = []
    for f in files:
        n = str(f.get("name", "")).lower()
        try:
            w, h, size = int(f.get("width") or 0), int(f.get("height") or 0), int(f.get("size") or 0)
        except ValueError:
            continue
        if n.endswith(".mp4") and "/" not in n and h >= min_h and w >= h * 1.0 - 1 and 0 < size <= max_mb * 1e6:
            ok.append((h, size, f))
    return max(ok, key=lambda t: (t[0], t[1]))[2] if ok else None


def length_s(x) -> float:
    s = str(x or "0")
    if ":" in s:
        parts = [float(p) for p in s.split(":")]
        return sum(p * 60 ** i for i, p in enumerate(reversed(parts)))
    try:
        return float(s)
    except ValueError:
        return 0.0


def judge(ident: str, md: dict) -> tuple[str, dict]:
    """('ok', podrobnosti) alebo ('skip', {'dovod': ...}) podľa metadát jedného filmu."""
    meta = md.get("metadata") or {}
    if as_list(meta.get("access-restricted-item")):
        return "skip", {"dovod": "obmedzený prístup"}
    lic = licence_check(meta)
    if not lic:
        return "skip", {"dovod": f"licencia: {meta.get('licenseurl') or 'žiadna'}"[:80]}
    if bad_content(meta):
        return "skip", {"dovod": "nevhodný obsah (reklama, ľudia v ťažkej téme, alkohol ...)"}
    f = best_file(md.get("files") or [])
    if not f:
        return "skip", {"dovod": f"žiadne mp4 s výškou >= {MIN_H}"}
    dur = length_s(f.get("length"))
    if dur < MIN_DUR:
        return "skip", {"dovod": "príliš krátky film"}
    if int(f["size"]) * 8 / max(dur, 1) / 1000 < MIN_KBPS:
        return "skip", {"dovod": "nízky dátový tok (rozmazané)"}
    return "ok", {"file": f, "dur": dur, "licence": lic, "meta": meta}


def search(http, kw: str, tier: str, rows: int, page: int) -> list[str]:
    base = "mediatype:movies AND "
    q = (f"{base}collection:prelinger AND color:Color AND ({kw})" if tier == "kolekcia" else
         f"{base}licenseurl:*publicdomain* AND date:[1900-01-01 TO {MAX_YEAR}-12-31] AND ({kw})")
    r = http.get(IA_SEARCH, params={"q": q, "fl[]": ["identifier"], "rows": rows, "page": page,
                                    "sort[]": "downloads desc", "output": "json"}).json()
    return [d["identifier"] for d in r.get("response", {}).get("docs", [])]


def cut_clip(src: Path, out: Path, start: float, dur: float, pos: float) -> bool:
    """Celý záber v pôvodnom pomere strán (bez orezu na 9:16; letterbox ho vloží do zvislého rámu), jemné odšumenie,
    najviac 1280 px na šírku, bez zvuku. `pos` sa už nepoužíva (ostalo kvôli volajúcim)."""
    out.parent.mkdir(parents=True, exist_ok=True)
    vf = ("hqdn3d=2:1.5:3:3,scale='min(1280,iw)':-2:flags=lanczos,setsar=1,fps=30,format=yuv420p")
    cmd = ["ffmpeg", "-y", "-v", "error", "-ss", f"{start:.2f}", "-i", str(src), "-t", f"{dur:.2f}", "-an", "-vf", vf,
           "-c:v", "libx264", "-crf", "20", "-preset", "medium", "-movflags", "+faststart", str(out)]
    return subprocess.run(cmd).returncode == 0 and out.exists()


def pick_segments(segs: list[tuple[int, int]], k: int) -> list[tuple[int, int]]:
    """k úsekov rovnomerne rozložených po filme."""
    if len(segs) <= k:
        return segs
    return [segs[round(i * (len(segs) - 1) / max(k - 1, 1))] for i in range(k)]


def seen(con) -> set[str]:
    return {r[0] for r in con.execute("SELECT id FROM ia_filmy")}


def mark(con, ident: str, stav: str, dovod: str = "", klipov: int = 0, tema: str = "") -> None:
    con.execute("INSERT OR REPLACE INTO ia_filmy VALUES(?,?,?,?,?,?)",
                (ident, stav, dovod, klipov, tema, dt.datetime.now().isoformat(timespec="seconds")))
    con.commit()


def process_film(con, http, ident: str, md: dict, info: dict, tema: str, kw: str, rng: random.Random,
                 per_film: int, clip_s: float, raw_dir: Path) -> int:
    f = info["file"]
    src = raw_dir / f"{ident}.mp4"
    raw_dir.mkdir(parents=True, exist_ok=True)
    try:
        with http.get(f"{IA_DL}{ident}/{f['name']}", stream=True, timeout=300) as r, open(src, "wb") as fh:
            for chunk in r.iter_content(1 << 20):
                fh.write(chunk)
        fr = Z.frames(src, 0, min(info["dur"], 600))
        segs = pick_segments(Z.segments(fr, clip_s), per_film)
        meta, (lic_tier, lic_txt, lic_url) = info["meta"], info["licence"]
        text = f"{tema} {kw} {meta.get('title', '')} {' '.join(as_list(meta.get('subject')))}"
        added = 0
        for i, (a, b) in enumerate(segs, 1):
            cid = re.sub(r"[^A-Za-z0-9_-]", "", f"ia-{ident}")[:48] + f"-{i:02d}"
            start, dur = a / Z.AFPS, min(clip_s, (b - a) / Z.AFPS)
            out = Z.KAT / "archive" / f"{cid}.mp4"
            if not out.exists() and not cut_clip(src, out, start, dur, rng.choice([0.2, 0.5, 0.8])):
                continue
            ok = Z.register(con, cid, out, "archive", text, poskytovatel="internet-archive",
                            url=f"https://archive.org/details/{ident}", autor=", ".join(as_list(meta.get("creator")))[:120],
                            licencia=lic_txt, licencia_url=lic_url, kredit=0, rodic=f"ia:{ident}", od_s=round(start, 2),
                            hladanie=f"{tema}: {kw}")
            added += int(ok)
        con.commit()
        return added
    finally:
        src.unlink(missing_ok=True)


def cmd_ia(con, pridaj: int = 24, pauza: float = 1.5, seed=None, http=None, per_film: int = 4, clip_s: float = 6.0,
           max_filmov: int = 60, rows: int = 40, dry: bool = False) -> int:
    """Dotiahne až `pridaj` nových klipov. Preskúmané filmy sa zapamätajú (aj zamietnuté), takže sa nič nerobí dvakrát."""
    con.execute(SCHEMA)
    http, rng = http or Http(), random.Random(seed)
    known, added, looked = seen(con), 0, 0
    plan = [(t, kw, tier) for t, kws in THEMES.items() for kw in kws for tier in ("kolekcia", "pd-url")]
    rng.shuffle(plan)
    for tema, kw, tier in plan:
        if added >= pridaj or looked >= max_filmov:
            break
        try:
            ids = search(http, kw, tier, rows, rng.randint(1, 3))
        except Exception as e:
            print(f"  ! hľadanie '{kw}': {e}")
            continue
        rng.shuffle(ids)
        for ident in ids:
            if added >= pridaj or looked >= max_filmov:
                break
            if ident in known:
                continue
            known.add(ident)
            looked += 1
            time.sleep(pauza)
            try:
                md = http.get(IA_META + ident).json()
                stav, info = judge(ident, md)
                if stav == "skip":
                    mark(con, ident, "preskoceny", info["dovod"], 0, tema)
                    continue
                if dry:   # len metadáta: koľko filmov by prešlo (bez sťahovania)
                    n = per_film
                    print(f"  ✓ {tema:6s} {ident[:36]:36s} {info['dur']:5.0f}s {info['file'].get('height')}p {info['licence'][1]} | {str(info['meta'].get('title'))[:40]}")
                    added += n
                    continue
                n = process_film(con, http, ident, md, info, tema, kw, rng, per_film, clip_s, Z.KAT / "ia_raw")
            except Exception as e:
                print(f"  ! {ident}: {e}")
                mark(con, ident, "chyba", str(e)[:80], 0, tema)
                continue
            mark(con, ident, "ok" if n else "bez-klipov", "" if n else "žiadny použiteľný úsek", n, tema)
            added += n
            beh.pokrok(min(added, pridaj), pridaj, f"Internet Archive: {added}/{pridaj} klipov, preskúmaných filmov {looked}")
            print(f"  ↓ {tema:6s} {ident[:40]:40s} +{n} klipov ({info['licence'][1]})")
            time.sleep(pauza)
    print(f"  -> Internet Archive: {added} nových klipov z {looked} preskúmaných filmov")
    return added


def pocet_klipov(con) -> int:
    return con.execute("SELECT COUNT(*) FROM klipy WHERE poskytovatel='internet-archive' AND (hlas IS NULL OR hlas=1)").fetchone()[0]


def stav(con) -> str:
    con.execute(SCHEMA)
    rows = con.execute("SELECT stav, COUNT(*) c, SUM(klipov) k FROM ia_filmy GROUP BY stav").fetchall()
    out = [f"  filmy: {', '.join(f'{r[0]} {r[1]}' for r in rows) or 'zatiaľ nič'}",
           f"  použiteľných klipov z Archive v katalógu: {pocet_klipov(con)}"]
    for r in con.execute("SELECT dovod, COUNT(*) c FROM ia_filmy WHERE stav='preskoceny' GROUP BY dovod ORDER BY c DESC LIMIT 6"):
        out.append(f"    preskočené ({r[1]}×): {r[0]}")
    return "\n".join(out)


def main() -> None:
    with beh.beh("stahovanie", "Sťahovanie klipov (Internet Archive)"):
        _main()


def _main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", nargs="?", default="run", choices=["run", "stav"])
    ap.add_argument("-n", type=int, default=24)
    ap.add_argument("--pauza", type=float, default=1.5)
    ap.add_argument("--len-meta", action="store_true", help="suchý beh: len skontroluje metadáta a spočíta, koľko filmov prejde")
    a = ap.parse_args()
    con = Z.connect()
    if a.cmd == "run":
        cmd_ia(con, a.n, a.pauza, dry=a.len_meta)
    print(stav(con))


if __name__ == "__main__":
    sys.exit(main())
