"""LaVide – stavový prehľad pre panel (karta „Stav“). IBA ČÍTA: nič nemení, nič nespúšťa.

Spája existujúce zdroje: bežiacu úlohu panela (JOB), zámok automatiky, katalóg záberov (SQLite),
dávky videí (output/<pieseň>/variants.json + schvalenie.json), frontu Buffera, denník (strategy/dennik.csv)
a app.log. Každá časť je v try/except, takže chýbajúci zdroj nikdy neskazí zvyšok prehľadu.
"""
from __future__ import annotations

try:   # Windows: podprocesy bez cmd okien (bezokien.py); inde nerobí nič
    import bezokien
    bezokien.aplikuj()
except Exception:  # noqa: BLE001
    pass

import datetime as dt
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

import beh
import odhad

ROOT = Path(__file__).resolve().parent
try:  # čas kódu v okamihu, keď sa panel spustil (ak je súbor novší, panel beží starší kód)
    NACITANE = max((ROOT / n).stat().st_mtime for n in ("gui.py", "stav.py"))
except (OSError, ValueError):
    NACITANE = 0.0
CHYBA_STARA_H = 24   # chyby staršie než toto sa neukazujú ako aktuálne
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


# ---------------------------------------------------------------- živé procesy a reálne časy behov
SKRIPTY = (("zabery.py", "stahovanie"), ("iarchiv.py", "stahovanie"), ("archive_fetch", "stahovanie"), ("clip_tagger", "tagovanie"),
           ("lavide.py", "render"), ("buffer_fronta", "planovanie"), ("automat.py", "planovanie"), ("tiktok_schranka", "planovanie"),
           ("publikovanie.py", "planovanie"), ("dennik.py", ""), ("tyzden", "render"))
_proc_cache: tuple[float, list[dict]] = (0.0, [])


