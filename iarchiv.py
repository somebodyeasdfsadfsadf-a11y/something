#!/usr/bin/env python3
"""Internet Archive = hlavný zdroj záberov (verejná doména, bez kľúča, bez uvádzania autora).

  python iarchiv.py            # dotiahne ~24 nových klipov do katalógu (footage/katalog/), potom vypíše štatistiku
  python iarchiv.py -n 60      # viac klipov
  python iarchiv.py stav       # koľko filmov sa preskúmalo, koľko prešlo a prečo ostatné nie

Postup (všetko automaticky, len oficiálne API archive.org, pomalé tempo):
1. Dopyty podľa tém (noc, ulica, mesto, dážď, okno, retro, vesmír ...) vo viacerých kolekciách (KOLEKCIE: prelinger, nasa,
   stock_footage s PD/CC0 licenciou položky). Kolekcie sa vyberajú podľa skóre (koľko použiteľných klipov dali), config: archiv.kolekcie.
   Jedno hľadanie vráti metadáta 100 filmov, lacný predfilter beží na nich a metadáta/miniatúry zvyšku sa berú paralelne.
2. Licencia z metadát. Prejde len: (a) dôveryhodná kolekcia (Prelinger, NASA: verejná doména) bez opačnej licencie,
   (b) položka s Public Domain / CC0 URL a rokom <= 1930 (používateľom zadanú licenciu bez roka neberieme);
   pozor: výber filmov berie len farebné od 1950, takže vetva (b) dnes v praxi nič neprinesie.
   CC BY, SA, NC, ND, bez licencie, novšie ako 1930 = preskočené. Dôvod sa zapíše do tabuľky ia_filmy.
3. Filter: dĺžka filmu, rozlíšenie (výška >= 480), dátový tok, bez reklám, vojny, detí, alkoholu a pod.
4. Sťahuje sa jeden film, vyberú sa úseky bez strihu a tmy, každý ostane celý v pôvodnom pomere strán
   (bez orezu; letterbox ho vloží do zvislého rámu), s ľahkým odšumením. Zrno a farby pridá render (look "phone").
5. Zaeviduje sa do katalógu (zdroj "archive"); Picker potom nepoužije ten istý záber dvakrát na jednom účte.
"""
from __future__ import annotations

try:   # Windows: podprocesy bez cmd okien (bezokien.py); inde nerobí nič
    import bezokien
    bezokien.aplikuj()
except Exception:  # noqa: BLE001
    pass

import argparse
import datetime as dt
import random
import re
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import zabery as Z
import beh
import fronta

IA_SEARCH, IA_META, IA_DL = "https://archive.org/advancedsearch.php", "https://archive.org/metadata/", "https://archive.org/download/"
# Kolekcie, z ktorých sa berú filmy. licencia: "kolekcia" = celá kolekcia je verejná doména (položka nesmie mať opačnú licenciu);
# "pd-url" = film musí mať sám PD/CC0 licenčné URL (bez ohraničenia roka). Prepísateľné v config.yaml: archiv.kolekcie.
# Zámerne NIE sú všeobecné kolekcie (opensource_movies, community, mirrortube ...): PD značku tam dáva ktokoľvek a často ide o
# stiahnuté videá z YouTube (riziko Content ID).
KOLEKCIE = {
    "prelinger": {"licencia": "kolekcia", "popis": "Prelinger Archives", "temy": ["noc", "ulica", "mesto", "dazd", "okno", "retro", "voda", "priroda"]},
    "nasa": {"licencia": "kolekcia", "popis": "NASA", "temy": ["vesmir", "priroda", "dazd", "voda"]},
    "stock_footage": {"licencia": "pd-url", "popis": "Internet Archive stock footage", "temy": ["priroda", "voda", "mesto", "dazd", "noc"]},
}
# Bezpečnostný zákaz (používateľ 2026-12-16): tieto kolekcie sa nikdy nepoužijú, bez ohľadu na licenciu a config.
# "vlogs" je väčšinou pornografia. config.yaml (archiv.zakazane_kolekcie) môže zoznam len rozšíriť, nie zúžiť.
ZAKAZANE_KOLEKCIE = {"vlogs", "vlog", "vlogging"}
TRUSTED = {k for k, v in KOLEKCIE.items() if v["licencia"] == "kolekcia"}
PD_URL = re.compile(r"creativecommons\.org/(licenses/publicdomain|publicdomain/(zero|mark))", re.I)
MAX_YEAR = 1930                              # používateľom zadaná PD licencia platí len pre staré filmy (v USA PD od 2026 do roku 1930)
MIN_H, MIN_DUR, MAX_MB, MIN_KBPS = 300, 40.0, 220, 250   # MIN_H: klip je v renderi v páse 1080 px, o zväčšení rozhodne kamera.max_zoom
MIN_YEAR = 1950          # farebný 16 mm film je až odvtedy; staršie (vetva pd-url do 1930) je čiernobiele

# Slovenská téma -> anglické dopyty (archívne filmy ich majú v názve, popise a predmetoch)
THEMES = {
    "noc": ["night", "evening street", "after dark", "neon"],
    "ulica": ["street", "sidewalk", "traffic", "avenue"],
    "mesto": ["city", "downtown", "skyline", "bridge"],
    "dazd": ["rain", "storm", "wet street", "umbrella"],
    "okno": ["window", "train window", "curtain", "bus ride"],
    "retro": ["streetcar", "trolley", "subway", "railroad station"],
}
THEMES["voda"] = ["river", "lake", "ocean waves", "harbor"]
THEMES["priroda"] = ["forest", "mountains", "sunset", "clouds"]
THEMES["vesmir"] = ["earth orbit", "aurora", "sun", "moon", "nebula", "lightning", "clouds"]

# Tagy, ktoré film musí mať, aby sa hodil k téme videa (zhoda = vážený počet trafených tagov, 0-1)
THEME_TAGS = {
    "noc": ["night", "evening", "dusk", "lights", "neon", "dark", "illuminated", "after dark"],
    "ulica": ["street", "sidewalk", "traffic", "avenue", "road", "pedestrian", "crosswalk", "intersection"],
    "mesto": ["city", "downtown", "skyline", "bridge", "urban", "town", "buildings", "metropolis", "aerial"],
    "dazd": ["rain", "storm", "wet", "umbrella", "snow", "fog", "clouds", "weather"],
    "okno": ["window", "train", "bus", "ride", "railroad", "journey", "trip", "travel", "scenic"],
    "retro": ["streetcar", "trolley", "subway", "station", "railroad", "highway", "transportation", "automobile"],
    "voda": ["river", "lake", "ocean", "sea", "waves", "harbor", "water", "boat", "coast", "beach"],
    "priroda": ["forest", "mountain", "mountains", "sunset", "clouds", "nature", "landscape", "trees", "sky", "scenic"],
    "vesmir": ["earth", "orbit", "aurora", "sun", "moon", "nebula", "space", "lightning", "clouds", "planet", "galaxy", "satellite"],
}
# Predfilter obsahu z metadát (title, subject, description, genre); prepisuje sa v config.yaml (archiv.predfilter)
PRED_POVOLENE = ["home movie", "home movies", "unedited footage", "outtakes", "documentary", "travelogue", "travel", "scenic", "nature", "landscape", "city", "urban", "town", "street",
                 "traffic", "transportation", "railroad", "train", "harbor", "river", "lake", "ocean", "mountain", "forest",
                 "sunset", "skyline", "bridge", "industry", "factory", "architecture", "aerial", "highway", "airport", "sky",
                 "space", "earth", "orbit", "aurora", "moon", "planet", "nebula", "galaxy", "satellite", "weather", "storm", "volcano"]
