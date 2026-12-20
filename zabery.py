#!/usr/bin/env python3
"""Katalóg záberov LaVide: lokálna knižnica + voliteľné externé zdroje -> výber pri generovaní.

  python zabery.py                 # zobrazí pomoc; nič nesťahuje ani nemení
  python zabery.py hlasuj          # len hlasovanie (http://127.0.0.1:8765), jednou rukou vľavo: D = áno, A = nie, S = preskočiť, W = späť, Q = znova (šípky tiež)
  python zabery.py import          # nareže dlhé videá z footage/vlastne/ na krátke klipy
  python zabery.py library-import  # zaeviduje hotové klipy z footage/library/ bez úpravy súborov
  python zabery.py archive         # hlavný zdroj: Internet Archive (verejná doména), viď iarchiv.py
  python zabery.py stiahni -n 40   # ZÁLOHA: kandidáti z Pixabay / Pexels cez oficiálne API (priprav ich volá len keď Archive nestačí)
                                   # bez kľúčov: bezplatné archívy (Wikimedia Commons, len public domain / CC0)
  python zabery.py sync            # zaeviduje už stiahnuté zábery (footage/stock/zdroje.csv, footage/archive/LICENSES.csv)
  python zabery.py stav            # koľko čoho je, čo treba natočiť (zapíše footage/katalog/katalog.csv a CO-NATOCIT.md)
  python zabery.py vyber introvert -n 6   # ukážka, aké zábery by sa vybrali pre niku

Katalóg je SQLite footage/katalog/katalog.sqlite (súbory videí nie sú v Gite). Lokálna knižnica hotových klipov je v footage/library/. lavide.py render používa iba
už zaevidované klipy: nikdy počas renderovania nesťahuje ani neimportuje nové assety. Každý import a každé
sťahovanie sa spúšťajú samostatným, explicitným príkazom. Bez príkazu sa zobrazí iba pomoc. Zamietnuté klipy sa nepoužijú.
"""
from __future__ import annotations

try:   # Windows: podprocesy bez cmd okien (bezokien.py); inde nerobí nič
    import bezokien
    bezokien.aplikuj()
except Exception:  # noqa: BLE001
    pass

import argparse
import csv
import datetime as dt
import hashlib
import json
import math
import os
import random
import re
import shutil
import sqlite3
import subprocess
import sys
import time
import unicodedata
from pathlib import Path

import beh  # srdcový tep behu pre kartu Stav v paneli (len zápis, nič nemení)
import fronta  # spoločný zámok na databázu (panel, príkazový riadok, automatika)

ROOT = Path(__file__).resolve().parent
KAT = ROOT / "footage" / "katalog"
DB_PATH = KAT / "katalog.sqlite"
OWN_DIR = ROOT / "footage" / "vlastne"
NET_DIR = KAT / "internet"
VIDEO_EXT = {".mp4", ".mov", ".m4v", ".webm", ".mkv", ".3gp", ".avi", ".mpg", ".mpeg", ".wmv", ".flv", ".ts",
             ".mts", ".m2ts", ".vob"}   # staré a nostalgické zábery bývajú aj v AVI/MPG/WMV
REPO_URL = "https://github.com/somebodyeasdfsadfsadf-a11y/lavide-video"
# Identifikácia pre servery: len verejný odkaz na projekt (LAVIDE_CONTACT ho môže nahradiť), nikdy nie e-mail automaticky.
_CONTACT = os.environ.get("LAVIDE_CONTACT", "").strip()
_CONTACT = _CONTACT if _CONTACT.startswith("https://") and "@" not in _CONTACT else REPO_URL  # len URL, nikdy e-mail
UA = f"LaVideFootage/0.3 ({_CONTACT}; personal, non-commercial)"

AFPS = 4            # snímky za sekundu pri analýze
AW, AH = 48, 32     # veľkosť analyzovaných snímok (stačí na jas, farby, pohyb)
OWN_EVERY = 3       # každé 3. video v dávke má vlastný záber

# --------------------------------------------------------------------------- slová, niky, nálady


def norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


# nika -> (slová v názve priečinka/súboru/hľadania, nálady z obrazu). Slovo = silný signál, nálady len slabý.
NICHE_RULES: dict[str, tuple[list[str], list[str]]] = {
    "introvert": (["introvert", "izba", "room", "bedroom", "sam", "alone", "okno", "window", "kut", "sluchadla",
                   "headphones", "lonely"], ["pokoj", "noc"]),
    "rano_po": (["rano", "morning", "postel", "bed", "zaluzie", "blinds", "ranajky", "kava", "coffee", "sunrise"], ["den", "pokoj"]),
    "piatok_vecer": (["piatok", "ulica", "street", "mesto", "city", "elektricka", "tram", "neon", "bus", "noc", "night",
                      "walk", "friday"], ["noc", "pohyb"]),
    "situationship": (["taxi", "auto", "car", "dvaja", "couple", "ruky", "hands", "odchod", "schody", "stairs", "leaving"], ["noc", "tlmene"]),
    "red_flags": (["telefon", "phone", "sprava", "texting", "chat", "screen"], ["noc", "tlmene"]),
    "zly_den": (["dazd", "rain", "sivo", "grey", "gray", "fog", "hmla", "puddle", "kaluz"], ["sero", "tlmene"]),
    "skuskove": (["skuska", "skuskove", "ucenie", "stol", "desk", "notes", "kniha", "book", "kniznica", "library", "laptop", "study"], []),
    "silvester": (["silvester", "ohnostroj", "firework", "fireworks", "polnoc", "novy rok", "new year"], []),
    "muzikanti": (["muzikanti", "bubny", "drum", "drums", "gitara", "guitar", "klavir", "piano", "basa", "bass", "skusobna",
                   "rehearsal", "nastroj", "palicky", "keys"], []),
    "sk_cz_hudba": (["kapela", "band", "koncert", "concert", "stage", "podium", "skusobna", "bubny", "gitara", "klavir"], []),
}
# hľadania na internete pre každú niku: "surové", mobilné formulácie (nie reklama)
NICHE_QUERIES: dict[str, list[str]] = {
    "introvert": ["bedroom lamp night phone", "looking out window night", "alone room headphones", "desk lamp dark room"],
    "rano_po": ["morning window light bedroom", "messy bed morning", "blinds sunlight room", "city morning street phone"],
    "piatok_vecer": ["night street walk pov", "tram window night", "city lights walking handheld", "bus window night"],
    "situationship": ["taxi window night", "car interior night", "stairs night walking", "holding hands walking night"],
    "red_flags": ["phone screen dark room", "texting at night", "phone notification night"],
    "zly_den": ["rain window", "rain street phone", "grey sky window", "puddle rain walking"],
    "skuskove": ["student desk notes night", "library study desk", "laptop late night desk"],
    "silvester": ["fireworks phone video", "new year fireworks street"],
    "muzikanti": ["drummer hands rehearsal", "piano keys close", "guitar hands playing", "rehearsal room band"],
    "sk_cz_hudba": ["small concert crowd phone", "band rehearsal room", "live music small club"],
}
GLOSSY = {"drone", "aerial", "timelapse", "time lapse", "cinematic", "studio", "green screen", "animation", "3d", "render",
          "slow motion", "slowmo", "business", "corporate", "model", "fashion", "ai generated", "abstract", "4k", "luxury"}
AVOID = {"cigarette", "smoking", "smoke", "vape", "alcohol", "beer", "wine", "vodka", "whisky", "whiskey", "cocktail",
         "drunk", "drinking", "ashtray", "tobacco"}


def words_in(text: str, words: list[str]) -> list[str]:
    t = f" {norm(text)} "
    return [w for w in words if f" {norm(w)} " in t or (len(w) >= 5 and norm(w) in t)]


def is_glossy(text: str) -> bool:
    t = f" {norm(text)} "
    return any(f" {norm(g)} " in t for g in GLOSSY | AVOID)


# --------------------------------------------------------------------------- analýza videa


def probe(path: Path) -> dict:
    """Šírka a výška po otočení (mobil), fps, dĺžka."""
    r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                        "stream=width,height,r_frame_rate:stream_side_data=rotation:stream_tags=rotate:format=duration",
                        "-of", "json", str(path)], capture_output=True, text=True)
    j = json.loads(r.stdout or "{}")
    st = (j.get("streams") or [{}])[0]
    w, h = int(st.get("width") or 0), int(st.get("height") or 0)
    rot = st.get("tags", {}).get("rotate") or next((sd.get("rotation") for sd in st.get("side_data_list", []) if "rotation" in sd), 0)
    if abs(int(float(rot or 0))) % 180 == 90:
        w, h = h, w
    num, _, den = (st.get("r_frame_rate") or "30/1").partition("/")
    fps = float(num) / float(den or 1) if float(den or 1) else 30.0
    return {"w": w, "h": h, "fps": round(fps, 2), "dur": float(j.get("format", {}).get("duration") or 0)}


def scene_strihy(path: Path, start: float = 0, dur: float | None = None, prah: float | None = None) -> list[float]:
    """Časy (s od začiatku úseku) tvrdých strihov a bliknutí. Meria sa na PÔVODNÝCH snímkach (nie 4 snímky/s ako v frames),
    preto chytí aj rýchly prestrih medzi podobne jasnými zábermi a jednosnímkový záblesk (ten dá dva zásahy za sebou).
    Prah vstup.scene (predvolene 0.22; nižšie = citlivejšie)."""
    prah = seg_prah("scene", 0.22) if prah is None else prah
    cmd = ["ffmpeg", "-v", "error", "-ss", f"{start:.2f}"] + (["-t", f"{dur:.2f}"] if dur else []) + ["-i", str(path)] + \
          ["-an", "-vf", f"scale=320:-2,select='gt(scene,{prah})',metadata=print:file=-", "-f", "null", "-"]
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=300).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    return [t for t in (float(m) for m in re.findall(r"pts_time:([0-9.]+)", out)) if not dur or t <= dur]


