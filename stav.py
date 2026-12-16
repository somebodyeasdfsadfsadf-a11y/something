"""LaVide – stavový prehľad pre panel (karta „Stav“). IBA ČÍTA: nič nemení, nič nespúšťa.

Spája existujúce zdroje: bežiacu úlohu panela (JOB), zámok automatiky, katalóg záberov (SQLite),
dávky videí (output/<pieseň>/variants.json + schvalenie.json), frontu Buffera, denník (strategy/dennik.csv)
a app.log. Každá časť je v try/except, takže chýbajúci zdroj nikdy neskazí zvyšok prehľadu.
"""
from __future__ import annotations

import datetime as dt
import json
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent
try:  # čas kódu v okamihu, keď sa panel spustil (ak je súbor novší, panel beží starší kód)
    NACITANE = max((ROOT / n).stat().st_mtime for n in ("gui.py", "stav.py"))
except (OSError, ValueError):
    NACITANE = 0.0
CHYBA_RE = re.compile(r"Traceback|Error|Exception|^\s*!|zlyhal|chyba", re.I)

# (kľúč, názov, vzor v názve kroku/úlohy)
FAZY = [
    ("stahovanie", "Sťahovanie klipov", r"stiahn|sťahu|archive|iarchiv|stock|nájsť nové|zábery"),
    ("tagovanie", "CLIP tagovanie", r"clip|tagov|ohodnot"),
    ("rezanie", "Rezanie záberov", r"rez|nareže|strih|surov"),
    ("render", "Render videí/vzoriek", r"render|vyrob|dávk|vzork|nahrad|náhrad"),
    ("planovanie", "Plánovanie / zverejnenie", r"buffer|plán|zverejn|schránk|fronta"),
]


def faza(text: str) -> str:
    """Hrubé zaradenie bežiaceho kroku podľa jeho názvu (len na zobrazenie)."""
    for k, _n, pat in FAZY:
        if re.search(pat, text or "", re.I):
            return k
    return ""


def verzia(root: Path = ROOT) -> dict:
    """Verzia kódu panela: git commit + čas, inak čas zmeny gui.py. 'bezi_stary' = súbor je novší než spustený panel."""
    out = {"commit": "", "cas_commitu": "", "cas_suboru": "", "zdroj": "súbor"}
    try:
        r = subprocess.run(["git", "log", "-1", "--pretty=%h\t%cI"], cwd=root, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=5).stdout.strip()
        h, _, c = r.partition("\t")
        if h:
            out.update(commit=h, cas_commitu=c[:16].replace("T", " "), zdroj="git")
    except (OSError, subprocess.SubprocessError):
        pass
    try:
        newest = max((root / n).stat().st_mtime for n in ("gui.py", "stav.py") if (root / n).exists())
        out["cas_suboru"] = dt.datetime.fromtimestamp(newest).isoformat(timespec="minutes").replace("T", " ")
        out["bezi_stary"] = bool(NACITANE) and newest > NACITANE + 1
    except (OSError, ValueError):
        pass
    return out


def katalog() -> dict:
    """Počty z katalógu záberov: spolu, otagované CLIPom, čakajúce na hlas, posledné sťahovanie."""
    out = {"spolu": 0, "otagovane": 0, "bez_tagov": 0, "caka_na_hlas": 0, "ano": 0, "surove_nespracovane": 0,
           "posledne_stahovanie": "", "stav": "ok"}
    try:
        import zabery
        if not zabery.DB_PATH.exists():
            out["stav"] = "nie je katalóg"
            return out
        con = zabery.connect()
        try:
            r = con.execute("SELECT COUNT(*) n, SUM(ext_json IS NOT NULL AND ext_json!='') t, SUM(hlas IS NULL) z, SUM(hlas=1) a "
                            f"FROM klipy WHERE {zabery.zdroj_sql()}").fetchone()
            out.update(spolu=r["n"] or 0, otagovane=r["t"] or 0, caka_na_hlas=r["z"] or 0, ano=r["a"] or 0)
            out["bez_tagov"] = out["spolu"] - out["otagovane"]
            r = con.execute("SELECT MAX(cas) c FROM stahovania").fetchone()
            out["posledne_stahovanie"] = (r["c"] or "")[:16].replace("T", " ")
            r = con.execute("SELECT COUNT(*) n FROM surove WHERE spracovane IS NULL OR spracovane=''").fetchone()
            out["surove_nespracovane"] = r["n"] or 0
        finally:
            con.close()
    except Exception as e:  # noqa: BLE001
        out["stav"] = f"nedá sa prečítať ({e.__class__.__name__})"
    return out


