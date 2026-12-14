"""LaVide ako normálna aplikácia: vlastné okno, bez čierneho cmd okna.

Spúšťa sa cez pythonw.exe (ikona LaVide na ploche a v ponuke Štart, alebo gui.bat). Vnútri beží ten istý
ovládací panel (gui.py) na http://127.0.0.1:8766/, len sa zobrazí v samostatnom okne Microsoft Edge
v režime aplikácie (bez panela s adresou a kariet). Zavretím okna sa aplikácia vypne (pozná to podľa signálu z okna, nie podľa procesu Edge); ak práve beží úloha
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


def open_window(url: str) -> None:
    exe = find_browser()
    if not exe:
        import webbrowser
        webbrowser.open(url)
        return
    # vlastný profil: okno bez kariet a záložiek, oddelené od tvojho bežného Edge
    prof = Path(os.environ.get("LOCALAPPDATA", str(ROOT))) / "LaVide" / "okno"
    subprocess.Popen([exe, f"--app={url}", f"--user-data-dir={prof}", "--window-size=1280,900",
                             "--no-first-run", "--no-default-browser-check", "--disable-features=Translate"])


def message(text: str) -> None:
    """Zrozumiteľná správa v okne (pythonw nemá konzolu)."""
    print(text)
    try:
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, text, "LaVide", 0x40)
    except Exception:  # noqa: BLE001
        pass


def panel_running(url: str) -> bool:
    """Beží už na porte panel LaVide (aj starší, ktorý nemá /api/zije)?"""
    import urllib.request
    for path in ("api/zije", ""):
        try:
            with urllib.request.urlopen(url + path, timeout=3) as r:
                if path or b"LaVide" in r.read(4000):
                    return True
        except Exception:  # noqa: BLE001
            continue
    return False


def wait_until_closed(gui, th: threading.Thread, grace: float = 150.0) -> None:
    """Okno sa sleduje podľa „žijem“ z panela (každé 4 s) a hlásenia pri zavretí, nie podľa procesu Edge:
    Edge často odovzdá okno už bežiacemu procesu a hneď skončí. Minimalizované okno posiela „žijem“ zriedkavejšie,
    preto rezerva 150 s."""
    while True:
        time.sleep(2)
        now = time.time()
        closed = gui.CLOSED_AT > gui.LAST_SEEN and now - gui.CLOSED_AT > 6
        if closed or now - gui.LAST_SEEN > grace or not th.is_alive():  # zavreté okno alebo Vypnúť panel
            return


def main() -> None:
    quiet_console()
    os.chdir(ROOT)
    sys.path.insert(0, str(ROOT))
    print(f"\n=== LaVide {time.strftime('%Y-%m-%d %H:%M:%S')} ===")
    import gui

    for k, v in gui.read_env().items():
        os.environ.setdefault(k, v)
    url = f"http://127.0.0.1:{gui.PORT}/"
    if panel_running(url):  # druhý klik na ikonu alebo ešte beží starý panel v čiernom okne
        print("panel už beží, otváram okno")
        open_window(url)
        return
    try:
        srv = gui.make_server(gui.PORT)
    except OSError as e:
        if panel_running(url):  # aplikácia (alebo starý panel) už beží: len otvor okno
            print("panel už beží, otváram okno")
            open_window(url)
        else:
            message(f"Panel sa nedá spustiť: port {gui.PORT} používa iný program.\n\n{e}\n\n"
                    f"Reštartuj počítač a skús znova. Podrobnosti sú v {LOG}.")
        return
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    threading.Thread(target=gui.buffer_auto, daemon=True).start()
    print(f"panel beží na {url}")
    open_window(url)
    t0 = time.time()
    while not gui.LAST_SEEN and time.time() - t0 < 40:  # čakám, kým sa okno ozve
        time.sleep(0.5)
    if not gui.LAST_SEEN:
        print("okno sa neozvalo, otváram bežný prehliadač")
        import webbrowser
        webbrowser.open(url)
        while not gui.LAST_SEEN and time.time() - t0 < 120:
            time.sleep(1)
    if not gui.LAST_SEEN:
        message(f"Okno panela sa neotvorilo. Panel beží na {url}, otvor si ho v prehliadači.\n"
                f"Vypneš ho tlačidlom Vypnúť panel. Podrobnosti sú v {LOG}.")
        th.join()  # beží, kým ho nevypneš tlačidlom Vypnúť panel
        return
    print("okno je otvorené")
    wait_until_closed(gui, th)
    while gui.JOB.get("bezi"):  # okno zavreté počas úlohy: nechaj ju dobehnúť
        time.sleep(5)
    print("okno zavreté, končím")
    srv.shutdown()


if __name__ == "__main__":
    main()
