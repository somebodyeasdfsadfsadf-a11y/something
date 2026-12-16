"""LaVide – prehľad zamietnutých záberov a filmov (karta „Zamietnuté“ v paneli).
Klip sa dá prehrať priamo v karte (/video/<id>), pri každom je dôvod zamietnutia.

Len PREHĽAD: nemení žiadny filter. Ukáže počty podľa dôvodu, vzorku s náhľadmi a dve tlačidlá:
  „Toto bolo dobré“ – klip sa pustí do hlasovania (tabuľka rucne_povolene), film sa pri ďalšom sťahovaní spracuje bez filtra obsahu;
  „Správne zamietnuté“ – vzorka sa skryje a počíta sa do štatistiky.
Ak používateľ vráti viac ako 30 % z aspoň 5 posúdených v jednom dôvode, ukáže sa návrh uvoľniť príslušný prah (len text).
"""
from __future__ import annotations

import datetime as dt
import json
import re
import sqlite3
import subprocess
from pathlib import Path

import zabery as Z

VZORKA = 20
MIN_POSUDENYCH = 5
PODIEL_NAVRH = 0.30
CACHE_DIR = Z.ROOT / "output" / ".nahlady-zamietnute"

# (regulárny výraz na dôvod) -> (kategória, kam v nastavení sa dá uvoľniť)
KATEGORIE = [   # poradie: od najkonkrétnejšieho (dôvod filtra slov kedysi obsahoval aj slovo „ľudia“)
    (r"zjavne nevhodný|nevhodný obsah|obsah:|predfilter", "Film nevhodný obsahom (predfilter)", "archiv.predfilter (min_skore nižšie = povolí viac)"),
    (r"zvislý", "Zvislý záber (len vlastné smú byť zvislé)", ""),
    (r"čiernobiel|sépiov", "Čiernobiele alebo sépiové", "render.letterbox.min_sat (nižšie = povolí menej sýte)"),
    (r"takmer čierne|tmav", "Príliš tmavé", "render.letterbox.min_bright (nižšie = povolí tmavšie)"),
    (r"titulná karta|text|grafik|karta", "Text, titulky, karta, logo", "archiv/zabery: GRAFIKA_MAX (vyššie = povolí viac) alebo render.letterbox.max_flat"),
    (r"dierky|pásky|artefakty", "Perforácia a artefakty pásky", "render.letterbox.max_holes a max_strips (vyššie = povolí viac)"),
    (r"malé rozlíšenie|zväčšenie|ostrosť|rozmazan|dátový tok|mp4", "Nízka kvalita (rozlíšenie, ostrosť, tok)", "render.letterbox.min_height, max_zoom, min_sharp"),
    (r"deti|dieťa", "Deti", ""),   # deti ostávajú zakázané vždy, uvoľnenie sa nenavrhuje
    (r"alkohol|fajčen", "Alkohol alebo fajčenie", "iarchiv.ALKOHOL_MAX (vyššie = povolí viac)"),
    (r"zhoda s témou", "Film nesedí k téme", "archiv.predfilter.min_zhoda (nižšie = povolí viac)"),
    (r"rok \d+", "Film starší ako 1950", "MIN_YEAR v iarchiv.py"),
    (r"licencia|obmedzený", "Licencia alebo prístup", ""),
    (r"príliš krátky|žiadny použiteľný", "Film príliš krátky alebo bez použiteľného úseku", "MIN_DUR v iarchiv.py"),
]
# Ľudia a tvár NIE SÚ filter (rozhodnutie používateľa 2026-12-16); staré dôvody „ľudia alebo tvár“ spadnú do „Iný dôvod“.