def _zoznam_procesov() -> list[tuple[int, str]]:
    """[(pid, príkazový riadok)] všetkých procesov. Bez psutil: PowerShell (Windows) alebo ps (Linux/Mac)."""
    try:
        import psutil  # type: ignore
        return [(p.pid, " ".join(p.info["cmdline"] or [p.info["name"] or ""])) for p in psutil.process_iter(["name", "cmdline"])]
    except Exception:  # noqa: BLE001
        pass
    try:
        if os.name == "nt":
            r = subprocess.run(["powershell", "-NoProfile", "-Command",
                                "Get-CimInstance Win32_Process | Select-Object ProcessId,Name,CommandLine | ConvertTo-Json -Compress"],
                               capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=15,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
            data = json.loads(r or "[]")
            data = [data] if isinstance(data, dict) else data
            return [(int(d["ProcessId"]), d.get("CommandLine") or d.get("Name") or "") for d in data]
        r = subprocess.run(["ps", "-eo", "pid=,args="], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=5).stdout
        out = []
        for ln in r.splitlines():
            pid, _, args = ln.strip().partition(" ")
            if pid.isdigit():
                out.append((int(pid), args.strip()))
        return out
    except (OSError, subprocess.SubprocessError, ValueError):
        return []


def zive_procesy(vynechaj: set[int] | None = None) -> list[dict]:
    """Bežiace ffmpeg a python skripty projektu (aj tie, čo nezapisujú tep, alebo boli spustené inde). Cache 4 s."""
    global _proc_cache
    if time.time() - _proc_cache[0] > 4:
        out = []
        moj = {os.getpid(), os.getppid()}
        for pid, cmd in _zoznam_procesov():
            if pid in moj or not cmd:
                continue
            low = cmd.lower().replace("\\", "/")
            nm = low.split()[0].rsplit("/", 1)[-1] if low.split() else ""
            if re.match(r"ffmpeg(\.exe)?$", nm):
                out.append({"pid": pid, "druh": "ffmpeg", "faza": "render", "prikaz": cmd[:160]})
                continue
            if "python" not in nm or "gui.py" in low or "app.pyw" in low:
                continue
            for pat, fz in SKRIPTY:
                if pat in low:
                    out.append({"pid": pid, "druh": "python", "faza": fz, "prikaz": cmd[:160]})
                    break
        _proc_cache = (time.time(), out)
    return [p for p in _proc_cache[1] if p["pid"] not in (vynechaj or set())]


def _vek(cas: str, now: dt.datetime) -> float | None:
    try:
        return (now - dt.datetime.fromisoformat(cas.replace(" ", "T"))).total_seconds()
    except (ValueError, AttributeError):
        return None


def posledne_behy(cfg: dict, root: Path = ROOT, now: dt.datetime | None = None, bd: Path | None = None) -> dict:
    """Posledný REÁLNY beh každej fázy: zo srdcového tepu (stav-beh/posledne.json) a, ak chýba, z výstupov a logov
    (katalóg sťahovaní, najnovšie MP4 v output/, buffer.log, tyzden.log). {faza: {cas, vysledok, zdroj}}"""
    now = now or dt.datetime.now()
    best: dict[str, dict] = {}

    def put(faza: str, cas: str, vysl: str, zdroj: str) -> None:
        if cas and (faza not in best or cas > best[faza]["cas"]):
            best[faza] = {"cas": cas, "vysledok": vysl, "zdroj": zdroj}

    for r in beh.posledne(bd):
        put(r.get("faza", ""), (r.get("koniec") or "").replace("T", " ")[:16], r.get("vysledok", ""), "beh")

    def mt(f: Path) -> str:
        return dt.datetime.fromtimestamp(f.stat().st_mtime).isoformat(timespec="minutes").replace("T", " ")
    try:
        base = root / (cfg.get("paths") or {}).get("output", "output")
        mp4 = [f for f in base.glob("*/*.mp4")] if base.is_dir() else []
        if mp4:
            put("render", mt(max(mp4, key=lambda f: f.stat().st_mtime)), "", "výstup")
    except OSError:
        pass
    for fz, names in (("planovanie", ("buffer.log", "tyzden.log", "automat.log")), ("render", ("tyzden.log",))):
        for n in names:
            try:
                put(fz, mt(root / n), "", "log")
            except OSError:
                pass
    try:
        import zabery
        if zabery.DB_PATH.exists():
            con = zabery.connect()
            try:
                r = con.execute("SELECT MAX(cas) c FROM stahovania").fetchone()
                put("stahovanie", (r["c"] or "")[:16].replace("T", " "), "", "katalóg")
                r = con.execute("SELECT MAX(pridane) c FROM klipy").fetchone()
                put("stahovanie", (r["c"] or "")[:16].replace("T", " "), "", "katalóg")
            except Exception:  # noqa: BLE001
                pass
            finally:
                con.close()
    except Exception:  # noqa: BLE001
        pass
    return best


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
        import aktualizacia
        out["aktualizacia"] = aktualizacia.citaj_stav(root)
        out["nacitany"] = (aktualizacia._NACITANY.get("commit") or "")[:7]
        out["vetva"] = subprocess.run(["git", "symbolic-ref", "--short", "-q", "HEAD"], cwd=root, capture_output=True, text=True,
                                      encoding="utf-8", errors="replace", timeout=5).stdout.strip()
    except (OSError, subprocess.SubprocessError, ImportError):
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
            r = con.execute("SELECT MAX(pridane) c FROM klipy").fetchone()  # Internet Archive/Commons sa do `stahovania` nezapisujú
            out["posledne_stahovanie"] = max(out["posledne_stahovanie"], (r["c"] or "")[:16].replace("T", " "))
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


def cistenie(root: Path = ROOT) -> dict:
    """Posledné čistenie disku (cistenie-stav.json): kedy, koľko súborov a miesta sa uvoľnilo, voľné miesto, posledný dry-run."""
    try:
        d = json.loads((root / "cistenie-stav.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        d = {}
    d = d if isinstance(d, dict) else {}
    return {"posledne": d.get("posledne") or {}, "ukaz": d.get("ukaz") or {}}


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


def odhady(cfg: dict, job: dict, beh_panel: bool, fz: str, zive: list[dict], k: dict, d: dict, root: Path, now: dt.datetime,
           bd: Path | None = None) -> dict:
    """Orientačné odhady dokončenia: bežiace úlohy, kroky na používateľovi, plánované termíny. Iba výpočet, nič nemení."""
    t = time.time()
    rows = beh.posledne(bd)
    behy = []
    try:
        pk = job.get("pokrok")
        if beh_panel:
            kk = (job.get("krok") or "").split(":")[0]
            behy.append(odhad.odhad_ulohy(job.get("nazov") or "Úloha panela", fz, pk[0] if pk else None, pk[1] if pk else None,
                                          ("panel", job.get("id"), kk, pk[1] if pk else None), t, now, rows))
        for r in zive:
            behy.append(odhad.odhad_ulohy(r.get("nazov") or "Beh", r.get("faza", ""), r.get("hotovo"), r.get("celkom"),
                                          (r.get("pid"), r.get("krok"), r.get("celkom")), t, now, rows, r.get("start", "")))
    except Exception:  # noqa: BLE001
        pass
    ty = []
    try:
        pc = odhad.pocty_hlasov()
        ty += odhad.odhad_hlasov(k.get("caka_na_hlas", 0), pc["hlasov"], pc["tempo"])
        try:
            import gui
            rezim, okno = gui.schvalovanie(cfg)
        except Exception:  # noqa: BLE001
            rezim, okno = "", None
        ty.append(odhad.odhad_videi(d.get("caka_na_schvalenie", 0), rezim, okno))
    except Exception:  # noqa: BLE001
        pass
    return {"behy": behy, "ty": ty, "plan": odhad.odhad_planu(cfg, root, now),
            "poznamka": "Odhady sú orientačné: rátajú sa z reálneho tempa doterajšieho postupu a z predošlých behov, nie sú sľub."}


def prehlad(cfg: dict, job: dict, root: Path = ROOT, now: dt.datetime | None = None, bd: Path | None = None) -> dict:
    import automat
    import dennik
    now = now or dt.datetime.now()
    krok = job.get("krok") or ""
    pokrok = job.get("pokrok")
    beh_panel = bool(job.get("bezi"))
    zive = beh.zive(bd, now)
    zive.sort(key=lambda r: r.get("start", ""))
    procesy = zive_procesy({r["pid"] for r in zive})
    hb = zive[-1] if zive and not beh_panel else None   # tep z príkazového riadka/automatiky, keď panel sám nič nespustil
    nazov = job.get("nazov") or "" if beh_panel else (hb["nazov"] if hb else "")
    if hb:
        krok = hb.get("krok") or ""
        pokrok = [hb["hotovo"], hb["celkom"]] if hb.get("hotovo") is not None and hb.get("celkom") else None
    fz = faza(f"{nazov} {krok}") if (beh_panel or hb) else ""
    if hb and hb.get("faza"):
        fz = hb["faza"]
    elif not (beh_panel or hb) and procesy:   # bez tepu aspoň z procesov
        fz = next((p["faza"] for p in procesy if p["faza"]), "")
    bezi = beh_panel or bool(hb) or bool(procesy)
    if not nazov and procesy:
        p0 = procesy[0]
        nazov = "Beží proces" + (" (ffmpeg)" if p0["druh"] == "ffmpeg" else "")
        krok = krok or p0["prikaz"]
    beh_ = {"bezi": bezi, "nazov": nazov, "krok": krok, "faza": fz,
            "hotovo": pokrok[0] if pokrok else None, "celkom": pokrok[1] if pokrok else None,
            "percent": round(100 * pokrok[0] / pokrok[1]) if pokrok and pokrok[1] else None,
            "posledny_vysledok": job.get("vysledok") or "", "sprava": job.get("sprava") or "",
            "na_pozadi": "" if bezi else automat.zamok_drzi(),
            "zamok": automat.zamok_info(),
            "zdroj": "panel" if beh_panel else ("tep" if hb else ("proces" if procesy else "")),
            "od": hb.get("bezi_od", "") if hb else ""}
    try:
        rows = dennik.citaj()
    except Exception:  # noqa: BLE001
        rows = []
    lim = now - dt.timedelta(hours=CHYBA_STARA_H)
    vsetky = [{"cas": r["cas"].replace("T", " "), "udalost": r["udalost"], "detail": r["detail"][:200]}
              for r in rows if r.get("vysledok") == "chyba"]
    nove = [x for x in vsetky if (_vek(x["cas"], now) or 0) <= CHYBA_STARA_H * 3600][-5:]
    stare = [x for x in vsetky if (_vek(x["cas"], now) or 0) > CHYBA_STARA_H * 3600][-5:]
    log = root / "app.log"
    try:
        log_dt = dt.datetime.fromtimestamp(log.stat().st_mtime)
        log_cas = log_dt.isoformat(timespec="seconds").replace("T", " ")
    except OSError:
        log_dt, log_cas = None, ""
    log_r = posledne_chyby(log)
    log_stary = bool(log_dt and log_dt < lim)
    kat, dav = katalog(), davky(cfg, root)
    return {"teraz": now.isoformat(timespec="seconds").replace("T", " "), "beh": beh_, "fazy": [{"k": k, "n": n} for k, n, _ in FAZY],
            "behy": [{"pid": r["pid"], "faza": r.get("faza", ""), "nazov": r.get("nazov", ""), "krok": r.get("krok", ""),
                      "hotovo": r.get("hotovo"), "celkom": r.get("celkom"), "od": r.get("bezi_od", ""), "zdroj": r.get("zdroj", "")}
                     for r in zive],
            "fronta": list(job.get("fronta") or []),
            "procesy": procesy, "posledne_behy": posledne_behy(cfg, root, now, bd),
            "katalog": kat, "cistenie": cistenie(root), "davky": dav, "buffer": fronta_buffer(cfg),
            "odhad": odhady(cfg, job, beh_panel, fz, zive, kat, dav, root, now, bd),
            "chyby": {"denník": nove, "stare": stare, "log": [] if log_stary else log_r, "log_stary": log_r if log_stary else [],
                      "log_cas": log_cas, "hranica_h": CHYBA_STARA_H},
            "blokatory": blokatory(cfg), "verzia": verzia(root),
            "straz": __import__("straz").citaj_stav(bd)}