PRED_ZAKAZANE = ["comedy", "comedies", "feature film", "drama", "serial", "episode", "newsreel", "news", "cartoon", "animation",
                 "trailer", "commercial", "advertisement", "romance",
                 "war", "political", "campaign", "propaganda", "military", "sales", "training", "interview", "speech", "ceremony",
                 "nasa connect", "destination tomorrow", "briefing", "press conference", "mission control", "animation", "simulation"]
# 2026-12-19: titulkové slová (musical, starring, directed by, cast) nie sú zakázané: má ich skoro každý film a samy nič nehovoria
TITULKOVE = ("musical", "starring", "directed by", "cast")
# 2026-12-16: ľudia sú povolení (astronaut, crew, student už nie sú zakázané slová); deti vyraďuje CLIP na každom klipe
PRED_MIN_SKORE = 0   # 2026-12-16: zamieta sa len záporné skóre (zakázané slovo); film bez slov (skóre 0) prejde
MIN_ZHODA = 0.25   # 2026-12-16: 0.35 falošne zamietalo mestá, ulice, vodu (jeden tag v popise = 0.25)

# Slová v metadátach (2026-12-16): vyraďujú LEN zjavne nevhodné filmy. Obsah záberu (deti, alkohol, fajčenie, text) posudzuje CLIP
# na náhľade filmu a potom na každom klipe. Staré široké slová (child, school, war, police, logo, animal ...) zamietli 44 %
# filmov s platnou licenciou, väčšinou falošne (napr. „school“ v popise prírodného filmu, „war“ v „software“, „sex“ v „Essex“).
ZJAVNE = re.compile(   # kdekoľvek v názve, predmetoch, popise aj autorovi
    r"\b(porn\w*|xxx|erotic\w*|nude|nudity|naked|striptease|fetish\w*|sex|sexy|sexual\w*|vlogs?|vlogging|nazis?|nazism|hitler|swastika)\b",
    re.I)
REKLAMA = re.compile(  # len v názve a predmetoch (v popise býva „commercial aviation“ a pod.)
    r"\b(advertis\w*|commercials?|tv spots?|trailers?|promos?|promotional|infomercials?|propaganda)\b", re.I)
REKLAMA_POPIS = re.compile(r"\b(advertising film|advertisement|(television|tv) commercials?|commercials? for|sponsored film)\b", re.I)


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


def kolekcie_nastavenie() -> dict:
    """KOLEKCIE + prípadné úpravy z config.yaml (archiv.kolekcie: {nazov: {licencia, temy}}; hodnota null kolekciu vypne)."""
    out = {k: dict(v) for k, v in KOLEKCIE.items()}
    try:
        import yaml
        c = ((yaml.safe_load((Z.ROOT / "config.yaml").read_text(encoding="utf-8")) or {}).get("archiv") or {}).get("kolekcie") or {}
        for k, v in c.items():
            if v is None or k.lower() in zakazane_kolekcie():
                out.pop(k, None)
            elif isinstance(v, dict) and v.get("licencia") in ("kolekcia", "pd-url"):
                out[k] = {"popis": k, "temy": list(THEMES), **out.get(k, {}), **v}
    except Exception:  # noqa: BLE001
        pass
    return out


def zakazane_kolekcie() -> set[str]:
    """ZAKAZANE_KOLEKCIE + doplnky z config.yaml (archiv.zakazane_kolekcie). Zákaz sa nedá vypnúť."""
    out = set(ZAKAZANE_KOLEKCIE)
    try:
        import yaml
        c = ((yaml.safe_load((Z.ROOT / "config.yaml").read_text(encoding="utf-8")) or {}).get("archiv") or {}).get("zakazane_kolekcie") or []
        out |= {str(x).lower() for x in c}
    except Exception:  # noqa: BLE001
        pass
    return out


def licence_check(meta: dict, kol: dict | None = None) -> tuple[str, str, str] | None:
    """(úroveň, popis licencie, url) alebo None, keď záber nesmieme použiť."""
    kol = kol or KOLEKCIE
    lurl = str(meta.get("licenseurl", "") or "")
    cols = {c.lower() for c in as_list(meta.get("collection"))}
    if cols & zakazane_kolekcie():
        return None
    for name, k in kol.items():
        if name in cols and k["licencia"] == "kolekcia" and (not lurl or PD_URL.search(lurl)):
            return "kolekcia", f"Public domain ({k.get('popis', name)})", lurl or f"https://archive.org/details/{name}"
    for name, k in kol.items():
        if name in cols and k["licencia"] == "pd-url" and PD_URL.search(lurl):
            return "pd-url", ("CC0" if "zero" in lurl else "Public domain") + f" ({k.get('popis', name)})", lurl
    y = meta_year(meta)
    if PD_URL.search(lurl) and y is not None and y <= MAX_YEAR:
        return "pd-url", ("CC0" if "zero" in lurl else "Public domain") + f" ({y})", lurl
    return None


def bad_content(meta: dict) -> str:
    """Zjavne nevhodný film podľa metadát: vráti nájdené slovo (dôvod), inak prázdny reťazec."""
    silne = " ".join(as_list(meta.get("title")) + as_list(meta.get("subject")))
    txt = " ".join([silne] + as_list(meta.get("description"))[:1] + as_list(meta.get("creator")))
    m = ZJAVNE.search(txt) or REKLAMA.search(silne) or REKLAMA_POPIS.search(" ".join(as_list(meta.get("description"))[:1]))
    return m.group(0).lower() if m else ""


def dovod_obsahu(slovo: str) -> str:
    return f"zjavne nevhodný film (slovo „{slovo}“ v názve alebo popise)"


PREF_H = 720   # cieľové rozlíšenie zdroja: z dostatočne ostrých súborov sa berie najmenší (rýchlejšie sťahovanie)


def best_file(files: list[dict], min_h: int = MIN_H, max_mb: int = MAX_MB, pref_h: int = PREF_H) -> dict | None:
    """Mp4 (h.264/MPEG4) s výškou >= pref_h a najmenšou veľkosťou; ak taký nie je, najvyššie rozlíšenie nad min_h.
    Súbory bez rozmerov a príliš veľké sa preskočia."""
    ok = []
    for f in files:
        n = str(f.get("name", "")).lower()
        try:
            w, h, size = int(f.get("width") or 0), int(f.get("height") or 0), int(f.get("size") or 0)
        except ValueError:
            continue
        if n.endswith(".mp4") and "/" not in n and h >= min_h and w >= h * 1.0 - 1 and 0 < size <= max_mb * 1e6:
            ok.append((h, size, f))
    dost = [t for t in ok if t[0] >= pref_h]
    if dost:
        return min(dost, key=lambda t: (t[1], -t[0]))[2]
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