def veta(dovod: str) -> str:
    """Technický dôvod zamietnutia -> jedna zrozumiteľná veta: čo sa zistilo a prečo to vadí."""
    d = (dovod or "").strip()
    dl = d.lower()
    m = re.search(r"skóre (-?\d+) \(povolené: ([^;]*); zakázané: ([^)]*)\)", d)
    if m:
        zak = m.group(3).strip()
        if zak and zak != "-":
            return f"V názve alebo popise filmu sú slová, ktoré naznačujú nevhodný druh filmu ({zak}), preto sa nesťahoval."
        return ("Popis filmu nemal žiadne slovo, podľa ktorého by sa dal posúdiť; starý filter ho preto zamietol, "
                "teraz sa takýto film posúdi znova.")
    if "zjavne nevhodný" in dl:
        return "Film má v názve alebo popise zjavne nevhodný obsah (napr. erotika, nacizmus), takže sa nepoužije nikdy."
    m = re.search(r"zhoda s témou (\w+) ([0-9.]+)", d)
    if m:
        return (f"Názov ani popis filmu nesedí k žiadnej téme videí (mesto, ulica, voda, noc, príroda ...), "
                f"takže by zábery nesúviseli s ostatnými (zhoda {m.group(2)}).")
    m = re.search(r"rok (\d+)", d)
    if m:
        return f"Film je z roku {m.group(1)}; farebné filmy sú až od roku 1950, staršie sú čiernobiele."
    pravidla = [
        (r"čiernobiel|sépiov", "Záber je čiernobiely alebo sépiový, do farebných videí sa nehodí."),
        (r"titulná karta|text, karta|grafik", "V zábere je text, titulok alebo grafika, čo vo videu pôsobí ako cudzí titulok."),
        (r"dierky", "Na okraji obrazu sú vidieť dierky filmovej pásky, záber by pôsobil ako chyba."),
        (r"artefakty|pásik", "V obraze sú pruhy zo starej filmovej pásky, záber by pôsobil ako chyba."),
        (r"tmav|takmer čierne", "Záber je takmer celý čierny, na mobile by nebolo nič vidieť."),
        (r"ostrosť|rozmazan", "Záber je rozmazaný, na mobile by pôsobil nekvalitne."),
        (r"malé rozlíšenie|zväčšenie", "Záber má príliš malé rozlíšenie, po zväčšení na mobil by bol rozmazaný."),
        (r"nedá prečítať", "Súbor záberu je poškodený alebo nemá obraz."),
        (r"zvislý", "Záber je na výšku, do videí idú len zábery na šírku."),
        (r"deti", "V zábere sú deti, také zábery sa nepoužívajú nikdy."),
        (r"alkohol|fajčen", "V zábere je alkohol alebo fajčenie."),
        (r"licencia|obmedzený", "Film nemá voľnú licenciu, nesmie sa použiť."),
        (r"príliš krátky|žiadny použiteľný", "Vo filme sa nenašiel žiadny čistý úsek bez strihu a tmy."),
        (r"čaká na premeranie", "Záber čaká na nové meranie kvality, potom sa posúdi znova."),
    ]
    for rx, t in pravidla:
        if re.search(rx, dl):
            return t
    return d[:160]


def kategoria(dovod: str) -> tuple[str, str]:
    d = (dovod or "").lower()
    for rx, nazov, kam in KATEGORIE:
        if re.search(rx, d):
            return nazov, kam
    return "Iný dôvod", ""


def _tabulky(con) -> None:
    con.execute("CREATE TABLE IF NOT EXISTS rucne_povolene(id TEXT PRIMARY KEY, cas TEXT)")
    con.execute("CREATE TABLE IF NOT EXISTS zamietnute_verdikt(id TEXT PRIMARY KEY, typ TEXT, kategoria TEXT, dobre INTEGER, cas TEXT)")
    vrat_naslepo_posudene(con)


