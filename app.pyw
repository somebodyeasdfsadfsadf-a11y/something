"""LaVide ako normálna aplikácia: vlastné okno, bez čierneho cmd okna.

Spúšťa sa cez pythonw.exe (ikona LaVide na ploche a v ponuke Štart, alebo gui.bat). Vnútri beží ten istý
ovládací panel (gui.py) na http://127.0.0.1:8766/, len sa zobrazí v samostatnom okne Microsoft Edge
v režime aplikácie (bez panela s adresou a kariet). Zavretím okna sa aplikácia vypne; ak práve beží úloha
(napr. týždenná dávka), dobehne potichu na pozadí a až potom sa aplikácia ukončí.
Výpisy idú do app.log (pri chybe ho pošli Claude v projekte).
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
LOG = ROOT / "app.log"


def quiet_console() -> None:
    """pythonw nemá konzolu: výpisy do app.log a podprocesy (python, ffmpeg, git) bez blikajúcich okien."""
    if LOG.exists() and LOG.stat().st_size > 2_000_000:
        LOG.replace(LOG.with_suffix(".log.old"))
    fh = open(LOG, "a", encoding="utf-8", buffering=1)
    sys.stdout = sys.stderr = fh
    if sys.platform.startswith("win"):
        no_window = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        orig = subprocess.Popen.__init__

        def init(self, *a, **kw):
            if not kw.get("creationflags"):
                kw["creationflags"] = no_window
            orig(self, *a, **kw)

        subprocess.Popen.__init__ = init  # type: ignore[method-assign]
        # úlohy panela spúšťajú python skripty: python.exe (so skrytou konzolou) namiesto pythonw.exe,
        # aby výpis išiel do panela a ffmpeg/git pod nimi nevytvárali nové okná
        exe = Path(sys.executable)
        if exe.name.lower() == "pythonw.exe" and (exe.parent / "python.exe").exists():
            sys.executable = str(exe.parent / "python.exe")


def find_browser() -> str | None:
    """Edge je na každom Windows 10/11; inak Chrome. Režim --app = okno bez adresného riadka."""
    env = os.environ
    cands = [Path(env.get(k, "")) / "Microsoft/Edge/Application/msedge.exe"
             for k in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA")]
    cands += [Path(env.get(k, "")) / "Google/Chrome/Application/chrome.exe"
              for k in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA")]
    for c in cands:
        if c.is_file():
            return str(c)
    return shutil.which("msedge") or shutil.which("chrome")


def open_window(url: str) -> subprocess.Popen | None:
    exe = find_browser()
    if not exe:
        import webbrowser
        webbrowser.open(url)
        return None
    # vlastný profil = samostatný proces, ktorý skončí, keď zavrieš okno
    prof = Path(os.environ.get("LOCALAPPDATA", str(ROOT))) / "LaVide" / "okno"
    return subprocess.Popen([exe, f"--app={url}", f"--user-data-dir={prof}", "--window-size=1280,900",
                             "--no-first-run", "--no-default-browser-check", "--disable-features=Translate"])


def main() -> None:
    quiet_console()
    os.chdir(ROOT)
    sys.path.insert(0, str(ROOT))
    print(f"\n=== LaVide {time.strftime('%Y-%m-%d %H:%M:%S')} ===")
    import gui

    for k, v in gui.read_env().items():
        os.environ.setdefault(k, v)
    url = f"http://127.0.0.1:{gui.PORT}/"
    try:
        srv = gui.make_server(gui.PORT)
    except OSError:  # aplikácia už beží: len otvor ďalšie okno
        print("panel už beží, otváram okno")
        open_window(url)
        return
    threading.Thread(target=gui.buffer_auto, daemon=True).start()
    print(f"panel beží na {url}")
    win = open_window(url)
    if win is None:  # bez Edge/Chrome: beží, kým nevypneš panel tlačidlom „Vypnúť panel“
        srv.serve_forever()
        return
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    while win.poll() is None:
        time.sleep(1)
    while gui.JOB.get("bezi"):  # okno zavreté počas úlohy: nechaj ju dobehnúť
        time.sleep(5)
    print("okno zavreté, končím")
    srv.shutdown()


if __name__ == "__main__":
    main()
