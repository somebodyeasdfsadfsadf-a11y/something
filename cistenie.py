"""LaVide – denné čistenie disku: maže len to, čo už nikto nepotrebuje (chybné a staré súbory).

    python cistenie.py            # zmaže (a zapíše do denníka, čo a koľko miesta sa uvoľnilo)
    python cistenie.py --ukaz     # dry-run: len vypíše, čo by sa zmazalo, nič nemení

Maže (limity v config.yaml -> cleanup):
  1. testovacie vzorky output/<pieseň>/T*.mp4 a náhľady output/<pieseň>/preview/ staršie než `sample_dni` (2),
  2. zamietnuté videá (NIE), ktoré nie sú v rade na zverejnenie ani zverejnené, staršie než `zamietnute_dni` (2),
  3. neplatné zostrihy (zvislé orezané m-*.mp4 bez -16x9, keď je zapnutý letterbox),
  4. cache zostrihov footage/katalog/montaze, ktorú nepoužíva žiadne video a je staršia než `montaze_dni` (14),
  5. logy a stav-beh: súbory staršie než `logy_dni` (30); logy nad `logy_max_mb` (50) sa skrátia na posledný 1 MB.

NIKDY nemaže: schválené (ÁNO), čakajúce na schválenie, naplánované v Bufferi, zverejnené videá, zložku na zverejnenie,
katalóg záberov (klipy, hlasy, sqlite), modely CLIP, vlastné zábery, vstup, archív, .env, piesne, strategy a kód.
Ochrana je dvojitá: kandidátov vyberá zoznam povolených miest a každé zmazanie ešte raz prejde `zakazana_cesta`.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
STAV = "cistenie-stav.json"

# Cesty (relatívne ku koreňu projektu), do ktorých sa NIKDY nezasahuje. Výnimka: footage/katalog/montaze (cache zostrihov).
ZAKAZANE_DIRS = ("footage/katalog", "footage/vlastne", "footage/vstup", "footage/archive", "footage/stock",
                 "songs", "strategy", "fonts", "assets", "tools", "tests", "docs", ".git", ".github", "styly", "prompty")
POVOLENE_VYNIMKY = ("footage/katalog/montaze",)
ZAKAZANE_PRIPONY = {".sqlite", ".db", ".onnx", ".pt", ".yaml", ".yml", ".py", ".pyw", ".env", ".csv", ".md", ".wav", ".mp3"}
ZAKAZANE_MENA = {"config.yaml", "katalog.sqlite", "posledne.json", ".buffer.json", "variants.json", "schvalenie.json"}
LOGY = ("app.log", "app.log.old", "buffer.log", "buffer.log.old", "tyzden.log", "tyzden.log.old", "automat.log", "automat.log.old")
VIDEO_RE = re.compile(r"^([A-Z]\d+)_(.+)\.mp4$")
DEFAULTY = {"sample_dni": 2, "zamietnute_dni": 2, "montaze_dni": 14, "logy_dni": 30, "logy_max_mb": 50, "stav_beh_dni": 30}


def _rel(path: Path, root: Path) -> str | None:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except (ValueError, OSError):
        return None


def zakazana_cesta(path: Path, root: Path, publish_dir: Path | None = None) -> str:
    """Prázdny reťazec = smie sa mazať; inak dôvod zákazu. Posledná poistka tesne pred každým zmazaním."""
    if path.is_symlink():
        return "symbolický odkaz"
    rel = _rel(path, root)
    if rel is None:
        return "mimo projektu"
    if rel in ("", "."):
        return "koreň projektu"
    name = path.name
    if name.startswith(".env") or name in ZAKAZANE_MENA:
        return "chránený súbor"
    if path.suffix.lower() in ZAKAZANE_PRIPONY:
        return "chránený typ súboru"
    if any(rel == v or rel.startswith(v + "/") for v in POVOLENE_VYNIMKY):
        return ""
    for d in ZAKAZANE_DIRS:
        if rel == d or rel.startswith(d + "/"):
            return f"chránená zložka {d}"
    pub = [(publish_dir or root / "output" / "na-publikovanie")]
    for pd in pub:
        prel = _rel(pd, root)
        if prel and (rel == prel or rel.startswith(prel + "/")):
            return "zložka na zverejnenie (rad Buffera)"
    if rel.startswith("output/na-publikovanie"):
        return "zložka na zverejnenie (rad Buffera)"
    return ""


def nastavenia(cfg: dict) -> dict:
    cc = cfg.get("cleanup") or {}
    return {k: type(v)(cc.get(k, v)) for k, v in DEFAULTY.items()}


def _json(f: Path):
    try:
        return json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def chranene_videa(cfg: dict, root: Path) -> tuple[set[str], set[str], set[str]]:
    """(chránené video_id, zamietnuté video_id, názvy zostrihov, ktoré chránené videá používajú)."""
    out = root / (cfg.get("paths") or {}).get("output", "output")
    chran: set[str] = set()
    zamiet: set[str] = set()
    klipy: set[str] = set()
    # zverejnené
    lf = root / (cfg.get("paths") or {}).get("log_csv", "strategy/videa-log.csv")
    if lf.exists():
        import csv
        try:
            with open(lf, encoding="utf-8-sig", newline="") as fh:
                chran |= {r["video_id"] for r in csv.DictReader(fh) if r.get("video_id")}
        except (OSError, csv.Error):
            pass
    # v Bufferi / v rade
    pf = Path(os.path.expandvars(os.path.expanduser((cfg.get("publish") or {}).get("folder") or "output/na-publikovanie")))
    pf = pf if pf.is_absolute() else root / pf
    rec = _json(pf / ".buffer.json")
    if isinstance(rec, dict):
        chran |= {Path(k).stem.split("_", 1)[-1] for k in rec}
    if not out.is_dir():
        return chran, zamiet, klipy
    for sd in out.iterdir():
        if not sd.is_dir() or sd.name == "na-publikovanie":
            continue
        sj = _json(sd / "schvalenie.json")
        hl = sj.get("hlasy") if isinstance(sj, dict) else {}
        hl = hl if isinstance(hl, dict) else {}
        latest = _json(sd / "variants.json")
        latest = latest if isinstance(latest, list) else []
        for vid, h in hl.items():
            if str(h) == "1":
                chran.add(vid)
            elif str(h) == "0":
                zamiet.add(vid)
        for v in latest:
            vid = v.get("video_id") if isinstance(v, dict) else None
            if vid and str(hl.get(vid)) != "0":
                chran.add(vid)          # čaká na schválenie (bez hlasu) alebo je schválené
        for v in latest:
            if isinstance(v, dict) and v.get("video_id") in chran and v.get("clip"):
                klipy.add(Path(str(v["clip"])).name)
    zamiet -= chran                      # zamietnuté, ale v rade / zverejnené = chránené
    return chran, zamiet, klipy


def _kand(path: Path, kat: str, dovod: str, now: float) -> dict:
    st = path.stat()
    return {"path": path, "kat": kat, "dovod": dovod, "bajty": st.st_size, "vek_dni": (now - st.st_mtime) / 86400}


def zber_kandidatov(cfg: dict, root: Path, now: dt.datetime | None = None) -> list[dict]:
    """Zoznam súborov na zmazanie (ešte neprejdených poistkou) + log skrátení."""
    s = nastavenia(cfg)
    t = (now or dt.datetime.now()).timestamp()
    chran, zamiet, klipy = chranene_videa(cfg, root)
    out = root / (cfg.get("paths") or {}).get("output", "output")
    res: list[dict] = []
    if out.is_dir():
        for sd in out.iterdir():
            if not sd.is_dir() or sd.name == "na-publikovanie":
                continue
            for f in sd.glob("*.mp4"):
                m = VIDEO_RE.match(f.name)
                if not m:
                    continue
                batch, vid = m.groups()
                if vid in chran:
                    continue
                vek = (t - f.stat().st_mtime) / 86400
                if vid in zamiet and vek > s["zamietnute_dni"]:
                    res.append(_kand(f, "zamietnute", "zamietnuté (NIE)", t))
                elif batch.startswith("T") and vek > s["sample_dni"]:
                    res.append(_kand(f, "vzorka", f"testovacia vzorka {batch}", t))
            pv = sd / "preview"
            if pv.is_dir():
                for f in pv.glob("*"):
                    if f.is_file() and (t - f.stat().st_mtime) / 86400 > s["sample_dni"]:
                        res.append(_kand(f, "vzorka", "náhľad", t))
    md = root / "footage" / "katalog" / "montaze"
    lb = ((cfg.get("render") or {}).get("letterbox") or {}).get("enabled", False)
    if md.is_dir():
        for f in md.glob("m-*.mp4"):
            if f.name in klipy:
                continue
            vek = (t - f.stat().st_mtime) / 86400
            if lb and not f.stem.endswith("-16x9") and vek > 1:
                res.append(_kand(f, "zostrih", "neplatný zostrih (orezaný zvislý)", t))
            elif vek > s["montaze_dni"]:
                res.append(_kand(f, "zostrih", "cache zostrihu, nepoužíva ju žiadne video", t))
    for n in LOGY:
        f = root / n
        if f.is_file() and (t - f.stat().st_mtime) / 86400 > s["logy_dni"]:
            res.append(_kand(f, "log", f"log starší než {s['logy_dni']} dní", t))
    bd = root / "stav-beh"
    if bd.is_dir():
        for f in bd.glob("*"):
            if f.is_file() and f.name != "posledne.json" and (t - f.stat().st_mtime) / 86400 > s["stav_beh_dni"]:
                res.append(_kand(f, "stav-beh", "starý záznam behu", t))
    return res


def skratenia(cfg: dict, root: Path) -> list[Path]:
    """Logy nad limitom veľkosti (skrátia sa na posledný 1 MB, nemažú)."""
    lim = nastavenia(cfg)["logy_max_mb"] * 1024 * 1024
    return [root / n for n in LOGY if (root / n).is_file() and (root / n).stat().st_size > lim]


def mb(b: float) -> str:
    return f"{b / 1024 ** 2:.1f} MB"


def spusti(cfg: dict | None = None, root: Path | None = None, ukaz: bool = False, log=print,
           now: dt.datetime | None = None, volne_gb=None) -> dict:
    """Vykoná (alebo len ukáže) čistenie. Vráti správu: {zmazane, bajty, preskocene, ...} a zapíše cistenie-stav.json."""
    root = (root or ROOT).resolve()
    if cfg is None:
        import yaml
        cfg = yaml.safe_load((root / "config.yaml").read_text(encoding="utf-8")) or {}
    cc = cfg.get("cleanup") or {}
    now = now or dt.datetime.now()
    pf = Path(os.path.expandvars(os.path.expanduser((cfg.get("publish") or {}).get("folder") or "output/na-publikovanie")))
    pf = pf if pf.is_absolute() else root / pf
    log(f"=== Čistenie disku {'(len ukáž, nič sa nemaže)' if ukaz else ''} {now:%Y-%m-%d %H:%M}".replace("  ", " "))
    if cc.get("enabled", True) is False:
        log("  čistenie je vypnuté (cleanup.enabled: false)")
        return {"zmazane": 0, "bajty": 0, "ukaz": ukaz, "vypnute": True}
    zmazane: list[dict] = []
    odmietnute: list[str] = []
    for k in zber_kandidatov(cfg, root, now):
        d = zakazana_cesta(k["path"], root, pf)
        if d:
            odmietnute.append(f"{k['path'].name}: {d}")
            continue
        zmazane.append(k)
    uvolnene = 0
    kat: dict[str, list[int]] = {}
    for k in zmazane:
        rel = _rel(k["path"], root)
        log(f"  {'zmazal by som' if ukaz else 'mažem'}: {rel} · {mb(k['bajty'])} · {k['dovod']}")
        if not ukaz:
            try:
                k["path"].unlink()
                if k["kat"] in ("vzorka", "zamietnute"):
                    k["path"].with_suffix(".ass").unlink(missing_ok=True)
                if k["path"].suffix.lower() == ".mp4":   # report videa (report_videa.py) patrí k videu
                    k["path"].with_suffix(".report.md").unlink(missing_ok=True)
                    k["path"].with_suffix(".report.json").unlink(missing_ok=True)
            except OSError as e:
                log(f"  ! {rel}: nepodarilo sa zmazať ({e})")
                continue
        uvolnene += k["bajty"]
        a = kat.setdefault(k["kat"], [0, 0])
        a[0] += 1
        a[1] += k["bajty"]
    for f in skratenia(cfg, root):
        d = zakazana_cesta(f, root, pf)
        if d:
            continue
        pred = f.stat().st_size
        log(f"  {'skrátil by som' if ukaz else 'skracujem'} log: {f.name} · {mb(pred)} -> 1 MB")
        if not ukaz:
            try:
                with open(f, "rb") as fh:
                    fh.seek(max(pred - 1024 * 1024, 0))
                    tail = fh.read()
                nl = tail.find(b"\n")
                f.write_bytes(tail[nl + 1:] if nl >= 0 else tail)
            except OSError as e:
                log(f"  ! {f.name}: nepodarilo sa skrátiť ({e})")
                continue
        uvolnene += max(pred - 1024 * 1024, 0)
        a = kat.setdefault("log", [0, 0])
        a[0] += 1
        a[1] += max(pred - 1024 * 1024, 0)
    for o in odmietnute:
        log(f"  ! poistka odmietla: {o}")
    pocet = sum(a[0] for a in kat.values())
    sprava = (f"{'Zmazalo by sa' if ukaz else 'Zmazané'}: {pocet} súborov, "
              f"{'uvoľnilo by sa' if ukaz else 'uvoľnené'} {mb(uvolnene)}" if pocet else "Nič na zmazanie.")
    log("  " + sprava)
    try:
        import shutil
        volne = round((volne_gb if volne_gb is not None else shutil.disk_usage(root).free / 1024 ** 3), 1)
    except OSError:
        volne = None
    rep = {"cas": now.isoformat(timespec="seconds"), "ukaz": ukaz, "pocet": pocet, "bajty": uvolnene, "mb": round(uvolnene / 1024 ** 2, 1),
           "kategorie": {k: {"pocet": a[0], "mb": round(a[1] / 1024 ** 2, 1)} for k, a in kat.items()},
           "odmietnute": len(odmietnute), "volne_gb": volne, "sprava": sprava}
    sf = root / STAV
    st = _json(sf) if sf.exists() else None
    st = st if isinstance(st, dict) else {}
    st["ukaz" if ukaz else "posledne"] = rep
    try:
        tmp = sf.with_suffix(".tmp")
        tmp.write_text(json.dumps(st, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, sf)
    except OSError:
        pass
    return rep


def main(argv: list[str]) -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    ukaz = "--ukaz" in argv or "--dry-run" in argv
    rep = spusti(ukaz=ukaz)
    if not ukaz and "--bez-dennika" not in argv:   # z panela/automatiky zapisuje denník úloha sama
        try:
            import dennik
            dennik.zapis("projekt", "Čistenie disku", rep.get("sprava", ""), "ok")
        except Exception:  # noqa: BLE001 – denník nikdy nezhodí čistenie
            pass


if __name__ == "__main__":
    main(sys.argv[1:])