def judge(ident: str, md: dict, kol: dict | None = None) -> tuple[str, dict]:
    """('ok', podrobnosti) alebo ('skip', {'dovod': ...}) podľa metadát jedného filmu."""
    meta = md.get("metadata") or {}
    if as_list(meta.get("access-restricted-item")):
        return "skip", {"dovod": "obmedzený prístup"}
    lic = licence_check(meta, kol)
    if not lic:
        return "skip", {"dovod": f"licencia: {meta.get('licenseurl') or 'žiadna'}"[:80]}
    zl = bad_content(meta)
    if zl:
        return "skip", {"dovod": dovod_obsahu(zl)}
    f = best_file(md.get("files") or [])
    if not f:
        return "skip", {"dovod": f"žiadne mp4 s výškou >= {MIN_H}"}
    dur = length_s(f.get("length"))
    if dur < MIN_DUR:
        return "skip", {"dovod": "príliš krátky film"}
    if int(f["size"]) * 8 / max(dur, 1) / 1000 < MIN_KBPS:
        return "skip", {"dovod": "nízky dátový tok (rozmazané)"}
    return "ok", {"file": f, "dur": dur, "licence": lic, "meta": meta}


def _text_filmu(meta: dict, dlzka_popisu: int = 600) -> tuple[str, str]:
    """(silné pole: názov, predmety, žáner, kľúčové slová; slabé pole: popis) malými písmenami."""
    silne = " ".join(as_list(meta.get("title")) + as_list(meta.get("subject")) + as_list(meta.get("genre"))
                     + as_list(meta.get("keywords"))).lower()
    slabe = " ".join(as_list(meta.get("description")))[:dlzka_popisu].lower()
    return silne, slabe


def _pocet(slova, text: str) -> list[str]:
    return [w for w in slova if re.search(r"(?<![a-z])" + re.escape(w.lower()) + r"(?![a-z])", text)]


def pred_nastavenie() -> dict:
    """Zoznamy povolených a zakázaných slov z config.yaml (archiv.predfilter), inak predvolené."""
    n = {"povolene": PRED_POVOLENE, "zakazane": PRED_ZAKAZANE, "min_skore": PRED_MIN_SKORE, "min_zhoda": MIN_ZHODA}
    try:
        import yaml
        c = (yaml.safe_load((Z.ROOT / "config.yaml").read_text(encoding="utf-8")) or {}).get("archiv", {}) or {}
        n.update({k: v for k, v in (c.get("predfilter") or {}).items() if k in n and v is not None})
    except Exception:  # noqa: BLE001
        pass
    return n


VZDELAVACIE = ["lecture", "lectures", "lesson", "lessons", "course", "telecourse", "tutorial", "seminar", "biology", "chemistry",
               "physics", "mathematics", "math", "physiology", "genetics", "algebra", "grammar", "panel discussion",
               "symposium", "webinar", "podcast", "sermon"]


def predfilter(meta: dict, nast: dict | None = None) -> tuple[bool, float, str]:
    """Relevantnosť filmu z metadát: povolené slovo +1, zakázané -2; od 2026-12-16 aj vzdelávacie slovo (prednáška, biológia,
    kurz ...) v NÁZVE alebo predmetoch -2, takže prednáška z biológie s jedným „nature“ v popise už neprejde. (ok, skóre, dôvod)"""
    nast = nast or pred_nastavenie()
    silne, slabe = _text_filmu(meta)
    pov_s = _pocet(nast["povolene"], silne)
    pov_w = [w for w in _pocet(nast["povolene"], slabe) if w not in pov_s]
    zak = _pocet(nast["zakazane"], silne + " " + slabe)
    vzd = _pocet(VZDELAVACIE, silne)
    skore = len(pov_s) + len(pov_w) - 2 * len(zak) - 2 * len(vzd)
    dov = (f"skóre {skore:g} (povolené: {', '.join((pov_s + pov_w)[:6]) or '-'}; zakázané: {', '.join((zak + vzd)[:6]) or '-'})")
    return skore >= nast["min_skore"], skore, dov


def zhoda_tem(meta: dict, tema: str, kw: str = "") -> tuple[float, str]:
    """Zhoda tagov filmu s tagmi témy videa (0-1): tag v názve alebo predmetoch váži 2, v popise 1; 4 body = zhoda 1."""
    silne, slabe = _text_filmu(meta)
    tagy = list(dict.fromkeys(THEME_TAGS.get(tema, []) + [w for w in kw.lower().split() if len(w) > 2]))
    s, w = _pocet(tagy, silne), [t for t in _pocet(tagy, slabe) if t not in _pocet(tagy, silne)]
    body = 2 * len(s) + len(w)
    return round(min(1.0, body / 4), 2), ", ".join(s + w)[:80]


def tema_filmu(meta: dict, tema: str, kw: str = "") -> tuple[str, float, str]:
    """Najlepšia téma filmu: (téma, zhoda, tagy). Film nájdený pod jednou témou často lepšie sedí k inej (prístav pri „voda“
    aj „mesto“); zamietne sa, len keď nesedí k žiadnej. Pri rovnosti vyhrá téma hľadania. Klipy dostanú túto tému,
    takže video skladá len zábery jednej témy."""
    best = (tema, *zhoda_tem(meta, tema, kw))
    for t in THEME_TAGS:
        if t != tema:
            zh, tg = zhoda_tem(meta, t)
            if zh > best[1]:
                best = (t, zh, tg)
    return best


def kluc_nazvu(meta: dict) -> str:
    """Názov filmu bez rozdielov v zápise (veľké písmená, podčiarkovníky, rok, „The“), na hľadanie toho istého filmu."""
    t = " ".join(as_list(meta.get("title"))).lower()
    t = re.sub(r"\((19|20)\d\d\)|\b(19|20)\d\d\b", " ", t)
    t = re.sub(r"[^a-z0-9]+", " ", t).strip()
    t = re.sub(r"^(the|a|an) ", "", t)
    return t


def duplikat(con, ident: str, meta: dict, dur: float) -> str:
    """Ten istý film pod iným identifikátorom (Archive má zrkadlá a reuploady): rovnaký názov, alebo rovnaký rok a dĺžka
    na sekundu. Vráti id už stiahnutého filmu, alebo ''."""
    _stlpce(con)
    n, y, d = kluc_nazvu(meta), meta_year(meta), int(round(dur or 0))
    for i, nz, rk, dz in con.execute("SELECT id, nazov, rok, dlzka FROM ia_filmy WHERE stav IN ('ok','bez-klipov') AND id != ?",
                                     (ident,)):
        if n and len(n) >= 6 and nz == n:
            return i
        if y and d >= 60 and rk == y and dz == d:
            return i
    return ""


