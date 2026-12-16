"""LaVide – srdcový tep (heartbeat) behov. Skripty (sťahovanie, CLIP, rezanie, render, plánovanie) tu zapisujú, čo práve robia,
BEZ OHĽADU na to, odkiaľ boli spustené (panel, príkazový riadok, automatika). Karta „Stav“ v paneli to len číta.

Zápis: stav-beh/<pid>.json (krok, hotové/celkom, pid, časy), po skončení sa pridá záznam do stav-beh/posledne.json.
Nikdy nezhodí skript: každá chyba zápisu sa ticho ignoruje. Správanie videí/záberov sa NEMENÍ.

Použitie v skripte:   with beh.beh("render", "Render dávky"):  ...   a v slučke   beh.pokrok(i, n, "video 3/10")
"""
from __future__ import annotations

import contextlib
import datetime as dt
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DIR = Path(os.environ.get("LAVIDE_BEH_DIR") or ROOT / "stav-beh")
ZIVY_MAX_S = 15 * 60          # tep starší než toto = proces visí/zomrel
POSLEDNE_MAX = 60             # koľko skončených behov si pamätáme
_cur: dict | None = None
_last_write = 0.0


def _now() -> str:
    return dt.datetime.now().isoformat(timespec="seconds")


def _zapis(d: dict, f: Path) -> None:
    try:
        DIR.mkdir(parents=True, exist_ok=True)
        tmp = f.with_suffix(".tmp")
        tmp.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, f)
    except OSError:
        pass


def _subor() -> Path:
    return DIR / f"{os.getpid()}.json"


def pid_zije(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        try:
            import ctypes
            h = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
            if not h:
                return False
            code = ctypes.c_ulong()
            ctypes.windll.kernel32.GetExitCodeProcess(h, ctypes.byref(code))
            ctypes.windll.kernel32.CloseHandle(h)
            return code.value == 259  # STILL_ACTIVE
        except Exception:  # noqa: BLE001
            return True
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OSError:
        return True
    return True


def zacni(faza: str, nazov: str, celkom: int | None = None, krok: str = "") -> None:
    global _cur
    _cur = {"pid": os.getpid(), "faza": faza, "nazov": nazov, "krok": krok, "hotovo": None, "celkom": celkom,
            "start": _now(), "tep": _now(), "prikaz": " ".join(sys.argv)[:200],
            "zdroj": "panel" if os.environ.get("LAVIDE_GUI") else "prikaz"}
    _zapis(_cur, _subor())


def krok(text: str, faza: str | None = None) -> None:
    """Nový krok (bez počtu). Faza sa dá zmeniť, ak skript prechádza sťahovanie → tagovanie → …"""
    if _cur is None:
        return
    _cur["krok"] = text[:200]
    if faza:
        _cur["faza"] = faza
    _cur["hotovo"] = None
    _cur["celkom"] = None
    _cur["tep"] = _now()
    _zapis(_cur, _subor())


def pokrok(hotovo: int, celkom: int | None = None, text: str | None = None, min_s: float = 1.0) -> None:
    """Posun v slučke. Zapisuje najviac raz za min_s sekúnd (poslednú hodnotu vždy zapíše koniec)."""
    global _last_write
    if _cur is None:
        return
    _cur["hotovo"] = hotovo
    if celkom is not None:
        _cur["celkom"] = celkom
    if text is not None:
        _cur["krok"] = text[:200]
    t = time.monotonic()
    if t - _last_write < min_s and not (celkom and hotovo >= celkom):
        return
    _last_write = t
    _cur["tep"] = _now()
    _zapis(_cur, _subor())


def skonci(vysledok: str = "ok", sprava: str = "") -> None:
    global _cur
    if _cur is None:
        return
    c, _cur = _cur, None
    try:
        _subor().unlink(missing_ok=True)
    except OSError:
        pass
    f = DIR / "posledne.json"
    try:
        rows = json.loads(f.read_text(encoding="utf-8"))
        if not isinstance(rows, list):
            rows = []
    except (OSError, ValueError):
        rows = []
    rows.append({"faza": c["faza"], "nazov": c["nazov"], "start": c["start"], "koniec": _now(), "vysledok": vysledok,
                 "sprava": sprava[:200], "hotovo": c.get("hotovo"), "celkom": c.get("celkom"), "zdroj": c.get("zdroj")})
    _zapis(rows[-POSLEDNE_MAX:], f)  # type: ignore[arg-type]


@contextlib.contextmanager
def beh(faza: str, nazov: str, celkom: int | None = None, krok_: str = ""):
    """Zapisuje tep po dobu bloku. Vnorený beh (už beží) sa nezapisuje znova, len aktualizuje krok."""
    if _cur is not None:
        krok(nazov, faza)
        yield
        return
    zacni(faza, nazov, celkom, krok_)
    try:
        yield
    except SystemExit as e:
        skonci("ok" if e.code in (None, 0) else "chyba", "" if e.code in (None, 0) else str(e.code))
        raise
    except BaseException as e:  # noqa: BLE001
        skonci("chyba", f"{e.__class__.__name__}: {e}")
        raise
    else:
        skonci("ok")


# ---------------------------------------------------------------- čítanie (pre kartu Stav)
def zive(dir_: Path | None = None, now: dt.datetime | None = None) -> list[dict]:
    """Bežiace behy: súbor má žijúci pid a čerstvý tep. Osirelé súbory (proces zomrel) sa ignorujú."""
    d = dir_ or DIR
    now = now or dt.datetime.now()
    out = []
    for f in sorted(d.glob("*.json")) if d.is_dir() else []:
        if f.name == "posledne.json":
            continue
        try:
            r = json.loads(f.read_text(encoding="utf-8"))
            vek = (now - dt.datetime.fromisoformat(r["tep"])).total_seconds()
        except (OSError, ValueError, KeyError):
            continue
        if not pid_zije(int(r.get("pid") or 0)) or vek > ZIVY_MAX_S:
            continue
        r["vek_s"] = int(vek)
        r["bezi_od"] = r.get("start", "").replace("T", " ")
        out.append(r)
    return out


def posledne(dir_: Path | None = None) -> list[dict]:
    try:
        rows = json.loads(((dir_ or DIR) / "posledne.json").read_text(encoding="utf-8"))
        return rows if isinstance(rows, list) else []
    except (OSError, ValueError):
        return []
