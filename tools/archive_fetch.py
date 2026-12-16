#!/usr/bin/env python3
"""Knižnica "surových" záberov z Wikimedia Commons (+ voliteľne Internet Archive).

  python tools/archive_fetch.py run            # hľadať -> stiahnuť -> orezať 9:16 -> náhľadový list
  python tools/archive_fetch.py sheet          # len znova vyrobiť náhľadové listy
  python tools/archive_fetch.py run --allow-by # povoliť aj CC BY (treba uvádzať autora, viď LICENSES.csv)

Výstup: footage/archive/clips/*.mp4 (v .gitignore), footage/archive/LICENSES.csv, footage/archive/sheet-*.jpg
Nechcený záber: pridaj jeho ID (napr. cm-12345-1) na nový riadok do footage/archive/rejected.txt a spusti `run`
(súbor sa zmaže a už sa nestiahne). Len oficiálne API, pomalé tempo, žiadny HTML scraping.
"""
import argparse, csv, datetime as dt, re, subprocess, sys, time
from pathlib import Path
import requests
sys_path = str(Path(__file__).resolve().parent.parent)
if sys_path not in sys.path: sys.path.insert(0, sys_path)
import beh

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "footage" / "archive"
CLIPS, LIC, REJ = OUT / "clips", OUT / "LICENSES.csv", OUT / "rejected.txt"
import os
# Wikimedia (2026): User-Agent BEZ kontaktu = "neidentifikovaný" klient, limit ~10 dotazov/min (preto padal na limite).
# S kontaktom (URL alebo e-mail) ~200/min. Predvolene odkaz na repo, e-mail sa nikdy nepridáva automaticky.
REPO_URL = "https://github.com/somebodyeasdfsadfsadf-a11y/lavide-video"
def _url_only(c: str) -> str:
    """Kontakt do User-Agenta: len https odkaz, e-mail sa nikdy neposiela (inak odkaz na repo)."""
    c = (c or "").strip()
    return c if c.startswith("https://") and "@" not in c else REPO_URL


_c = _url_only(os.environ.get("LAVIDE_CONTACT", ""))
UA = {"User-Agent": f"LaVideFootage/0.3 ({_c}; personal, non-commercial) python-requests"}
COMMONS = "https://commons.wikimedia.org/w/api.php"
IA_SEARCH, IA_META = "https://archive.org/advancedsearch.php", "https://archive.org/metadata/"
# obsah, ktorý nechceme (značky, ľudia v popredí, alkohol/cigarety, titulky, zvieratá/mapy/animácie...)
BAD = re.compile(
    r"logo|brand|advert|commercial|trailer|bumper|promo|interview|speech|press|conference|portrait|selfie|smok|cigar|beer|wine|"
    r"alcohol|vodka|\bbar\b|party|concert|animation|simulation|\bmap\b|globe|satellite|screencast|lecture|news|tutorial|training|"
    r"how to|steps? to|walkthrough|covid|hiv|health|clinical|patient|care\b|supervision|"
    r"war|army|navy|air force|military|soldier|marine|kfor|nato|anglico|exercise|march\b|police|officer|tased|taser|arrest|"
    r"shoot|shootout|crash|impact|dashcam|bodycam|body cam|security camera|suspect|kidnap|secuestro|"
    r"president|minister|senator|politic|first lady|white house|ceremony|mission|artemis|orion|nasa|space|moon|earth at night|"
    r"hurricane|protest|nude|sex|baby|child|kids|school|wedding|funeral|zoo|animal|\b1[0-9]{3}\b|colori[sz]ed|b-roll|\bsvs\b",
    re.I)
BAD_META = re.compile(r"army|navy|air force|marine corps|department of|white house|nasa|ministry|government|police|"
                      r"military|congress|senate|u\.s\.|unodc|who\b|united nations", re.I)
QUERIES = ["tram", "tram ride", "bus window", "train window", "street walking", "empty street", "night street", "night city",
           "rain window", "rain street", "puddle", "stairs", "corridor", "elevator", "room", "window curtain", "kitchen",
           "hands", "feet walking", "bicycle", "underground station", "escalator", "parking lot", "highway night",
           "traffic", "river walk", "forest walk", "snow street", "fog", "sunset window", "balcony", "playground empty",
           "market", "bridge", "subway", "bus stop", "old town", "courtyard", "road trip", "car window"]