def zapis_kluc(con, ident: str, meta: dict, dur: float) -> None:
    with fronta.db_zamok("Zápis filmu (Internet Archive)"):
        _stlpce(con)
        con.execute("UPDATE ia_filmy SET nazov=?, rok=?, dlzka=? WHERE id=?",
                    (kluc_nazvu(meta), meta_year(meta), int(round(dur or 0)), ident))
        con.commit()


def oznac_duplikaty(con, http, kol: dict, lim) -> int:
    """Raz (2026-12-19): už stiahnuté filmy dostanú kľúč (názov, rok, dĺžka); film, ktorý je kópiou skôr stiahnutého,
    stratí klipy z výberu aj hlasovania (obsah_vyradene, nič sa nemaže). Vracia počet vyradených klipov."""
    con.execute("CREATE TABLE IF NOT EXISTS migracie(nazov TEXT PRIMARY KEY, cas TEXT)")
    if con.execute("SELECT 1 FROM migracie WHERE nazov='duplikaty-2026-12-19'").fetchone():
        return 0
    _stlpce(con)
    con.execute("CREATE TABLE IF NOT EXISTS obsah_vyradene(id TEXT PRIMARY KEY, film TEXT, dovod TEXT)")
    n_k = 0
    for (ident,) in con.execute("SELECT id FROM ia_filmy WHERE stav='ok' AND nazov IS NULL ORDER BY cas").fetchall():
        try:
            lim.wait()
            md = http.get(IA_META + ident).json()
            st, info = judge(ident, md, kol)
            meta, dur = (md.get("metadata") or {}), (info.get("dur") or 0) if st == "ok" else 0
        except Exception as e:  # noqa: BLE001  film bez metadát sa preskočí (nové sťahovanie ho aj tak porovná)
            print(f"  ! {ident}: {e}")
            continue
        dup = duplikat(con, ident, meta, dur)
        zapis_kluc(con, ident, meta, dur)
        if dup:
            ids = [r[0] for r in con.execute("SELECT id FROM klipy WHERE rodic=?", (f"ia:{ident}",))]
            with fronta.db_zamok("Zápis filmu (Internet Archive)"):
                con.executemany("INSERT OR REPLACE INTO obsah_vyradene VALUES(?,?,?)",
                                [(i, ident, f"rovnaký film ako {dup}") for i in ids])
                con.execute("UPDATE ia_filmy SET stav='duplikat', dovod=? WHERE id=?", (f"rovnaký film ako {dup}", ident))
                con.commit()
            print(f"  ✗ {ident[:40]:40s} je ten istý film ako {dup}: {len(ids)} klipov vyradených")
            n_k += len(ids)
    con.execute("INSERT OR IGNORE INTO migracie VALUES('duplikaty-2026-12-19', ?)", (dt.datetime.now().isoformat(timespec="seconds"),))
    con.commit()
    return n_k


def zapis_zhodu(con, ident: str, zhoda: float, tagy: str) -> None:
    with fronta.db_zamok("Zápis filmu (Internet Archive)"):
        _stlpce(con)
        con.execute("UPDATE ia_filmy SET zhoda=?, tagy=? WHERE id=?", (zhoda, tagy, ident))
        con.commit()


def thumb_bytes(http, ident: str) -> bytes | None:
    """Miniatúra filmu z Archive (pár kB), alebo None."""
    try:
        r = http.get(f"https://archive.org/services/img/{ident}", timeout=30)
        return r.content if r.status_code == 200 and r.content else None
    except Exception:  # noqa: BLE001
        return None


def nahlad_z_bytes(b: bytes | None):
    if not b:
        return None
    try:
        import io
        from PIL import Image
        return Image.open(io.BytesIO(b)).convert("RGB")
    except Exception:  # noqa: BLE001
        return None


def nahlad(http, ident: str):
    """Miniatúra filmu z Archive ako PIL obrázok (alebo None)."""
    return nahlad_z_bytes(thumb_bytes(http, ident))


ALKOHOL_MAX = 0.30   # CLIP príznak alkohol (fajčenie, pivo, alkohol) na náhľade filmu


def nahlad_ok(img, enc, bank) -> tuple[bool, str]:
    """CLIP na náhľade filmu: rozhoduje o OBSAHU filmu (deti, alkohol a fajčenie). Ľudia sú povolení a grafiku (titulnú kartu)
    náhľad často ukazuje aj pri dobrom filme, preto sa grafika posudzuje až na každom klipe."""
    if img is None or enc is None:
        return True, ""
    try:
        _, feats, _ = __import__("clip_tagger").score(enc.images([img]), bank)
    except Exception:  # noqa: BLE001  bez modelu sa film posudzuje až po stiahnutí
        return True, ""
    if float(feats.get("deti", 0)) >= Z.DETI_MAX:
        return False, f"náhľad: deti (CLIP {float(feats['deti']):.2f})"
    if float(feats.get("alkohol", 0)) >= ALKOHOL_MAX:
        return False, f"náhľad: alkohol alebo fajčenie (CLIP {float(feats['alkohol']):.2f})"
    return True, ""


DOC_POLIA = ["identifier", "title", "subject", "description", "year", "date", "licenseurl", "collection", "creator", "color", "genre"]


def search_docs(http, kw: str, kolekcia: str, rows: int, page: int, kol: dict | None = None) -> list[dict]:
    """Jedno hľadanie vráti metadáta pre `rows` filmov naraz, takže sa nemusí pýtať /metadata na každý film osobitne."""
    k = (kol or KOLEKCIE).get(kolekcia, {})
    # jeden dopyt = kolekcia + farba + rok od MIN_YEAR + témy (kľúčové slová spojené cez OR) -> metadáta naraz
    q = f"mediatype:movies AND collection:{kolekcia} AND color:Color AND date:[{MIN_YEAR}-01-01 TO 2030-12-31] AND ({kw})"
    q += "".join(f" AND -collection:{z}" for z in sorted(zakazane_kolekcie()))
    if k.get("licencia") == "pd-url":
        q += " AND licenseurl:(*publicdomain*)"
    r = http.get(IA_SEARCH, params={"q": q, "fl[]": DOC_POLIA, "rows": rows, "page": page,
                                    "sort[]": "downloads desc", "output": "json"}).json()
    return [d for d in r.get("response", {}).get("docs", []) if d.get("identifier")]


def search(http, kw: str, tier: str, rows: int, page: int) -> list[str]:
    return [d["identifier"] for d in search_docs(http, kw, "prelinger" if tier == "kolekcia" else tier, rows, page)]


