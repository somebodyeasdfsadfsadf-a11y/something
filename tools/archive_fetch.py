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

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "footage" / "archive"
CLIPS, LIC, REJ = OUT / "clips", OUT / "LICENSES.csv", OUT / "rejected.txt"
UA = {"User-Agent": "lavide-footage-tool/0.1 (hobby music project; polite, low rate)"}
COMMONS = "https://commons.wikimedia.org/w/api.php"
IA_SEARCH, IA_META = "https://archive.org/advancedsearch.php", "https://archive.org/metadata/"
# obsah, ktorý nechceme (značky, ľudia v popredí, alkohol/cigarety, titulky, zvieratá/mapy/animácie...)
BAD = re.compile(r"logo|brand|advert|commercial|trailer|interview|speech|press|conference|portrait|selfie|smok|cigar|beer|wine|"
                 r"alcohol|vodka|bar\b|party|concert|animation|simulation|map|globe|satellite|screencast|lecture|news|"
                 r"war|army|military|police|protest|nude|sex|baby|child|school", re.I)
QUERIES = ["tram", "tram ride", "bus window", "train window", "street walking", "empty street", "night street", "night city",
           "rain window", "rain street", "puddle", "stairs", "corridor", "elevator", "room", "window curtain", "kitchen",
           "hands", "feet walking", "bicycle", "underground station", "escalator", "parking lot", "highway night",
           "traffic", "river walk", "forest walk", "snow street", "fog", "sunset window", "balcony", "playground empty",
           "market", "bridge", "subway", "bus stop", "old town", "courtyard", "road trip", "car window"]
PD_RE = re.compile(r"^(cc0|cc-zero|public domain|pd\b)", re.I)
BY_RE = re.compile(r"^cc[ -]by( |-)(\d|$)", re.I)       # CC BY x.y (NIE -SA / -NC / -ND)


def get(url, **kw):
    for _ in range(8):
        r = requests.get(url, headers=UA, timeout=60, **kw)
        if r.status_code in (429, 503):
            wait = int(r.headers.get("retry-after", 10))
            if wait > 90: raise RuntimeError(f"server žiada čakať {wait}s (limit) - skús neskôr: {url[:80]}")
            time.sleep(wait + 2); continue
        r.raise_for_status(); return r
    raise RuntimeError(f"príliš veľa pokusov: {url}")


def licence_ok(name: str, allow_by: bool) -> bool:
    n = (name or "").strip()
    if re.search(r"-(sa|nc|nd)\b|\bsa\b|nc|nd", n, re.I) and not PD_RE.match(n):
        return False
    return bool(PD_RE.match(n) or (allow_by and BY_RE.match(n)))


def strip_html(s): return re.sub(r"<[^>]+>", "", s or "").strip()


def commons_candidates(queries, allow_by, min_h, per_q):
    seen = {}
    for q in queries:
        p = {"action": "query", "format": "json", "generator": "search", "gsrsearch": f"filetype:video {q}",
             "gsrnamespace": 6, "gsrlimit": per_q, "prop": "imageinfo", "iiprop": "url|size|extmetadata|mime"}
        try: pages = get(COMMONS, params=p).json().get("query", {}).get("pages", {})
        except Exception as e: print("  ! hľadanie", q, e); continue
        for pg in pages.values():
            ii = (pg.get("imageinfo") or [{}])[0]; m = ii.get("extmetadata", {})
            lic = m.get("LicenseShortName", {}).get("value", "")
            title = pg["title"].removeprefix("File:")
            w, h, dur = ii.get("width", 0), ii.get("height", 0), ii.get("duration", 0) or 0
            if not licence_ok(lic, allow_by) or BAD.search(title) or max(w, h) < min_h or dur < 5 or ii.get("size", 0) > 400e6:
                continue
            if h < min_h and w < min_h * 9 // 16 + 1: continue
            cid = f"cm-{pg['pageid']}"
            seen[cid] = dict(id=cid, source="wikimedia-commons", title=title, url=ii["descriptionurl"], file=ii["url"], w=w, h=h,
                             dur=float(dur), licence=lic, licence_url=strip_html(m.get("LicenseUrl", {}).get("value", "")),
                             author=strip_html(m.get("Artist", {}).get("value", ""))[:120],
                             attribution=("ano" if BY_RE.match(lic) else "nie"))
        time.sleep(1.5)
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
               "-vf", "scale=1080:1920:force_original_aspect_ratio=increase:flags=lanczos,crop=1080:1920,setsar=1,fps=30",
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
            with get(c["file"], stream=True) as r, src.open("wb") as f:
                for ch in r.iter_content(1 << 20): f.write(ch)
            pr = probe(src); dur = float(pr[-1]) if pr else 0
        except Exception as e:
            print("  ! preskočené", c["id"], e); src.unlink(missing_ok=True); continue
        today = dt.date.today().isoformat()
        for out, ss in make_clips(c, src, a.per_file, a.seg, dur):
            lic.append(dict(clip_id=out.stem, file=str(out.relative_to(ROOT)), source=c["source"], title=c["title"], url=c["url"],
                            licence=c["licence"], licence_url=c["licence_url"], author=c["author"], attribution_required=c["attribution"],
                            download_date=today, segment_start_s=f"{ss:.1f}"))
        src.unlink(missing_ok=True); write_lic(lic); print("  +", c["id"], c["title"][:50], c["licence"]); time.sleep(1)
    write_lic(lic); sheet()


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["run", "sheet"])
    ap.add_argument("--target", type=int, default=80, help="cieľový počet klipov")
    ap.add_argument("--per-file", type=int, default=2); ap.add_argument("--seg", type=float, default=6.0)
    ap.add_argument("--min-height", type=int, default=1000, help="min. rozlíšenie zdroja (nízke by po crope 9:16 bolo rozmazané)")
    ap.add_argument("--per-query", type=int, default=30); ap.add_argument("--queries", nargs="*")
    ap.add_argument("--allow-by", action="store_true", help="povoliť CC BY (uvádzať autora podľa LICENSES.csv)")
    ap.add_argument("--ia", nargs="*", metavar="KOLEKCIA", help="pridať Internet Archive kolekcie (napr. prelinger)")
    a = ap.parse_args(); sheet() if a.cmd == "sheet" else run(a)