def davky(cfg: dict, root: Path = ROOT) -> dict:
    """Videá vo všetkých dávkach: spolu, schválené, čakajú na schválenie, zamietnuté, už v rade/zverejnené."""
    out = {"spolu": 0, "schvalene": 0, "caka_na_schvalenie": 0, "zamietnute": 0, "v_rade": 0, "piesne": []}
    base = root / (cfg.get("paths") or {}).get("output", "output")
    try:
        import gui
        done = gui.published_ids()
    except Exception:  # noqa: BLE001
        done = set()
    for vf in sorted(base.glob("*/variants.json")) if base.is_dir() else []:
        try:
            vs = json.loads(vf.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        try:
            hl = (json.loads((vf.parent / "schvalenie.json").read_text(encoding="utf-8")).get("hlasy") or {})
        except (OSError, ValueError):
            hl = {}
        n = ok = no = rade = 0
        for v in vs:
            vid = v.get("video_id")
            if not vid:
                continue
            n += 1
            if vid in done:
                rade += 1
            elif hl.get(vid) == 1:
                ok += 1
            elif hl.get(vid) == 0:
                no += 1
        cakaju = n - ok - no - rade
        out["spolu"] += n; out["schvalene"] += ok; out["zamietnute"] += no; out["v_rade"] += rade
        out["caka_na_schvalenie"] += cakaju
        out["piesne"].append({"piesen": vf.parent.name, "spolu": n, "schvalene": ok, "caka": cakaju, "v_rade": rade})
    return out


def fronta_buffer(cfg: dict) -> dict:
    try:
        import gui
        b = gui.buffer_status(cfg)
        return {"zapnuty": b["zapnuty"], "kluc": b["kluc"], "fronta": b["fronta"], "spolu": sum(b["fronta"].values()),
                "limit": b["limit"], "posledne": b["posledne"]}
    except Exception:  # noqa: BLE001
        return {"zapnuty": False, "kluc": False, "fronta": {}, "spolu": 0, "limit": 0, "posledne": ""}


def posledne_chyby(log: Path, n: int = 8, tail_bytes: int = 60_000) -> list[str]:
    """Posledné chybové riadky z konca app.log (celý súbor sa nečíta)."""
    try:
        with open(log, "rb") as fh:
            fh.seek(0, 2)
            fh.seek(max(fh.tell() - tail_bytes, 0))
            lines = fh.read().decode("utf-8", errors="replace").splitlines()
    except OSError:
        return []
    hits = [ln.strip()[:300] for ln in lines if ln.strip() and CHYBA_RE.search(ln)]
    return hits[-n:]


def blokatory(cfg: dict) -> list[dict]:
    """Čo blokuje prácu: chýbajúci kľúč, FFmpeg, knižnice, Buffer."""
    import shutil
    out = []
    try:
        import gui
        env = gui.read_env() | {k: v for k, v in __import__("os").environ.items() if v}
        if not (env.get("PIXABAY_API_KEY") or env.get("PEXELS_API_KEY")):
            out.append({"text": "Chýba kľúč Pixabay/Pexels (stock zábery sa nesťahujú).", "kam": "nastavenie"})
        bc = gui.buffer_cfg(cfg)
        if bc["enabled"] and not env.get("BUFFER_API_KEY"):
            out.append({"text": "Buffer je zapnutý, ale chýba BUFFER_API_KEY (nič sa nenaplánuje).", "kam": "nastavenie"})
        if not gui.has_module("onnxruntime"):
            out.append({"text": "Nie sú nainštalované knižnice na CLIP tagovanie (onnxruntime), stock sa bez tagov nepoužije.", "kam": "dotazy"})
    except Exception:  # noqa: BLE001
        pass
    if not shutil.which("ffmpeg"):
        out.append({"text": "Chýba FFmpeg (render ani rezanie nepobežia).", "kam": "dotazy"})
    return out


def prehlad(cfg: dict, job: dict, root: Path = ROOT, now: dt.datetime | None = None) -> dict:
    import automat
    import dennik
    now = now or dt.datetime.now()
    krok = job.get("krok") or ""
    pokrok = job.get("pokrok")
    beh = {"bezi": bool(job.get("bezi")), "nazov": job.get("nazov") or "", "krok": krok,
           "faza": faza(f"{job.get('nazov', '')} {krok}") if job.get("bezi") else "",
           "hotovo": pokrok[0] if pokrok else None, "celkom": pokrok[1] if pokrok else None,
           "percent": round(100 * pokrok[0] / pokrok[1]) if pokrok and pokrok[1] else None,
           "posledny_vysledok": job.get("vysledok") or "", "sprava": job.get("sprava") or "",
           "na_pozadi": "" if job.get("bezi") else automat.zamok_drzi()}
    try:
        rows = dennik.citaj()
    except Exception:  # noqa: BLE001
        rows = []
    chyby_den = [{"cas": r["cas"].replace("T", " "), "udalost": r["udalost"], "detail": r["detail"][:200]}
                 for r in rows if r.get("vysledok") == "chyba"][-5:]
    log = root / "app.log"
    try:
        log_cas = dt.datetime.fromtimestamp(log.stat().st_mtime).isoformat(timespec="seconds").replace("T", " ")
    except OSError:
        log_cas = ""
    return {"teraz": now.isoformat(timespec="seconds").replace("T", " "), "beh": beh, "fazy": [{"k": k, "n": n} for k, n, _ in FAZY],
            "katalog": katalog(), "davky": davky(cfg, root), "buffer": fronta_buffer(cfg),
            "chyby": {"denník": chyby_den, "log": posledne_chyby(log), "log_cas": log_cas},
            "blokatory": blokatory(cfg), "verzia": verzia(root)}