def odmietni_z_docu(doc: dict, kol: dict, pn: dict, tema: str, kw: str) -> str | None:
    """Lacné zamietnutie len z metadát z hľadania (bez ďalšej požiadavky). Kontroluje len polia, ktoré doc naozaj má."""
    if "collection" in doc and not licence_check(doc, kol):
        return f"licencia: {doc.get('licenseurl') or 'žiadna'}"[:80]
    if "title" not in doc:   # holé hľadanie bez metadát: posúdi sa až po načítaní filmu
        return None
    zl = bad_content(doc)
    if zl:
        return dovod_obsahu(zl)
    ok, _, dov = predfilter(doc, pn)
    if not ok:
        return "obsah: " + dov
    _t, zh, tg = tema_filmu(doc, tema, kw)
    if zh < pn["min_zhoda"]:
        return f"zhoda s témou {tema} {zh} < {pn['min_zhoda']} (tagy: {tg or '-'})"
    y = meta_year(doc)
    if y is not None and y < MIN_YEAR:
        return f"rok {y} < {MIN_YEAR}"
    return None


class Limiter:
    """Spoločný limit požiadaviek na archive.org pre všetky vlákna (aspoň `interval` s medzi dvoma požiadavkami)."""

    def __init__(self, interval: float):
        self.interval, self.t, self.lock = interval, 0.0, threading.Lock()

    def wait(self) -> None:
        if self.interval <= 0:
            return
        with self.lock:
            d = self.t + self.interval - time.monotonic()
            if d > 0:
                time.sleep(d)
            self.t = time.monotonic()


def ciste_okraje(src: Path, start: float, dur: float) -> str:
    """Filter crop=..., ktorý odreže čierne okraje vpálené do filmu (4:3 film v 16:9 súbore, pruhy z prepisu).
    Bez neho je obraz vo videu menší a posunutý mimo stred a pomer strán sa líši od susedných záberov. '' = nič na orez."""
    cmd = ["ffmpeg", "-v", "info", "-ss", f"{start:.2f}", "-i", str(src), "-t", f"{min(dur, 4):.2f}", "-an",
           "-vf", "fps=4,cropdetect=limit=24:round=2:reset=0", "-f", "null", "-"]
    try:
        err = subprocess.run(cmd, capture_output=True, text=True, timeout=120).stderr
        sw, sh = (int(x) for x in re.findall(r"Stream.*Video.*?(\d{2,5})x(\d{2,5})", err)[0])
    except (OSError, subprocess.SubprocessError, IndexError, ValueError):
        return ""
    m = re.findall(r"crop=(\d+):(\d+):(\d+):(\d+)", err)
    if not m:
        return ""
    w, h, x, y = (int(v) for v in m[-1])
    if w < sw * 0.5 or h < sh * 0.5 or (w >= sw * 0.97 and h >= sh * 0.97):   # takmer celý obraz alebo podozrivo malý (tmavá scéna)
        return ""
    return f"crop={w}:{h}:{x}:{y},"


def cut_clip(src: Path, out: Path, start: float, dur: float, pos: float) -> bool:
    """Celý záber v pôvodnom pomere strán (bez orezu na 9:16; letterbox ho vloží do zvislého rámu), bez vpálených čiernych
    okrajov, jemné odšumenie, najviac 1280 px na šírku, bez zvuku. `pos` sa už nepoužíva (ostalo kvôli volajúcim)."""
    out.parent.mkdir(parents=True, exist_ok=True)
    vf = (ciste_okraje(src, start, dur) + "hqdn3d=2:1.5:3:3,scale='min(1280,iw)':-2:flags=lanczos,setsar=1,fps=30,format=yuv420p")
    cmd = ["ffmpeg", "-y", "-v", "error", "-ss", f"{start:.2f}", "-i", str(src), "-t", f"{dur:.2f}", "-an", "-vf", vf,
           "-c:v", "libx264", "-crf", "20", "-preset", "medium", "-movflags", "+faststart", str(out)]
    return subprocess.run(cmd).returncode == 0 and out.exists()