PD_RE = re.compile(r"^(cc0|cc-zero|public domain|pd\b)", re.I)
BY_RE = re.compile(r"^cc[ -]by( |-)(\d|$)", re.I)       # CC BY x.y (NIE -SA / -NC / -ND)


class RateLimited(Exception):
    pass


def get(url, **kw):
    """Slušne: rešpektuje Retry-After; pri dlhom limite hodí RateLimited (beh sa dá bezpečne zopakovať, hotové sa nesťahuje znova)."""
    for attempt in range(3):
        r = requests.get(url, headers=UA, timeout=60, **kw)
        if r.status_code in (429, 503):
            wait = int(r.headers.get("retry-after", 30) or 30)
            if wait > 900 or attempt == 2: raise RateLimited(f"Wikimedia žiada čakať {wait}s")
            print(f"  ... limit servera, čakám {wait}s"); r.close(); time.sleep(wait + 3); continue
        r.raise_for_status(); return r
    raise RateLimited("príliš veľa pokusov")


def licence_ok(name: str, allow_by: bool) -> bool:
    n = (name or "").strip()
    if re.search(r"-(sa|nc|nd)\b|\bsa\b|nc|nd", n, re.I) and not PD_RE.match(n):
        return False
    return bool(PD_RE.match(n) or (allow_by and BY_RE.match(n)))


def strip_html(s): return re.sub(r"<[^>]+>", "", s or "").strip()


def commons_candidates(queries, allow_by, min_h, per_q):
    seen = {}
    for q in queries:
        p = {"action": "query", "format": "json", "formatversion": 2, "generator": "search", "gsrsearch": f"filetype:video {q}",
             "gsrnamespace": 6, "gsrlimit": per_q, "prop": "videoinfo", "viprop": "url|size|derivatives|extmetadata"}
        try: pages = get(COMMONS, params=p).json().get("query", {}).get("pages", [])
        except Exception as e: print("  ! hľadanie", q, e); continue
        for pg in pages:
            ii = (pg.get("videoinfo") or [{}])[0]; m = ii.get("extmetadata", {})
            if not ii: continue
            lic = m.get("LicenseShortName", {}).get("value", "")
            title = pg["title"].removeprefix("File:")
            meta = " ".join(strip_html(m.get(k, {}).get("value", "")) for k in ("Artist", "Credit", "Categories"))
            w, h, dur = ii.get("width", 0), ii.get("height", 0), ii.get("duration", 0) or 0
            if not licence_ok(lic, allow_by) or BAD.search(title) or BAD_META.search(meta) or dur < 5:
                continue
            # zdroje na stiahnutie: transkódy (menšie) od najväčšieho po najmenší s výškou >= min_h, nakoniec originál (ak nie je obrovský)
            short = lambda d: min(d.get("width", 0), d.get("height", 0))
            ders = sorted((d for d in ii.get("derivatives", []) if "webm" in d.get("type", "") and short(d) >= min_h),
                          key=lambda d: d["width"])
            urls = [d["src"] for d in ders]
            if min(w, h) >= min_h and ii.get("size", 0) <= 120e6: urls.append(ii["url"].split("?")[0])
            if not urls: continue
            cid = f"cm-{pg['pageid']}"
            seen[cid] = dict(id=cid, source="wikimedia-commons", title=title, url=ii["descriptionurl"], file=urls[0], files=urls, w=w, h=h,
                             dur=float(dur), licence=lic, licence_url=strip_html(m.get("LicenseUrl", {}).get("value", "")),
                             author=strip_html(m.get("Artist", {}).get("value", ""))[:120],
                             attribution=("ano" if BY_RE.match(lic) else "nie"))
        time.sleep(2)
    return list(seen.values())


