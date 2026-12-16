"""LaVide – spoločný zámok na databázu záberov (katalog.sqlite) pre všetky procesy.

Panel (gui.py), príkazový riadok (zabery.py, iarchiv.py) aj automatika berú ten istý zámok, takže sa dlhé zápisy do databázy
nikdy neprekrývajú a nevznikne „database is locked“. Ten, kto príde druhý, počká (a vypíše, na koho čaká).
Zámok je súborový (fcntl / msvcrt), takže ho systém uvoľní sám, aj keď proces spadne. V jednom procese je zámok vnoriteľný.
Správanie videí/záberov sa NEMENÍ.
"""
from __future__ import annotations

import contextlib
import os
import sqlite3
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DIR = Path(os.environ.get("LAVIDE_BEH_DIR") or ROOT / "stav-beh")
SUBOR = DIR / "db.lock"
INFO = DIR / "db.info"
KROK_S = 0.5
_tl = threading.RLock()
_stav: dict = {"hlbka": 0, "fh": None}


def _uzamkni(fh) -> bool:
    try:
        if os.name == "nt":
            import msvcrt
            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except OSError:
        return False


def _odomkni(fh) -> None:
    try:
        if os.name == "nt":
            import msvcrt
            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
    except OSError:
        pass
    fh.close()


def drzi() -> str:
    """Kto práve drží zámok (názov behu), alebo ''. Len orientačne, pre výpis."""
    try:
        return INFO.read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def zamkni(nazov: str = "", timeout: float | None = None, subor: Path | None = None) -> None:
    """Počká na zámok. Po `timeout` sekundách vyhodí TimeoutError (None = čaká bez limitu)."""
    subor = subor or SUBOR
    _tl.acquire()
    try:
        if _stav["hlbka"] == 0:
            subor.parent.mkdir(parents=True, exist_ok=True)
            fh = open(subor, "a+b")
            start, hlasene = time.time(), False
            while not _uzamkni(fh):
                if timeout is not None and time.time() - start > timeout:
                    fh.close()
                    raise TimeoutError("databáza je dlho obsadená")
                if not hlasene:
                    print(f"  čakám na databázu, drží ju: {drzi() or 'iná úloha'}", flush=True)
                    hlasene = True
                time.sleep(KROK_S)
            _stav["fh"] = fh
            try:
                (subor.parent / "db.info").write_text(nazov or f"pid {os.getpid()}", encoding="utf-8")
            except OSError:
                pass
        _stav["hlbka"] += 1
    except BaseException:
        _tl.release()
        raise


def uvolni(subor: Path | None = None) -> None:
    try:
        _stav["hlbka"] -= 1
        if _stav["hlbka"] == 0 and _stav["fh"] is not None:
            try:
                ((subor or SUBOR).parent / "db.info").write_text("", encoding="utf-8")
            except OSError:
                pass
            _odomkni(_stav["fh"])
            _stav["fh"] = None
    finally:
        _tl.release()


@contextlib.contextmanager
def db_zamok(nazov: str = "", timeout: float | None = None, subor: Path | None = None):
    zamkni(nazov, timeout, subor)
    try:
        yield
    finally:
        uvolni(subor)


def s_opakovanim(fn, con=None, pokusy: int = 6, pauza: float = 0.5):
    """Krátky zápis do databázy: pri „database is locked“ chvíľu počká a skúsi znova (po neúspechu vráti transakciu späť)."""
    for i in range(pokusy):
        try:
            return fn()
        except sqlite3.OperationalError as e:
            m = str(e).lower()
            if ("locked" not in m and "busy" not in m) or i == pokusy - 1:
                raise
            if con is not None:
                try:
                    con.rollback()
                except sqlite3.Error:
                    pass
            time.sleep(pauza * (i + 1))
