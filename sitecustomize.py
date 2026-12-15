"""Načíta sa pri štarte každého Pythonu, ktorý má PYTHONPATH na tento priečinok (nastavuje ho panel a automatika).
Keď je LAVIDE_BEZ_OKIEN=1, každý podproces (ffmpeg, git, python) sa spustí bez konzolového okna,
takže na pozadí nič nebliká ani neotvára cmd. Bez premennej nerobí nič."""
import os
import subprocess
import sys

if sys.platform.startswith("win") and os.environ.get("LAVIDE_BEZ_OKIEN") == "1":
    _no_window = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
    _orig = subprocess.Popen.__init__

    def _init(self, *a, **kw):
        if not kw.get("creationflags"):
            kw["creationflags"] = _no_window
        _orig(self, *a, **kw)

    subprocess.Popen.__init__ = _init  # type: ignore[method-assign]