def vrat_naslepo_posudene(con) -> int:
    """Raz (2026-12-16): klipy posúdené v karte so starým malým náhľadom (obe tlačidlá) idú do bežného hlasovania
    s plným prehrávačom: pridajú sa do rucne_povolene a ich posúdenie sa zmaže. Hlasy ÁNO/NIE z hlasovania ostávajú."""
    con.execute("CREATE TABLE IF NOT EXISTS migracie(nazov TEXT PRIMARY KEY, cas TEXT)")
    if con.execute("SELECT 1 FROM migracie WHERE nazov='zamietnute-naslepo-2026-12-16'").fetchone():
        return 0
    now = dt.datetime.now().isoformat(timespec="seconds")
    ids = [r[0] for r in con.execute("SELECT id FROM zamietnute_verdikt WHERE typ='klip'")]
    con.executemany("INSERT OR IGNORE INTO rucne_povolene VALUES(?,?)", [(i, now) for i in ids])
    con.execute("DELETE FROM zamietnute_verdikt WHERE typ='klip'")
    con.execute("INSERT INTO migracie VALUES('zamietnute-naslepo-2026-12-16', ?)", (now,))
    con.commit()
    return len(ids)


def povolene_rucne(con) -> set[str]:
    try:
        return {r[0].lower() for r in con.execute("SELECT id FROM rucne_povolene")}
    except sqlite3.Error:
        return set()


def _klipy_zamietnute(con, cfg: dict) -> list[dict]:
    """Klipy mimo hlasovania s dôvodom: kvalita, obsah filmu, deti, grafika (a ľudia, ak je zapnutý prah)."""
    out: dict[str, dict] = {}
    rows = {r["id"].lower(): r for r in con.execute("SELECT id, subor, zdroj, rodic, ext_json, sirka, vyska FROM klipy WHERE zdroj != 'vlastne'")}
    try:
        import kamera
        nast = kamera.nastavenie(cfg)
        cache = kamera.nacitaj_cache(Path(cfg.get("_dir", Z.ROOT)) / "output" / ".kvalita-klipov.json")
    except Exception:  # noqa: BLE001
        kamera, nast, cache = None, {}, {}
    try:
        vyr = [r[0] for r in con.execute("SELECT id FROM kvalita_vyradene")]
    except sqlite3.Error:
        vyr = []
    for i in vyr:
        r = rows.get(i.lower())
        if not r:
            continue
        dov = "vyradené kontrolou kvality (čaká na premeranie novým meraním)"
        if Z.zvisly(r):
            dov = f"zvislý záber {r['sirka']}x{r['vyska']}"
        elif kamera:
            try:   # len z uloženého merania; karta nespúšťa ffmpeg na stovkách klipov
                p = kamera.posudok_z_cache(Z.absf(r["subor"]), nast, cache)
                if p:
                    dov = p[1]
            except Exception:  # noqa: BLE001
                pass
        out[i.lower()] = {"id": r["id"], "dovod": dov, "film": r["rodic"] or ""}
    try:
        for i, film, dov in con.execute("SELECT id, film, dovod FROM obsah_vyradene"):
            r = rows.get(i.lower())
            if r:
                out[i.lower()] = {"id": r["id"], "dovod": "nevhodný obsah filmu: " + (dov or ""), "film": film}
    except sqlite3.Error:
        pass
    for r in rows.values():
        if r["id"].lower() in out or not r["ext_json"]:
            continue
        try:
            f = json.loads(r["ext_json"])
        except ValueError:
            continue
        dov = ""
        if "deti" in f and float(f.get("deti", 0)) >= Z.DETI_MAX:
            dov = f"deti (CLIP {float(f['deti']):.2f})"
        elif float(f.get("grafika", 0)) >= Z.GRAFIKA_MAX:
            dov = f"text, karta alebo grafika (CLIP {float(f['grafika']):.2f})"
        if dov:
            out[r["id"].lower()] = {"id": r["id"], "dovod": dov, "film": r["rodic"] or ""}
    return list(out.values())