def jeden_na_zaber(segs: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """Z každého súvislého záberu (úseky, ktoré na seba nadväzujú) len jeden kúsok, prostredný. Dva kúsky toho istého záberu
    vedľa seba vo videu pôsobia ako chybný prestrih (skok v tom istom obraze)."""
    out, grp = [], []
    for sg in segs:
        if grp and sg[0] > grp[-1][1] + 1:
            out.append(grp[len(grp) // 2])
            grp = []
        grp.append(sg)
    if grp:
        out.append(grp[len(grp) // 2])
    return out


def pick_segments(segs: list[tuple[int, int]], k: int) -> list[tuple[int, int]]:
    """k úsekov rovnomerne rozložených po filme."""
    if len(segs) <= k:
        return segs
    return [segs[round(i * (len(segs) - 1) / max(k - 1, 1))] for i in range(k)]


def seen(con) -> set[str]:
    return {r[0] for r in con.execute("SELECT id FROM ia_filmy")}


def _stlpce(con) -> None:
    for stlpec, typ in (("zhoda", "REAL"), ("tagy", "TEXT"), ("kolekcia", "TEXT"), ("nazov", "TEXT"), ("rok", "INTEGER"),
                        ("dlzka", "INTEGER")):
        try:
            con.execute(f"ALTER TABLE ia_filmy ADD COLUMN {stlpec} {typ}")
        except Exception:  # noqa: BLE001  stĺpec už existuje
            pass


def mark(con, ident: str, stav: str, dovod: str = "", klipov: int = 0, tema: str = "", kolekcia: str = "") -> None:
    with fronta.db_zamok("Zápis filmu (Internet Archive)"):
        _stlpce(con)
        con.execute("INSERT OR REPLACE INTO ia_filmy(id, stav, dovod, klipov, tema, cas, kolekcia) VALUES(?,?,?,?,?,?,?)",
                    (ident, stav, dovod, klipov, tema, dt.datetime.now().isoformat(timespec="seconds"), kolekcia))
        con.commit()


def skore_kolekcii(con, rng: random.Random, kol: list[str]) -> list[str]:
    """Poradie kolekcií podľa Thompson samplingu: Beta(1 + filmy s klipmi, 1 + filmy bez klipov). Slabé sa utlmia, nové dostanú šancu."""
    _stlpce(con)
    st = {r[0]: (r[1] or 0, r[2] or 0) for r in con.execute(
        "SELECT kolekcia, SUM(klipov > 0), SUM(klipov = 0 AND stav IN ('bez-klipov','ok')) FROM ia_filmy WHERE kolekcia != '' GROUP BY kolekcia")}
    return sorted(kol, key=lambda k: -rng.betavariate(1 + st.get(k, (0, 0))[0], 1 + st.get(k, (0, 0))[1]))


def process_film(con, http, ident: str, md: dict, info: dict, tema: str, kw: str, rng: random.Random,
                 per_film: int, clip_s: float, raw_dir: Path) -> int:
    f = info["file"]
    src = raw_dir / f"{ident}.mp4"
    raw_dir.mkdir(parents=True, exist_ok=True)
    try:
        with http.get(f"{IA_DL}{ident}/{f['name']}", stream=True, timeout=300) as r, open(src, "wb") as fh:
            for chunk in r.iter_content(1 << 20):
                fh.write(chunk)
        fr = Z.frames(src, 0, min(info["dur"], 720))   # prvých 12 min filmu (dlhšie by sťahovanie zbytočne spomalilo)
        segs = pick_segments(jeden_na_zaber(Z.segments(fr, clip_s)), per_film)
        meta, (lic_tier, lic_txt, lic_url) = info["meta"], info["licence"]
        text = f"{tema} {kw} {meta.get('title', '')} {' '.join(as_list(meta.get('subject')))}"
        strihy = []
        for i, (a, b) in enumerate(segs, 1):
            cid = re.sub(r"[^A-Za-z0-9_-]", "", f"ia-{ident}")[:48] + f"-{i:02d}"
            start, dur = a / Z.AFPS, min(clip_s, (b - a) / Z.AFPS)
            out = Z.KAT / "archive" / f"{cid}.mp4"
            if not out.exists() and not cut_clip(src, out, start, dur, rng.choice([0.2, 0.5, 0.8])):
                continue
            strihy.append((cid, out, start))
        added = 0
        with fronta.db_zamok("Zápis klipov (Internet Archive)"):   # zámok len na krátky zápis, nie počas sťahovania a strihu
            for cid, out, start in strihy:
                ok = Z.register(con, cid, out, "archive", text, poskytovatel="internet-archive",
                                url=f"https://archive.org/details/{ident}", autor=", ".join(as_list(meta.get("creator")))[:120],
                                licencia=lic_txt, licencia_url=lic_url, kredit=0, rodic=f"ia:{ident}", od_s=round(start, 2),
                                hladanie=f"{tema}: {kw}")
                added += int(ok)
            con.commit()
        return added
    finally:
        src.unlink(missing_ok=True)


def prefetch(http, lim: Limiter, ident: str, kol: dict | None = None, pn: dict | None = None, tema: str = "", kw: str = "") -> dict:
    """Beží vo vlákne: metadáta filmu a (až keď film prejde lacnými kontrolami z metadát) miniatúra. Bez dotyku databázy.
    Film, ktorý by sa aj tak zamietol, tak nespotrebuje druhú požiadavku na miniatúru."""
    out = {"id": ident, "md": None, "thumb": None, "chyba": ""}
    try:
        lim.wait()
        out["md"] = http.get(IA_META + ident).json()
        if pn is not None:
            stav_, info = judge(ident, out["md"], kol)
            if stav_ != "ok" or not predfilter(info["meta"], pn)[0] or tema_filmu(info["meta"], tema, kw)[1] < pn["min_zhoda"]:
                return out
            y = meta_year(info["meta"])
            if y is not None and y < MIN_YEAR:
                return out
        lim.wait()
        out["thumb"] = thumb_bytes(http, ident)
    except Exception as e:  # noqa: BLE001
        out["chyba"] = str(e)[:80]
    return out


def spracuj_povolene(con, http, rng: random.Random, per_film: int, clip_s: float, kol: dict, lim: Limiter) -> int:
    """Filmy, ktoré používateľ v karte „Zamietnuté“ označil ako dobré (stav 'povolene'): bez filtra obsahu, ostáva licencia a kontrola súboru."""
    try:
        ids = [r[0] for r in con.execute("SELECT id FROM ia_filmy WHERE stav='povolene'")]
    except Exception:  # noqa: BLE001
        return 0
    added = 0
    for ident in ids:
        try:
            lim.wait()
            md = http.get(IA_META + ident).json()
            st, info = judge(ident, md, kol)
            if st != "ok":
                mark(con, ident, "preskoceny", "ručne povolené, ale: " + info["dovod"])
                continue
            n = process_film(con, http, ident, md, info, "", "", rng, per_film, clip_s, Z.KAT / "ia_raw")
            mark(con, ident, "ok" if n else "bez-klipov", "ručne povolené", n)
            zapis_kluc(con, ident, info["meta"], info["dur"])
            added += n
        except Exception as e:  # noqa: BLE001
            print(f"  ! povolený film {ident}: {e}")
            mark(con, ident, "chyba", str(e)[:80])
    return added


def cmd_ia(con, pridaj: int = 24, pauza: float = 1.5, seed=None, http=None, per_film: int = 12, clip_s: float = 4.0,
           max_filmov: int = 60, rows: int = 100, dry: bool = False, vlakna: int = 4) -> int:
    """Dotiahne až `pridaj` nových klipov z viacerých kolekcií Archive (KOLEKCIE). Preskúmané filmy sa zapamätajú (aj zamietnuté).
    Rýchlosť: hľadanie vráti metadáta pre 100 filmov naraz, lacný predfilter beží na nich, metadáta a miniatúry zvyšku sa berú
    paralelne (spoločný limit požiadaviek podľa `pauza`), sťahuje sa len film, ktorý prešiel aj náhľadom."""
    con.execute(SCHEMA)
    _stlpce(con)
    http, rng = http or Http(), random.Random(seed)
    known, added, looked = seen(con), 0, 0
    pn, kol = pred_nastavenie(), kolekcie_nastavenie()
    lim = Limiter(pauza / 2)
    enc = bank = None
    if not dry:
        try:   # miniatúru kontroluje CLIP (jedna snímka); bez modelu sa tento krok preskočí
            sys.path.insert(0, str(Z.ROOT / "tools"))
            import clip_tagger
            enc = clip_tagger.ClipOnnx(Z.KAT / "modely", 2)
            bank = clip_tagger.text_bank(enc)
        except Exception as e:  # noqa: BLE001
            print(f"  (náhľad bez CLIP: {e})")
    pool = ThreadPoolExecutor(max_workers=max(1, vlakna))

    def _davka(kandidati: list[str], tema0: str, kw: str, kolekcia: str) -> None:
        nonlocal added, looked
        for dat in pool.map(lambda i: prefetch(http, lim, i, kol, pn, tema0, kw), kandidati):
            tema = tema0
            if added >= pridaj or looked >= max_filmov:
                break
            ident, md = dat["id"], dat["md"]
            looked += 1
            try:
                if md is None:
                    raise RuntimeError(dat["chyba"] or "bez metadát")
                stav, info = judge(ident, md, kol)
                if stav == "skip":
                    mark(con, ident, "preskoceny", info["dovod"], 0, tema, kolekcia)
                    continue
                ok_o, skore, dov = predfilter(info["meta"], pn)
                tema_f, zh, zh_tagy = tema_filmu(info["meta"], tema, kw)
                if not ok_o:
                    mark(con, ident, "preskoceny", "obsah: " + dov, 0, tema, kolekcia)
                    continue
                if zh < pn["min_zhoda"]:
                    mark(con, ident, "preskoceny", f"zhoda s témou {tema} {zh} < {pn['min_zhoda']} (tagy: {zh_tagy or '-'})", 0, tema, kolekcia)
                    continue
                y = meta_year(info["meta"])
                if y is not None and y < MIN_YEAR:
                    mark(con, ident, "preskoceny", f"rok {y} < {MIN_YEAR}", 0, tema, kolekcia)
                    continue
                # čiernobiele sa posudzuje až po klipoch (kamera.farba): náhľad býva titulná karta alebo čiernobiely úvod
                ok_n, dov_n = nahlad_ok(nahlad_z_bytes(dat["thumb"]), enc, bank)
                if not ok_n:
                    mark(con, ident, "preskoceny", dov_n, 0, tema, kolekcia)
                    continue
                if dry:   # len metadáta: koľko filmov by prešlo (bez sťahovania)
                    print(f"  ✓ {kolekcia[:8]:8s} {tema:6s} {ident[:36]:36s} {info['dur']:5.0f}s {info['file'].get('height')}p {info['licence'][1]} | {str(info['meta'].get('title'))[:40]}")
                    added += per_film
                    continue
                dup = duplikat(con, ident, info["meta"], info["dur"])
                if dup:   # ten istý film pod iným identifikátorom (zrkadlo, reupload)
                    mark(con, ident, "preskoceny", f"rovnaký film už je stiahnutý ({dup})", 0, tema, kolekcia)
                    continue
                tema = tema_f   # klipy a film dostanú tému, ku ktorej film naozaj sedí
                n = process_film(con, http, ident, md, info, tema, kw if tema == tema0 else "", rng, per_film, clip_s, Z.KAT / "ia_raw")
            except Exception as e:  # noqa: BLE001
                print(f"  ! {ident}: {e}")
                mark(con, ident, "chyba", str(e)[:80], 0, tema, kolekcia)
                continue
            mark(con, ident, "ok" if n else "bez-klipov", f"zhoda {zh} ({zh_tagy}); obsah {dov}" if n else "žiadny použiteľný úsek", n, tema, kolekcia)
            zapis_zhodu(con, ident, zh, zh_tagy)
            zapis_kluc(con, ident, info["meta"], info["dur"])
            added += n
            beh.pokrok(min(added, pridaj), pridaj, f"Internet Archive: {added}/{pridaj} klipov, preskúmaných filmov {looked}")
            print(f"  ↓ {kolekcia[:8]:8s} {tema:6s} {ident[:40]:40s} +{n} klipov ({info['licence'][1]})")

    try:
        if not dry:
            added += spracuj_povolene(con, http, rng, per_film, clip_s, kol, lim)
            oznac_na_preposudenie(con)
            relevancia_stiahnutych(con, http, pauza)
            oznac_duplikaty(con, http, kol, lim)
        znova: dict[tuple[str, str], list[str]] = {}
        if not dry:
            for i, t, k in con.execute("SELECT id, COALESCE(tema,''), COALESCE(kolekcia,'') FROM ia_filmy WHERE stav='znova' "
                                       "ORDER BY cas LIMIT ?", (ZNOVA_NA_BEH,)).fetchall():
                znova.setdefault((t or "mesto", k), []).append(i)
        for _ in range(max_filmov * 2 + ZNOVA_NA_BEH):   # poistka proti nekonečnému hľadaniu
            if added >= pridaj or looked >= max_filmov:
                break
            if znova:   # najprv filmy zamietnuté starými filtrami (slová, náhľad), znova posúdené novými pravidlami
                (tema, kolekcia), kandidati = znova.popitem()
                _davka(kandidati, tema, "", kolekcia)
                continue
            kolekcia = skore_kolekcii(con, rng, list(kol))[0]
            tema = rng.choice(kol[kolekcia].get("temy") or list(THEMES))
            kw = rng.choice(THEMES.get(tema) or [tema])
            try:
                lim.wait()
                docs = search_docs(http, kw, kolekcia, rows, rng.randint(1, 3), kol)
            except Exception as e:  # noqa: BLE001
                print(f"  ! hľadanie {kolekcia}/'{kw}': {e}")
                continue
            rng.shuffle(docs)
            kandidati = []
            for d in docs:
                ident = d["identifier"]
                if ident in known:
                    continue
                known.add(ident)
                dovod = odmietni_z_docu(d, kol, pn, tema, kw)
                if dovod:
                    mark(con, ident, "preskoceny", dovod, 0, tema, kolekcia)
                    continue
                kandidati.append(ident)
                if len(kandidati) >= 12:
                    break
            _davka(kandidati, tema, kw, kolekcia)
    finally:
        pool.shutdown(wait=True)
    print(f"  -> Internet Archive: {added} nových klipov z {looked} preskúmaných filmov")
    return added


ZNOVA_NA_BEH = 12   # koľko filmov zamietnutých starými filtrami sa znova posúdi v jednom behu
# Dôvody starých filtrov (do 2026-12-16), ktoré sa prerobili: široké slová, náhľad s ľuďmi/grafikou, čiernobiely náhľad, výška 480
STARE_DOVODY = re.compile(r"^nevhodný obsah|^obsah:|^náhľad: ľudia|^náhľad: grafika|^čiernobiely náhľad|výškou >= 480")


def oznac_na_preposudenie(con) -> int:
    """Raz za každú migráciu (tabuľka migracie): filmy zamietnuté starými filtrami dostanú stav 'znova' a cmd_ia ich postupne
    posúdi novými pravidlami (nič sa nemaže). Klipy označené starým slovným filtrom (obsah_vyradene) sa pustia späť: obsah
    posúdi CLIP na každom klipe. Vracia počet filmov na opätovné posúdenie."""
    con.execute("CREATE TABLE IF NOT EXISTS migracie(nazov TEXT PRIMARY KEY, cas TEXT)")
    hotove = {r[0] for r in con.execute("SELECT nazov FROM migracie")}
    n = 0
    for nazov, vzor in MIGRACIE:
        if nazov in hotove:
            continue
        with fronta.db_zamok("Opätovné posúdenie zamietnutých filmov"):
            con.execute(SCHEMA)
            ids = [r[0] for r in con.execute("SELECT id, dovod FROM ia_filmy WHERE stav='preskoceny'") if vzor.search(r[1] or "")]
            con.executemany("UPDATE ia_filmy SET stav='znova' WHERE id=?", [(i,) for i in ids])
            if nazov == "prefiltre-2026-12-16":
                try:   # obsah_vyradene: staré slovné skóre filmu; ostávajú len klipy zo zjavne nevhodných filmov
                    con.execute("DELETE FROM obsah_vyradene WHERE dovod NOT LIKE 'zjavne nevhodný%'")
                except Exception:  # noqa: BLE001  tabuľka ešte neexistuje
                    pass
            if nazov == "skore0-2026-12-16":
                try:   # klipy stiahnutých filmov označené len pre skóre 0 sa vrátia do hlasovania
                    con.execute("DELETE FROM obsah_vyradene WHERE dovod LIKE 'obsah: skóre 0 %'")
                except Exception:  # noqa: BLE001  tabuľka ešte neexistuje
                    pass
            if nazov in MIGRACIE_KLIPY:
                try:
                    zle = [r[0] for r in con.execute("SELECT id, dovod FROM obsah_vyradene") if vzor.search(r[1] or "")]
                    con.executemany("DELETE FROM obsah_vyradene WHERE id=?", [(i,) for i in zle])
                except Exception:  # noqa: BLE001  tabuľka ešte neexistuje
                    pass
            con.execute("INSERT INTO migracie VALUES(?, ?)", (nazov, dt.datetime.now().isoformat(timespec="seconds")))
            con.commit()
        n += len(ids)
    return n


# (názov migrácie, dôvody zamietnutia, ktoré sa posúdia znova). Nová migrácia = nový riadok, staré sa nespustia znova.
MIGRACIE = [("prefiltre-2026-12-16", STARE_DOVODY),
            ("tema-2026-12-16b", re.compile(r"^zhoda s témou")),
            ("skore0-2026-12-16", re.compile(r"^obsah: skóre 0 ")),   # min_skore 1 -> 0: neutrálny film (bez slov) sa nezamieta
            ("titulky-2026-12-19", re.compile(r"^obsah: .*zakázané: [^)]*\b(musical|starring|directed by|cast)\b"))]
# migrácie, pri ktorých sa aj klipy už stiahnutých filmov s rovnakým dôvodom vrátia do výberu a hlasovania
MIGRACIE_KLIPY = {"titulky-2026-12-19"}


def relevancia_stiahnutych(con, http, pauza: float) -> int:
    """Raz (2026-12-16): už stiahnuté filmy sa posúdia novým predfiltrom (vzdelávacie filmy, prednášky) a klipy nevhodných
    sa vyradia z hlasovania aj výberu (obsah_vyradene, nič sa nemaže). Zhoda s témou sa tu neposudzuje."""
    con.execute("CREATE TABLE IF NOT EXISTS migracie(nazov TEXT PRIMARY KEY, cas TEXT)")
    if con.execute("SELECT 1 FROM migracie WHERE nazov='relevancia-2026-12-16'").fetchone():
        return 0
    _, n = spatne_oznac(con, http, pauza=pauza / 2, len_obsah=True)
    con.execute("INSERT OR IGNORE INTO migracie VALUES('relevancia-2026-12-16', ?)", (dt.datetime.now().isoformat(timespec="seconds"),))
    con.commit()
    print(f"  -> spätná kontrola stiahnutých filmov: {n} klipov z nevhodných filmov vyradených")
    return n


def spatne_oznac(con, http=None, pauza: float = 1.0, dry: bool = False, len_obsah: bool = False) -> tuple[int, int]:
    """Prejde už stiahnuté filmy, znova posúdi ich obsah z metadát a klipy tých nevhodných OZNAČÍ (tabuľka obsah_vyradene;
    nič nemaže, hlasy ostávajú). Vracia (preskúmaných filmov, označených klipov)."""
    con.execute(SCHEMA)
    con.execute("CREATE TABLE IF NOT EXISTS obsah_vyradene(id TEXT PRIMARY KEY, film TEXT, dovod TEXT)")
    http, pn = http or Http(), pred_nastavenie()
    filmy = con.execute("SELECT id, tema FROM ia_filmy WHERE stav='ok'").fetchall()
    n_f = n_k = 0
    for ident, tema in filmy:
        time.sleep(pauza)
        try:
            meta = (http.get(IA_META + ident).json().get("metadata") or {})
        except Exception as e:  # noqa: BLE001
            print(f"  ! {ident}: {e}")
            continue
        n_f += 1
        ok, skore, dov = predfilter(meta, pn)
        _t, zh, tg = tema_filmu(meta, tema or "mesto")
        dovod = "" if ok and (len_obsah or zh >= pn["min_zhoda"]) else ("obsah: " + dov if not ok else f"zhoda s témou {tema} {zh}")
        zapis_zhodu(con, ident, zh, tg)
        if not dovod:
            continue
        ids = [r[0] for r in con.execute("SELECT id FROM klipy WHERE rodic=?", (f"ia:{ident}",))]
        print(f"  ✗ {ident[:40]:40s} {len(ids)} klipov | {dovod[:90]}")
        n_k += len(ids)
        if not dry:
            con.executemany("INSERT OR REPLACE INTO obsah_vyradene VALUES(?,?,?)", [(i, ident, dovod[:200]) for i in ids])
    con.commit()
    return n_f, n_k


def pocet_klipov(con) -> int:
    return con.execute("SELECT COUNT(*) FROM klipy WHERE poskytovatel='internet-archive' AND (hlas IS NULL OR hlas=1)").fetchone()[0]


def stav(con) -> str:
    con.execute(SCHEMA)
    rows = con.execute("SELECT stav, COUNT(*) c, SUM(klipov) k FROM ia_filmy GROUP BY stav").fetchall()
    out = [f"  filmy: {', '.join(f'{r[0]} {r[1]}' for r in rows) or 'zatiaľ nič'}",
           f"  použiteľných klipov z Archive v katalógu: {pocet_klipov(con)}"]
    _stlpce(con)
    for r in con.execute("SELECT COALESCE(kolekcia,'?'), COUNT(*), SUM(klipov) FROM ia_filmy GROUP BY kolekcia"):
        out.append(f"    kolekcia {r[0] or '?'}: {r[1]} filmov, {r[2] or 0} klipov")
    for r in con.execute("SELECT dovod, COUNT(*) c FROM ia_filmy WHERE stav='preskoceny' GROUP BY dovod ORDER BY c DESC LIMIT 6"):
        out.append(f"    preskočené ({r[1]}×): {r[0]}")
    return "\n".join(out)


def main() -> None:
    # Zámok na databázu sa drží len pri krátkych zápisoch (mark, register), nie počas celého sťahovania a rezania;
    # panel a iné úlohy tak nečakajú hodiny.
    with beh.beh("stahovanie", "Sťahovanie klipov (Internet Archive)"):
        _main()


def _main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", nargs="?", default="run", choices=["run", "stav", "spatne"])
    ap.add_argument("-n", type=int, default=24)
    ap.add_argument("--pauza", type=float, default=1.5)
    ap.add_argument("--max-filmov", type=int, default=60, help="najviac koľko filmov sa v jednom behu preskúma (predvolene 60)")
    ap.add_argument("--len-meta", action="store_true", help="suchý beh: len skontroluje metadáta a spočíta, koľko filmov prejde")
    a = ap.parse_args()
    con = Z.connect()
    if a.cmd == "run":
        cmd_ia(con, a.n, a.pauza, dry=a.len_meta, max_filmov=a.max_filmov)
        if not a.len_meta:
            with fronta.db_zamok("Meranie nových klipov"):
                Z.zmeraj_nove(con)   # nové klipy sa nesmú dostať do hlasovania bez zmeranej kvality
    elif a.cmd == "spatne":
        f, k = spatne_oznac(con, pauza=a.pauza, dry=a.len_meta)
        print(f"  -> preskúmaných {f} filmov, označených {k} klipov ako nevhodné (nič sa nemaže)")
    print(stav(con))


if __name__ == "__main__":
    sys.exit(main())