def ia_candidates(collections, min_h, per_q):
    """Internet Archive: licenseurl si nahráva používateľ (nespoľahlivé), preto len z dôveryhodných kolekcií a len PD/CC0 URL."""
    out = []
    ok_url = re.compile(r"creativecommons\.org/publicdomain/(zero|mark)/1\.0")
    for col in collections:
        q = f"collection:{col} AND mediatype:movies"
        j = get(IA_SEARCH, params={"q": q, "fl[]": ["identifier"], "rows": per_q, "output": "json"}).json().get("response", {})
        for d in j.get("docs", []):
            time.sleep(1)
            md = get(IA_META + d["identifier"]).json(); meta = md.get("metadata", {})
            lurl = meta.get("licenseurl", "")
            pd_col = col in {"prelinger", "nasa", "opensource_movies_pd"}
            if not (ok_url.search(lurl) or pd_col): continue
            vids = [f for f in md.get("files", []) if f.get("name", "").lower().endswith(".mp4")]
            if not vids: continue
            f = max(vids, key=lambda x: int(x.get("size", 0) or 0))
            if int(f.get("size", 0) or 0) > 400e6 or BAD.search(meta.get("title", "")): continue
            w, h = int(f.get("width", 0) or 0), int(f.get("height", 0) or 0)
            out.append(dict(id=f"ia-{d['identifier']}"[:60], source="internet-archive", title=meta.get("title", d["identifier"]),
                            url=f"https://archive.org/details/{d['identifier']}", file=f"https://archive.org/download/{d['identifier']}/{f['name']}",
                            w=w, h=h, dur=float(f.get("length", 0) or 0), licence=("Public Domain Mark/CC0" if ok_url.search(lurl) else f"PD kolekcia {col}"),
                            licence_url=lurl, author=str(meta.get("creator", ""))[:120], attribution="nie"))
    return out


def probe(path):
    r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height:format=duration",
                        "-of", "csv=p=0", str(path)], capture_output=True, text=True).stdout.split()
    return r


def make_clips(c, src, n, seg, dur):
    """n úsekov po seg sekúnd, rovnomerne rozložených (bez prvých/posledných 10 %), 9:16 crop 1080x1920, bez zvuku."""
    lo, hi = dur * 0.1, dur * 0.9 - seg
    starts = [lo] if n == 1 or hi <= lo else [lo + (hi - lo) * i / (n - 1) for i in range(n)]
    made = []
    for i, ss in enumerate(starts, 1):
        out = CLIPS / f"{c['id']}-{i}.mp4"
        cmd = ["ffmpeg", "-y", "-v", "error", "-ss", f"{ss:.2f}", "-i", str(src), "-t", str(seg), "-an",
               "-vf", "scale='min(1280,iw)':-2:flags=lanczos,setsar=1,fps=30",
               "-c:v", "libx264", "-crf", "20", "-preset", "medium", "-pix_fmt", "yuv420p", str(out)]
        if subprocess.run(cmd).returncode == 0 and out.exists(): made.append((out, ss))
    return made


def rejected():
    return {l.strip() for l in REJ.read_text().splitlines() if l.strip() and not l.startswith("#")} if REJ.exists() else set()


def read_lic():
    return list(csv.DictReader(LIC.open(encoding="utf-8"))) if LIC.exists() else []


def write_lic(rows):
    cols = ["clip_id", "file", "source", "title", "url", "licence", "licence_url", "author", "attribution_required", "download_date", "segment_start_s"]
    with LIC.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, cols); w.writeheader(); w.writerows(rows)
    by = sorted({f'{r["title"]} / {r["author"]} / {r["licence"]} / {r["url"]}' for r in rows if r["attribution_required"] == "ano"})
    (OUT / "ATTRIBUTION.txt").write_text("\n".join(by) + ("\n" if by else ""), encoding="utf-8")