def prehlad(con, cfg: dict | None = None, vzorka: int = VZORKA) -> dict:
    cfg = cfg or {}
    _tabulky(con)
    povol, posud = povolene_rucne(con), {r[0].lower(): r for r in con.execute("SELECT id, typ, kategoria, dobre FROM zamietnute_verdikt")}
    skupiny: dict[str, dict] = {}

    def skup(nazov: str, kam: str) -> dict:
        return skupiny.setdefault(nazov, {"kategoria": nazov, "kam": kam, "pocet": 0, "dobre": 0, "spravne": 0, "vzorka": []})

    for k in _klipy_zamietnute(con, cfg):
        if k["id"].lower() in povol:
            continue
        nazov, kam = kategoria(k["dovod"])
        g = skup(nazov, kam)
        g["pocet"] += 1
        if k["id"].lower() in posud:
            pass
        elif len(g["vzorka"]) < vzorka:
            g["vzorka"].append({"typ": "klip", "id": k["id"], "dovod": k["dovod"], "veta": veta(k["dovod"]), "film": k["film"],
                                "nahlad": "/api/zamietnute/nahlad?id=" + k["id"], "video": "/video/" + k["id"]})
    try:
        filmy = con.execute("SELECT id, dovod FROM ia_filmy WHERE stav='preskoceny' ORDER BY cas DESC").fetchall()
    except sqlite3.Error:
        filmy = []
    for fid, dov in filmy:
        nazov, kam = kategoria(dov)
        g = skup(nazov, kam)
        g["pocet"] += 1
        if fid.lower() in posud:
            pass
        elif len(g["vzorka"]) < vzorka:
            g["vzorka"].append({"typ": "film", "id": fid, "dovod": dov, "veta": veta(dov), "film": fid,
                                "nahlad": f"https://archive.org/services/img/{fid}", "odkaz": f"https://archive.org/details/{fid}"})
    for v in posud.values():   # počty posúdení podľa kategórie (aj filmy, ktoré už nie sú v stave „preskočený“)
        skup(v["kategoria"], next((k for _, n, k in KATEGORIE if n == v["kategoria"]), ""))["dobre" if v["dobre"] else "spravne"] += 1
    out = sorted(skupiny.values(), key=lambda g: -g["pocet"])
    for g in out:
        n = g["dobre"] + g["spravne"]
        g["navrh"] = ""
        if n >= MIN_POSUDENYCH and g["dobre"] / n > PODIEL_NAVRH and g["kam"]:
            g["navrh"] = (f"Vrátil si {g['dobre']} z {n} posúdených ({100 * g['dobre'] // n} %): filter je tu pravdepodobne príliš prísny. "
                          f"Navrhujem uvoľniť: {g['kam'] or 'príslušný prah'}.")
    return {"dovody": out, "spolu": sum(g["pocet"] for g in out), "povolenych": len(povol)}


def posud(con, typ: str, ident: str, dobre: bool, dovod: str = "") -> None:
    """Zapíše posúdenie. dobre=True: klip ide do hlasovania, film sa pri ďalšom sťahovaní spracuje bez filtra obsahu."""
    _tabulky(con)
    now = dt.datetime.now().isoformat(timespec="seconds")
    nazov = kategoria(dovod)[0]
    con.execute("INSERT OR REPLACE INTO zamietnute_verdikt VALUES(?,?,?,?,?)", (ident, typ, nazov, int(dobre), now))
    if dobre and typ == "klip":
        con.execute("INSERT OR REPLACE INTO rucne_povolene VALUES(?,?)", (ident, now))
    elif dobre and typ == "film":
        con.execute("UPDATE ia_filmy SET stav='povolene', dovod='ručne povolené' WHERE id=?", (ident,))
    con.commit()


def nahlad_klip(con, ident: str) -> bytes | None:
    """JPEG z jednej snímky klipu (cache v output/.nahlady-zamietnute)."""
    r = con.execute("SELECT subor FROM klipy WHERE id=?", (ident,)).fetchone()
    if not r:
        return None
    f = Z.absf(r["subor"])
    if not f.exists():
        return None
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    c = CACHE_DIR / (re.sub(r"[^A-Za-z0-9_-]", "_", ident) + ".jpg")
    if not c.exists():
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", "1", "-i", str(f), "-frames:v", "1", "-vf", "scale=360:-2", str(c)])
        if not c.exists():
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(f), "-frames:v", "1", "-vf", "scale=360:-2", str(c)])
    return c.read_bytes() if c.exists() else None