def frames(path: Path, start: float = 0, dur: float | None = None) -> list[dict]:
    """Malé RGB snímky (AFPS/s) -> jas, sýtosť, ostrosť, rozdiel voči predošlej snímke (pohyb). Všetko 0..1."""
    cmd = ["ffmpeg", "-v", "error", "-ss", f"{start:.2f}", "-i", str(path)] + (["-t", f"{dur:.2f}"] if dur else []) + \
          ["-vf", f"fps={AFPS},scale={AW}:{AH}", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"]
    raw = subprocess.run(cmd, capture_output=True).stdout
    n = AW * AH * 3
    k = len(raw) // n
    if not k:
        return []
    try:
        import numpy as np
    except ImportError:  # bez numpy pomalá čistá verzia
        np = None
    if np is None:
        out = _frames_py(raw, n)
    else:
        out = _frames_np(np, raw, k)
    for t in scene_strihy(path, start, dur):   # snímky okolo tvrdého strihu alebo bliknutia (presná detekcia na pôvodných snímkach) sú zlé: úsek sa tam rozdelí
        i = int(t * AFPS)
        for j in range(max(0, i - 1), min(len(out), i + 2)):
            out[j]["strih"] = True
    return out


def _frames_np(np, raw: bytes, k: int) -> list[dict]:
    n = AW * AH * 3
    a = np.frombuffer(raw[:k * n], dtype=np.uint8).reshape(k, AH, AW, 3).astype(np.float32)
    lum = (0.299 * a[..., 0] + 0.587 * a[..., 1] + 0.114 * a[..., 2]) / 255      # (k, AH, AW)
    mx, mn = a.max(axis=3), a.min(axis=3)
    sat = np.where(mx > 0, (mx - mn) / np.where(mx > 0, mx, 1), 0).sum(axis=(1, 2)) / (AW * AH)
    flat = lum.reshape(k, -1)
    grad = np.abs(np.diff(lum, axis=2)).sum(axis=(1, 2)) / flat.shape[1]   # rozdiely len v rámci riadku
    diff = np.zeros(k)
    if k > 1:
        diff[1:] = np.abs(flat[1:] - flat[:-1]).sum(axis=1) / flat.shape[1]
    jas = flat.mean(axis=1)
    return [{"jas": float(jas[i]), "sytost": float(sat[i]), "ostrost": float(grad[i]), "diff": float(diff[i])} for i in range(k)]


def _frames_py(raw: bytes, n: int) -> list[dict]:
    out, prev = [], None
    for k in range(len(raw) // n):
        b = raw[k * n:(k + 1) * n]
        lum = [(0.299 * b[i] + 0.587 * b[i + 1] + 0.114 * b[i + 2]) / 255 for i in range(0, n, 3)]
        sat = 0.0
        for i in range(0, n, 3):
            mx, mn = max(b[i], b[i + 1], b[i + 2]), min(b[i], b[i + 1], b[i + 2])
            sat += (mx - mn) / mx if mx else 0
        grad = sum(abs(lum[i] - lum[i + 1]) for i in range(len(lum) - 1) if (i + 1) % AW) / len(lum)
        diff = sum(abs(a - c) for a, c in zip(lum, prev)) / len(lum) if prev else 0.0
        out.append({"jas": sum(lum) / len(lum), "sytost": sat / (AW * AH), "ostrost": grad, "diff": diff})
        prev = lum
    return out


def seg_prah(kluc: str, default: float) -> float:
    """Prah strihu/fade z config.yaml (vstup.cut, vstup.fade); bez konfigurácie predvolená hodnota."""
    try:
        return float((_cfg().get("vstup") or {}).get(kluc, default))
    except (TypeError, ValueError):
        return default


def orez_fade(fr: list[dict], a: int, b: int, fade: float) -> tuple[int, int]:
    """Zo začiatku a konca úseku odreže fade-in/out: snímky, ktorých jas sa líši od mediánu úseku o viac než fade (relatívne)."""
    if fade <= 0 or b - a < 4:
        return a, b
    js = sorted(f["jas"] for f in fr[a:b])
    med = js[len(js) // 2]
    tol = fade * max(med, 0.05)
    while a < b and abs(fr[a]["jas"] - med) > tol:
        a += 1
    while b > a and abs(fr[b - 1]["jas"] - med) > tol:
        b -= 1
    return a, b


def segments(fr: list[dict], clip_s: float = 6.0, min_s: float = 2.5, cut: float | None = None, dark: float = 0.03,
             max_s: float | None = None, blur: float = 0.0, fade: float | None = None) -> list[tuple[int, int]]:
    """Rozdelí video na úseky bez strihu, bez tmy (vrecko) a bez prudkého švihu, potom na kúsky ~clip_s sekúnd.
    max_s = kúsok nikdy nepresiahne túto dĺžku; blur > 0 = vyradí rozmazané snímky (ostrosť < blur × medián videa).
    Prestrih vnútri klipu rozdelí zdroj na čisté úseky (kratké sa zahodia), fade-in/out na okrajoch úseku sa odreže (fade, 0 = vypnuté).
    Prahy: vstup.cut (predvolene 0.16), vstup.fade (predvolene 0.25) v config.yaml. Vracia (od, do) v indexoch snímok."""
    if not fr:
        return []
    cut = seg_prah("cut", 0.16) if cut is None else cut
    fade = seg_prah("fade", 0.25) if fade is None else fade
    med = sorted(f["diff"] for f in fr)[len(fr) // 2]
    med_sharp = sorted(f["ostrost"] for f in fr)[len(fr) // 2]
    bad = [f["jas"] < dark or f.get("strih") or f["diff"] > max(cut, 4 * med)
           or (blur > 0 and med_sharp > 0.01 and f["ostrost"] < blur * med_sharp) for f in fr]
    runs, s = [], None
    for i, b in enumerate(bad + [True]):
        if not b and s is None:
            s = i
        elif b and s is not None:
            runs.append((s, i)); s = None
    out = []
    per, mn = clip_s * AFPS, min_s * AFPS
    for a, b in runs:
        a, b = orez_fade(fr, a, b, fade)
        if b - a < mn:
            continue
        k = max(1, round((b - a) / per))
        if max_s:
            k = max(k, math.ceil((b - a) / (max_s * AFPS)))
        step = (b - a) / k
        for j in range(k):
            x, y = a + round(j * step), a + round((j + 1) * step)
            if y - x >= mn:
                out.append((x, y))
    return out


def seg_stats(fr: list[dict]) -> dict:
    n = max(len(fr), 1)
    d = [f["diff"] for f in fr[1:]] or [0.0]
    jitter = sum(abs(d[i] - d[i - 1]) for i in range(1, len(d))) / max(len(d) - 1, 1)
    return {"jas": sum(f["jas"] for f in fr) / n, "sytost": sum(f["sytost"] for f in fr) / n,
            "ostrost": sum(f["ostrost"] for f in fr) / n, "pohyb": sum(d) / len(d), "chvenie": jitter}


def clamp(x: float) -> float:
    return max(0.0, min(1.0, x))


SOURCE_PRIOR = {"vlastne": 0.05, "library": 0.08, "archive": 0.4, "internet": 0.7, "stock": 0.75}


def stock_score(st: dict, zdroj: str, w: int, h: int, fps: float, text: str = "") -> float:
    """0 = vyzerá ako z mobilu kamaráta, 1 = reklamný stock. Heuristika: zdroj, sýte farby, plynulý (gimbal/dron) pohyb,
    technika (4K na šírku, 50+ fps slow-mo), vysoká ostrosť, 'lesklé' slová v popise."""
    sat = clamp((st["sytost"] - 0.22) / 0.35)
    moving = st["pohyb"] > 0.012
    smooth = clamp(1 - (st["chvenie"] / max(st["pohyb"], 1e-6)) / 0.6) if moving else 0.35
    tech = 0.2 if h >= w else 0.6
    if max(w, h) >= 3000:
        tech += 0.3
    if fps >= 48:
        tech += 0.3
    sharp = clamp((st["ostrost"] - 0.03) / 0.08)
    visual = 0.35 * sat + 0.3 * smooth + 0.2 * clamp(tech) + 0.15 * sharp
    s = 0.5 * SOURCE_PRIOR.get(zdroj, 0.5) + 0.5 * visual + (0.15 if is_glossy(text) else 0)
    return round(clamp(s), 3)


def auto_tags(st: dict, text: str) -> tuple[list[str], list[str]]:
    """(nálady, niky). Nika sa priradí pri zhode slova (názov priečinka/súboru/hľadania) alebo pri 2 zhodných náladách."""
    moods = ["noc" if st["jas"] < 0.22 else "den" if st["jas"] > 0.45 else "sero",
             "pohyb" if st["pohyb"] > 0.025 else "pokoj"]
    if st["sytost"] < 0.18:
        moods.append("tlmene")
    elif st["sytost"] > 0.42:
        moods.append("farebne")
    if st["chvenie"] > 0.006:
        moods.append("z-ruky")
    t = norm(text)
    niches = []
    for niche, (ws, ms) in NICHE_RULES.items():
        if f" {norm(niche)} " in f" {t} " or words_in(t, ws):
            niches.append(niche)
        elif len(ms) >= 2 and all(m in moods for m in ms):
            niches.append(niche)
    return moods, niches


def vzhlad(r) -> str:
    """Typ záberu (vizuálny preset) pre štatistiku: svetlo × pohyb, napr. noc-pohyb, den-pokoj, sero-pokoj."""
    m = (r["nalady"] if not isinstance(r, str) else r or "").split(",")
    light = next((x for x in ("noc", "den", "sero") if x in m), "sero")
    return f"{light}-{'pohyb' if 'pohyb' in m else 'pokoj'}"


# Strihové presety (premenná pre A/B test). dĺžka záberu v sekundách; 0 = celý úryvok jeden záber.
STRIHY = {"jeden": 0.0, "dva": None, "rytmus": 2.4}


def cut_plan(strih: str, dur: float) -> list[float]:
    """Dĺžky záberov vo videu: jeden = 1 záber, dva = strih v polovici, rytmus = strih každých ~2,4 s (max 6 záberov)."""
    if strih == "dva" and dur >= 4:
        return [dur / 2, dur / 2]
    if strih == "rytmus" and dur >= 4:
        k = max(2, min(6, round(dur / STRIHY["rytmus"])))
        return [dur / k] * k
    return [dur]


# --------------------------------------------------------------------------- databáza

SCHEMA = """
CREATE TABLE IF NOT EXISTS klipy(
  id TEXT PRIMARY KEY, subor TEXT NOT NULL, zdroj TEXT NOT NULL, poskytovatel TEXT DEFAULT '', url TEXT DEFAULT '',
  autor TEXT DEFAULT '', licencia TEXT DEFAULT '', licencia_url TEXT DEFAULT '', kredit INTEGER DEFAULT 0,
  rodic TEXT DEFAULT '', od_s REAL DEFAULT 0, dlzka_s REAL DEFAULT 0, sirka INTEGER DEFAULT 0, vyska INTEGER DEFAULT 0,
  fps REAL DEFAULT 0, jas REAL, sytost REAL, pohyb REAL, chvenie REAL, ostrost REAL, stock_skore REAL,
  nalady TEXT DEFAULT '', niky TEXT DEFAULT '', tagy TEXT DEFAULT '', hladanie TEXT DEFAULT '',
  hlas INTEGER, hlas_cas TEXT, rucne INTEGER DEFAULT 0, pridane TEXT);
CREATE TABLE IF NOT EXISTS pouzitia(klip TEXT, video_id TEXT, nika TEXT, datum TEXT);
CREATE TABLE IF NOT EXISTS surove(cesta TEXT PRIMARY KEY, velkost INTEGER, mtime REAL, spracovane TEXT);
CREATE TABLE IF NOT EXISTS hlasy_log(klip TEXT, hlas INTEGER, cas TEXT);
CREATE TABLE IF NOT EXISTS filmy(rodic TEXT PRIMARY KEY, ano INTEGER DEFAULT 0, nie INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS stahovania(cas TEXT, id TEXT, hladanie TEXT, poskytovatel TEXT, bajty INTEGER, sekundy REAL,
  odhad REAL, stav TEXT);
"""
# hlasy_log si pamätá aj tagy klipu v čase hlasovania (zdroj, hľadanie, tagy, nálady, niky, dĺžka, pohyb, jas)
LOG_COLS = {"zdroj": "TEXT", "hladanie": "TEXT", "tagy": "TEXT", "nalady": "TEXT", "niky": "TEXT", "dlzka_s": "REAL",
            "pohyb": "REAL", "jas": "REAL"}
# doplnkové stĺpce (pridajú sa aj do starej databázy): hodnotenie zo snímok (kontaktné listy) a z externého modelu (tools/clip_tagger.py)
# čo si hlasovanie pamätá navyše: čas rozhodnutia (ms), odhad modelu v tej chvíli a príznaky klipu (JSON) – podklad na budúci klasifikátor
LOG_EXTRA = {"ms": "INTEGER", "p_model": "REAL", "priznaky": "TEXT"}
EXTRA_COLS = {"vizual_skore": "REAL", "vizual_niky": "TEXT DEFAULT ''", "vizual_pozn": "TEXT DEFAULT ''",
              "ext_stock": "REAL", "ext_niky": "TEXT DEFAULT ''", "ext_json": "TEXT DEFAULT ''"}
TECH = ["subor", "zdroj", "poskytovatel", "url", "autor", "licencia", "licencia_url", "kredit", "rodic", "od_s", "dlzka_s",
        "sirka", "vyska", "fps", "jas", "sytost", "pohyb", "chvenie", "ostrost", "stock_skore", "hladanie"]
AUTO = ["nalady", "niky", "tagy"]   # prepíšu sa len ak klip nebol ručne upravený


def connect(path: Path | None = None) -> sqlite3.Connection:
    path = path or DB_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(path), timeout=120)
    con.row_factory = sqlite3.Row
    try:   # WAL: čítanie (panel, hlasovanie) nečaká na zápis sťahovania a naopak; zápisy sa len zaradia za seba
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("PRAGMA busy_timeout=120000")
        con.execute("PRAGMA synchronous=NORMAL")
    except sqlite3.Error:
        pass
    con.executescript(SCHEMA)
    have = {r[1] for r in con.execute("PRAGMA table_info(klipy)")}
    for col, typ in EXTRA_COLS.items():
        if col not in have:
            con.execute(f"ALTER TABLE klipy ADD COLUMN {col} {typ}")
    have = {r[1] for r in con.execute("PRAGMA table_info(hlasy_log)")}
    for col, typ in {**LOG_COLS, **LOG_EXTRA}.items():
        if col not in have:
            con.execute(f"ALTER TABLE hlasy_log ADD COLUMN {col} {typ}")
    return con


def all_niches(r) -> set[str]:
    keys = r.keys() if hasattr(r, "keys") else r
    out = set()
    for k in ("niky", "vizual_niky", "ext_niky"):
        if k in keys and r[k]:
            out |= set(filter(None, r[k].split(",")))
    return out


def eff_stock(r) -> float:
    """Stock skóre, ktoré sa používa pri výbere: priemer heuristiky, hodnotenia zo snímok a externého modelu (čo je k dispozícii)."""
    keys = r.keys() if hasattr(r, "keys") else r
    xs = [r[k] for k in ("stock_skore", "vizual_skore", "ext_stock") if k in keys and r[k] is not None]
    return sum(xs) / len(xs) if xs else 0.5


def upsert(con: sqlite3.Connection, row: dict) -> None:
    """Technické údaje sa aktualizujú vždy, tagy len pri rucne=0, hlas sa nikdy neprepíše."""
    cols = ["id"] + [c for c in TECH + AUTO if c in row] + ["pridane"]
    vals = [row["id"]] + [row[c] for c in cols[1:-1]] + [dt.date.today().isoformat()]
    upd = ", ".join(f"{c}=excluded.{c}" if c in TECH else f"{c}=CASE WHEN rucne=1 THEN {c} ELSE excluded.{c} END"
                    for c in cols[1:-1])
    con.execute(f"INSERT INTO klipy({','.join(cols)}) VALUES({','.join('?' * len(cols))}) ON CONFLICT(id) DO UPDATE SET {upd}", vals)


def rel(p: Path) -> str:
    try:
        return p.resolve().relative_to(ROOT).as_posix()
    except ValueError:
        return str(p)


def absf(s: str) -> Path:
    p = Path(s.replace("\\", "/"))
    return p if p.is_absolute() else ROOT / p


# --------------------------------------------------------------------------- import vlastných videí


def cut(src: Path, out: Path, start: float, dur: float) -> bool:
    """Krátky klip bez zvuku, max 1080 px na kratšej strane, mobil sa otočí správne (autorotate)."""
    out.parent.mkdir(parents=True, exist_ok=True)
    cmd = ["ffmpeg", "-y", "-v", "error", "-ss", f"{start:.2f}", "-i", str(src), "-t", f"{dur:.2f}", "-an",
           "-vf", "scale='if(lt(iw,ih),min(1080,iw),-2)':'if(lt(iw,ih),-2,min(1080,ih))',fps=30,format=yuv420p",
           "-c:v", "libx264", "-crf", "20", "-preset", "medium", "-movflags", "+faststart", str(out)]
    return subprocess.run(cmd).returncode == 0 and out.exists()


def cmd_import(con: sqlite3.Connection, clip_s: float = 6.0, max_per_file: int = 40, src_dir: Path | None = None) -> int:
    """Nové alebo zmenené videá z footage/vlastne/ -> klipy footage/katalog/vlastne/. Názov priečinka a súboru = tagy
    (napr. footage/vlastne/bubny/, footage/vlastne/introvert/izba-noc.mp4)."""
    src_dir = src_dir or OWN_DIR
    raws = [f for f in sorted(src_dir.rglob("*")) if f.suffix.lower() in VIDEO_EXT and f.is_file()]
    added = 0
    for f in raws:
        key = rel(f)
        stt = f.stat()
        old = con.execute("SELECT velkost, mtime FROM surove WHERE cesta=?", (key,)).fetchone()
        if old and old["velkost"] == stt.st_size and abs(old["mtime"] - stt.st_mtime) < 1:
            continue
        pr = probe(f)
        if pr["dur"] < 2:
            print(f"  ! {f.name}: príliš krátke alebo nečitateľné, preskakujem"); continue
        print(f"  ✂ {key} ({pr['dur']:.0f} s)")
        fr = frames(f)
        segs = segments(fr, clip_s)[:max_per_file]
        pid = hashlib.sha1(key.encode()).hexdigest()[:6]
        hint = " ".join(f.relative_to(src_dir).with_suffix("").parts)
        for i, (a, b) in enumerate(segs, 1):
            cid = f"vl-{pid}-{i:02d}"
            start, dur = a / AFPS, (b - a) / AFPS
            out = KAT / "vlastne" / f"{cid}.mp4"
            if not out.exists() and not cut(f, out, start, dur):
                continue
            st = seg_stats(fr[a:b])
            moods, niches = auto_tags(st, hint)
            upsert(con, {"id": cid, "subor": rel(out), "zdroj": "vlastne", "poskytovatel": "mobil", "licencia": "vlastné",
                         "rodic": key, "od_s": round(start, 2), "dlzka_s": round(dur, 2), "sirka": pr["w"], "vyska": pr["h"],
                         "fps": pr["fps"], **{k: round(v, 4) for k, v in st.items()},
                         "stock_skore": stock_score(st, "vlastne", pr["w"], pr["h"], pr["fps"], hint),
                         "nalady": ",".join(moods), "niky": ",".join(niches), "tagy": norm(hint), "hladanie": ""})
            added += 1
        con.execute("INSERT OR REPLACE INTO surove VALUES(?,?,?,?)", (key, stt.st_size, stt.st_mtime, dt.datetime.now().isoformat()))
        con.commit()
    print(f"  -> vlastné: {added} nových klipov z {len(raws)} videí")
    return added


def cmd_import_library(con: sqlite3.Connection, src_dir: Path | None = None, min_duration: float = 1.0) -> int:
    """Zaeviduje hotové klipy z footage/library/ bez strihania, presúvania alebo prekódovania.

    Každý súbor je samostatný asset so zdrojom `library` (nie `vlastne`). Import číta len metadáta cez ffprobe
    a tagy odvodí z názvu podpriečinkov/súboru; nevykonáva obrazovú ani CLIP analýzu. Opakované spustenie nemení
    nezmenené súbory a existujúce ručné hlasovania zachová.
    """
    src_dir = Path(src_dir or (ROOT / "footage" / "library"))
    print(f"  knižnica: {src_dir.resolve()}")
    if not src_dir.exists():
        src_dir.mkdir(parents=True, exist_ok=True)
        print("  ! priečinok knižnice neexistoval, vytvoril som ho. Nakopíruj doň klipy (najlepšie do podpriečinkov "
              "podľa témy, napr. introvert/, noc/) a spusti import znova.")
        return 0

    vsetko = [f for f in sorted(src_dir.rglob("*")) if f.is_file() and f.name != ".gitkeep"]
    files = [f for f in vsetko if f.suffix.lower() in VIDEO_EXT]
    ine = sorted({f.suffix.lower() or "(bez prípony)" for f in vsetko if f not in files})
    if ine:
        print(f"  ! {len(vsetko) - len(files)} súborov nie je video, ktoré poznám ({', '.join(ine)}), preskočené. "
              f"Podporované: {', '.join(sorted(VIDEO_EXT))}")
    if not files:
        print(f"  ! v {src_dir.resolve()} nie sú žiadne videá. Skontroluj, či si klipy kopíroval do tohto priečinka "
              "(na tom istom počítači, kde beží panel).")
    added = updated = skipped = 0
    for f in files:
        try:
            rel_key = f.resolve().relative_to(src_dir.resolve()).as_posix()
            stat = f.stat()
        except (OSError, ValueError) as e:
            print(f"  ! {f}: neviem prečítať súbor ({e})")
            skipped += 1
            continue

        fingerprint_key = f"library:{rel_key}"
        old = con.execute("SELECT velkost, mtime FROM surove WHERE cesta=?", (fingerprint_key,)).fetchone()
        if old and old["velkost"] == stat.st_size and abs(old["mtime"] - stat.st_mtime) < 1:
            continue

        try:
            # Knižnica je už kurátorovaná používateľom: import potrebuje iba technické metadáta.
            # Nedekódujeme 15 sekúnd každého súboru kvôli CLIP/obrazu; stovky klipov sa tak zaevidujú rýchlo.
            pr = probe(f)
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as e:
            print(f"  ! {rel_key}: ffprobe zlyhal ({e})")
            skipped += 1
            continue
        if pr.get("dur", 0) < min_duration or not pr.get("w") or not pr.get("h"):
            print(f"  ! {rel_key}: neplatné video alebo kratšie než {min_duration:g} s")
            skipped += 1
            continue

        hint = " ".join(Path(rel_key).with_suffix("").parts)
        text = f" {norm(hint)} "
        niches = [n for n, (words, _moods) in NICHE_RULES.items()
                  if f" {norm(n)} " in text or words_in(text.strip(), words)]
        cid = "lib-" + hashlib.sha1(rel_key.encode("utf-8")).hexdigest()[:12]
        existed = con.execute("SELECT 1 FROM klipy WHERE id=?", (cid,)).fetchone() is not None
        upsert(con, {"id": cid, "subor": rel(f), "zdroj": "library", "poskytovatel": "local-library",
                     "licencia": "", "rodic": "", "od_s": 0.0, "dlzka_s": round(pr["dur"], 2),
                     "sirka": pr["w"], "vyska": pr["h"], "fps": pr["fps"],
                     "stock_skore": 0.5, "nalady": "", "niky": ",".join(niches),
                     "tagy": norm(hint), "hladanie": ""})
        con.execute("INSERT OR REPLACE INTO surove VALUES(?,?,?,?)",
                    (fingerprint_key, stat.st_size, stat.st_mtime, dt.datetime.now().isoformat()))
        con.commit()
        if existed:
            updated += 1
        else:
            added += 1

    print(f"  -> knižnica: {added} nových, {updated} aktualizovaných, {skipped} preskočených z {len(files)} klipov")
    if added:
        print("  -> nové klipy sú v katalógu a môžu ísť do videí; v karte Knižnica záberov ich môžeš odhlasovať (NIE = nepoužije sa).")
    return added + updated


# --------------------------------------------------------------------------- vstup: dlhé video -> klipy 5–10 s na výšku

IN_DIR = ROOT / "footage" / "vstup"
# varianty jedného kúska: (riadok výrezu 0..1, priblíženie, rýchlosť). Prvý je základ (stred, bez zmeny).
VARIANTY = [(0.5, 1.0, 1.0), (0.2, 1.12, 1.1), (0.8, 1.0, 0.9)]


def cut_916(src: Path, out: Path, start: float, dur: float, cx: float = 0.5, zoom: float = 1.0, speed: float = 1.0) -> bool:
    """Klip 1080x1920 (9:16) bez zvuku: výplň výrezu cx (0 = ľavý okraj, 1 = pravý), priblíženie zoom, rýchlosť speed.
    Nižšie nároky: preset veryfast, 2 vlákna, strop bitrate (disk aj RAM)."""
    out.parent.mkdir(parents=True, exist_ok=True)
    src_len = dur if speed >= 1 else dur * speed
    vf = (f"setpts=PTS/{speed:.4f},scale=1080:1920:force_original_aspect_ratio=increase,"
          f"scale=ceil(iw*{zoom:.4f}/2)*2:ceil(ih*{zoom:.4f}/2)*2,crop=1080:1920:(iw-1080)*{cx:.3f}:(ih-1920)/2,"
          "fps=30,setsar=1,format=yuv420p")
    cmd = ["ffmpeg", "-y", "-v", "error", "-threads", "2", "-ss", f"{start:.2f}", "-i", str(src), "-t", f"{src_len:.2f}", "-an",
           "-vf", vf, "-c:v", "libx264", "-crf", "23", "-maxrate", "6M", "-bufsize", "12M", "-preset", "veryfast",
           "-movflags", "+faststart", str(out)]
    ok = subprocess.run(cmd).returncode == 0 and out.exists()
    if not ok:
        out.unlink(missing_ok=True)
    return ok


def cmd_vstup(con: sqlite3.Connection, cfg: dict | None = None, src_dir: Path | None = None, min_free_gb: float = 3.0) -> int:
    """Automaticky: každé video z footage/vstup/ (aj z podpriečinkov; názov priečinka a súboru = tagy) nareže na klipy
    5–10 s na výšku 1080x1920 (bez strihov, tmy a rozmazaných kúskov) + varianty (iný výrez a rýchlosť) a zaeviduje ich
    do katalógu ako vlastné zábery. Spracovaný súbor sa presunie do vstup/spracovane/ (alebo zmaže, config vstup.povodne: zmazat)."""
    vc = (cfg or {}).get("vstup") or {}
    src_dir = src_dir or IN_DIR
    if src_dir == IN_DIR:
        for k in ("kapelove", "ambientne"):   # dve databázy, do ktorých používateľ časom pridáva
            (src_dir / k).mkdir(parents=True, exist_ok=True)
    if not src_dir.exists():
        return 0
    done = src_dir / "spracovane"
    raws = [f for f in sorted(src_dir.rglob("*")) if f.suffix.lower() in VIDEO_EXT and f.is_file() and done not in f.parents]
    min_s, max_s = float(vc.get("min_s", 5)), float(vc.get("max_s", 10))
    clip_s, per_file = float(vc.get("dlzka_s", 7)), int(vc.get("max_klipov", 30))
    nvar = max(0, min(len(VARIANTY) - 1, int(vc.get("varianty", 2))))
    bez_orezu = _lb_aktivne(cfg or {})   # letterbox: pomer strán zdroja ostáva (4:3 = 4:3, 16:9 = 16:9, 9:16 = 9:16), bez orezu a bez variantov s výrezom
    if bez_orezu:
        nvar = 0
    added = 0
    for f in raws:
        if shutil.disk_usage(KAT.parent if KAT.parent.exists() else ROOT).free < min_free_gb * 2**30:
            print(f"  ! málo miesta na disku (< {min_free_gb:g} GB), {f.name} počká"); break
        key = rel(f)
        pr = probe(f)
        if pr["dur"] < min_s:
            print(f"  ! {f.name}: kratšie než {min_s:g} s alebo nečitateľné, preskakujem"); continue
        print(f"  ✂ {key} ({pr['dur']:.0f} s)")
        fr = frames(f)
        segs = segments(fr, clip_s, min_s, max_s=max_s, blur=float(vc.get("blur", 0.45)))
        segs = [(a, b) for a, b in segs if (b - a) / AFPS >= min_s - 0.01]
        if len(segs) > per_file:  # rovnomerne rozprestri výber po celom videu
            segs = [segs[int(i * len(segs) / per_file)] for i in range(per_file)]
        pid = hashlib.sha1(key.encode()).hexdigest()[:6]
        hint = " ".join(f.relative_to(src_dir).with_suffix("").parts)
        for i, (a, b) in enumerate(segs, 1):
            st = seg_stats(fr[a:b])
            start, dur = a / AFPS, (b - a) / AFPS
            moods, niches = auto_tags(st, hint)
            for vi in range(nvar + 1):
                cx, zoom, speed = VARIANTY[vi]
                cid = f"vl-{pid}-{i:02d}" + (f"-v{vi}" if vi else "")
                if dur / speed < 4.5 and vi:   # zrýchlený variant by bol príliš krátky
                    continue
                out = KAT / "vlastne" / f"{cid}.mp4"
                if bez_orezu:
                    if not out.exists() and not cut(f, out, start, dur):
                        continue
                elif not out.exists() and not cut_916(f, out, start, dur, cx, zoom, speed):
                    continue
                kw, kh = (pr["w"], pr["h"]) if bez_orezu else (1080, 1920)
                upsert(con, {"id": cid, "subor": rel(out), "zdroj": "vlastne", "poskytovatel": "mobil", "licencia": "vlastné",
                             "rodic": key, "od_s": round(start, 2), "dlzka_s": round(dur / speed, 2), "sirka": kw, "vyska": kh,
                             "fps": 30, **{k: round(v, 4) for k, v in st.items()},
                             "stock_skore": stock_score(st, "vlastne", pr["w"], pr["h"], pr["fps"], hint),
                             "nalady": ",".join(moods), "niky": ",".join(niches),
                             "tagy": norm(hint) + (f" varianta{vi} x{speed:g}" if vi else ""), "hladanie": ""})
                added += 1
        con.execute("INSERT OR REPLACE INTO surove VALUES(?,?,?,?)", (key, f.stat().st_size, f.stat().st_mtime, dt.datetime.now().isoformat()))
        con.commit()
        if str(vc.get("povodne", "presunut")) == "zmazat":
            f.unlink(missing_ok=True)
        else:
            target = done / f.relative_to(src_dir)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(f), str(target))
    if raws:
        print(f"  -> vstup: {added} nových klipov (5–10 s, 9:16) z {len(raws)} videí")
    return added


def auto_vstup(cfg: dict) -> int:
    """Spracuje videá vo footage/vstup. Volá sa iba pri explicitnom importe, nie počas renderovania."""
    base = Path(cfg.get("_dir", ROOT))
    d = base / "footage" / "vstup"
    if not d.exists() or not any(f.suffix.lower() in VIDEO_EXT for f in d.rglob("*") if "spracovane" not in f.parts):
        return 0
    try:
        con = connect(base / "footage" / "katalog" / "katalog.sqlite")
        return cmd_vstup(con, cfg, d)
    except (OSError, sqlite3.Error) as e:
        print(f"  ! spracovanie vstupu zlyhalo: {e}")
        return 0


# --------------------------------------------------------------------------- evidencia existujúcich záberov


def analyse_file(f: Path) -> tuple[dict, dict]:
    pr = probe(f)
    fr = frames(f, 0, min(pr["dur"] or 20, 20))
    return pr, seg_stats(fr) if fr else {"jas": 0.3, "sytost": 0.3, "ostrost": 0.05, "pohyb": 0.01, "chvenie": 0.001}


def register(con: sqlite3.Connection, cid: str, f: Path, zdroj: str, text: str, **extra) -> bool:
    if con.execute("SELECT 1 FROM klipy WHERE id=?", (cid,)).fetchone() or not f.exists():
        return False
    pr, st = analyse_file(f)
    moods, niches = auto_tags(st, text)
    upsert(con, {"id": cid, "subor": rel(f), "zdroj": zdroj, "dlzka_s": round(pr["dur"], 2), "sirka": pr["w"], "vyska": pr["h"],
                 "fps": pr["fps"], **{k: round(v, 4) for k, v in st.items()},
                 "stock_skore": stock_score(st, zdroj, pr["w"], pr["h"], pr["fps"], text),
                 "nalady": ",".join(moods), "niky": ",".join(niches), "tagy": norm(text)[:300], **extra})
    return True


def cmd_sync(con: sqlite3.Connection) -> int:
    """Zaeviduje zábery stiahnuté skôr (tools/archive_fetch.py -> LICENSES.csv). Stock (footage/stock) len ak je zabery.stock zapnutý."""
    n = 0
    zd = ROOT / "footage" / "stock" / "zdroje.csv"
    if zd.exists() and stock_zapnuty():
        for r in csv.DictReader(zd.open(encoding="utf-8")):
            f = ROOT / "footage" / "stock" / r["subor"].replace("\\", "/")
            cid = Path(r["subor"].replace("\\", "/")).stem
            n += register(con, cid, f, "stock", f"{r.get('hladanie', '')} {r.get('stranka', '')}",
                          poskytovatel=r.get("zdroj", ""), url=r.get("stranka", ""), autor=r.get("autor", ""),
                          licencia=f"{r.get('zdroj', '')} license", hladanie=r.get("hladanie", ""))
    lic = ROOT / "footage" / "archive" / "LICENSES.csv"
    if lic.exists():
        for r in csv.DictReader(lic.open(encoding="utf-8")):
            n += register(con, r["clip_id"], absf(r["file"]), "archive", r.get("title", ""),
                          poskytovatel=r.get("source", ""), url=r.get("url", ""), autor=r.get("author", ""),
                          licencia=r.get("licence", ""), licencia_url=r.get("licence_url", ""),
                          kredit=int(r.get("attribution_required") == "ano"))
    con.commit()
    print(f"  -> súbory z priečinkov, ktoré ešte neboli v katalógu: {n} (stiahnuté klipy sa zapisujú hneď)")
    return n


# --------------------------------------------------------------------------- učenie z hlasov


def features(r) -> dict[str, float]:
    """Príznaky klipu pre model: obraz, zdroj, slová z hľadania/tagov, niky, nálady."""
    f = {"bias": 1.0, "jas": (r["jas"] or 0) - 0.3, "sytost": (r["sytost"] or 0) - 0.3, "pohyb": min((r["pohyb"] or 0) * 20, 2),
         "chvenie": min((r["chvenie"] or 0) * 100, 2), "ostrost": (r["ostrost"] or 0) * 10, "stock": eff_stock(r) - 0.5,
         "nasirku": float((r["sirka"] or 0) > (r["vyska"] or 0)), f"zdroj={r['zdroj']}": 1.0}
    for w in set(norm(f"{r['hladanie']} {r['tagy']}").split()):
        if len(w) > 2 and not w.isdigit():
            f[f"w={w}"] = 0.5
    for t in filter(None, (r["niky"] or "").split(",") + (r["nalady"] or "").split(",")):
        f[f"t={t}"] = 0.7
    keys = r.keys() if hasattr(r, "keys") else r
    for t in filter(None, ((r["vizual_niky"] if "vizual_niky" in keys else "") or "").split(",")):
        f[f"v={t}"] = 0.7
    if "ext_json" in keys and r["ext_json"]:   # skóre z externého modelu (CLIP): podobnosť s popismi nálad
        try:
            for k, v in json.loads(r["ext_json"]).items():
                f[f"x={k}"] = float(v)
        except (ValueError, TypeError, AttributeError):
            pass
    return f


class Model:
    """Logistická regresia (L2) na hlasoch ÁNO/NIE. Malé dáta -> silná regularizácia; bez hlasov = len stock skóre."""

    def __init__(self, l2: float = 0.3, epochs: int = 200, lr: float = 0.3):
        self.w: dict[str, float] = {}
        self.l2, self.epochs, self.lr, self.n = l2, epochs, lr, 0

    def fit(self, rows, label=None) -> "Model":
        lab = label or (lambda r: r["hlas"])
        data = [(features(r), float(y)) for r in rows if (y := lab(r)) is not None]
        self.n = len(data)
        if self.n < 4 or len({y for _, y in data}) < 2:
            return self
        for _ in range(self.epochs):
            grad: dict[str, float] = {}
            for x, y in data:
                e = self._p(x) - y
                for k, v in x.items():
                    grad[k] = grad.get(k, 0.0) + e * v
            for k, g in grad.items():
                self.w[k] = self.w.get(k, 0.0) - self.lr * (g / self.n + self.l2 * self.w.get(k, 0.0) / self.n * 4)
        return self

    def _p(self, x: dict) -> float:
        z = sum(self.w.get(k, 0.0) * v for k, v in x.items())
        return 1 / (1 + math.exp(-max(-30, min(30, z))))

    def p(self, r) -> float:
        prior = clamp(0.85 - 0.7 * eff_stock(r))
        if self.n < 4 or not self.w:
            return round(prior, 3)
        a = min(1.0, self.n / 40)  # postupne viac veriť hlasom
        return round((1 - a) * prior + a * self._p(features(r)), 3)


def perf_labels(con: sqlite3.Connection, metrics: list[dict] | None = None) -> dict[str, tuple[float, int]]:
    """Výkon na TikToku podľa klipu: {klip: (podiel úspešných videí, počet videí)}. Úspešné video = (zdieľania +
    uloženia) na 1000 zhliadnutí nad mediánom zmeraných videí (rovnaká metrika ako model fáz, tools/fazy.py)."""
    try:
        sys.path.insert(0, str(ROOT / "tools"))
        import fazy
        if metrics is None:
            f = ROOT / "strategy" / "metriky.csv"
            metrics = list(csv.DictReader(open(f, encoding="utf-8-sig", newline=""))) if f.exists() else []
        rates = fazy.video_rates(metrics)
    except Exception:  # noqa: BLE001 – bez metrík len hlasy
        return {}
    if len(rates) < 3:
        return {}
    xs = sorted(rates.values())
    med = xs[len(xs) // 2]
    per: dict[str, list[float]] = {}
    for r in con.execute("SELECT DISTINCT klip, video_id FROM pouzitia"):
        if r["video_id"] in rates:
            v = rates[r["video_id"]]
            per.setdefault(r["klip"], []).append(1.0 if v > med or (med > 0 and v == med) else 0.0)
    return {k: (sum(v) / len(v), len(v)) for k, v in per.items()}


class Skore:
    """Skóre klipu = odhad tvojho ÁNO (Model na hlasoch) + výkon podobných záberov na TikToku (Model na metrikách).
    Váha výkonu rastie s počtom zmeraných klipov: 0 bez dát, najviac 0.7 pri ~60 zmeraných."""

    def __init__(self, con: sqlite3.Connection, rows, perf: dict | None = None):
        self.perf = perf_labels(con) if perf is None else perf
        self.user = Model().fit(rows)
        self.tt = Model().fit(rows, label=lambda r: (self.perf.get(r["id"]) or (None,))[0])
        self.n = self.user.n
        self.n_perf = self.tt.n
        self.a = min(0.7, self.n_perf / 85) if self.tt.w else 0.0

    def p(self, r) -> float:
        pu = self.user.p(r)
        if not self.a:
            return pu
        return round((1 - self.a) * pu + self.a * self.tt._p(features(r)), 3)


def query_stats(con: sqlite3.Connection) -> dict[str, tuple[int, int]]:
    """Hľadanie -> (áno, nie) z hlasov. Používa sa na Thompson sampling pri ďalšom sťahovaní."""
    out: dict[str, tuple[int, int]] = {}
    for r in con.execute("SELECT hladanie, SUM(hlas=1) a, SUM(hlas=0) n FROM klipy WHERE hladanie!='' GROUP BY hladanie"):
        out[r["hladanie"]] = (r["a"] or 0, r["n"] or 0)
    return out


PERF_VAHA = 2.0   # jedno video z TikToku má váhu ako 2 hlasy
ZREZ_MIN, ZREZ_PODIEL = 6, 0.15   # hľadanie s aspoň 6 hlasmi a pod 15 % ÁNO (a bez úspechu na TikToku) sa už nesťahuje


def query_score(con: sqlite3.Connection, perf: dict | None = None) -> dict[str, dict]:
    """Hľadanie -> {ano, nie, tt_ok, tt_zle, a, b, zrezane}: hlasy + výkon klipov z neho na TikToku."""
    perf = perf_labels(con) if perf is None else perf
    out: dict[str, dict] = {}
    for q, (a, n) in query_stats(con).items():
        out[q] = {"ano": a, "nie": n, "tt_ok": 0.0, "tt_zle": 0.0}
    for r in con.execute("SELECT id, hladanie FROM klipy WHERE hladanie!=''"):
        if r["id"] in perf:
            s, k = perf[r["id"]]
            d = out.setdefault(r["hladanie"], {"ano": 0, "nie": 0, "tt_ok": 0.0, "tt_zle": 0.0})
            d["tt_ok"] += s * k
            d["tt_zle"] += (1 - s) * k
    for d in out.values():
        d["a"] = 1 + d["ano"] + PERF_VAHA * d["tt_ok"]
        d["b"] = 1 + d["nie"] + PERF_VAHA * d["tt_zle"]
        nv = d["ano"] + d["nie"]
        d["zrezane"] = nv >= ZREZ_MIN and d["ano"] / nv < ZREZ_PODIEL and d["tt_ok"] == 0
    return out


SLOVO_MIN = 4       # slovo hľadania sa posudzuje až od tolkých hlasov
SLOVO_PODIEL = 0.2  # slovo s menším podielom ÁNO (a bez úspechu) vyradí všetky hľadania, ktoré ho obsahujú


def slova_hlasov(con: sqlite3.Connection) -> dict[str, tuple[int, int]]:
    """Slovo z hľadania -> (áno, nie) zo všetkých odhlasovaných klipov z internetu/stocku, ktoré to hľadanie našlo.
    Takto sa učí, ktoré tagy a témy (napr. 'dron', 'city', 'rain') dávajú zábery, ktoré sa ti páčia."""
    out: dict[str, list[int]] = {}
    try:
        for r in con.execute("SELECT hladanie, hlas FROM klipy WHERE hlas IN (0,1) AND hladanie!='' AND zdroj IN ('internet','stock')"):
            for w in set(norm(r["hladanie"]).split()):
                if len(w) > 2:
                    out.setdefault(w, [0, 0])[0 if r["hlas"] == 1 else 1] += 1
    except sqlite3.Error:
        pass
    return {w: (a, n) for w, (a, n) in out.items()}


def choose_queries(con: sqlite3.Connection, k: int, rng: random.Random, niches: list[str] | None = None) -> list[tuple[str, str]]:
    """Vyberie k hľadaní: Thompson sampling z Beta(áno + úspechy na TikToku, nie + neúspechy); nové hľadania majú šancu,
    zrezané (opakovane zamietané a bez úspechu na TikToku) sa vynechajú."""
    stats = query_score(con)
    cand = [(n, q) for n, qs in NICHE_QUERIES.items() if not niches or n in niches for q in qs]
    sl = slova_hlasov(con)
    zle = {w for w, (a, n) in sl.items() if a + n >= SLOVO_MIN and a / (a + n) < SLOVO_PODIEL}
    live = [c for c in cand if not (stats.get(c[1]) or {}).get("zrezane") and not (set(norm(c[1]).split()) & zle)]
    live = live or [c for c in cand if not (stats.get(c[1]) or {}).get("zrezane")] or cand
    def draw(q: str) -> float:
        d = stats.get(q) or {"a": 1, "b": 1}
        x = rng.betavariate(d["a"], d["b"])
        ws = [sl[w] for w in set(norm(q).split()) if w in sl]
        if ws:   # polovica váhy: ako dopadli slová hľadania v iných hľadaniach
            x = 0.5 * x + 0.5 * sum(rng.betavariate(1 + a, 1 + n) for a, n in ws) / len(ws)
        return x
    return sorted(live, key=lambda nq: -draw(nq[1]))[:k]


def candidate_row(c: dict, q: str, niche: str) -> dict:
    """Kandidát pred stiahnutím ako riadok katalógu (len metadáta: slová, zdroj, rozmer); obraz neutrálny."""
    return {"id": c["id"], "zdroj": "internet", "hladanie": q, "tagy": c.get("text", ""), "niky": niche, "nalady": "",
            "jas": 0.3, "sytost": 0.3, "pohyb": 0.0, "chvenie": 0.0, "ostrost": 0.0, "stock_skore": None,
            "sirka": c.get("sirka", 0), "vyska": c.get("vyska", 1), "hlas": None}


PREDFILTER_MIN_HLASOV, PREDFILTER_P = 20, 0.3  # keď je model naučený, kandidát s odhadom pod 0.3 sa nesťahuje


def log_download(con: sqlite3.Connection, cid: str, q: str, prov: str, bajty: int, sek: float, odhad: float, stav: str) -> None:
    con.execute("INSERT INTO stahovania VALUES(?,?,?,?,?,?,?,?)",
                (dt.datetime.now().isoformat(timespec="seconds"), cid, q, prov, bajty, round(sek, 2), odhad, stav))


# --------------------------------------------------------------------------- sťahovanie z internetu


def load_env() -> None:
    f = ROOT / ".env"
    if f.exists():
        for line in f.read_text(encoding="utf-8").splitlines():
            k, sep, v = line.strip().partition("=")
            if sep and not k.startswith("#") and v.strip() and not os.environ.get(k.strip()):
                os.environ[k.strip()] = v.strip().strip('"')


def http_get(url: str, **kw):
    import requests
    h = {"User-Agent": UA, **kw.pop("headers", {})}
    for attempt in range(3):
        r = requests.get(url, headers=h, timeout=kw.pop("timeout", 60), **kw)
        if r.status_code in (429, 503):
            wait = int(r.headers.get("retry-after", 30) or 30)
            if wait > 300 or attempt == 2:
                raise RuntimeError(f"server žiada počkať {wait} s, skús neskôr")
            print(f"  ... limit servera, čakám {wait} s"); time.sleep(wait + 2); continue
        r.raise_for_status()
        return r
    raise RuntimeError("príliš veľa pokusov")


def search_pexels(q: str, key: str, per: int) -> list[dict]:
    r = http_get("https://api.pexels.com/videos/search", headers={"Authorization": key},
                 params={"query": q, "orientation": "portrait", "size": "medium", "per_page": per}).json()
    out = []
    for v in r.get("videos", []):
        files = [f for f in v.get("video_files", []) if f.get("file_type") == "video/mp4" and (f.get("height") or 0) >= 1280
                 and (f.get("height") or 0) > (f.get("width") or 0)]
        if not files or not 4 <= v.get("duration", 0) <= 60:
            continue
        f = min(files, key=lambda f: abs(f["height"] - 1920))
        slug = (v.get("url") or "").rstrip("/").split("/")[-1]
        out.append({"id": f"pexels-{v['id']}", "link": f["link"], "url": v.get("url", ""), "autor": v.get("user", {}).get("name", ""),
                    "text": re.sub(r"[-\d]+", " ", slug), "poskytovatel": "pexels",
                    "licencia": "Pexels License", "licencia_url": "https://www.pexels.com/license/"})
    return out


def search_pixabay(q: str, key: str, per: int) -> list[dict]:
    r = http_get("https://pixabay.com/api/videos/", params={"key": key, "q": q, "per_page": max(3, per), "safesearch": "true"}).json()
    out = []
    for h in r.get("hits", []):
        v = h.get("videos", {}).get("large") or h.get("videos", {}).get("medium") or {}
        if not v.get("url") or not 4 <= h.get("duration", 0) <= 60 or (v.get("height") or 0) < 720:
            continue
        out.append({"id": f"pixabay-{h['id']}", "link": v["url"], "url": h.get("pageURL", ""), "autor": h.get("user", ""),
                    "sirka": v.get("width") or 0, "vyska": v.get("height") or 0,
                    "text": h.get("tags", ""), "poskytovatel": "pixabay",
                    "licencia": "Pixabay Content License", "licencia_url": "https://pixabay.com/service/license-summary/"})
    return out


def cmd_stiahni(con: sqlite3.Connection, n: int = 30, pause: float = 2.0, niches: list[str] | None = None, seed: int | None = None) -> int:
    if not stock_zapnuty():
        print("  (stock z Pixabay/Pexels je vypnutý: zabery.stock: false v config.yaml)")
        return 0
    return _cmd_stiahni_stock(con, n, pause, niches, seed)


def _cmd_stiahni_stock(con: sqlite3.Connection, n: int = 30, pause: float = 2.0, niches: list[str] | None = None, seed: int | None = None) -> int:
    """Stiahne až n nových kandidátov na hlasovanie. Hľadania vyberá Thompson sampling podľa toho, čo si doteraz schválil."""
    load_env()
    pex, pix = os.environ.get("PEXELS_API_KEY"), os.environ.get("PIXABAY_API_KEY")
    if not (pex or pix):
        print("  (Pixabay/Pexels kľúč nie je, beriem len z bezplatných archívov; kľúč Pixabay je zadarmo a hneď na pixabay.com/api/docs)")
        return 0
    rng = random.Random(seed)
    have = {r["id"] for r in con.execute("SELECT id FROM klipy")}
    sk = Skore(con, all_clips(con))
    got = 0
    for niche, q in choose_queries(con, max(3, n // 3), rng, niches):
        if got >= n:
            break
        found = []
        try:
            if pix:  # hlavný zdroj (kľúč sa vydáva hneď)
                found += search_pixabay(q, pix, 8)
            if pex:  # voliteľný (Pexels dočasne nevydáva nové kľúče)
                found += search_pexels(q, pex, 8)
        except Exception as e:
            print(f"  ! hľadanie '{q}': {e}"); continue
        time.sleep(pause)
        fresh = [c for c in found if c["id"] not in have and not is_glossy(f"{c['text']} {c['url']}")]
        # predfilter: najprv odhad z metadát (slová, zdroj, rozmer) podľa hlasov aj výkonu na TikToku, slabé sa nesťahujú
        scored = sorted(((sk.p(candidate_row(c, q, niche)), c) for c in fresh), key=lambda x: -x[0])
        if sk.n >= PREDFILTER_MIN_HLASOV:
            for p_, c in scored:
                if p_ < PREDFILTER_P:
                    log_download(con, c["id"], q, c.get("poskytovatel", ""), 0, 0.0, p_, "preskocene")
            scored = [(p_, c) for p_, c in scored if p_ >= PREDFILTER_P]
        for odhad, c in scored[:3]:  # max 3 z jedného hľadania, nech je front pestrý
            if got >= n:
                break
            out = NET_DIR / f"{c['id']}.mp4"
            out.parent.mkdir(parents=True, exist_ok=True)
            t0, size = time.time(), 0
            try:
                with http_get(c["link"], stream=True, timeout=300) as r, open(out, "wb") as fh:
                    for chunk in r.iter_content(1 << 20):
                        fh.write(chunk)
                        size += len(chunk)
            except Exception as e:
                log_download(con, c["id"], q, c.get("poskytovatel", ""), size, time.time() - t0, odhad, "chyba")
                print(f"  ! {c['id']}: {e}"); out.unlink(missing_ok=True); continue
            log_download(con, c["id"], q, c.get("poskytovatel", ""), size, time.time() - t0, odhad, "ok")
            text = f"{q} {niche} {c['text']}"
            if register(con, c["id"], out, "internet", text, poskytovatel=c["poskytovatel"], url=c["url"], autor=c["autor"],
                        licencia=c["licencia"], licencia_url=c["licencia_url"], hladanie=q):
                have.add(c["id"]); got += 1; beh.pokrok(got, n, f"stock klip {got}/{n}")
                print(f"  ↓ {niche:13s} {q:35s} {c['id']}")
                con.commit()
            time.sleep(pause)
    print(f"  -> {got} nových kandidátov na hlasovanie")
    return got


def cmd_archivy(pridaj: int = 12, run=None) -> int:
    """Dotiahne pár nových klipov z Wikimedia Commons (len public domain / CC0, bez kľúča) cez tools/archive_fetch.py.
    Nezávislé od Pixabay/Pexels, takže zábery pribúdajú aj bez kľúča. Chyba archívu nič nezastaví. Vráti návratový kód."""
    import subprocess
    lic = ROOT / "footage" / "archive" / "LICENSES.csv"
    have = 0
    if lic.exists():
        with open(lic, encoding="utf-8") as fh:
            have = max(0, sum(1 for _ in fh) - 1)
    cmd = [sys.executable, str(ROOT / "tools" / "archive_fetch.py"), "run", "--target", str(have + pridaj),
           "--per-query", "15", "--pause", "4"]
    try:
        return (run or subprocess.call)(cmd, cwd=ROOT)
    except OSError as e:
        print(f"  ! archívy: {e}")
        return 1


ZALOHA_POD = 60   # Pixabay/Pexels sa sťahuje len keď je použiteľných klipov z Internet Archive menej než toľko


def cmd_archiv_hlavny(con: sqlite3.Connection) -> int:
    """Hlavný zdroj: Internet Archive (iarchiv.py), potom Wikimedia Commons. Chyba jedného nezastaví druhý."""
    n = 0
    try:
        import iarchiv
        n = iarchiv.cmd_ia(con)
    except Exception as e:  # noqa: BLE001
        print(f"  ! Internet Archive: {e}")
    cmd_archivy()
    return n


def cmd_zaloha(con: sqlite3.Connection, n: int = 30) -> int:
    """Pixabay/Pexels (stock) len ak je zapnutý zabery.stock a Archive nemá dosť klipov."""
    if not stock_zapnuty():
        return 0
    try:
        import iarchiv
        mame = iarchiv.pocet_klipov(con)
    except Exception:  # noqa: BLE001
        mame = 0
    if mame >= ZALOHA_POD:
        print(f"  (Archive má {mame} klipov, záloha Pixabay/Pexels netreba)")
        return 0
    return cmd_stiahni(con, n)


# --------------------------------------------------------------------------- výber záberu pre video


def skupina(cid: str) -> str:
    """Varianty jedného záberu (vl-ab12cd-03, vl-ab12cd-03-v1 ...) sú jedna skupina: ten istý kúsok sa neopakuje."""
    return re.sub(r"-v\d+$", "", cid)


def kategoria(r) -> str:
    """Vlastný záber: kapelove / ambientne podľa priečinka footage/vlastne|vstup/<kategoria>/ ; ostatné = ''."""
    p = ((r["rodic"] or "") if r["zdroj"] == "vlastne" else "").lower().replace("\\", "/")
    return "kapelove" if "/kapelove/" in p else "ambientne" if "/ambientne/" in p else ""


def ucet_pre_niku(cfg: dict, niche: str) -> str:
    """TikTok účet, na ktorý ide nika (publish.buffer.ucty); '' ak žiadny."""
    for u in (((cfg.get("publish") or {}).get("buffer") or {}).get("ucty") or []):
        if niche and niche in (u.get("niky") or []):
            return u.get("nazov", "")
    return ""


def pouzite_na_ucte(con: sqlite3.Connection, cfg: dict, ucet: str, dni: int = 0) -> set[str]:
    """Skupiny záberov, ktoré už na účte boli (dni = 0: navždy, inak len za posledných `dni`)."""
    since = (dt.date.today() - dt.timedelta(days=dni)).isoformat() if dni else ""
    return {skupina(u["klip"]) for u in con.execute("SELECT klip, nika FROM pouzitia WHERE datum>=?", (since,))
            if ucet_pre_niku(cfg, u["nika"]) == ucet}


def cerstve_na_ucet(cfg: dict, con: sqlite3.Connection | None = None, db: Path | None = None) -> dict[str, int]:
    """Koľko čerstvých (na účte ešte nepoužitých) záberov ostáva pre každý účet. Pre panel."""
    own = con is None
    base = Path(cfg.get("_dir", ROOT))
    con = con or connect(db or base / "footage" / "katalog" / "katalog.sqlite")
    try:
        zc = cfg.get("zabery") or {}
        pk = Picker(con, exclude=set((cfg.get("render") or {}).get("exclude_clips") or []), min_p=zc.get("min_p", 0.0),
                    potvrdit=zc.get("potvrdit_zdroje") or [])
        out = {}
        for u in (((cfg.get("publish") or {}).get("buffer") or {}).get("ucty") or []):
            used = pouzite_na_ucte(con, cfg, u.get("nazov", ""), int(zc.get("ucet_znovu_po_dni", 0)))
            ok = {skupina(r["id"]) for r, _ in pk.clips
                  if kategoria(r) != "kapelove" or set(u.get("niky") or []) & set(zc.get("kapelove_niky", KAPELOVE_NIKY))}
            out[u.get("nazov", "")] = len(ok - used)
        return out
    finally:
        if own:
            con.close()


KAPELOVE_NIKY = ["sk_cz_hudba", "muzikanti"]   # kapelové zábery len pri textoch z pohľadu poslucháča (fan page hudba)


def zamietnute(con: sqlite3.Connection) -> set[str]:
    """Všetky zamietnuté zábery (hlas NIE) ako malé písmená: id aj názov súboru bez prípony.
    Berie sa tabuľka klipy aj posledný platný hlas z hlasy_log, takže veto prežije aj nový katalóg alebo vynulovaný stĺpec."""
    out: set[str] = set()
    try:
        for r in con.execute("SELECT id, subor FROM klipy WHERE hlas=0"):
            out |= {r[0].lower(), Path(r[1].replace("\\", "/")).stem.lower()}
        last: dict[str, int] = {}
        for r in con.execute("SELECT klip, hlas FROM hlasy_log ORDER BY rowid"):
            if r[1] in (0, 1):
                last[r[0]] = r[1]
            elif r[1] == -1:
                last.pop(r[0], None)
        out |= {k.lower() for k, h in last.items() if h == 0}
    except sqlite3.Error:
        pass
    return out


GRAFIKA_MAX = 0.25  # CLIP príznak grafika (mapa, titulná karta, text, logo) nad touto hodnotou = záber sa nevyberie
DETI_MAX = 0.20     # CLIP príznak deti nad touto hodnotou = záber sa nevyberie (deti sú zakázané vždy)
# Ľudia v archívnych záberoch sú od 2026-12-16 POVOLENÉ (rozhodnutie používateľa, aj zblízka). Prah platí už len pre stock (ZDROJE_STOCK)
# a dá sa zapnúť späť v config.yaml: zabery.ludia_max (napr. 0.25 = záber s ľuďmi/tvárou sa nevyberie; 0 = ľudia povolení).
LUDIA_MAX = 0.0
STOCK_LUDIA_MAX = 0.25


def s_ludmi(con: sqlite3.Connection, prah: float = LUDIA_MAX) -> set[str]:
    """Tvrdý filter klipov z internetu podľa CLIP: grafika (karty, text) a deti sa nevyberú VŽDY; ľudia/tvár len ak prah > 0
    (predvolene povolené). Vlastné zábery kapely sa nefiltrujú. Klip bez CLIP tagov alebo bez príznaku deti (ešte
    nehodnotený novým tagovaním) sa tu posudzuje ako nehodnotený a nevyberie sa, kým ho CLIP neohodnotí."""
    out: set[str] = set()
    try:
        for r in con.execute("SELECT id, subor, ext_json FROM klipy WHERE zdroj NOT IN ('vlastne','library') AND ext_json!='' AND ext_json IS NOT NULL"):
            try:
                f = json.loads(r[2])
            except ValueError:
                continue
            if ("deti" not in f or float(f.get("deti", 0)) >= DETI_MAX or float(f.get("grafika", 0)) >= GRAFIKA_MAX
                    or (prah and prah > 0 and float(f.get("ludia", 0)) + float(f.get("tvar", 0)) >= prah)):
                out |= {r[0].lower(), Path(r[1].replace("\\", "/")).stem.lower()}
    except sqlite3.Error:
        pass
    return out


def zamietnute_z_db(db: Path, ludia_max: float = 0.0) -> set[str]:
    """To isté pre lavide.py: len na čítanie, bez vytvárania katalógu; bez databázy prázdna množina.
    ludia_max > 0 pridá aj zábery s ľuďmi (s_ludmi)."""
    if not db.exists():
        return set()
    try:
        con = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True, timeout=30)
        try:
            try:
                povol = {r[0].lower() for r in con.execute("SELECT id FROM rucne_povolene")}
            except sqlite3.Error:
                povol = set()
            return zamietnute(con) | (s_ludmi(con, ludia_max) - povol)
        finally:
            con.close()
    except sqlite3.Error:
        return set()


# Tvrdý filter na zdroj. Predvolene sú povolené len vlastné zábery kapely a Internet Archive (Wikimedia = archive).
# Stock (Pixabay/Pexels = zdroj internet/stock) je VYPNUTÝ prepínačom zabery.stock: false v config.yaml; údaje ani kód sa nemažú.
# Po zapnutí (zabery.stock: true) sa stock použije len ak ho CLIP ohodnotil a nie sú v ňom ľudia (viď s_ludmi, stock_bez_ohodnotenia).
ZDROJE_ZAKLAD = ("vlastne", "archive", "library")
ZDROJE_STOCK = ("internet", "stock")


LEN_ARCHIV_ENV = "LAVIDE_LEN_ARCHIV"   # režim „len archív“ (tlačidlo v paneli): nastaví ho lavide.py pre celý beh


def len_archiv(cfg: dict) -> dict:
    """Režim skúšobných videí len zo záberov Internet Archive: bez Pixabay/Pexels a bez vlastných záberov,
    klipy z jedného filmu, letterbox 16:9 s čiernymi pásmi (bez orezu), rýchly strih ~1,2 až 1,7 s na dobe.
    Vráti kópiu configu; súbor config.yaml sa nemení. Sťahuje sa len to, čo už robí bežný beh (Internet Archive)."""
    zc = {**(cfg.get("zabery") or {}), "archiv": True, "stock": False, "stock_podiel": 0.0, "vlastne": False,
          "vlastne_podiel": 0.0, "kniznica": False, "kniznica_podiel": 0.0, "jeden_film": True}
    rc = dict(cfg.get("render") or {})
    rc["footage_mix"] = {"archive": 1.0}
    rc["letterbox"] = {**(rc.get("letterbox") or {}), "enabled": True}
    rychle = [st for st in rc.get("styles") or []
              if int(st.get("strih_klipy", 1) or 1) > 1 and 1.2 <= float(st.get("strih_s") or 1.4) <= 1.7]
    if rychle:
        rc["styles"] = rychle
    return {**cfg, "zabery": zc, "render": rc}


def stock_zapnuty(cfg: dict | None = None) -> bool:
    cfg = cfg if cfg is not None else _cfg()
    return bool((cfg.get("zabery") or {}).get("stock", False))


def vlastne_zapnute(cfg: dict | None = None) -> bool:
    """Prepína iba starý import dlhých vlastných videí; kurátorovaná footage/library/ je samostatný zdroj."""
    cfg = cfg if cfg is not None else _cfg()
    return bool((cfg.get("zabery") or {}).get("vlastne", True))


def kniznica_zapnuta(cfg: dict | None = None) -> bool:
    """Lokálna kurátorovaná knižnica je samostatný zdroj, oddelený od vlastných natočených videí."""
    cfg = cfg if cfg is not None else _cfg()
    return bool((cfg.get("zabery") or {}).get("kniznica", True))


def ziskavanie_zapnute(cfg: dict | None = None) -> bool:
    """Automatické získavanie záberov (Internet Archive, Commons, stock, CLIP, rezanie z footage/vstup).
    Od 2026-12-20 je v config.yaml vypnuté: zábery pripravuje používateľ ručne do footage/library/."""
    cfg = cfg if cfg is not None else _cfg()
    return bool((cfg.get("zabery") or {}).get("ziskavanie", True))


def archiv_zapnuty(cfg: dict | None = None) -> bool:
    """Či sa do videí smú brať aj skôr stiahnuté zábery z Internet Archive (zdroj 'archive')."""
    cfg = cfg if cfg is not None else _cfg()
    return bool((cfg.get("zabery") or {}).get("archiv", True))


ZISKAVANIE_PRIKAZY = {"import", "stiahni", "archive", "sync", "priprav"}
ZISKAVANIE_VYPNUTE = ("Automatické získavanie záberov je vypnuté (config.yaml: zabery.ziskavanie: false). "
                      "Daj hotové klipy do footage/library/<téma>/ a spusti: python zabery.py library-import")


def povolene_zdroje(cfg: dict | None = None) -> tuple[str, ...]:
    zdroje = ["archive"] if archiv_zapnuty(cfg) else []
    if vlastne_zapnute(cfg):
        zdroje.append("vlastne")
    if kniznica_zapnuta(cfg):
        zdroje.append("library")
    if stock_zapnuty(cfg):
        zdroje.extend(ZDROJE_STOCK)
    return tuple(zdroje)


def zdroj_sql(cfg: dict | None = None) -> str:
    zdroje = povolene_zdroje(cfg)
    if not zdroje:
        return "0"   # žiadny povolený zdroj: nič sa nevyberie
    return "zdroj IN (" + ",".join(f"'{x}'" for x in zdroje) + ")"


def _stock_ok(r) -> bool:
    """Zapnutý stock: len klipy, ktoré CLIP ohodnotil a nemajú ľudí ani tvár. Neohodnotený stock sa nepoužije."""
    if r["zdroj"] not in ZDROJE_STOCK:
        return True
    try:
        f = json.loads(r["ext_json"] or "")
    except ValueError:
        return False
    return float(f.get("ludia", 0)) + float(f.get("tvar", 0)) < STOCK_LUDIA_MAX


def schvalene_ano(con: sqlite3.Connection) -> set[str]:
    """Klipy s hlasom ÁNO alebo označené „Toto bolo dobré“ v karte Zamietnuté (malé písmená)."""
    out: set[str] = set()
    for q in ("SELECT lower(id) FROM klipy WHERE hlas=1", "SELECT lower(id) FROM rucne_povolene"):
        try:
            out |= {r[0] for r in con.execute(q)}
        except sqlite3.Error:
            pass
    return out


def all_clips(con: sqlite3.Connection, exclude: set[str] | None = None, aj_nezmerane: bool = False) -> list:
    try:   # klip, ktorý používateľ v karte „Zamietnuté“ označil ako dobrý, sa pustí do hlasovania (veto hlas=0 a nezmerané ostáva)
        povol = {r[0].lower() for r in con.execute("SELECT id FROM rucne_povolene")}
    except sqlite3.Error:
        povol = set()
    ano = schvalene_ano(con)   # klip s ÁNO: tvoje rozhodnutie platí, automatická kontrola kvality ho už nevyradí
    ex = {x.lower() for x in exclude or set()} | zamietnute(con) | (s_ludmi(con) - povol) | (vyradene_kvalitou(con) - povol - ano) | (set() if aj_nezmerane else nezmerane(con))  # ľudia/tvár (CLIP), kvalita: nikdy, aj v hlasovaní
    return [r for r in con.execute(f"SELECT * FROM klipy WHERE {zdroj_sql()}")
            if _stock_ok(r) and r["id"].lower() not in ex and Path(r["subor"]).stem.lower() not in ex and absf(r["subor"]).exists()]


def tema_klipu(r) -> str:
    """Téma klipu (noc, ulica, mesto, voda ...): archív ju má v poli hladanie („téma: dopyt“), stock sa odvodí zo slov
    hľadania a tagov podľa iarchiv.THEME_TAGS. '' = neznáma."""
    try:
        import iarchiv
        temy = iarchiv.THEME_TAGS
    except Exception:  # noqa: BLE001
        return ""
    h = (r["hladanie"] or "") if "hladanie" in r.keys() else ""
    t, _, _ = h.partition(":")
    if ":" in h and t.strip() in temy:
        return t.strip()
    text = f" {norm(h + ' ' + (r['tagy'] or ''))} "
    skore = {k: sum(f" {w} " in text for w in v) for k, v in temy.items()}
    k = max(skore, key=skore.get) if skore else ""
    return k if k and skore[k] > 0 else ""


def pomer(r) -> str:
    try:
        import zostrih
        return zostrih.pomer_skupina(int(r["sirka"] or 0), int(r["vyska"] or 0))
    except Exception:  # noqa: BLE001
        return "?"


SEM_VYNECHAJ = {"deti", "grafika", "alkohol", "tvar", "ludia"}   # príznaky obsahu, nie témy záberu
SEM_MIN = 0.5   # podobnosť obsahu (CLIP) záberu z iného filmu s prvým záberom videa


def semantika(r) -> dict[str, float]:
    """CLIP príznaky klipu (izba v noci, ulica v noci, mesto, voda, interiér ...) ako vektor; {} = klip ešte nehodnotený."""
    try:
        f = json.loads(r["ext_json"] or "")
    except (ValueError, TypeError, IndexError, KeyError):
        return {}
    return {k: float(v) for k, v in f.items() if k not in SEM_VYNECHAJ and isinstance(v, (int, float))}


def podobnost(a: dict[str, float], b: dict[str, float]) -> float | None:
    """Kosínusová podobnosť obsahu dvoch klipov 0-1; None = nedá sa posúdiť (chýba CLIP alebo samé nuly)."""
    ks = set(a) | set(b)
    na = math.sqrt(sum(a.get(k, 0) ** 2 for k in ks))
    nb = math.sqrt(sum(b.get(k, 0) ** 2 for k in ks))
    if not na or not nb:
        return None
    return sum(a.get(k, 0) * b.get(k, 0) for k in ks) / (na * nb)


def rovnaky_usek(a, b, rezerva: float = 0.5) -> bool:
    """Dva klipy s rovnakým obsahom: ten istý klip (aj variant), alebo z toho istého filmu s prekrývajúcim sa časom
    (napr. ten istý film stiahnutý znova a narezaný pod iným id). V jednom videu sa také nesmú stretnúť."""
    if skupina(a["id"].lower()) == skupina(b["id"].lower()):
        return True
    if not a["rodic"] or a["rodic"] != b["rodic"]:
        return False
    a0, b0 = float(a["od_s"] or 0), float(b["od_s"] or 0)
    a1, b1 = a0 + float(a["dlzka_s"] or 0), b0 + float(b["dlzka_s"] or 0)
    return a0 < b1 + rezerva and b0 < a1 + rezerva


def kompatibilne(ref, r, volnost: int = 0) -> bool:
    """Patria dva klipy do jedného videa? Rovnaký pomer strán (4:3 / 16:9 ...), rovnaký druh zdroja (archív s archívom,
    stock so stockom), rovnaká téma (klip bez témy len z toho istého filmu) a z iného filmu aj podobný obsah podľa CLIP
    (kancelária s kanceláriou, ulica s ulicou), aby video nepreskakovalo medzi nesúvisiacimi scénami."""
    # volnost (keď prísne pravidlá nedajú dosť záberov): 1 = pomer strán sa nekontroluje (zostrih aj tak vyreže
    # rovnaký formát) a iný film stačí s rovnakou témou; 2 = ktorýkoľvek klip rovnakého druhu zdroja (farbu dorovná zostrih)
    if (ref["zdroj"] in ZDROJE_STOCK) != (r["zdroj"] in ZDROJE_STOCK):
        return False
    if "library" in (ref["zdroj"], r["zdroj"]) and ref["zdroj"] != r["zdroj"]:
        return False  # kurátorovaná knižnica sa v jednom videu nemieša s iným zdrojom
    if volnost >= 2:
        return True
    if volnost < 1 and pomer(ref) != pomer(r):
        return False
    if ref["zdroj"] == r["zdroj"] == "library":
        # Pri ručne kurátorovaných klipoch sú rozhodujúce tagy z priečinkov, nie CLIP/Internet Archive témy.
        na = set(filter(None, (ref["niky"] or "").split(",")))
        nb = set(filter(None, (r["niky"] or "").split(",")))
        if na & nb:
            return True
        ma = set(filter(None, (ref["nalady"] or "").split(",")))
        mb = set(filter(None, (r["nalady"] or "").split(",")))
        if ma & mb:
            return True
        stop = {"clip", "video", "footage", "library", "stock", "zaber", "zabery"}
        ta = set(norm(ref["tagy"] or "").split()) - stop
        tb = set(norm(r["tagy"] or "").split()) - stop
        return bool(ta & tb)
    if ref["rodic"] and ref["rodic"] == r["rodic"]:
        return True
    t1, t2 = tema_klipu(ref), tema_klipu(r)
    if not t1 or t1 != t2:
        return False
    if volnost >= 1:
        return True
    pod = podobnost(semantika(ref), semantika(r))
    return pod is None or pod >= SEM_MIN


class Picker:
    """Výber záberov pre dávku videí.
    Hlas NIE = nikdy; kurátorovaná lokálna knižnica má predvolenú prioritu a v jednom videu sa nemieša s inými zdrojmi.
    Staré vlastné/externé zdroje zostávajú samostatne nastaviteľné. Neodhlasovaný lokálny klip je použiteľný hneď;
    nedávno použité zábery sú penalizované a ten istý klip sa v jednom zostrihu neopakuje, ak existuje alternatíva."""

    def __init__(self, con: sqlite3.Connection, seed: str = "", min_p: float = 0.0, exclude: set[str] | None = None,
                 today: dt.date | None = None, potvrdit: list[str] | None = None, vlastne_podiel: float = 1 / OWN_EVERY,
                 kapelove_niky: list[str] | None = None, zaloha_penalta: float = 0.8, stock_podiel: float = 0.2,
                 jeden_film: bool = True, film_prieskum: float = 0.15, kniznica_podiel: float = 1.0):
        self.con, self.rng, self.min_p = con, random.Random(seed), min_p
        self.jeden_film = jeden_film
        self.film_prieskum, self.prieskum = film_prieskum, False
        self.film_sk = filmy_skore(con)
        self.stock_podiel, self.stock_n, self.stock_flag = max(0.0, min(1.0, stock_podiel)), 0, False
        self.zaloha_penalta = zaloha_penalta
        self.volnost = 0   # uvoľnenie pravidla „k sebe patriace zábery“ (kompatibilne), nastavuje zostrih
        self.banned: set[str] = set()   # skupiny záberov, ktoré sa na aktuálnom účte nesmú opakovať
        self.kap_niky = set(KAPELOVE_NIKY if kapelove_niky is None else kapelove_niky)
        self.niche_now = ""
        self.share = max(0.0, min(1.0, vlastne_podiel))
        self.library_share = max(0.0, min(1.0, kniznica_podiel))
        pot = [x.lower() for x in potvrdit or []]
        rows = all_clips(con, exclude)
        self.model = Skore(con, rows)
        voted = any(r["hlas"] is not None for r in rows)
        self.clips = []
        for r in rows:
            p = self.model.p(r)
            if r["hlas"] == 0:
                continue
            if pot and r["hlas"] is None and r["zdroj"] == "vlastne" and any(x in (r["rodic"] or "").lower() for x in pot):
                continue  # zdroj čaká na ÁNO v rýchlom hlasovaní (zabery.potvrdit_zdroje), do videí až po ÁNO
            if voted and r["hlas"] is None and r["zdroj"] != "vlastne" and p < min_p:
                continue
            self.clips.append((r, p))
        since = ((today or dt.date.today()) - dt.timedelta(days=21)).isoformat()
        self.recent: dict[str, int] = {}
        for u in con.execute("SELECT klip, COUNT(*) c FROM pouzitia WHERE datum>=? GROUP BY klip", (since,)):
            self.recent[u["klip"]] = u["c"]
        self.recent_g: dict[str, int] = {}
        for k, c in self.recent.items():
            self.recent_g[skupina(k)] = self.recent_g.get(skupina(k), 0) + c
        self.batch_g: dict[str, int] = {}
        # Internet Archive je hlavný zdroj; Pixabay/Pexels (zdroj internet/stock) len ako záloha, keď archívnych klipov nestačí
        self.mame_archiv = any(r["zdroj"] == "archive" for r, _ in self.clips)
        self.batch: dict[str, int] = {}
        self.count = self.own = self.library_n = 0
        self.last_parent = None

    @staticmethod
    def _niches(r) -> set[str]:
        """Ručne nastavené niky platia samé, inak sa zjednotia s nikami zo snímok a z externého modelu."""
        return set(filter(None, (r["niky"] or "").split(","))) if r["rucne"] else all_niches(r)

    def _cost(self, r, p: float, niche: str, look: str = "") -> float:
        niky = self._niches(r)
        fit = 1.0 if niche and niche in niky else 0.4 if not niky else 0.0
        return (eff_stock(r) * 0.6 + (1 - p) * 0.6 - (0.5 if r["hlas"] == 1 else 0) - 0.6 * fit
                - (0.3 if look and vzhlad(r) == look else 0)
                + 0.25 * self.recent.get(r["id"], 0) + 1.5 * self.batch.get(r["id"], 0)
                + (self.zaloha_penalta if self.mame_archiv and r["zdroj"] in ("internet", "stock") else 0)
                + 0.4 * self.recent_g.get(skupina(r["id"]), 0) + 3.0 * self.batch_g.get(skupina(r["id"]), 0)
                + (0.4 if r["rodic"] and r["rodic"] == self.last_parent else 0) + self.rng.random() * 0.05
                - self._film_bonus(r))

    def _film_bonus(self, r) -> float:
        """Dobrý film (vysoký podiel ÁNO) sa uprednostní; v prieskumnom videu (film_prieskum) sa skóre ignoruje a ide sa
        radšej po filmoch s málo hlasmi, nech sa nové filmy občas vyskúšajú."""
        if not self._je_film(r):
            return 0.0
        p, n = film_p(self.film_sk, r["rodic"])
        if self.prieskum:
            return 0.8 if n < 3 else 0.0
        return 1.0 * (p - 0.5)

    def _avail(self, niche: str) -> list:
        return [c for c in self.clips if skupina(c[0]["id"]) not in self.banned and self._rovnaky_pomer(c[0])
                and (self.stock_flag or c[0]["zdroj"] not in ZDROJE_STOCK)
                and (kategoria(c[0]) != "kapelove" or niche in self.kap_niky)]

    zvisly: bool | None = None   # pomer strán aktuálneho videa (zvislý 9:16 vs vodorovný pás); nastaví pick_video

    def _rovnaky_pomer(self, r) -> bool:
        if self.zvisly is None or not r["sirka"] or not r["vyska"]:
            return True
        return (r["vyska"] > r["sirka"]) == self.zvisly

    def _take(self, r) -> None:
        self.batch[r["id"]] = self.batch.get(r["id"], 0) + 1
        g = skupina(r["id"])
        self.batch_g[g] = self.batch_g.get(g, 0) + 1
        self.last_parent = r["rodic"] or r["id"]

    @staticmethod
    def _je_film(r) -> bool:
        """Archív: klipy z jedného zdrojového filmu (rodic = ia:<id>). Stock: každý klip je vlastný zdroj, film nemá."""
        return r["zdroj"] == "archive" and bool(r["rodic"])

    def _filmy_s_dostatkom(self, niche: str, k: int) -> set[str]:
        n: dict[str, set[str]] = {}
        for r, _ in self._avail(niche):
            if self._je_film(r):
                n.setdefault(r["rodic"], set()).add(skupina(r["id"]))
        return {f for f, g in n.items() if len(g) >= k}

    def _dalsi_z_filmu(self, niche: str, rows: list, film: str, look: str):
        """Ďalší klip toho istého filmu. Keď film nemá dosť klipov, doplní z filmu s najpodobnejšou farbou (jas, sýtosť).
        Vráti (klip, film) alebo (None, film)."""
        used = {skupina(r["id"]) for r in rows}
        av = [c for c in self._avail(niche) if skupina(c[0]["id"]) not in used and self._je_film(c[0])
              and kompatibilne(rows[0], c[0], self.volnost)]
        same = [c for c in av if c[0]["rodic"] == film]
        if not same:
            ref = [r for r in rows if r["rodic"] == film and r["jas"] is not None]
            if ref:   # iný film len s podobným svetlom a sýtosťou (inak by video skákalo medzi rôznymi farbami)
                cj0 = sum(r["jas"] or 0 for r in ref) / len(ref); cs0 = sum(r["sytost"] or 0 for r in ref) / len(ref)
                av = [c for c in av if abs((c[0]["jas"] or 0) - cj0) <= 0.22 and abs((c[0]["sytost"] or 0) - cs0) <= 0.2]
            if not ref or not av:
                return None, film

            def prof(r):
                return ((r["jas"] or 0), (r["sytost"] or 0))
            cj = sum(prof(r)[0] for r in ref) / len(ref); cs = sum(prof(r)[1] for r in ref) / len(ref)
            fl: dict[str, list] = {}
            for c in av:
                fl.setdefault(c[0]["rodic"], []).append(prof(c[0]))
            film = min(fl, key=lambda f: (sum(x[0] for x in fl[f]) / len(fl[f]) - cj) ** 2
                       + (sum(x[1] for x in fl[f]) / len(fl[f]) - cs) ** 2)
            same = [c for c in av if c[0]["rodic"] == film]
        r, _p = min(same, key=lambda c: self._cost(c[0], c[1], niche, look))
        self._take(r)
        return r, film

    def _one(self, niche: str, force_own: bool, look: str = "", avoid: set[str] | None = None, force_stock: bool = False,
             filmy: set[str] | None = None, ref=None, force_library: bool = False):
        allc = self._avail(niche)
        if ref is not None:   # ďalší záber videa: len klip, ktorý k prvému patrí (pomer strán, zdroj, téma)
            allc = [c for c in allc if kompatibilne(ref, c[0], self.volnost) and skupina(c[0]["id"]) not in {skupina(a) for a in avoid or ()}]
        if not allc:
            return None
        if filmy:   # prvý klip: archív len z filmov, ktoré majú dosť klipov na celé video
            ok = [c for c in allc if not self._je_film(c[0]) or c[0]["rodic"] in filmy]
            allc = ok or allc
        stk = [c for c in allc if c[0]["zdroj"] in ZDROJE_STOCK]
        own = [c for c in allc if c[0]["zdroj"] == "vlastne"]
        own_fit = [c for c in own if niche in self._niches(c[0])] if niche else []
        library = [c for c in allc if c[0]["zdroj"] == "library"]
        library_fit = [c for c in library if niche in self._niches(c[0])] if niche else []
        if force_library and library:
            pool = library_fit or library
        elif force_stock and stk:
            pool = [c for c in stk if niche in self._niches(c[0])] or stk   # kvóta stocku (zabery.stock_podiel)
        elif own_fit and min(self.batch.get(c[0]["id"], 0) for c in own_fit) == 0:
            pool = own_fit                       # vlastný záber k nike = vždy prednosť, kým sa neopakuje
        elif force_own and own:
            pool = own_fit or own                # kvóta: každé 3. video vlastné
        else:
            fit = [c for c in allc if niche and niche in self._niches(c[0])]
            pool = allc if not fit else fit + [c for c in allc if not self._niches(c[0])]
        if avoid:  # v jednom videe ten istý záber (ani jeho variant) dvakrát len ak niet iného
            ag = {skupina(a) for a in avoid}
            pool = [c for c in pool if skupina(c[0]["id"]) not in ag] or [c for c in allc if skupina(c[0]["id"]) not in ag] or pool
        pool = [c for c in pool if c in allc] or allc
        r, p = min(pool, key=lambda c: self._cost(c[0], c[1], niche, look))
        self._take(r)
        return r

    def pick_video(self, niche: str = "", k: int = 1) -> list:
        """k záberov pre jedno video. Prvý určí typ a pomer strán, ďalšie majú kompatibilný zdroj a tému.
        Kvóta lokálnej knižnice sa ráta na celé videá, nie na jednotlivé prestrihy."""
        if not self.clips:
            return []
        self.zvisly = None
        need_own = self.own < int((self.count + 1) * self.share + 1e-9)
        need_library = self.library_n < int((self.count + 1) * self.library_share + 1e-9)
        has_library = any(c[0]["zdroj"] == "library" for c in self.clips)
        force_library = need_library and has_library
        # stock je len voliteľná kvóta; pri dostupnej knižnici má prednosť knižnica
        self.stock_flag = (self.stock_n < int((self.count + 1) * self.stock_podiel + 1e-9)
                           and not (need_own and any(c[0]["zdroj"] == "vlastne" for c in self.clips))
                           and not force_library)
        self.prieskum = self.rng.random() < self.film_prieskum
        filmy = None
        if self.jeden_film and k > 1:   # prvý záber z filmu s najviac klipmi (aspoň 6 alebo k), nech video drží jeden film
            filmy = self._filmy_s_dostatkom(niche, min(k, 6)) or self._filmy_s_dostatkom(niche, 3)
        first = self._one(niche, need_own, force_stock=self.stock_flag, filmy=filmy, force_library=force_library)
        if first is None and self.stock_flag:
            self.stock_flag = False
            first = self._one(niche, need_own, filmy=filmy, force_library=force_library)
        if first is None:
            return []
        self.zvisly = bool(first["vyska"] and first["sirka"] and first["vyska"] > first["sirka"])   # celé video z jedného pomeru strán
        self.stock_flag = first["zdroj"] in ZDROJE_STOCK
        rows = [first]
        film = first["rodic"] if self.jeden_film and self._je_film(first) else None
        for _ in range(k - 1):
            nxt = None
            if film:   # jeden film na video: jednotný vibe a farba
                nxt, film = self._dalsi_z_filmu(niche, rows, film, vzhlad(rows[0]))
            if nxt is None:
                nxt = self._one(niche, False, vzhlad(rows[0]), {r["id"] for r in rows}, ref=rows[0])
            if nxt is None:
                break
            rows.append(nxt)
        self.count += 1
        self.own += any(r["zdroj"] == "vlastne" for r in rows)
        self.library_n += any(r["zdroj"] == "library" for r in rows)
        self.stock_n += first["zdroj"] in ZDROJE_STOCK
        self.stock_flag = False
        return rows

    def pick(self, niche: str = ""):
        rows = self.pick_video(niche, 1)
        return rows[0] if rows else None


def jednotna_farba(f: Path, cielovy_jas: float = 100.0) -> str:
    """Rovnaká farebná úprava pre všetky klipy jedného videa: jas sa doťahuje k rovnakej hodnote (gamma podľa meraného
    jasu klipu), sýtosť sa stlmí a pridá sa rovnaký teplý odtieň, aby klipy z rôznych zdrojov vyzerali ako jedna sada."""
    try:
        import kamera
        jas = kamera.merania(f)[0]
    except Exception:  # noqa: BLE001  meranie nikdy nesmie zhodiť zostrih
        jas = cielovy_jas
    g = 1.0
    if 8 < jas < 240:
        g = max(0.75, min(1.8, math.log(jas / 255.0) / math.log(cielovy_jas / 255.0)))
    return f"eq=gamma={g:.3f}:saturation=0.7,colorbalance=rm=0.03:gm=0.0:bm=-0.04:rh=0.02:bh=-0.03,"


def montage(files: list[tuple[Path, float]], out: Path, W: int = 1080, H: int = 1920, fps: int = 30,
            vojst: bool = False) -> bool:
    """Spojí zábery (súbor, dĺžka) do jedného videa. Každý záber od začiatku, bez prechodov (tvrdý strih ako z mobilu).
    vojst=True (letterbox): zdroj sa vojde celý do W x H (zvislé zábery dostanú čierne pruhy po bokoch, bez orezu)
    a farba všetkých klipov sa zjednotí; inak sa zábery orežú na výplň (zvislé video)."""
    out.parent.mkdir(parents=True, exist_ok=True)
    cmd = ["ffmpeg", "-y", "-v", "error"]
    for f, d in files:
        cmd += ["-stream_loop", "-1", "-t", f"{d:.3f}", "-i", str(f)]
    fit = (f"scale={W}:{H}:force_original_aspect_ratio=decrease,pad={W}:{H}:(ow-iw)/2:(oh-ih)/2:black" if vojst
           else f"scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H}")
    chains = "".join(f"[{i}:v]{fit},{jednotna_farba(f) if vojst else ''}fps={fps},setsar=1,"
                     f"trim=duration={d:.3f},setpts=PTS-STARTPTS[v{i}];" for i, (f, d) in enumerate(files))
    cmd += ["-filter_complex", chains + "".join(f"[v{i}]" for i in range(len(files))) + f"concat=n={len(files)}:v=1:a=0[out]",
            "-map", "[out]", "-an", "-c:v", "libx264", "-crf", "18", "-preset", "veryfast", "-pix_fmt", "yuv420p", str(out)]
    return subprocess.run(cmd).returncode == 0 and out.exists()


def zvisly(r) -> bool:
    """Klip na výšku (výška > šírka)."""
    try:
        return int(r["vyska"] or 0) > int(r["sirka"] or 0) > 0
    except (TypeError, ValueError, IndexError, KeyError):
        return False


def nekvalitne_klipy(cfg: dict, con: sqlite3.Connection) -> set[str]:
    """ID klipov z katalógu (okrem vlastných), ktoré neprejdú kontrolou kvality kamery (kamera.kvalita_ok).
    Výsledok sa pamätá v output/.kvalita-klipov.json, takže sa každý klip meria len raz."""
    out: set[str] = set()
    try:
        import kamera
        nast = kamera.nastavenie(cfg)
        cf = Path(cfg.get("_dir", ROOT)) / "output" / ".kvalita-klipov.json"
        cache = kamera.nacitaj_cache(cf)
        n0 = len(cache)
        for r in con.execute("SELECT id, subor, sirka, vyska FROM klipy WHERE zdroj NOT IN ('vlastne','library')"):
            if zvisly(r):   # zvislé smú byť len lokálne/vlastné zábery (archív, Commons, Pixabay: len 16:9 alebo 4:3)
                out.add(r["id"].lower())
                continue
            f = absf(r["subor"])
            if f.exists() and not kamera.kvalita_ok(f, nast, cache=cache)[0]:
                out.add(r["id"].lower())
        if len(cache) != n0:
            kamera.uloz_cache(cf, cache)
        con.execute("CREATE TABLE IF NOT EXISTS kvalita_zmerane(id TEXT PRIMARY KEY)")
        con.execute("DELETE FROM kvalita_zmerane")
        con.execute("INSERT OR IGNORE INTO kvalita_zmerane SELECT lower(id) FROM klipy WHERE zdroj NOT IN ('vlastne','library')")
        con.execute("CREATE TABLE IF NOT EXISTS kvalita_vyradene(id TEXT PRIMARY KEY)")
        con.execute("DELETE FROM kvalita_vyradene")
        con.executemany("INSERT OR IGNORE INTO kvalita_vyradene VALUES(?)", [(i,) for i in out])
        con.commit()
    except Exception as e:  # noqa: BLE001  kontrola nesmie zhodiť render
        print(f"  ! kontrola kvality katalógu zlyhala ({e})")
    return out


def klipy_so_strihom(con: sqlite3.Connection, max_klipov: int = 400) -> set[str]:
    """Spätná kontrola automaticky získaných klipov: klip s prestrihom alebo bliknutím vnútri sa nepoužije.
    Lokálna knižnica sa preskakuje (je ručne kurátorovaná) a nie je predmetom drahého scene-scan.
    Každý ostatný klip sa meria raz, najviac max_klipov na volanie."""
    con.execute("CREATE TABLE IF NOT EXISTS strihy_zmerane(id TEXT PRIMARY KEY, n INTEGER)")
    done = {r[0] for r in con.execute("SELECT id FROM strihy_zmerane")}
    # Hotové klipy z lokálnej knižnice sú používateľom vybrané; neopakuj na nich drahý scene-scan pri každom renderi.
    todo = [r for r in con.execute("SELECT id, subor FROM klipy WHERE zdroj != 'library'") if r["id"].lower() not in done][:max_klipov]
    for r in todo:
        f = absf(r["subor"])
        if not f.exists():
            continue
        n = len([t for t in scene_strihy(f) if t > 0.15])   # prvý zásah na úplnom začiatku nie je strih vnútri klipu
        con.execute("INSERT OR REPLACE INTO strihy_zmerane VALUES(?,?)", (r["id"].lower(), n))
    con.commit()
    return {r[0] for r in con.execute("SELECT id FROM strihy_zmerane WHERE n > 0")}


def zmeraj_nove(con: sqlite3.Connection) -> int:
    """Premeria kvalitu (sýtosť, karty, dierky ...) všetkých klipov; zmeraný klip sa nemeria znova. Volá sa po každom sťahovaní."""
    return len(nekvalitne_klipy(_cfg(), con))


def nezmerane(con: sqlite3.Connection) -> set[str]:
    """Bezpečné zlyhanie: klip, ktorému ešte nikto nezmeral kvalitu alebo ho nehodnotil CLIP, sa nesmie dostať do hlasovania ani výberu.
    Platí, len keď sa meranie už raz spustilo (existuje tabuľka kvalita_zmerane), takže staré databázy a testy sa nemenia."""
    try:
        con.execute("SELECT 1 FROM kvalita_zmerane LIMIT 1")
    except sqlite3.Error:
        return set()
    out = {r[0].lower() for r in con.execute(
        "SELECT id FROM klipy WHERE zdroj NOT IN ('vlastne','library') AND lower(id) NOT IN (SELECT id FROM kvalita_zmerane)")}
    out |= {r[0].lower() for r in con.execute(
        "SELECT id FROM klipy WHERE zdroj NOT IN ('vlastne','library') AND (ext_json IS NULL OR ext_json = '')")}
    return out


def vyradene_kvalitou(con: sqlite3.Connection) -> set[str]:
    """Klipy, ktoré neprešli kontrolou kvality (čiernobiele, karty, dierky ...) pri poslednom meraní; nejdú ani do hlasovania."""
    out: set[str] = set()
    for tab in ("kvalita_vyradene", "obsah_vyradene"):   # obsah_vyradene: klipy z filmov s nevhodným obsahom (iarchiv.py spatne)
        try:
            out |= {r[0].lower() for r in con.execute(f"SELECT id FROM {tab}")}
        except sqlite3.Error:
            pass
    return out


def _lb_aktivne(cfg: dict) -> bool:
    try:
        import kamera
        return kamera.aktivne(cfg)
    except Exception:  # noqa: BLE001
        return False


def _audio_piesne(cfg: dict, song: str) -> Path | None:
    """Find the song audio using the same rules as the Beat Editor.

    Older code only recognized audio.wav/audio.mp3/...; the editor also supports
    files with descriptive names. Keep render-time beat detection consistent.
    """
    try:
        import beat_editor
    except ImportError:
        return None
    try:
        return beat_editor.audio_path(Path(cfg.get("_dir", ROOT)), cfg, song)
    except (beat_editor.BeatEditorError, OSError, ValueError):
        return None


def _song_meta_for_beats(cfg: dict, song: str) -> dict:
    """Načíta len rytmické polia song.yaml; bez závislosti na hlavnom render module."""
    d = Path(cfg.get("_dir", ROOT)) / ((cfg.get("paths") or {}).get("songs") or "songs") / song
    f = d / "song.yaml"
    if not f.is_file():
        return {}
    try:
        import yaml
        data = yaml.safe_load(f.read_text(encoding="utf-8-sig")) or {}
        return data if isinstance(data, dict) else {}
    except Exception as exc:  # noqa: BLE001
        print(f"  ! {song}: song.yaml sa nedá načítať pre beat grid ({exc}); použijem auto-detekciu")
        return {}


def _zostrih_variantu(cfg: dict, con: sqlite3.Connection, pk: "Picker", v: dict, niche: str, dur: float, base: Path,
                      build: bool, zostava: int = 1):
    """Zábery a zostrih pre jedno video so strihom do rytmu. Vráti (rows, dĺžky záberov, súbor zostrihu) alebo None.
    Postup: plán strihov na dobách hudby -> výber k sebe patriacich záberov (s rezervou) -> vyradenie záberov, ktoré
    farbou alebo jasom nesedia -> poradie podľa podobnosti -> zostrih -> kontrola strihov a čiernych snímok
    (zlý záber von, zostrih znova)."""
    import zostrih as ZS
    zn = ZS.nastavenie(cfg)
    vid = v.get("video_id", "?")
    zaber_s = float((v.get("style") or {}).get("strih_s") or zn["zaber_s"])
    beat_meta = _song_meta_for_beats(cfg, v.get("song", ""))
    beat_start = float(v.get("start", 0))
    doby = ZS.doby_hudby(_audio_piesne(cfg, v.get("song", "")), beat_start, dur, beat_meta) if build else None
    if build and doby:
        istota = f", istota {doby.istota:.2f}" if getattr(doby, "istota", None) is not None else ""
        print(f"  · {vid}: doby: {getattr(doby, 'zdroj', '?')}, {getattr(doby, 'bpm', None) or '?'} BPM{istota}, "
              f"{len(doby)} dôb v úryvku")
    elif build:
        print(f"  ! {vid}: doby sa nepodarilo zistiť, strihy budú mimo rytmu")
    rep: dict = {"doby": ({"zdroj": getattr(doby, "zdroj", ""), "bpm": getattr(doby, "bpm", None),
                           "istota": getattr(doby, "istota", None), "pocet": len(doby),
                           "doladenie_ms": getattr(doby, "doladenie_ms", 0.0)} if doby else {}),
                 "vyradene": []}
    plan = ZS.plan_strihov(dur, zaber_s, zn["prvy_s"], doby, zn["max_zaberov"])
    potreba = len(plan) + 2
    if zostava > 1:   # malý katalóg: každé video z dávky dostane svoj diel (zvyšok strihov dajú druhé výrezy klipov)
        volne = len({skupina(c[0]["id"]) for c in pk.clips if skupina(c[0]["id"]) not in pk.banned})
        potreba = max(zn["min_klipov"] + 1, min(potreba, volne // zostava))
    rows = []
    for vol in (0, 1, 2):   # málo k sebe patriacich záberov: najprv iný pomer strán a tá istá téma, potom celý archív
        pk.volnost = vol
        uniq, videne = [], set()
        for r in pk.pick_video(niche, potreba):   # rezerva na zábery, ktoré nesedia farbou alebo majú zlý strih
            if skupina(r["id"]) not in videne and not any(rovnaky_usek(r, u) for u in uniq):
                videne.add(skupina(r["id"]))
                uniq.append(r)
        if len(uniq) > len(rows):
            rows = uniq
        if len(rows) >= min(len(plan), potreba):
            break
    pk.volnost = 0
    rep["volnost"] = vol
    if vol and rows:
        print(f"  · {vid}: k sebe patriacich záberov bolo málo, doplnené {'z rovnakej témy' if vol == 1 else 'z celého archívu'}")
    if len(rows) < zn["min_klipov"]:
        print(f"  ! {vid}: len {len(rows)} použiteľných záberov v katalógu (treba {zn['min_klipov']}), video sa nevyrobí")
        return None
    if not build:   # bez zostrihu (výber náhrady): súbor ešte neexistuje, vyrobí sa až pri build=True
        return rows[:len(plan)], plan, base / "footage" / "katalog" / "montaze" / f"z-caka-{vid}.mp4"
    files = {r["id"]: absf(r["subor"]) for r in rows}
    dl = {r["id"]: ZS.dlzka(files[r["id"]]) for r in rows}
    rep["vyradene"] += [{"id": r["id"], "dovod": "klip kratší ako 1 s"} for r in rows if dl[r["id"]] < 1.0]
    rows = [r for r in rows if dl[r["id"]] >= 1.0]
    prof, od = {}, {}
    d_max = max(plan) + 0.4
    for r in rows:   # čisté okno v klipe: bez prelínačky a stmievačky (strih ich nevidí, vo videu sú dva obrazy cez seba)
        f, L = files[r["id"]], dl[r["id"]]
        d0 = min(L, d_max)
        for o in dict.fromkeys([ZS.okno(L, d0), 0.15, max(0.0, L - d0 - 0.1)]):
            if ZS.prelinacka(f, max(0.0, o - 0.2), min(L, d0 + 0.4)) == 0.0:
                od[r["id"]] = o
                break
        else:
            print(f"  · {vid}: záber {r['id']} má prelínačku, vynechaný")
            rep["vyradene"].append({"id": r["id"], "dovod": "prelínačka alebo stmievačka v použiteľnom úseku"})
            con.execute("CREATE TABLE IF NOT EXISTS strihy_zmerane(id TEXT PRIMARY KEY, n INTEGER)")
            con.execute("INSERT OR REPLACE INTO strihy_zmerane VALUES(?,?)", (r["id"].lower(), 2))
            continue
        p = ZS.profil(f, od[r["id"]], d0)
        if p:
            prof[r["id"]] = p
        else:
            rep["vyradene"].append({"id": r["id"], "dovod": "farbu záberu sa nepodarilo zmerať"})
    con.commit()
    rows = [r for r in rows if r["id"] in prof]
    otl, kept = {}, []
    for r in rows:   # rovnaký obraz pod iným id (ten istý film z dvoch zdrojov): v jednom videu len raz
        otl[r["id"]] = ZS.otlacok(files[r["id"]], od[r["id"]] + 0.5)
        if any(ZS.rovnaky_obraz(otl[r["id"]], otl[k["id"]]) for k in kept):
            print(f"  · {vid}: záber {r['id']} je rovnaký ako iný v tomto videu, vynechaný")
            rep["vyradene"].append({"id": r["id"], "dovod": "rovnaký obraz ako iný záber v tomto videu"})
            continue
        kept.append(r)
    rows = kept
    vyradene: list[str] = []
    if len(rows) >= 3:   # zábery, ktoré ani po dorovnaní nesedia k zvyšku (iná scéna, iné svetlo), von (jedno kolo voči mediánu)
        # cieľ farby podľa filmu prvého záberu (on určuje video); zmes rôznych filmov by dala cieľ, ku ktorému nesedí nik
        jadro = [r for r in rows if r["rodic"] and r["rodic"] == rows[0]["rodic"]]
        c = ZS.ciel([prof[r["id"]] for r in (jadro if len(jadro) >= 3 else rows)])
        vz = {r["id"]: ZS.vzdialenost(prof[r["id"]], c, zn["max_zisk"]) for r in rows}
        zle = [r for r in rows if vz[r["id"]][0] > zn["max_farba"] or vz[r["id"]][1] > zn["max_jas"]]
        # najviac tretina záberov von (tie najhoršie): kontrola dolaďuje, video nezhodí
        zle = sorted(zle, key=lambda r: -max(vz[r["id"]][0] / zn["max_farba"], vz[r["id"]][1] / zn["max_jas"]))[:max(0, min(len(rows) // 3, len(rows) - zn["min_klipov"] - 1))]
        vyradene += [r["id"] for r in zle]
        rep["vyradene"] += [{"id": r["id"], "dovod": f"nesedí farbou/jasom k zvyšku videa (farba {vz[r['id']][0]:.2f} "
                             f"> {zn['max_farba']} alebo jas {vz[r['id']][1]:.2f} > {zn['max_jas']})"} for r in zle]
        rows = [r for r in rows if r not in zle]
    if vyradene:
        print(f"  · {vid}: {len(vyradene)} záberov nesedí farbou/jasom k zvyšku videa, vynechané")
    koniec, od_povodne = {}, {}
    lb16 = _lb_aktivne(cfg)
    for pokus in range(3):
        if len(rows) < zn["min_zaberov"]:
            print(f"  ! {vid}: po kontrole ostalo {len(rows)} záberov (treba {zn['min_zaberov']}), video sa nevyrobí")
            return None
        if len(rows) < len(plan):   # menej záberov: rovnaký rytmus, dlhšie zábery
            plan = ZS.plan_strihov(dur, (dur - zn["prvy_s"]) / max(1, len(rows) - 1), zn["prvy_s"], doby, len(rows))
        use = rows[:len(plan)]
        poradie = ZS.zorad([prof[r["id"]] for r in use], 0, [r["rodic"] or r["id"] for r in use])   # prvý = háčik; filmy pokope
        use = [use[i] for i in poradie]
        for i in range(1, len(use)):   # dva výrezy toho istého klipu nie hneď po sebe
            if use[i]["id"].split("#")[0] == use[i - 1]["id"].split("#")[0]:
                j = next((j for j in range(i + 1, len(use)) if use[j]["id"].split("#")[0] != use[i - 1]["id"].split("#")[0]
                          and (j + 1 >= len(use) or use[j + 1]["id"].split("#")[0] != use[i]["id"].split("#")[0])), None)
                if j is not None:
                    use[i], use[j] = use[j], use[i]
        plan = plan[:len(use)]
        plan[-1] += 0.4   # chvost: render z neho nič neodreže náhodne (zostrih nie je o > 1 s dlhší než úryvok)
        c = ZS.ciel([prof[r["id"]] for r in use])
        zab = []
        volne = [koniec.get(r["id"], dl[r["id"]]) - od[r["id"]] - 0.05 for r in use]
        dd, dlh = [], 0.0
        for d, vo in zip(plan, volne):   # krátky klip: čo sa nezmestí, ide do ďalšieho záberu (zostrih nesmie byť kratší)
            x = min(d + dlh, vo)
            dlh = d + dlh - x
            dd.append(x)
        for i in range(len(dd) - 1, -1, -1):
            if dlh <= 1e-3:
                break
            x = min(dlh, volne[i] - dd[i])
            dd[i] += max(0.0, x)
            dlh -= max(0.0, x)
        if dlh > 0.05 and koniec:   # druhé výrezy sú na tento rytmus prikrátke: bez nich, klipy znova celé
            rows = [r for r in rows if "#" not in r["id"]]
            od.update(od_povodne)
            koniec.clear()
            plan = ZS.plan_strihov(dur, zaber_s, zn["prvy_s"], doby, zn["max_zaberov"])
            continue
        if dlh > 0.05:
            rows = [r for r in rows if dl[r["id"]] - od[r["id"]] >= max(plan)]   # príliš krátke klipy von a znova
            plan = ZS.plan_strihov(dur, zaber_s, zn["prvy_s"], doby, zn["max_zaberov"])
            continue
        plan = dd
        for r, d in zip(use, plan):
            zab.append((files[r["id"]], od[r["id"]], d, ZS.filter_farby(prof[r["id"]], c, zn["max_zisk"])))
        sw0, sh0 = (use[0]["sirka"] or 1920), (use[0]["vyska"] or 1080)
        W, H = (max(1080, min(2000, int(1080 * sw0 / sh0) // 2 * 2)), 1080) if lb16 else (1080, 1920)
        h = hashlib.sha1(("z3|" + "|".join(f"{z[0].stem}:{z[1]:.2f}:{z[2]:.3f}:{z[3]}" for z in zab)).encode()).hexdigest()[:10]
        clip = base / "footage" / "katalog" / "montaze" / f"z-{h}-{W}x{H}.mp4"
        if not clip.exists() and not ZS.montaz(zab, clip, W, H):
            print(f"  ! {vid}: zostrih zlyhal")
            return None
        zle = ZS.zle_zabery(clip, plan)
        if not zle:
            assert len({skupina(r["id"]) for r in use}) == len(use), "záber dvakrát v jednom videu"
            _uloz_report(vid, rep, use, plan, doby, files)
            return use, plan, clip
        for i, dovod in zle.items():   # klip so strihom/čiernou vnútri sa už nikdy nepoužije
            print(f"  · {vid}: záber {use[i]['id']} vyradený ({dovod})")
            rep["vyradene"].append({"id": use[i]["id"], "dovod": f"po zostrihu: {dovod}"})
            con.execute("CREATE TABLE IF NOT EXISTS strihy_zmerane(id TEXT PRIMARY KEY, n INTEGER)")
            con.execute("INSERT OR REPLACE INTO strihy_zmerane VALUES(?,?)", (use[i]["id"].split("#")[0].lower(), 1))
        con.commit()
        clip.unlink(missing_ok=True)
        bad = {use[i]["id"].split("#")[0] for i in zle}
        rows = [r for r in rows if r["id"].split("#")[0] not in bad]
        plan = ZS.plan_strihov(dur, zaber_s, zn["prvy_s"], doby, zn["max_zaberov"])
    print(f"  ! {vid}: zostrih neprešiel kontrolou strihov, video sa nevyrobí")
    return None


REPORT: dict[str, dict] = {}   # video_id -> podklady pre report_videa.py (vyplní _zostrih_variantu)
_VOLNOST = {0: "k sebe patriace zábery: rovnaký film / téma a pomer strán ako prvý záber",
            1: "doplnené z rovnakej témy (iný pomer strán), k sebe patriacich bolo málo",
            2: "doplnené z celého katalógu, k sebe patriacich bolo málo"}


def _uloz_report(vid: str, rep: dict, use: list, plan: list[float], doby, files: dict) -> None:
    try:
        import report_videa
        rep["strihy"] = report_videa.analyza_strihov(plan, list(doby) if doby else None, getattr(doby, "index0", None))
        preco = _VOLNOST.get(rep.get("volnost", 0), "")
        rep["zabery"] = [{"id": r["id"], "subor": Path(str(files.get(r["id"], r["subor"]))).name, "zdroj": r["zdroj"],
                          "niky": r["niky"] or "", "film": r["rodic"] or "", "dlzka_s": round(d, 3),
                          "preco": ("prvý záber (háčik): najlepšie skóre pre túto niku; " if i == 0 else "") + preco}
                         for i, (r, d) in enumerate(zip(use, plan))]
        REPORT[vid] = rep
    except Exception as e:  # noqa: BLE001  report nikdy nezhodí výber záberov
        print(f"  ! {vid}: podklady reportu sa nepodarilo pripraviť ({e})")


ZLOG_FIELDS = ["video_id", "datum", "nika", "strih", "zaber_typ", "pocet_zaberov", "zdroje", "klipy", "vlastny"]


def apply_to_variants(cfg: dict, variants: list[dict], record: bool = True, db: Path | None = None,
                      log_csv: Path | None = None, build: bool = True, uz_v_davke: list[dict] | None = None) -> list[dict]:
    """Vyberie zábery výhradne z už existujúceho katalógu a prípadne z nich zostaví montáže.

    Táto funkcia je súčasť renderovania a zámerne nikdy nesťahuje ani neimportuje assety.
    Získavanie záberov patrí do samostatných príkazov (library-import, import, priprav, archive, stiahni).
    Bez katalógu alebo bez použiteľných klipov vráti varianty bez zmeny.
    """
    base = Path(cfg.get("_dir", ROOT))
    dbp = db or (base / "footage" / "katalog" / "katalog.sqlite")
    if not variants:
        return variants
    if not dbp.exists():
        return variants   # bez katalógu nie sú žiadne hlasy
    con = connect(dbp)
    zc = cfg.get("zabery") or {}
    excl = set((cfg.get("render") or {}).get("exclude_clips") or [])
    excl |= s_ludmi(con, float(zc.get("ludia_max", LUDIA_MAX)))
    try:
        excl |= klipy_so_strihom(con)   # prestrih / bliknutie vnútri klipu: nikdy (vlastné ani archív)
    except Exception as e:  # noqa: BLE001  kontrola nesmie zhodiť render
        print(f"  ! kontrola strihov zlyhala ({e})")   # ľudia v zábere: nikdy (len ambientné zábery)
    if _lb_aktivne(cfg):   # letterbox potrebuje celý zdroj: klipy už orezané na 9:16 sa nepoužijú (vlastné zvislé idú s pruhmi)
        excl |= {r[0].lower() for r in con.execute("SELECT id FROM klipy WHERE vyska > sirka AND zdroj NOT IN ('vlastne','library')")}
        excl |= nekvalitne_klipy(cfg, con) - schvalene_ano(con)   # tá istá (jediná) kontrola kvality ako pri sťahovaní; ÁNO ju prebije

    def make_picker() -> Picker:
        return Picker(con, seed=variants[0].get("video_id", ""), exclude=excl, min_p=zc.get("min_p", 0.0),
                      potvrdit=zc.get("potvrdit_zdroje") or [], vlastne_podiel=float(zc.get("vlastne_podiel", 1 / OWN_EVERY)),
                      kapelove_niky=zc.get("kapelove_niky"), zaloha_penalta=float(zc.get("zaloha_penalta", 0.8)),
                      stock_podiel=float(zc.get("stock_podiel", 0.2)), jeden_film=bool(zc.get("jeden_film", True)),
                      film_prieskum=float(zc.get("film_prieskum", 0.15)),
                      kniznica_podiel=float(zc.get("kniznica_podiel", 1.0)))
    pk = make_picker()
    odstup = int(zc.get("ucet_znovu_po_dni", 0))   # 0 = ten istý kúsok na tom istom účte nikdy znova
    if not pk.clips:   # katalóg nemá nič použiteľné: ostanú pôvodné zábery, ale zamietnuté nikdy
        veto = zamietnute(con) | {x.lower() for x in excl}
        return [v for v in variants if Path(str(v.get("clip", ""))).stem.lower() not in veto]
    acct_used: dict[str, set[str]] = {}
    v_zostrihoch: set[str] = {skupina(k) for x in uz_v_davke or [] for k in str(x.get("klipy") or "").split(",") if k}
    strihy = [x for x in zc.get("strihy", list(STRIHY)) if x in STRIHY] or ["jeden"]
    out, seen, zlog = [], set(), []
    today = dt.date.today().isoformat()
    for i, v in enumerate(variants):
        niche = (v.get("caption_row") or {}).get("niche", "") or ""
        dur = max(0.5, float(v.get("end", 0)) - float(v.get("start", 0))) if "end" in v else 10.0
        strih = strihy[i % len(strihy)]
        plan = cut_plan(strih, dur)
        ucet = ucet_pre_niku(cfg, niche)
        if ucet not in acct_used:
            acct_used[ucet] = pouzite_na_ucte(con, cfg, ucet, odstup) if ucet else set()
        nk = int((v.get("style") or {}).get("strih_klipy", 1) or 1)
        # zostrih: záber z inej montáže tej istej dávky sa neopakuje ani na inom účte (dve takmer rovnaké videá = spam)
        pk.banned = acct_used[ucet] | (v_zostrihoch if nk > 1 else set())
        if nk > 1:   # zostrih do rytmu (zostrih.py): rýchle strihy, jedna téma, jeden pomer strán, jedna farba
            z = _zostrih_variantu(cfg, con, pk, v, niche, dur, base, build, zostava=len(variants) - i)
            if z is None:
                continue
            rows, plan, clip = z
            strih = "rytmus"
            v_zostrihoch |= {skupina(r["id"]) for r in rows}
            v = dict(v)
            if v.get("video_id") in REPORT:
                v["report"] = REPORT.pop(v["video_id"])
        else:
            rows = pk.pick_video(niche, len(plan))
            if not rows:
                print(f"  ! {v.get('video_id', '?')}: na účte {ucet or '-'} nie sú čerstvé zábery, video sa radšej nevyrobí")
                continue
            if len({r["id"] for r in rows}) < len(rows):   # málo záberov: radšej menej strihov ako opakovanie
                uniq = list({r["id"]: r for r in rows}.values())
                rows, plan, strih = uniq, cut_plan("dva" if len(uniq) == 2 else "jeden", dur), "dva" if len(uniq) == 2 else "jeden"
                rows = rows[:len(plan)]
            v = dict(v)
            files = [absf(r["subor"]) for r in rows]
            if len(rows) == 1:
                clip = files[0]
            else:
                h = hashlib.sha1("|".join(f"{r['id']}:{d:.2f}" for r, d in zip(rows, plan)).encode()).hexdigest()[:10]
                clip = base / "footage" / "katalog" / "montaze" / f"m-{h}.mp4"
                lb16 = _lb_aktivne(cfg)
                mw = 1920
                if lb16:   # každý film ostáva vo svojom pomere strán (4:3 ako 4:3, 16:9 ako 16:9), bez orezu a bez pruhov po bokoch
                    sw0, sh0 = rows[0]["sirka"] or 1920, rows[0]["vyska"] or 1080
                    mw = max(1080, min(2000, int(1080 * sw0 / sh0) // 2 * 2))
                    clip = clip.with_name(f"{clip.stem}-lb{mw}.mp4")
                if build and not clip.exists() and not montage(list(zip(files, [d + 0.4 for d in plan])), clip,
                                                               *((mw, 1080) if lb16 else ()), vojst=lb16):
                    clip, rows, strih = files[0], rows[:1], "jeden"
        typ = vzhlad(rows[0])
        v["clip"], v["zdroj"], v["klip_id"] = str(clip), rows[0]["zdroj"], rows[0]["id"]
        v["strih"], v["zaber_typ"], v["klipy"] = strih, typ, ",".join(r["id"] for r in rows)
        v["format"] = "|".join([rows[0]["zdroj"]] + v.get("format", "").split("|")[1:])
        credits = [f"{r['autor']} / {r['licencia']} / {r['url']}" for r in rows if r["kredit"]]
        if credits:
            v["kredit"] = "; ".join(credits)
        key = f"{v['song']}|{v['hook_id']}|{v['klipy']}|{strih}|{v['overlay']}|{v['style'].get('name')}"
        if nk > 1:   # zostrih: id podľa plánu videa, nie podľa záberov (výber náhrady bez zostrihu a s ním dá to isté id)
            key = f"{v['song']}|{v['hook_id']}|zostrih|{v.get('video_id', '')}|{v['overlay']}|{v['style'].get('name')}"
        v["video_id"] = f"{v['song']}-{v['hook_id']}-{hashlib.sha1(key.encode()).hexdigest()[:6]}"
        if v["video_id"] in seen:
            continue
        seen.add(v["video_id"])
        out.append(v)
        if ucet:
            acct_used[ucet] = acct_used[ucet] | {skupina(r["id"]) for r in rows}
        if record:
            for r in rows:
                con.execute("INSERT INTO pouzitia VALUES(?,?,?,?)", (r["id"], v["video_id"], niche, today))
            zlog.append({"video_id": v["video_id"], "datum": today, "nika": niche, "strih": strih, "zaber_typ": typ,
                         "pocet_zaberov": len(rows), "zdroje": ",".join(sorted({r["zdroj"] for r in rows})),
                         "klipy": v["klipy"], "vlastny": int(any(r["zdroj"] == "vlastne" for r in rows))})
    con.commit()
    if zlog:
        f = log_csv or (base / "strategy" / "zabery-log.csv")
        f.parent.mkdir(parents=True, exist_ok=True)
        new = not f.exists()
        with open(f, "a", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=ZLOG_FIELDS)
            if new:
                w.writeheader()
            w.writerows(zlog)
    own = sum(bool(v.get("klipy")) and any(c.startswith("vl-") for c in v["klipy"].split(",")) for v in out)
    mix = {}
    for v in out:
        mix[v.get("strih", "?")] = mix.get(v.get("strih", "?"), 0) + 1
    print(f"  katalóg záberov: {len(out)} videí, {own} s vlastným záberom, strihy {mix}")
    return out


# --------------------------------------------------------------------------- hlasovanie (lokálna stránka)


def queue(con: sqlite3.Connection, limit: int = 30) -> list[dict]:
    """Front na hlasovanie: najprv sľubné (vysoké P), každé 4. najneistejšie (model sa z neho naučí najviac)."""
    rows = all_clips(con)
    fs = filmy_skore(con)
    m = Model().fit(rows)
    todo = [(r, m.p(r)) for r in rows if r["hlas"] is None]
    best = sorted(todo, key=lambda c: -c[1])
    unsure = sorted(todo, key=lambda c: abs(c[1] - 0.5))
    out, used = [], set()
    bi = ui = 0
    while len(out) < min(limit, len(todo)):
        src, idx = (unsure, ui) if len(out) % 4 == 3 else (best, bi)
        while idx < len(src) and src[idx][0]["id"] in used:
            idx += 1
        if idx >= len(src):
            src, idx = (best, bi) if src is unsure else (unsure, ui)
            while idx < len(src) and src[idx][0]["id"] in used:
                idx += 1
            if idx >= len(src):
                break
        r, p = src[idx]
        used.add(r["id"])
        if src is unsure:
            ui = idx + 1
        else:
            bi = idx + 1
        out.append({"id": r["id"], "zdroj": r["zdroj"], "poskytovatel": r["poskytovatel"], "hladanie": r["hladanie"],
                    "niky": r["niky"], "nalady": r["nalady"], "p": p, "stock": r["stock_skore"], "dlzka": r["dlzka_s"],
                    "licencia": r["licencia"], "autor": r["autor"], "url": r["url"],
                    "film": r["rodic"] if r["zdroj"] == "archive" else "",
                    "film_skore": round(film_p(fs, r["rodic"])[0], 2) if r["zdroj"] == "archive" and r["rodic"] else None,
                    "film_hlasov": film_p(fs, r["rodic"])[1] if r["zdroj"] == "archive" and r["rodic"] else 0})
    return out


def _filmy_csv() -> Path:
    return ROOT / "strategy" / "filmy_skore.csv"


def filmy_skore(con: sqlite3.Connection) -> dict[str, tuple[int, int]]:
    """Zdrojový film (rodic) -> (áno, nie) zo všetkých hlasov. Ukladá sa v tabuľke filmy a v strategy/filmy_skore.csv,
    takže skóre prežije aj nový katalóg (pri prázdnej tabuľke sa načíta z CSV)."""
    rows = {r[0]: (r[1], r[2]) for r in con.execute("SELECT rodic, ano, nie FROM filmy")}
    if not rows and _filmy_csv().exists():
        try:
            for r in csv.DictReader(_filmy_csv().open(encoding="utf-8")):
                con.execute("INSERT OR REPLACE INTO filmy VALUES(?,?,?)", (r["rodic"], int(r["ano"]), int(r["nie"])))
                rows[r["rodic"]] = (int(r["ano"]), int(r["nie"]))
            con.commit()
        except (OSError, KeyError, ValueError):
            pass
    return rows


def film_p(sk: dict[str, tuple[int, int]], rodic: str | None) -> tuple[float, int]:
    """(podiel ÁNO s priorom, počet hlasov) filmu; nový film = (0.5, 0)."""
    a, n = sk.get(rodic or "", (0, 0))
    return (a + 1) / (a + n + 2), a + n


def _film_hlas(con: sqlite3.Connection, cid: str, stary: int | None, novy: int | None) -> None:
    r = con.execute("SELECT rodic, zdroj FROM klipy WHERE id=?", (cid,)).fetchone()
    if not r or r["zdroj"] != "archive" or not r["rodic"] or stary == novy:
        return
    filmy_skore(con)
    con.execute("INSERT OR IGNORE INTO filmy(rodic) VALUES(?)", (r["rodic"],))
    for h, d in ((stary, -1), (novy, 1)):
        if h in (0, 1):
            col = "ano" if h == 1 else "nie"
            con.execute(f"UPDATE filmy SET {col}=MAX(0, {col}+?) WHERE rodic=?", (d, r["rodic"]))
    try:
        _filmy_csv().parent.mkdir(parents=True, exist_ok=True)
        with _filmy_csv().open("w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh); w.writerow(["rodic", "ano", "nie"])
            for row in con.execute("SELECT rodic, ano, nie FROM filmy ORDER BY rodic"):
                w.writerow(list(row))
    except OSError:
        pass


def vote(con: sqlite3.Connection, cid: str, h: int | None, niky: list[str] | None = None, ms: int | None = None,
         p: float | None = None, skip: bool = False) -> None:
    """Uloží hlas (1 = áno, 0 = nie, None = späť). skip = len záznam v logu (klip ostáva neodhlasovaný, hlas -2).
    Krátky zápis: pri zamknutej databáze počká a skúsi znova."""
    fronta.s_opakovanim(lambda: _vote(con, cid, h, niky, ms, p, skip), con)


def _vote(con: sqlite3.Connection, cid: str, h: int | None, niky: list[str] | None, ms: int | None,
          p: float | None, skip: bool) -> None:
    now = dt.datetime.now().isoformat(timespec="seconds")
    if not skip:
        old = con.execute("SELECT hlas FROM klipy WHERE id=?", (cid,)).fetchone()
        _film_hlas(con, cid, old["hlas"] if old else None, h)
        con.execute("UPDATE klipy SET hlas=?, hlas_cas=? WHERE id=?", (h, now if h is not None else None, cid))
        if niky is not None:
            con.execute("UPDATE klipy SET niky=?, rucne=1 WHERE id=?", (",".join(niky), cid))
    r = con.execute("SELECT * FROM klipy WHERE id=?", (cid,)).fetchone()
    pr = json.dumps({k: round(v, 4) for k, v in features(r).items()}, ensure_ascii=False) if r else None
    cols = list(LOG_COLS)
    con.execute(f"INSERT INTO hlasy_log(klip, hlas, cas, ms, p_model, priznaky, {', '.join(cols)}) VALUES(?,?,?,?,?,?{',?' * len(cols)})",
                (cid, -2 if skip else (-1 if h is None else h), now, ms, p, pr, *([r[c] for c in cols] if r else [None] * len(cols))))
    con.commit()


def export_hlasy(con: sqlite3.Connection, out: Path | None = None) -> Path:
    """Posledný platný hlas každého klipu + príznaky v čase hlasu -> CSV (stĺpce: klip, hlas, cas, ms, p_model, priznaky ako JSON).
    Z tohto súboru sa dá neskôr natrénovať jednoduchý klasifikátor dobrých záberov (zatiaľ len príprava)."""
    import csv
    out = out or (KAT / "hlasy_export.csv")
    out.parent.mkdir(parents=True, exist_ok=True)
    last: dict[str, sqlite3.Row] = {}
    for r in con.execute("SELECT rowid, * FROM hlasy_log ORDER BY rowid"):
        if r["hlas"] in (0, 1):
            last[r["klip"]] = r
        elif r["hlas"] == -1:   # späť zruší predošlý hlas
            last.pop(r["klip"], None)
    with open(out, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["klip", "hlas", "cas", "ms", "p_model", "priznaky"])
        for r in last.values():
            w.writerow([r["klip"], r["hlas"], r["cas"], r["ms"], r["p_model"], r["priznaky"] or ""])
    return out


def model_stats(con: sqlite3.Connection) -> dict:
    """Pre panel: úspešnosť podľa hľadania a zdroja (hlasy + TikTok), rýchlosť sťahovania, stav modelu."""
    perf = perf_labels(con)
    rows = all_clips(con)
    sk = Skore(con, rows, perf)
    qs = query_score(con, perf)
    dotazy = sorted(({"hladanie": q, "ano": d["ano"], "nie": d["nie"], "tt_ok": round(d["tt_ok"], 1),
                      "tt_zle": round(d["tt_zle"], 1), "podiel": round(d["a"] / (d["a"] + d["b"]), 2), "zrezane": d["zrezane"]}
                     for q, d in qs.items()), key=lambda x: -x["podiel"])
    zdroje = []
    for r in con.execute("SELECT COALESCE(NULLIF(poskytovatel,''), zdroj) z, SUM(hlas=1) a, SUM(hlas=0) n, COUNT(*) c "
                         "FROM klipy GROUP BY z ORDER BY c DESC"):
        a, n = r["a"] or 0, r["n"] or 0
        zdroje.append({"zdroj": r["z"], "ano": a, "nie": n, "spolu": r["c"], "podiel": round(a / (a + n), 2) if a + n else None})
    st = con.execute("SELECT COUNT(*) c, SUM(stav='ok') ok, SUM(stav='preskocene') skip, SUM(bajty) b, SUM(sekundy) s "
                     "FROM stahovania WHERE cas >= ?", ((dt.datetime.now() - dt.timedelta(days=30)).isoformat(),)).fetchone()
    ok, sec, b = st["ok"] or 0, st["s"] or 0.0, st["b"] or 0
    return {"hlasov": sk.n, "zmeranych_klipov": sk.n_perf, "vaha_tiktok": round(sk.a, 2), "dotazy": dotazy[:40],
            "zdroje": zdroje, "stahovanie": {"stiahnute": ok, "preskocene": st["skip"] or 0,
                                              "mb_s": round(b / 1e6 / sec, 2) if sec else None,
                                              "s_na_klip": round(sec / ok, 1) if ok else None,
                                              "predfilter": sk.n >= PREDFILTER_MIN_HLASOV}}


def schvalene(con: sqlite3.Connection, zdroj: str = "", nika: str = "", limit: int = 300) -> dict:
    """Prehľad schválených záberov (hlas ÁNO) pre panel: zoznam s filtrom podľa zdroja a niky + počty podľa zdroja
    (ÁNO / NIE / čaká), aby bolo vidieť, odkiaľ zábery v hlasovaní pochádzajú."""
    rows = [r for r in con.execute(f"SELECT * FROM klipy WHERE hlas=1 AND {zdroj_sql()} ORDER BY hlas_cas DESC")]
    druh = lambda r: r["zdroj"] if r["zdroj"] in ("vlastne", "archive", "library") else "stock"  # noqa: E731
    out = [{"id": r["id"], "druh": druh(r), "zdroj": r["zdroj"], "poskytovatel": r["poskytovatel"] or "",
            "niky": sorted(all_niches(r)), "film": r["rodic"] or "", "cas": r["hlas_cas"] or "",
            "rozmer": f"{r['sirka']}x{r['vyska']}"} for r in rows]
    if zdroj:
        out = [x for x in out if x["druh"] == zdroj]
    if nika:
        out = [x for x in out if nika in x["niky"]]
    pocty: dict[str, dict] = {}
    for r in con.execute(f"SELECT zdroj, COALESCE(NULLIF(poskytovatel,''), zdroj) p, SUM(hlas=1) a, SUM(hlas=0) n, "
                         f"SUM(hlas IS NULL) c FROM klipy WHERE {zdroj_sql()} GROUP BY zdroj, p ORDER BY zdroj, p"):
        pocty[f"{r['zdroj']}/{r['p']}"] = {"ano": r["a"] or 0, "nie": r["n"] or 0, "caka": r["c"] or 0}
    niky = sorted({n for x in out for n in x["niky"]})
    return {"klipy": out[:limit], "spolu": len(out), "pocty": pocty, "niky": niky}


def counts(con: sqlite3.Connection) -> dict:
    r = con.execute("SELECT COUNT(*) n, SUM(hlas=1) a, SUM(hlas=0) nie, SUM(hlas IS NULL) z, "
                    "SUM(zdroj='vlastne') v, SUM(zdroj='library') l FROM klipy "
                    f"WHERE {zdroj_sql()}").fetchone()
    # „zostáva“ = len to, čo sa naozaj ukáže v hlasovaní (bez klipov vyradených filtrom kvality, farby, ľudí a obsahu)
    try:
        zostava = sum(1 for c in all_clips(con) if c["hlas"] is None)
    except sqlite3.Error:
        zostava = r["z"] or 0
    return {"spolu": r["n"] or 0, "ano": r["a"] or 0, "nie": r["nie"] or 0, "zostava": zostava,
            "vlastne": r["v"] or 0, "kniznica": r["l"] or 0}


PAGE = """<!doctype html><html lang="sk"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>LaVide – kontrola záberov</title><style>
:root{color-scheme:dark;--bg:#111417;--panel:#1c2025;--line:#303740;--muted:#9ba6b3;--text:#eef3f8;--blue:#2980b9;--green:#27ae60;--red:#c0392b}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--text);font:14px/1.45 Inter,system-ui,Segoe UI,sans-serif}
button,input{font:inherit}button{border:1px solid var(--line);border-radius:9px;padding:9px 13px;background:#222a34;color:var(--text);cursor:pointer}button:hover{border-color:#6b88a5;background:#2a3542}button:focus-visible,input:focus-visible{outline:2px solid #78bdf1;outline-offset:2px}
#workspace{min-height:100vh;width:100%;max-width:1600px;margin:0 auto;display:flex;flex-direction:column}
.topbar{display:flex;align-items:center;gap:12px;padding:13px 18px;border-bottom:1px solid var(--line);background:#12161c;min-height:62px}
.brand{min-width:190px}.brand strong{display:block;font-size:16px;letter-spacing:-.02em}.brand small{display:block;color:var(--muted);font-size:11px}
#cnt{font-weight:700;font-size:13px}.top-spacer{flex:1}.top-actions{display:flex;align-items:center;gap:7px;flex-wrap:wrap}.top-actions button{font-size:12px}
#layout{display:grid;grid-template-columns:minmax(0,1.45fr) minmax(330px,.75fr);gap:14px;padding:14px;align-items:stretch;flex:1;min-height:0}
.panel{background:var(--panel);border:1px solid var(--line);border-radius:13px;min-width:0;overflow:hidden}
#review-panel{display:flex;flex-direction:column;padding:13px;gap:10px;min-height:0}
.media-head{display:flex;align-items:flex-start;justify-content:space-between;gap:10px}.media-meta{min-width:0}.source-badge{display:inline-flex;align-items:center;border-radius:20px;padding:4px 9px;font-weight:750;font-size:11px;background:#33475d;margin-bottom:5px}.media-info{color:var(--muted);font-size:11px;line-height:1.45;overflow-wrap:anywhere;max-width:920px}
#wrap{position:relative;width:100%;height:min(66vh,760px);min-height:210px;display:grid;place-items:center;background:#080a0d;border:1px solid #252b34;border-radius:11px;overflow:hidden;transition:box-shadow .12s}
#v{display:block;width:auto;height:auto;max-width:100%;max-height:100%;object-fit:contain;background:#000;border-radius:5px}
#wrap.fy{box-shadow:inset 0 0 0 5px #25834d}#wrap.fn{box-shadow:inset 0 0 0 5px #a83c3c}#wrap.fs{box-shadow:inset 0 0 0 5px #718096}
.media-controls{display:flex;align-items:center;gap:8px;flex-wrap:wrap}.media-controls button{font-size:12px}.media-controls .hint{color:var(--muted);font-size:11px;margin-left:auto}
#decision-panel{padding:16px;display:flex;flex-direction:column;gap:12px}.decision-heading h1{font-size:19px;margin:0 0 3px}.decision-heading p{color:var(--muted);font-size:12px;margin:0}.decision-actions{display:grid;grid-template-columns:1fr 1fr;gap:8px}.decision-actions button{min-height:48px;font-size:14px;font-weight:750}.decision-actions #yes{background:#1b5838;border-color:#2a8350}.decision-actions #no{background:#642828;border-color:#a34343}.decision-actions #skip{grid-column:1/-1;background:#202733}
#undo{background:#34302a}.tag-head{display:flex;justify-content:space-between;align-items:center;gap:8px}.tag-head b{font-size:13px}.tag-head small{color:var(--muted);font-size:11px}#tagcount{color:#8fc7f5;font-weight:700;font-size:11px}
#tagsearch{width:100%;padding:9px 10px;border:1px solid var(--line);border-radius:8px;background:#0d1116;color:var(--text)}
.group-tabs{display:flex;gap:6px;flex-wrap:wrap}.group-tabs button{font-size:11px;padding:6px 9px}.group-tabs button.active{background:#1b3d58;border-color:#4c85b5}
#chips{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:6px;max-height:270px;overflow:auto;padding-right:3px}.chip{display:flex;align-items:center;gap:7px;text-align:left;min-width:0;padding:8px 9px;font-size:12px;background:#202630;border:1px solid #343d49}.chip kbd{font-size:10px;min-width:17px;text-align:center;padding:1px 3px;border-radius:4px;background:#0e141b;color:#aab8c7}.chip.on{background:#173b5b;border-color:#64a7d8;color:#fff}.chip .label{min-width:0}.tag-help{color:var(--muted);font-size:11px;line-height:1.5}.key-help{margin:0 14px 14px;color:var(--muted);font-size:11px}.key-help summary{cursor:pointer;padding:9px 0}.key-help div{padding:0 0 8px;line-height:1.8}
#done{display:none;margin:14px;padding:26px;text-align:center;background:var(--panel);border:1px solid var(--line);border-radius:13px}#done h2{margin:0 0 6px}#done p{color:var(--muted)}#najdi{background:#215d8b;border-color:#3a83b9}
#workspace:fullscreen{width:100vw;height:100dvh;max-width:none;background:var(--bg)}#workspace:fullscreen #layout{height:calc(100dvh - 72px);min-height:0}#workspace:fullscreen #wrap{height:100%;min-height:0}
@media(max-width:980px){#layout{grid-template-columns:minmax(0,1fr) minmax(300px,.8fr)}#chips{grid-template-columns:1fr 1fr}}
@media(max-width:760px){.topbar{padding:10px;flex-wrap:wrap}.brand{min-width:0;flex:1}.top-actions{width:100%;justify-content:flex-end}.top-spacer{display:none}#layout{grid-template-columns:1fr;padding:9px;gap:9px}#review-panel{padding:9px}#wrap{height:min(55vh,620px);min-height:180px}#decision-panel{padding:12px}#chips{max-height:220px}#workspace:fullscreen #layout{display:flex;flex-direction:column;height:calc(100dvh - 100px)}#workspace:fullscreen #review-panel{flex:1;min-height:0}#workspace:fullscreen #wrap{flex:1;height:auto}#workspace:fullscreen #decision-panel{flex:0 0 auto;max-height:42vh;overflow:auto}}
</style></head><body>
<div id="workspace">
<header class="topbar"><div class="brand"><strong>LaVide · Kontrola záberov</strong><small>Lokálna knižnica · hlasovanie a tematické štítky</small></div><div id="cnt">Načítavam…</div><div class="top-spacer"></div><div class="top-actions"><button id="audio" type="button" onclick="toggleMute()" aria-pressed="true">Zvuk vypnutý</button><button id="fullscreen" type="button" onclick="toggleFullscreen()">⛶ Celá obrazovka</button></div></header>
<div id="layout">
<section id="review-panel" class="panel">
 <div class="media-head"><div class="media-meta"><div id="zdrojb" class="source-badge">Zdroj klipu</div><div id="info" class="media-info"></div></div><div id="progress" class="media-info"></div></div>
 <div id="wrap"><video id="v" autoplay muted loop playsinline controls preload="metadata"></video></div>
 <div class="media-controls"><button type="button" id="playpause" onclick="togglePlayback()">⏸ Pauza</button><button type="button" onclick="restartClip()">↺ Od začiatku</button><button type="button" id="audio-inline" onclick="toggleMute()" aria-pressed="true">Zvuk vypnutý</button><span class="hint">Nastavenie zvuku platí pre všetky ďalšie klipy aj ďalšie otvorenia hlasovania.</span></div>
</section>
<aside id="decision-panel" class="panel">
 <div class="decision-heading"><h1>Je tento záber použiteľný?</h1><p>Hodnoť obsah a náladu klipu, nie iba technickú kvalitu. Ak si nie si istý, preskoč ho.</p></div>
 <div class="decision-actions"><button id="no" type="button">✕ NIE · nevhodný</button><button id="yes" type="button">✓ ÁNO · použiť</button><button id="undo" type="button">↶ Vrátiť posledné rozhodnutie</button><button id="skip" type="button">Preskočiť bez hlasu · S</button></div>
 <div class="tag-head"><b>Tematické štítky</b><span id="tagcount">0 vybraných</span></div>
 <p class="tag-help">Vyber iba témy, ktoré záber naozaj vystihujú. Štítky pomáhajú autocutu nájsť vhodné zábery; ÁNO/NIE hodnotí celkovú použiteľnosť.</p>
 <input id="tagsearch" type="search" placeholder="Filtrovať štítky…" autocomplete="off" aria-label="Filtrovať tematické štítky">
 <div class="group-tabs"><button type="button" class="active" data-group="all">Všetky</button><button type="button" data-group="life">Každodennosť</button><button type="button" data-group="mood">Nálada</button><button type="button" data-group="music">Hudba</button></div>
 <div id="chips" aria-label="Tematické štítky"></div>
 <div class="tag-help">Klávesy: D = ÁNO · A = NIE · S = preskočiť · W = späť · 1–9 / 0 = štítky.</div>
</aside>
</div>
<details class="key-help"><summary>Všetky klávesové skratky a pravidlá hlasovania</summary><div><b>D / →</b> ÁNO · <b>A / ←</b> NIE · <b>S</b> preskočiť bez uloženia hlasu · <b>W / U</b> vrátiť rozhodnutie · <b>Q</b> od začiatku · <b>E / medzerník</b> pauza · <b>M</b> zvuk zapnúť/vypnúť · <b>F</b> celá obrazovka · <b>1–9, 0</b> tematické štítky · <b>Esc</b> ukončí fullscreen. Klip sa predvolene prehráva potichu; zvuk sa zapne iba po vedomom stlačení tlačidla.</div></details>
<div id="done"><h2>Všetky dostupné zábery sú skontrolované</h2><p id="dmsg">Zatiaľ nič na hlasovanie.</p><div style="display:flex;justify-content:center;gap:8px;flex-wrap:wrap"><button id="reload" type="button">Znova načítať čakajúce zábery</button><button id="najdi" type="button">Importovať / obnoviť lokálnu knižnicu</button></div><p class="tag-help">Preskočené klipy ostávajú bez hlasu a zobrazia sa pri ďalšom načítaní. Import iba zaeviduje hotové klipy z footage/library; nič nesťahuje, nestrihá ani neprekóduje.</p></div>
</div>
<script>
const NIKY=__NIKY__;
const LABELS=__NIKY_LABELS__;
const GROUPS={introvert:'life',rano_po:'life',piatok_vecer:'life',situationship:'life',red_flags:'life',skuskove:'life',zly_den:'mood',silvester:'mood',muzikanti:'music',sk_cz_hudba:'music'};
let q=[],cur=null,hist=[],sel=new Set(),t0=0,done=0,skipped=0,failedMedia=0,activeGroup='all';
const AUDIO_PREF_KEY='lavide.review.audio-enabled.v1';
const LEGACY_AUDIO_PREF_KEY='lavide.footage-review.muted.v1';
let audioMuted=true;
try{const shared=localStorage.getItem(AUDIO_PREF_KEY);audioMuted=shared!==null?shared!=='true':localStorage.getItem(LEGACY_AUDIO_PREF_KEY)!=='false'}catch(e){}
const $=id=>document.getElementById(id);
function renderChips(){const term=$('tagsearch').value.trim().toLocaleLowerCase('sk');const items=NIKY.filter(n=>(activeGroup==='all'||GROUPS[n]===activeGroup)&&(!term||n.toLocaleLowerCase('sk').includes(term)||(LABELS[n]||'').toLocaleLowerCase('sk').includes(term)));
 $('chips').innerHTML=items.map(n=>{const i=NIKY.indexOf(n),key=i===9?'0':String(i+1);return `<button type="button" class="chip ${sel.has(n)?'on':''}" data-n="${n}" aria-pressed="${sel.has(n)}" onclick="toggleTag('${n}')"><kbd>${key}</kbd><span class="label">${LABELS[n]||n}</span></button>`}).join('')||'<p class="tag-help">Nenašli sa žiadne štítky.</p>';
 $('tagcount').textContent=sel.size+' vybraných';}
function toggleTag(n){if(!cur)return;sel.has(n)?sel.delete(n):sel.add(n);cur.sel=[...sel];cur.niky=[...sel].join(',');renderChips()}
$('tagsearch').addEventListener('input',renderChips);
document.querySelectorAll('[data-group]').forEach(b=>b.addEventListener('click',()=>{activeGroup=b.dataset.group;document.querySelectorAll('[data-group]').forEach(x=>x.classList.toggle('active',x===b));renderChips()}));
function applyAudioPreference(){const v=$('v'),label=audioMuted?'Zvuk vypnutý':'Zvuk zapnutý';v.muted=audioMuted;v.defaultMuted=audioMuted;['audio','audio-inline'].forEach(id=>{const b=$(id);if(b){b.textContent=label;b.setAttribute('aria-pressed',String(audioMuted))}})}
function saveAudioPreference(){try{localStorage.setItem(AUDIO_PREF_KEY,String(!audioMuted));localStorage.setItem(LEGACY_AUDIO_PREF_KEY,String(audioMuted))}catch(e){}}
function toggleMute(){audioMuted=!audioMuted;saveAudioPreference();applyAudioPreference();}
function setAudioMuted(muted,persist=true){audioMuted=!!muted;if(persist)saveAudioPreference();applyAudioPreference()}
window.addEventListener('storage',e=>{if(e.key===AUDIO_PREF_KEY){audioMuted=e.newValue!=='true';applyAudioPreference()}});
window.addEventListener('focus',()=>{try{const shared=localStorage.getItem(AUDIO_PREF_KEY);if(shared!==null){audioMuted=shared!=='true';applyAudioPreference()}}catch(e){}});
let parentPaused=false;
function pauseForParentReview(){parentPaused=true;const v=$('v');if(v)v.pause()}
function resumeForParentReview(){parentPaused=false;const v=$('v');if(!v||!cur||document.hidden||!document.hasFocus())return;applyAudioPreference();v.play().catch(()=>{$('info').textContent='Prehrávanie sa nepodarilo obnoviť. Stlač Prehrať.';syncPlaybackButton()})}
function resumeQueueFromParent(){parentPaused=false;load()}
// Also persist changes made through the video's native controls, not only our button.
$('v').addEventListener('volumechange',()=>{const nextMuted=!!$('v').muted;if(nextMuted!==audioMuted){audioMuted=nextMuted;saveAudioPreference();applyAudioPreference();}});
async function toggleFullscreen(){const el=$('workspace');try{if(document.fullscreenElement)await document.exitFullscreen();else if(el.requestFullscreen)await el.requestFullscreen();else alert('Celá obrazovka nie je v tomto prehliadači podporovaná.')}catch(e){$('info').textContent='Fullscreen sa nepodaril: '+e.message}}
document.addEventListener('fullscreenchange',()=>{$('fullscreen').textContent=document.fullscreenElement?'⛶ Ukončiť fullscreen':'⛶ Celá obrazovka'});
function syncPlaybackButton(){const v=$('v'),b=$('playpause');if(b)b.textContent=v.paused?'▶ Prehrať':'⏸ Pauza'}
$('v').addEventListener('play',syncPlaybackButton);$('v').addEventListener('pause',syncPlaybackButton);$('v').addEventListener('ended',syncPlaybackButton);
function togglePlayback(){const v=$('v');if(v.paused){v.play().then(syncPlaybackButton).catch(()=>{$('info').textContent='Prehrávanie zablokoval prehliadač. Stlač Prehrať ešte raz.';syncPlaybackButton()})}else{v.pause();syncPlaybackButton()}}
function restartClip(){const v=$('v');v.currentTime=0;v.play().then(syncPlaybackButton).catch(()=>{$('info').textContent='Prehrávanie zablokoval prehliadač. Stlač Prehrať.';syncPlaybackButton()})}
async function load(){try{const r=await fetch('/api/front');if(!r.ok)throw new Error('HTTP '+r.status);const j=await r.json();q=j.front||[];stav=j.stav||{ano:0,nie:0,zostava:0};$('cnt').textContent=`${stav.ano} áno · ${stav.nie} nie · ${stav.zostava} čaká`;next()}catch(e){$('cnt').textContent='Nepodarilo sa načítať frontu';$('info').textContent=e.message}}
let stav={ano:0,nie:0};
$('najdi').onclick=()=>{if(parent!==window&&parent.run){parent.run('library-import');$('dmsg').textContent='Importujem lokálnu knižnicu… (priebeh v Pipeline)'}else alert('Spusti: python zabery.py library-import')};
$('reload').onclick=()=>{seen.clear();skipped=0;done=0;load()};
function flash(c){const w=$('wrap');w.className=c;setTimeout(()=>w.className='',180)}
function zdrojOdznak(c){const z=c.zdroj==='library'?['Lokálna knižnica','#6c5ce7']:c.zdroj==='vlastne'?['Vlastný záber','#2e7d32']:c.zdroj==='archive'?['Archív','#1565c0']:['Stock: '+(c.poskytovatel||c.zdroj),'#a35432'];$('zdrojb').textContent=z[0];$('zdrojb').style.background=z[1]}
function next(){const v=$('v');v.pause();applyAudioPreference();
 cur=q.shift();t0=Date.now();if(!cur){v.removeAttribute('src');v.load();$('layout').style.display='none';$('done').style.display='block';$('dmsg').textContent=((stav.ano+stav.nie)?`Všetky dostupné zábery sú odhlasované (${stav.ano} áno, ${stav.nie} nie).`:'Zatiaľ nie sú zábery na hlasovanie.')+(skipped?` Preskočené bez hlasu: ${skipped}; pri ďalšom načítaní sa vrátia do fronty.`:'')+(failedMedia?` Nepodarilo sa prehrať ${failedMedia} klipov; v tejto relácii sa znova nevrátia.`:'');return}
 $('layout').style.display='grid';$('done').style.display='none';$('playpause').textContent='⏸ Pauza';
 v.onloadedmetadata=()=>{applyAudioPreference();if(!parentPaused&&!document.hidden&&document.hasFocus())v.play().then(syncPlaybackButton).catch(()=>{$('info').textContent+=' · Prehrávanie zablokoval prehliadač; stlač Prehrať.';syncPlaybackButton()})};v.onerror=()=>{if(cur){const c=cur;cur=null;seen.add(c.id);failedMedia++;done++;next();$('progress').textContent=`V tejto relácii: ${done} rozhodnutí · neprehrateľné: ${failedMedia}`}};
 sel=new Set((cur.niky||'').split(',').filter(Boolean));cur.sel=[...sel];activeGroup='all';$('tagsearch').value='';document.querySelectorAll('[data-group]').forEach(x=>x.classList.toggle('active',x.dataset.group==='all'));renderChips();
 v.src='/video/'+encodeURIComponent(cur.id);v.load();zdrojOdznak(cur);
 $('info').textContent=`${cur.id} · ${cur.zdroj}${cur.poskytovatel?' / '+cur.poskytovatel:''} · hľadanie: ${cur.hladanie||'–'} · odhad vhodnosti: ${Math.round(cur.p*100)} %${cur.film?' · kolekcia '+cur.film:''} · ${cur.licencia||''} ${cur.autor||''}`;
 $('progress').textContent=`V tejto relácii: ${done} rozhodnutí${failedMedia?` · neprehrateľné: ${failedMedia}`:''}`;}
const seen=new Set();
async function refill(){const r2=await fetch('/api/front');const f=(await r2.json()).front||[];q=q.concat(f.filter(x=>x.id!==cur?.id&&!seen.has(x.id)&&!q.some(y=>y.id===x.id)))}
async function send(h,skip){if(!cur)return;const c=cur,ms=Date.now()-t0;flash(skip?'fs':h?'fy':'fn');cur=null;
 if(skip){seen.add(c.id);skipped++;done++;fetch('/api/hlas',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({id:c.id,preskoc:true,ms,p:c.p})}).catch(()=>{});next();if(q.length<5)refill().then(()=>{if(!cur&&q.length)next()});return}
 hist.push(c);seen.add(c.id);done++;next();
 try{const r=await fetch('/api/hlas',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({id:c.id,hlas:h,niky:c.sel||[],ms,p:c.p})});const j=await r.json();stav=j;$('cnt').textContent=`${j.ano} áno · ${j.nie} nie · ${j.zostava} čaká`;if(q.length<5)refill().then(()=>{if(!cur&&q.length)next()})}catch(e){$('info').textContent='Uloženie hlasu zlyhalo: '+e.message}}
async function undo(){const c=hist.pop();if(!c)return;done=Math.max(0,done-1);try{await fetch('/api/hlas',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({id:c.id,hlas:null})})}catch(e){}
 seen.delete(c.id);if(cur)q.unshift(cur);cur=null;q.unshift(c);next()}
$('yes').onclick=()=>send(1);$('no').onclick=()=>send(0);$('skip').onclick=()=>send(null,true);$('undo').onclick=undo;
document.onkeydown=e=>{if(e.ctrlKey||e.metaKey||e.altKey)return;const target=e.target;if(target&&(/INPUT|TEXTAREA|SELECT/.test(target.tagName)||target.isContentEditable))return;const k=e.key.toLowerCase();
 if(k==='d'||k==='arrowright')send(1);else if(k==='a'||k==='arrowleft')send(0);else if(k==='s')send(null,true);else if(k==='w'||k==='u')undo();else if(k==='q')restartClip();else if(k==='e'||k===' '){togglePlayback();e.preventDefault()}else if(k==='m')toggleMute();else if(k==='f')toggleFullscreen();else if(/^[1-9]$/.test(k))toggleTag(NIKY[+k-1]);else if(k==='0')toggleTag(NIKY[9])};
document.addEventListener('visibilitychange',()=>{if(document.hidden)$('v').pause()});window.addEventListener('blur',()=>$('v').pause());
load();
</script></body></html>"""


def send_file(h, f: Path, ctype: str = "video/mp4") -> None:
    """Pošle súbor s podporou Range (prehliadač tak vie v klipe pretáčať). Spoločné pre hlasovanie a ovládací panel."""
    size = f.stat().st_size
    a, b = 0, max(size - 1, 0)
    m = re.match(r"bytes=(\d*)-(\d*)", h.headers.get("Range", ""))
    if m and size:
        a = int(m.group(1) or 0)
        b = min(int(m.group(2)) if m.group(2) else size - 1, size - 1)
        h.send_response(206); h.send_header("Content-Range", f"bytes {a}-{b}/{size}")
    else:
        h.send_response(200)
    h.send_header("Content-Type", ctype); h.send_header("Accept-Ranges", "bytes")
    h.send_header("Content-Length", str(b - a + 1 if size else 0)); h.end_headers()
    with open(f, "rb") as fh:
        fh.seek(a)
        left = b - a + 1 if size else 0
        try:
            while left > 0:
                chunk = fh.read(min(1 << 16, left))
                if not chunk:
                    break
                h.wfile.write(chunk); left -= len(chunk)
        except (BrokenPipeError, ConnectionResetError):
            pass


def send_json(h, obj, code: int = 200) -> None:
    b = json.dumps(obj, ensure_ascii=False).encode()
    h.send_response(code); h.send_header("Content-Type", "application/json; charset=utf-8")
    h.send_header("Content-Length", str(len(b))); h.end_headers(); h.wfile.write(b)


def page_html(embedded: bool = False) -> bytes:
    labels = {
        "introvert": "Samota / introvert", "rano_po": "Ráno po", "piatok_vecer": "Piatkový večer",
        "situationship": "Vzťahy", "red_flags": "Správy / red flags", "zly_den": "Daždivý alebo zlý deň",
        "skuskove": "Škola / skúškové", "silvester": "Silvester", "muzikanti": "Hudobníci a nástroje",
        "sk_cz_hudba": "SK/CZ hudobná scéna",
    }
    page = PAGE.replace("__NIKY__", json.dumps(list(NICHE_RULES), ensure_ascii=False)).replace(
        "__NIKY_LABELS__", json.dumps(labels, ensure_ascii=False)
    )
    if embedded:
        embedded_css = """
/* Embedded in LaVide workspace: use host palette and remove duplicate outer app chrome. */
body.embedded{background:transparent;color:var(--text);font-family:Inter,system-ui,Segoe UI,sans-serif}
body.embedded #workspace{max-width:none;min-height:0}
body.embedded .topbar{display:none}
body.embedded #layout{grid-template-columns:minmax(0,1.48fr) minmax(270px,.72fr);padding:0;gap:12px}
body.embedded #wrap{height:min(62vh,680px);min-height:250px}
body.embedded .key-help{display:none}
body.embedded #done{margin:0}
body.embedded .panel{border-color:#303b47;background:#171d24;box-shadow:0 10px 24px #0002}
body.embedded button{border-radius:9px;font-weight:650;transition:filter .14s,border-color .14s}
body.embedded button:hover{filter:brightness(1.09)}
body.embedded button:focus-visible,input:focus-visible{outline:2px solid #8cc9ff;outline-offset:2px}
body.embedded .chip{background:#202832;border-color:#354252}
body.embedded .chip.on{background:#173b5b;border-color:#65aeea}
body.embedded #tagsearch{background:#10151b;border-color:#3a4653}
body.embedded .group-tabs button.active{background:#263e54;border-color:#5a8eb8}
body.embedded #audio[aria-pressed="false"],body.embedded #audio-inline[aria-pressed="false"]{background:#164f38;border-color:#287b55}
body.embedded #audio[aria-pressed="true"],body.embedded #audio-inline[aria-pressed="true"]{background:#26323e;border-color:#3a4653}
body.embedded .decision-actions #yes{background:#164f38;border-color:#287b55}
body.embedded .decision-actions #no{background:#5b292d;border-color:#8a4148}
@media(max-width:760px){body.embedded #layout{grid-template-columns:1fr;padding:0;gap:9px}body.embedded #wrap{height:min(55vh,600px);min-height:190px}}
"""
        page = page.replace("</style>", embedded_css + "</style>", 1)
        page = page.replace("<body>", '<body class="embedded">', 1)
    return page.encode()


def handle_get(h, path: str, db: Path | None = None) -> bool:
    """Cesty hlasovania (/api/front, /video/<id>). Vráti False, ak cesta nie je jeho. Volá ho aj gui.py."""
    if not (path.startswith("/api/front") or path.startswith("/video/")):
        return False
    con = connect(db or DB_PATH)
    try:
        if path.startswith("/api/front"):
            send_json(h, {"front": queue(con), "stav": counts(con)})
        else:
            from urllib.parse import unquote
            r = con.execute(f"SELECT subor FROM klipy WHERE id=? AND {zdroj_sql()}", (unquote(path[7:].split("?")[0]),)).fetchone()
            f = absf(r["subor"]) if r else None
            if not f or not f.exists():
                h.send_error(404)
            else:
                send_file(h, f)
    finally:
        con.close()
    return True


def handle_post(h, path: str, body: dict, db: Path | None = None) -> bool:
    """POST /api/hlas {id, hlas: 1|0|null, niky}. Vráti False, ak cesta nie je jeho."""
    if path != "/api/hlas":
        return False
    hl = body.get("hlas")
    skip = bool(body.get("preskoc"))
    if (hl not in (0, 1, None) and not skip) or not body.get("id"):
        send_json(h, {"chyba": "zlý hlas"}, 400)
        return True
    niky = [n for n in body.get("niky") or [] if n in NICHE_RULES] if "niky" in body and hl is not None else None
    con = connect(db or DB_PATH)
    try:
        def num(k, t):
            try:
                return t(body[k]) if body.get(k) is not None else None
            except (TypeError, ValueError):
                return None
        vote(con, body["id"], hl, None if skip else niky, num("ms", int), num("p", float), skip)
        send_json(h, counts(con))
    finally:
        con.close()
    return True


def make_server(db: Path | None = None, port: int = 8765):
    db = db or DB_PATH
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            if self.path in ("/", "/index.html"):
                b = page_html()
                self.send_response(200); self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
            elif not handle_get(self, self.path, db):
                self.send_error(404)

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0)) or 0) or b"{}")
            if not handle_post(self, self.path, body, db):
                self.send_error(404)

    return ThreadingHTTPServer(("127.0.0.1", port), H)


def cmd_hlasuj(port: int = 8765, open_browser: bool = True) -> None:
    srv = make_server(None, port)
    url = f"http://127.0.0.1:{port}/"
    print(f"  hlasovanie beží na {url}  (ukončíš Ctrl+C)")
    if open_browser:
        import webbrowser
        webbrowser.open(url)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n  hlasy sú uložené v katalógu")


# --------------------------------------------------------------------------- snímky na vizuálne hodnotenie


def cmd_snimky(con: sqlite3.Connection, only_new: bool = True, per_sheet: int = 12, out_dir: Path | None = None) -> list[Path]:
    """Kontaktné listy: každý klip = riadok 3 snímok (začiatok, stred, koniec) + ID. Listy nahraj do projektu v Claude,
    ten podľa obrázkov vyplní hodnotenie (CSV: id, niky, stock_skore 0–1, poznamka) a ty ho načítaš `zabery.py hodnotenie`."""
    from PIL import Image, ImageDraw, ImageFont
    out_dir = out_dir or (KAT / "snimky")
    out_dir.mkdir(parents=True, exist_ok=True)
    rows = [r for r in all_clips(con) if r["hlas"] != 0 and not (only_new and r["vizual_skore"] is not None)]
    tw, th, lab = 150, 266, 26
    try:
        font = ImageFont.truetype(str(ROOT / "fonts" / "Inter-Bold.otf"), 17)
    except OSError:
        font = ImageFont.load_default()
    sheets, index = [], []
    for si in range(0, len(rows), per_sheet):
        chunk = rows[si:si + per_sheet]
        cols = 2  # 2 klipy vedľa seba, každý 3 snímky
        img = Image.new("RGB", (cols * (3 * tw + 12), ((len(chunk) + 1) // 2) * (th + lab)), (17, 17, 17))
        d = ImageDraw.Draw(img)
        for k, r in enumerate(chunk):
            x0, y0 = (k % cols) * (3 * tw + 12), (k // cols) * (th + lab)
            dur = r["dlzka_s"] or probe(absf(r["subor"]))["dur"] or 3
            d.text((x0 + 4, y0 + 4), f"{r['id']}  ({r['zdroj']})", fill="white", font=font)
            for j, t in enumerate((0.1, 0.5, 0.9)):
                raw = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{dur * t:.2f}", "-i", str(absf(r["subor"])), "-frames:v", "1",
                                      "-vf", f"scale={tw}:{th}:force_original_aspect_ratio=increase,crop={tw}:{th}",
                                      "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], capture_output=True).stdout
                if len(raw) == tw * th * 3:
                    img.paste(Image.frombytes("RGB", (tw, th), raw), (x0 + j * tw, y0 + lab))
            index.append({"list": len(sheets) + 1, "id": r["id"], "zdroj": r["zdroj"], "hladanie": r["hladanie"], "niky_odhad": r["niky"]})
        f = out_dir / f"list-{len(sheets) + 1:03d}.jpg"
        img.save(f, quality=82)
        sheets.append(f)
    with open(out_dir / "zoznam.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=["list", "id", "zdroj", "hladanie", "niky_odhad"])
        w.writeheader(); w.writerows(index)
    (out_dir / "hodnotenie-vzor.csv").write_text("id,niky,stock_skore,poznamka\n" + "".join(f"{x['id']},,,\n" for x in index),
                                                 encoding="utf-8")
    print(f"  -> {len(sheets)} kontaktných listov ({len(index)} klipov) v {out_dir}")
    return sheets


def cmd_hodnotenie(con: sqlite3.Connection, f: Path) -> int:
    """Načíta hodnotenie zo snímok (CSV id, niky, stock_skore, poznamka). Neprepíše hlasy ani ručné niky."""
    n = 0
    with open(f, encoding="utf-8-sig") as fh:
        data = list(csv.DictReader(fh))
    for r in data:
        cid = (r.get("id") or "").strip()
        if not cid:
            continue
        sc = (r.get("stock_skore") or "").replace(",", ".").strip()
        niky = ",".join(x for x in re.split(r"[ ,;|]+", r.get("niky") or "") if x in NICHE_RULES)
        cur = con.execute("UPDATE klipy SET vizual_skore=COALESCE(?, vizual_skore), vizual_niky=?, vizual_pozn=? WHERE id=?",
                          (clamp(float(sc)) if sc else None, niky, (r.get("poznamka") or "")[:200], cid))
        n += cur.rowcount
    con.commit()
    print(f"  -> hodnotenie zo snímok načítané pre {n} klipov")
    return n


# --------------------------------------------------------------------------- prehľad a čo natočiť

SHOTS = {
    "introvert": "ty v izbe zozadu pri lampe; pohľad z okna v noci; slúchadlá na stole; roh miestnosti na párty (bez tvárí)",
    "rano_po": "rozostlaná posteľ, svetlo cez žalúzie; ranná ulica z okna; hrnček na parapete; topánky pri dverách",
    "piatok_vecer": "chôdza nočnou ulicou (mobil v ruke, nie gimbal); okno električky/autobusu v noci; neóny, semafory",
    "situationship": "dvaja zozadu idú preč; okno taxíka v noci; schodisko paneláku; ruky (bez tvárí)",
    "red_flags": "displej mobilu v tme (prázdna konverzácia, bez mien); notifikácia na stole",
    "zly_den": "dážď na okne; kaluže a mokrý chodník; sivá obloha z balkóna",
    "skuskove": "stôl s poznámkami v noci; knižnica; notebook a lampa",
    "silvester": "ohňostroj z mobilu (28. 12. až 3. 1.); ráno 1. januára prázdna ulica",
    "muzikanti": "ruky na bicích zblízka; paličky; klávesy; gitara; káble a pedále v skúšobni",
    "sk_cz_hudba": "skúška celej kapely (široký záber); malý koncert z publika; nosenie nástrojov",
}
TARGET_OWN = 8


def cmd_stav(con: sqlite3.Connection) -> str:
    rows = all_clips(con)
    m = Skore(con, rows)
    lines = ["nika            vlastné  knižnica  schválené  čaká  spolu"]
    gaps = []
    for niche in NICHE_RULES:
        rs = [r for r in rows if niche in (r["niky"] or "").split(",") and r["hlas"] != 0]
        own = sum(r["zdroj"] == "vlastne" for r in rs)
        library = sum(r["zdroj"] == "library" for r in rs)
        lines.append(f"{niche:15s} {own:7d} {library:9d} {sum(r['hlas'] == 1 for r in rs):10d} {sum(r['hlas'] is None for r in rs):5d} {len(rs):6d}")
        if own < TARGET_OWN:
            gaps.append((niche, own))
    c = counts(con)
    by_src: dict[str, int] = {}
    for r in rows:
        by_src[r["zdroj"]] = by_src.get(r["zdroj"], 0) + 1
    head = (f"Katalóg: {len(rows)} klipov ({', '.join(f'{k} {v}' for k, v in sorted(by_src.items()))}); "
            f"hlasy: {c['ano']} áno, {c['nie']} nie, {c['zostava']} čaká; model naučený na {m.n} hlasoch")
    txt = head + "\n\n" + "\n".join(lines)
    md = ["# Čo natočiť (vlastné zábery majú prednosť a najmenej pôsobia ako stock)", "",
          f"Cieľ: aspoň {TARGET_OWN} vlastných klipov na niku. Natoč mobilom na výšku, 10–60 s na záber, kľudne viac záberov v jednom videe",
          "(skript ich sám nareže). Hoď do `footage/vlastne/<nika>/` a spusti `python zabery.py import`.", "",
          "Pravidlá: bez cudzích rozpoznateľných tvárí (alebo len so súhlasom), bez fajčenia a alkoholu zblízka, bez značiek v popredí.", ""]
    for niche, own in sorted(gaps, key=lambda g: g[1]):
        md.append(f"- **{niche}** ({own}/{TARGET_OWN}): {SHOTS.get(niche, '')}")
    KAT.mkdir(parents=True, exist_ok=True)
    (KAT / "CO-NATOCIT.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    cols = ["id", "zdroj", "poskytovatel", "subor", "dlzka_s", "niky", "nalady", "stock_skore", "hlas", "licencia", "autor", "url", "kredit"]
    with open(KAT / "katalog.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh); w.writerow(cols + ["p_ano", "zaber_typ"])
        for r in rows:
            w.writerow([r[k] for k in cols] + [m.p(r), vzhlad(r)])
    credit = sorted({f"{r['autor']} / {r['licencia']} / {r['url']}" for r in rows if r["kredit"] and r["hlas"] != 0})
    (KAT / "ATTRIBUTION.txt").write_text("\n".join(credit) + ("\n" if credit else ""), encoding="utf-8")
    return txt


# --------------------------------------------------------------------------- CLI


def _cfg() -> dict:
    try:
        import yaml
        cfg = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8")) or {}
        return len_archiv(cfg) if os.environ.get(LEN_ARCHIV_ENV) else cfg
    except (ImportError, OSError):
        return {}


def auto_tag(con: sqlite3.Connection, limit: int = 60) -> int:
    """Voliteľné automatické tagovanie CLIP (tools/clip_tagger.py, ONNX). Bez knižníc, bez internetu pri prvom behu alebo
    pri chybe sa ticho preskočí a zvyšok automatizácie beží ďalej. Za jeden beh najviac `limit` klipov, ďalšie nabudúce."""
    try:
        import onnxruntime, tokenizers  # noqa: F401
        sys.path.insert(0, str(ROOT / "tools"))
        import clip_tagger
        n = clip_tagger.run(con, clip_tagger.ClipOnnx(KAT / "modely"), 4, False, limit)
        if n:
            print(f"  CLIP: ohodnotených {n} klipov")
        return n
    except ImportError:
        return 0  # model nie je nainštalovaný (pip install -r requirements-model.txt), nič sa nedeje
    except Exception as e:  # sieť, poškodený model ... tagovanie je len bonus
        print(f"  CLIP tagovanie preskočené: {e}")
        return 0


def main() -> None:
    cmd = sys.argv[1] if len(sys.argv) > 1 and not sys.argv[1].startswith("-") else ""
    faza, nazov = {"import": ("rezanie", "Rezanie záberov"), "library-import": ("tagovanie", "Import hotovej knižnice"),
                   "stiahni": ("stahovanie", "Sťahovanie klipov"),
                   "archive": ("stahovanie", "Sťahovanie klipov (Internet Archive)"), "sync": ("tagovanie", "Synchronizácia katalógu"),
                   "priprav": ("stahovanie", "Príprava záberov")}.get(cmd, (None, None))
    if not faza:   # snimky, hodnotenie, stav, hlasuj, vyber ... nie sú dlhé behy
        return _main()
    with beh.beh(faza, nazov), fronta.db_zamok(nazov):   # spoločný zámok na databázu (panel aj príkazový riadok)
        _main()


def _main() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd")
    i = sub.add_parser("import"); i.add_argument("--dlzka", type=float, default=6.0, help="dĺžka klipu v s")
    li = sub.add_parser("library-import", help="zaeviduje hotové klipy z footage/library bez úprav videí")
    li.add_argument("--dir", type=Path, default=ROOT / "footage" / "library", help="priečinok s hotovými klipmi")
    li.add_argument("--min-duration", type=float, default=1.0, help="minimálna dĺžka platného videa v sekundách")
    s = sub.add_parser("stiahni"); s.add_argument("-n", type=int, default=30); s.add_argument("--niky", nargs="*")
    s.add_argument("--pauza", type=float, default=2.0)
    sub.add_parser("sync"); sub.add_parser("stav")
    sub.add_parser("archive", help="Internet Archive (hlavný zdroj): dotiahne nové klipy, viď iarchiv.py")
    sub.add_parser("priprav", help="kroky 1–3 bez otvorenia hlasovania (volá ovládací panel gui.py)")
    sn = sub.add_parser("snimky", help="kontaktné listy na vizuálne hodnotenie"); sn.add_argument("--vsetky", action="store_true")
    ho = sub.add_parser("hodnotenie", help="načíta CSV s hodnotením zo snímok"); ho.add_argument("subor")
    sub.add_parser("export-hlasy", help="hlasy + príznaky do CSV (podklad na klasifikátor)")
    h = sub.add_parser("hlasuj"); h.add_argument("--port", type=int, default=8765)
    v = sub.add_parser("vyber"); v.add_argument("nika", nargs="?", default=""); v.add_argument("-n", type=int, default=6)
    a = ap.parse_args()
    if not a.cmd:
        ap.print_help()
        return  # bezpečný default: bez explicitného príkazu sa nič nesťahuje, neimportuje ani nespúšťa
    if a.cmd in ZISKAVANIE_PRIKAZY and not ziskavanie_zapnute():
        print(f"  ! {ZISKAVANIE_VYPNUTE}")
        return
    con = connect()
    if a.cmd == "import":
        cmd_vstup(con, _cfg()); cmd_import(con, a.dlzka)
    elif a.cmd == "library-import":
        cmd_import_library(con, a.dir, min_duration=max(0.0, a.min_duration))
    elif a.cmd == "stiahni":
        cmd_stiahni(con, a.n, a.pauza, a.niky)
    elif a.cmd == "archive":
        import iarchiv
        iarchiv.cmd_ia(con); print(iarchiv.stav(con))
    elif a.cmd == "sync":
        cmd_sync(con)
    elif a.cmd == "stav":
        print(cmd_stav(con))
    elif a.cmd == "snimky":
        cmd_snimky(con, only_new=not a.vsetky)
    elif a.cmd == "hodnotenie":
        cmd_hodnotenie(con, Path(a.subor))
    elif a.cmd == "export-hlasy":
        print(f"  uložené: {export_hlasy(con)}")
    elif a.cmd == "hlasuj":
        cmd_hlasuj(a.port)
    elif a.cmd == "vyber":
        pk = Picker(con, seed=str(time.time()))
        for k in range(a.n):
            r = pk.pick(a.nika)
            if not r:
                print("  katalóg je prázdny"); break
            print(f"  {k + 1}. {r['id']:22s} {r['zdroj']:8s} hlas={r['hlas']} stock={r['stock_skore']} niky={r['niky']}")
    elif a.cmd == "priprav":
        print("1/4 vlastné videá"); beh.krok("1/4 vlastné videá, rezanie", "rezanie"); cmd_vstup(con, _cfg()); cmd_import(con)
        print("2/4 Internet Archive (hlavný zdroj) a Wikimedia Commons, bez kľúča"); beh.krok("2/4 sťahovanie z Internet Archive a Commons", "stahovanie"); cmd_archiv_hlavny(con)
        print("3/4 už stiahnuté zábery"); beh.krok("3/4 CLIP tagovanie", "tagovanie"); cmd_sync(con); auto_tag(con); zmeraj_nove(con)
        print("4/4 (stock vypnutý)"); cmd_zaloha(con)
        print(cmd_stav(con))
    else:  # jeden príkaz na všetko
        print("1/5 vlastné videá"); beh.krok("1/5 vlastné videá, rezanie", "rezanie"); cmd_vstup(con, _cfg()); cmd_import(con)
        print("2/5 Internet Archive (hlavný zdroj) a Wikimedia Commons, bez kľúča"); beh.krok("2/5 sťahovanie z Internet Archive a Commons", "stahovanie"); cmd_archiv_hlavny(con)
        print("3/5 už stiahnuté zábery"); beh.krok("3/5 CLIP tagovanie", "tagovanie"); cmd_sync(con); auto_tag(con); zmeraj_nove(con)
        print("4/5 (stock vypnutý)"); cmd_zaloha(con)
        print("5/5 prehľad"); print(cmd_stav(con))
        pocet = counts(con)["zostava"]
        con.close()
        fronta.uvolni()   # hlasovací server beží dlho, databázu nesmie držať
        if pocet:
            cmd_hlasuj()


if __name__ == "__main__":
    main()