def sheet():
    from PIL import Image, ImageDraw, ImageFont
    clips = sorted(CLIPS.glob("*.mp4")); cols, rows, tw, th = 6, 3, 180, 320
    font = next(iter([ImageFont.truetype(str(ROOT / "fonts" / "Inter-Bold.otf"), 15)]), None)
    for old in OUT.glob("sheet-*.jpg"): old.unlink()
    for pi in range(0, len(clips), cols * rows):
        img = Image.new("RGB", (cols * tw, rows * (th + 22)), "black"); d = ImageDraw.Draw(img)
        for k, c in enumerate(clips[pi:pi + cols * rows]):
            tmp = OUT / ".thumb.jpg"
            subprocess.run(["ffmpeg", "-y", "-v", "error", "-ss", "2", "-i", str(c), "-frames:v", "1", "-vf", f"scale={tw}:{th}", str(tmp)])
            x, y = (k % cols) * tw, (k // cols) * (th + 22)
            if tmp.exists(): img.paste(Image.open(tmp), (x, y + 22))
            d.text((x + 3, y + 3), c.stem, fill="white", font=font)
        img.save(OUT / f"sheet-{pi // (cols * rows) + 1}.jpg", quality=85)
    (OUT / ".thumb.jpg").unlink(missing_ok=True)
    print(f"  náhľadové listy: {len(clips)} klipov -> {OUT}/sheet-*.jpg")


def run(a):
    OUT.mkdir(parents=True, exist_ok=True); CLIPS.mkdir(exist_ok=True)
    rej = rejected(); lic = [r for r in read_lic() if r["clip_id"] not in rej]
    for r in read_lic():
        if r["clip_id"] in rej: (ROOT / r["file"]).unlink(missing_ok=True)
    for f in CLIPS.glob("*.mp4"):
        if f.stem in rej: f.unlink()
    have = {r["clip_id"].rsplit("-", 1)[0] for r in lic}
    cands = commons_candidates(a.queries or QUERIES, a.allow_by, a.min_height, a.per_query)
    if a.ia: cands += ia_candidates(a.ia, a.min_height, a.per_query)
    cands = [c for c in cands if c["id"] not in have and not any(r.startswith(c["id"]) for r in rej)]
    print(f"kandidátov: {len(cands)} (cieľ {a.target} klipov, {a.per_file} z jedného zdroja)")
    tmpdir = OUT / ".dl"; tmpdir.mkdir(exist_ok=True)
    for c in cands:
        if len(lic) >= a.target: break
        src = tmpdir / (c["id"] + Path(c["file"]).suffix)
        try:
            for u in c.get("files", [c["file"]]):
                try:
                    with get(u, stream=True) as r, src.open("wb") as f:
                        for ch in r.iter_content(1 << 20): f.write(ch)
                    break
                except requests.HTTPError as e:
                    print("   (zdroj nejde, skúšam ďalší)", e.response.status_code); continue
            pr = probe(src); dur = float(pr[-1]) if pr else 0
        except RateLimited as e:
            print(f"\n!! {e}. Hotové klipy sú uložené ({len(lic)}). Spusti ten istý príkaz znova o ~15 minút, nadviaže a nič sa nesťahuje dvakrát.")
            src.unlink(missing_ok=True); break
        except Exception as e:
            print("  ! preskočené", c["id"], e); src.unlink(missing_ok=True); continue
        today = dt.date.today().isoformat()
        for out, ss in make_clips(c, src, a.per_file, a.seg, dur):
            lic.append(dict(clip_id=out.stem, file=str(out.relative_to(ROOT)), source=c["source"], title=c["title"], url=c["url"],
                            licence=c["licence"], licence_url=c["licence_url"], author=c["author"], attribution_required=c["attribution"],
                            download_date=today, segment_start_s=f"{ss:.1f}"))
        src.unlink(missing_ok=True); beh.pokrok(len(lic), a.target, f"Commons: {len(lic)}/{a.target} klipov"); write_lic(lic); print("  +", c["id"], c["title"][:50], c["licence"]); time.sleep(a.pause)
    write_lic(lic); sheet()


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["run", "sheet"])
    ap.add_argument("--target", type=int, default=80, help="cieľový počet klipov")
    ap.add_argument("--per-file", type=int, default=2); ap.add_argument("--seg", type=float, default=6.0)
    ap.add_argument("--min-height", type=int, default=720, help="min. kratšia strana zdroja (px) (nízke by po crope 9:16 bolo rozmazané)")
    ap.add_argument("--per-query", type=int, default=30); ap.add_argument("--queries", nargs="*")
    ap.add_argument("--pause", type=float, default=8.0, help="pauza medzi sťahovaniami (s)")
    ap.add_argument("--contact", help="verejný https odkaz do User-Agent (napr. Instagram kapely); e-mail sa ignoruje")
    ap.add_argument("--allow-by", action="store_true", help="povoliť CC BY (uvádzať autora podľa LICENSES.csv)")
    ap.add_argument("--ia", nargs="*", metavar="KOLEKCIA", help="pridať Internet Archive kolekcie (napr. prelinger)")
    a = ap.parse_args()
    if a.contact: UA["User-Agent"] = f"LaVideFootage/0.3 ({_url_only(a.contact)}; personal, non-commercial) python-requests"
    if a.cmd == "sheet":
        sheet()
    else:
        with beh.beh("stahovanie", "Sťahovanie klipov (Wikimedia Commons)", krok_="hľadám kandidátov"):
            run(a)
