"""Jedno miesto pre Windows: každý podproces (ffmpeg, git, python, powershell) sa spustí bez konzolového okna.

Príčina náhodných cmd okien: podprocesy s vlastným `creationflags` (napr. nižšia priorita sťahovania) obišli staré záplaty
(`if not creationflags`), a Python bez konzoly (pythonw, Plánovač) im potom otvoril nové okno. Tu sa príznak CREATE_NO_WINDOW
vždy PRIPOČÍTA k existujúcim. Zapína sa, keď je LAVIDE_BEZ_OKIEN=1 alebo proces nemá konzolu; z čierneho okna spusteného
ručne (bat) sa nič nemení. Mimo Windows nerobí nič.
"""
from __future__ import annotations

import os
import subprocess
import sys

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
_hotovo = False


def vlajky(creationflags: int | None) -> int:
    """Existujúce creationflags + CREATE_NO_WINDOW (nič sa nestratí)."""
    return int(creationflags or 0) | NO_WINDOW


def bez_konzoly() -> bool:
    """True, keď proces nemá konzolové okno (pythonw, Plánovač úloh, služba)."""
    try:
        import ctypes
        return ctypes.windll.kernel32.GetConsoleWindow() == 0  # type: ignore[attr-defined]
    except Exception:  # noqa: BLE001
        return False


def aplikuj(vzdy: bool = False) -> bool:
    """Obalí subprocess.Popen. Vráti True, ak je záplata aktívna. Bezpečné volať opakovane."""
    global _hotovo
    if _hotovo:
        return True
    if not sys.platform.startswith("win"):
        return False
    if not (vzdy or os.environ.get("LAVIDE_BEZ_OKIEN") == "1" or bez_konzoly()):
        return False
    orig = subprocess.Popen.__init__

    def init(self, *a, **kw):
        kw["creationflags"] = vlajky(kw.get("creationflags"))
        orig(self, *a, **kw)

    subprocess.Popen.__init__ = init  # type: ignore[method-assign]
    _hotovo = True
    return True
