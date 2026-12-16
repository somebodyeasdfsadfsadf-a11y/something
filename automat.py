"""LaVide – automatika na pozadí: Plánovač úloh Windows (bez okna panela) alebo časovače systemd --user na Linuxe (VM).

    pythonw automat.py spusti <uloha>   # beh jednej úlohy (volá ho Plánovač); --hned = aj keď nie je na rade
    pythonw automat.py dobehni          # po prihlásení: spustí, čo sa zameškalo, keď bol PC vypnutý
    python  automat.py zapni [uloha]    # zaregistruje úlohy v Plánovači (priečinok \\LaVide\\)
    python  automat.py vypni [uloha]    # vypne úlohy (ostanú zaregistrované, dajú sa znova zapnúť)
    python  automat.py stav             # čo je zapnuté, kedy bežalo, s akým výsledkom

Úlohy robia presne to isté ako tlačidlá v paneli (gui.job_steps), každý beh sa zapíše do denníka
(strategy/dennik.csv), chyba sa ukáže v paneli (karta Automatika aj kontrola zdravia v Denníku).
Panel a automatika nikdy nebežia naraz: zdieľajú zámok automat.lock.
Úlohy bežia len keď si prihlásený (bez hesla); zameškané sa dobehnú po zapnutí PC (StartWhenAvailable + dobehni).
Týždenná dávka nič nezverejní: videá idú do Buffera až po tvojom ÁNO v karte Videá.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
STAV = ROOT / "automat-stav.json"
ZAMOK = ROOT / "automat.lock"
LOG = ROOT / "automat.log"
PRIECINOK = "\\LaVide\\"
ZAMOK_MAX_H = 8  # starší zámok = spadnutý beh, ignoruje sa

# kedy: časy (HH:MM), den = deň v týždni pre týždenné úlohy; interval_h = ako často má úloha bežať (pre dobehnutie)
ULOHY: dict[str, dict] = {
    "buffer": {"nazov": "Doplnenie Buffera", "kedy": "denne 6:00, 12:00, 16:00, 22:00",
               "casy": ["06:00", "12:00", "16:00", "22:00"], "interval_h": 6,
               "popis": "Zruší videá s NIE, zaradí videá, ktoré prešli oknom na veto (alebo majú ÁNO), a doplní frontu Buffera (Free drží 10 na účet). Účet s potlačeným dosahom dostane pauzu."},
    "metriky": {"nazov": "Metriky", "kedy": "denne 5:30", "casy": ["05:30"], "interval_h": 24,
                "popis": "Stiahne čísla z Bufferu, prepočíta váhy a štatistiku."},
    "model": {"nazov": "Týždenný model", "kedy": "nedeľa 8:00", "den": "Sunday", "casy": ["08:00"], "interval_h": 168,
              "popis": "Krok modelu (fázy, bandit, dosah) a report."},
    "tyzden": {"nazov": "Týždenná dávka", "kedy": "nedeľa 9:00", "den": "Sunday", "casy": ["09:00"], "interval_h": 168,
               "popis": "Vyrobí dávku na ďalší týždeň. Máš okno na NIE v karte Videá, potom ide von samo (alebo podľa režimu čaká na ÁNO)."},
    "cistenie": {"nazov": "Čistenie disku", "kedy": "denne 4:30", "casy": ["04:30"], "interval_h": 24,
                 "kedy_bez": "denne cez panel (po štarte a každých 6 h, ak je na rade)", "popis": "Zmaže nepotrebné a chybné súbory: staré vzorky a náhľady, zamietnuté videá, neplatné zostrihy, staré logy. Schválené, čakajúce a zverejnené videá, katalóg záberov a modely nechá."},
}
DOBEHNI = "dobehni"


# ------------------------------------------------------------------ stav a zámok


def citaj_stav(f: Path | None = None) -> dict:
    f = f or STAV
    try:
        return json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def zapis_stav(stav: dict, f: Path | None = None) -> None:
    f = f or STAV
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps(stav, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(f)


def zaznamenaj(uloha: str, vysledok: str, sprava: str = "", now: dt.datetime | None = None, f: Path | None = None) -> dict:
    stav = citaj_stav(f)
    t = (now or dt.datetime.now()).isoformat(timespec="minutes")
    s = stav.setdefault(uloha, {})
    s.update(posledny=t, vysledok=vysledok, sprava=sprava[:400])
    if vysledok == "ok":
        s["posledny_ok"] = t
    zapis_stav(stav, f)
    return stav


def na_rade(uloha: str, stav: dict, now: dt.datetime | None = None, cast: float = 1.0) -> bool:
    """Je úloha na rade? Áno, ak od posledného úspechu (alebo od zapnutia) prešlo aspoň cast × interval."""
    now = now or dt.datetime.now()
    s = stav.get(uloha) or {}
    od = s.get("posledny_ok") or s.get("zapnute")
    if not od:
        return False  # ešte nezapnutá: dobehnutie nesmie hneď vyrobiť dávku
    try:
        last = dt.datetime.fromisoformat(od)
    except ValueError:
        return True
    return now - last >= dt.timedelta(hours=ULOHY[uloha]["interval_h"] * cast)


TEP_MAX_S = 180   # držiteľ zámku ho „obnovuje“ každých 20 s; bez obnovy dlhšie než toto je zámok mŕtvy
TEP_KROK_S = 20
_tepy: dict[str, threading.Event] = {}


def zamok_info(f: Path | None = None) -> dict:
    """Kto drží zámok: {nazov, pid, od_s (ako dlho), tep_s (pred kým obnovil), zije, mrtvy}. Prázdny dict = nikto."""
    f = f or ZAMOK
    try:
        tep_s = time.time() - f.stat().st_mtime
        txt = f.read_text(encoding="utf-8").strip()
    except OSError:
        return {}
    pid, od, nazov = 0, None, txt
    prv = txt.split("|", 2)
    if len(prv) == 3 and prv[0].isdigit() and prv[1].isdigit():   # nový formát pid|čas|názov; starý je len názov
        pid, od, nazov = int(prv[0]), int(prv[1]), prv[2]
    import beh
    zije = beh.pid_zije(pid) if pid else None
    mrtvy = zije is False or tep_s > TEP_MAX_S or tep_s > ZAMOK_MAX_H * 3600
    return {"nazov": nazov or "iná úloha", "pid": pid, "od_s": int(time.time() - od) if od else None,
            "tep_s": int(tep_s), "zije": zije, "mrtvy": mrtvy}


def zamok_drzi(f: Path | None = None) -> str:
    """Názov behu, ktorý drží zámok, alebo ''. Zámok mŕtveho procesu alebo bez tepu sa ignoruje."""
    i = zamok_info(f)
    return "" if not i or i["mrtvy"] else i["nazov"]


def _tep(f: Path, obsah: str, stop: threading.Event) -> None:
    while not stop.wait(TEP_KROK_S):
        try:
            if f.read_text(encoding="utf-8") != obsah:
                return
            os.utime(f)
        except OSError:
            return


def zamkni(nazov: str, f: Path | None = None) -> bool:
    f = f or ZAMOK
    if zamok_drzi(f):
        return False
    try:
        f.unlink()  # starý (spadnutý) zámok
    except OSError:
        pass
    try:
        fd = os.open(f, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        return False
    obsah = f"{os.getpid()}|{int(time.time())}|{nazov}"
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(obsah)
    stop = threading.Event()
    stary = _tepy.pop(str(f), None)
    if stary:
        stary.set()
    _tepy[str(f)] = stop
    threading.Thread(target=_tep, args=(f, obsah, stop), daemon=True).start()
    return True


def odomkni(f: Path | None = None) -> None:
    f = f or ZAMOK
    stop = _tepy.pop(str(f), None)
    if stop:
        stop.set()
    try:
        f.unlink()
    except OSError:
        pass


# ------------------------------------------------------------------ beh


def tichy_beh() -> None:
    """pythonw: výpisy do automat.log, podprocesy (python, ffmpeg, git) bez blikajúcich okien."""
    if LOG.exists() and LOG.stat().st_size > 2_000_000:
        LOG.replace(LOG.with_suffix(".log.old"))
    if sys.stdout is None or "pythonw" in Path(sys.executable).name.lower():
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


def kroky(uloha: str, gui) -> tuple[str, list[tuple]]:
    """Kroky úlohy z tých istých definícií ako tlačidlá panela."""
    cfg = gui.load_cfg()
    ws = cfg.get("weekly_song") or ""
    nazov = "Automatika: " + ULOHY[uloha]["nazov"]
    if uloha == "buffer":
        steps = []
        if ws:  # do plánu to, čo prešlo oknom na veto a PR-bezpečnosťou; potom zruš NIE a vyrob za ne náhrady
            steps += [(l, c, True) for l, c, _ in gui.job_steps("zverejni", ws)[1]]
            steps.append(("Ruším zamietnuté videá v pláne a v Bufferi", [sys.executable, "lavide.py", "zrus", ws], True))
            steps.append(("Vyrábam náhrady za zamietnuté", [sys.executable, "lavide.py", "nahrad", ws], True))
        return nazov, steps + gui.job_steps("buffer")[1]
    if uloha == "tyzden":
        return nazov, gui.job_steps("tyzden", ws)[1]
    return nazov, gui.job_steps(uloha)[1]


def spusti(uloha: str, hned: bool = False, cakaj_min: int = 45) -> str:
    """Spustí úlohu, keď je na rade (alebo hned). Vráti ok | chyba | preskocene."""
    import gui
    for k, v in gui.read_env().items():
        os.environ.setdefault(k, v)
    if not hned and not na_rade(uloha, citaj_stav(), cast=0.5):
        print(f"{dt.datetime.now():%Y-%m-%d %H:%M} {uloha}: nedávno bežala, preskakujem")
        return "preskocene"
    nazov, steps = kroky(uloha, gui)
    koniec = time.time() + cakaj_min * 60
    while not zamkni(nazov):
        if time.time() > koniec:
            msg = f"Nespustila sa, {cakaj_min} min bežalo: {zamok_drzi()}. Skúsi sa nabudúce."
            zaznamenaj(uloha, "chyba", msg)
            gui.dennik.zapis("chyba", nazov, msg, "chyba")
            return "chyba"
        time.sleep(30)
    try:
        if not hned and not na_rade(uloha, citaj_stav(), cast=0.5):  # medzitým ju dobehol iný beh
            return "preskocene"
        print(f"{dt.datetime.now():%Y-%m-%d %H:%M} {nazov}")
        import beh, stav
        beh.zacni(stav.faza(nazov) or "planovanie", nazov, krok="automatika")
        gui.JOB.update(nazov=nazov, bezi=True, krok="", pokrok=None, riadky=[], vysledok="", sprava="")
        gui._run(nazov, steps, uloha)  # zapíše denník (ok/chyba s vysvetlením)
        ok = gui.JOB.get("vysledok") == "ok"
        tail = [ln for ln in gui.JOB.get("riadky", []) if ln.strip()][-15:]
        print("\n".join(tail))
        zaznamenaj(uloha, "ok" if ok else "chyba", "" if ok else gui.JOB.get("sprava", ""))
        return "ok" if ok else "chyba"
    except Exception as e:  # noqa: BLE001 – chyba musí skončiť v denníku, nie potichu
        zaznamenaj(uloha, "chyba", str(e))
        gui.dennik.zapis("chyba", nazov, str(e), "chyba")
        return "chyba"
    finally:
        try:
            import beh
            beh.skonci("ok" if gui.JOB.get("vysledok") == "ok" else "chyba", gui.JOB.get("sprava", "") or "")
        except Exception:  # noqa: BLE001 – tep nikdy nezhodí úlohu
            pass
        odomkni()


def dobehni() -> list[str]:
    """Po prihlásení: zapnuté úlohy, ktoré sú po termíne (PC bol vypnutý), v poradí metriky, model, dávka, Buffer."""
    zap = {u for u, s in planovac_stav().items() if s.get("zapnuta")}
    out = []
    for u in ("cistenie", "metriky", "model", "tyzden", "buffer"):
        if u in zap and na_rade(u, citaj_stav()):
            out.append(f"{u}: {spusti(u)}")
    return out


# ------------------------------------------------------------------ Plánovač úloh Windows


def ps(script: str, timeout: int = 60) -> subprocess.CompletedProcess:
    kw = {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)} if sys.platform.startswith("win") else {}
    return subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", script],
                          capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout, **kw)


def _q(s: str) -> str:
    return "'" + str(s).replace("'", "''") + "'"


def pythonw() -> Path:
    for p in (ROOT / ".venv" / "Scripts" / "pythonw.exe", Path(sys.executable).with_name("pythonw.exe")):
        if p.exists():
            return p
    return Path(sys.executable)


def registruj_skript(uloha: str, exe: Path | None = None) -> str:
    """PowerShell, ktorý zaregistruje jednu úlohu (aktuálny používateľ, bez hesla, dobehne zameškané)."""
    exe = exe or pythonw()
    if uloha == DOBEHNI:
        trig = "$t = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME; $t.Delay = 'PT3M'"
        args, popis = f'"{ROOT / "automat.py"}" dobehni', "LaVide: po prihlásení dobehne zameškané úlohy"
    else:
        u = ULOHY[uloha]
        if u.get("den"):
            trig = "$t = @(" + ",".join(f"(New-ScheduledTaskTrigger -Weekly -DaysOfWeek {u['den']} -At {_q(c)})" for c in u["casy"]) + ")"
        else:
            trig = "$t = @(" + ",".join(f"(New-ScheduledTaskTrigger -Daily -At {_q(c)})" for c in u["casy"]) + ")"
        args, popis = f'"{ROOT / "automat.py"}" spusti {uloha}', f"LaVide: {u['nazov']} ({u['kedy']})"
    return "; ".join([
        "$ErrorActionPreference = 'Stop'",
        trig,
        f"$a = New-ScheduledTaskAction -Execute {_q(exe)} -Argument {_q(args)} -WorkingDirectory {_q(ROOT)}",
        "$s = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries "
        "-ExecutionTimeLimit (New-TimeSpan -Hours 6) -MultipleInstances IgnoreNew",
        "$p = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive -RunLevel Limited",
        f"Register-ScheduledTask -TaskPath {_q(PRIECINOK)} -TaskName {_q(uloha)} -Action $a -Trigger $t -Settings $s "
        f"-Principal $p -Description {_q(popis)} -Force | Out-Null",
    ])


# ------------------------------------------------------------------ Linux: časovače systemd --user (VM)

def linux() -> bool:
    return sys.platform.startswith("linux")


def sctl(*args: str, timeout: int = 30) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(["systemctl", "--user", *args], capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as e:
        return subprocess.CompletedProcess(args, 127, "", str(e))


def ma_casovac(uloha: str) -> bool:
    """Úloha má vlastný časovač lavide-<úloha>.timer. Buffer ho nemá: dopĺňa ho panel sám (štart + každých 6 h)."""
    return uloha not in ("buffer", "cistenie")


def _cas(txt: str) -> str:
    """'Tue 2026-12-15 20:00:00 CET' -> '2026-12-15T20:00'; prázdne/n/a -> ''."""
    import re
    m = re.search(r"(\d{4}-\d\d-\d\d)[ T](\d\d:\d\d)", txt or "")
    return f"{m.group(1)}T{m.group(2)}" if m else ""


def casovace_stav() -> dict[str, dict]:
    """{uloha: {zapnuta, dalsi, posledny}} z `systemctl --user show lavide-<úloha>.timer`. Chýbajúci časovač = nenainštalovaný."""
    out: dict[str, dict] = {}
    for u in ULOHY:
        if not ma_casovac(u):
            continue
        r = sctl("show", f"lavide-{u}.timer", "-p", "LoadState", "-p", "ActiveState", "-p", "UnitFileState",
                 "-p", "NextElapseUSecRealtime", "-p", "LastTriggerUSec")
        kv = dict(ln.split("=", 1) for ln in (r.stdout or "").splitlines() if "=" in ln)
        if r.returncode or kv.get("LoadState", "not-found") == "not-found":
            out[u] = {"zapnuta": False, "nainstalovany": False, "dalsi": "", "posledny": ""}
            continue
        out[u] = {"zapnuta": kv.get("ActiveState") == "active", "nainstalovany": True,
                  "dalsi": _cas(kv.get("NextElapseUSecRealtime", "")), "posledny": _cas(kv.get("LastTriggerUSec", ""))}
    return out


def zapni_linux(ulohy: list[str], zap: bool) -> list[str]:
    chyby = []
    for u in ulohy:
        if not ma_casovac(u):
            continue
        r = sctl("enable" if zap else "disable", "--now", f"lavide-{u}.timer")
        if r.returncode:
            chyby.append(f"{u}: {(r.stderr or r.stdout).strip()[:300] or 'časovač sa nepodarilo ovládať'}")
    return chyby


def spusti_sluzbu(uloha: str) -> tuple[bool, str]:
    """Linux: spustí službu lavide-<úloha>.service (ako časovač). (False, ..) ak služba neexistuje, panel spustí úlohu sám."""
    if not ma_casovac(uloha) or sctl("cat", f"lavide-{uloha}.service").returncode:
        return False, ""
    r = sctl("start", "--no-block", f"lavide-{uloha}.service")
    if r.returncode:
        return False, (r.stderr or r.stdout).strip()[:300]
    return True, f"Spustené: {ULOHY[uloha]['nazov']} (výsledok bude v Denníku)"


def posledny_z_dennika(uloha: str, rows: list[dict] | None = None) -> dict:
    """Posledný beh úlohy z strategy/dennik.csv: {posledny, vysledok, sprava} (prázdne, ak ešte nebeželo)."""
    if rows is None:
        import dennik
        rows = dennik.citaj()
    n = ULOHY[uloha]["nazov"]
    mena = {n, "Automatika: " + n} | ({"Buffer"} if uloha == "buffer" else set())
    best = None
    for r in rows:
        if r.get("udalost") in mena and (best is None or r["cas"] >= best["cas"]):
            best = r
    return {"posledny": best["cas"], "vysledok": best["vysledok"], "sprava": best["detail"]} if best else {}


def zapni(ulohy: list[str] | None = None) -> list[str]:
    ulohy = ulohy or list(ULOHY)
    if linux():
        return zapni_linux(ulohy, True)
    chyby = []
    stav = citaj_stav()
    teraz = dt.datetime.now().isoformat(timespec="minutes")
    for u in ulohy + [DOBEHNI]:
        r = ps(registruj_skript(u))
        if r.returncode:
            chyby.append(f"{u}: {(r.stderr or r.stdout).strip()[:300]}")
        elif u in ULOHY:
            stav.setdefault(u, {}).setdefault("zapnute", teraz)
    zapis_stav(stav)
    return chyby


def vypni(ulohy: list[str] | None = None) -> list[str]:
    if linux():
        return zapni_linux(ulohy or list(ULOHY), False)
    ulohy = ulohy or list(ULOHY) + [DOBEHNI]
    chyby = []
    for u in ulohy:
        r = ps(f"Disable-ScheduledTask -TaskPath {_q(PRIECINOK)} -TaskName {_q(u)} | Out-Null")
        if r.returncode and "No MSFT_ScheduledTask" not in r.stderr:
            chyby.append(f"{u}: {r.stderr.strip()[:300]}")
    return chyby


def planovac_stav() -> dict[str, dict]:
    """{uloha: {zapnuta, dalsi}} z Plánovača úloh. Mimo Windows prázdne."""
    if not sys.platform.startswith("win"):
        return {}
    r = ps(f"Get-ScheduledTask -TaskPath {_q(PRIECINOK)} -ErrorAction SilentlyContinue | ForEach-Object {{ "
           "$i = $_ | Get-ScheduledTaskInfo; [pscustomobject]@{n=$_.TaskName; s=[string]$_.State; "
           "d=if($i.NextRunTime){$i.NextRunTime.ToString('yyyy-MM-ddTHH:mm')}else{''}} } | ConvertTo-Json -Compress")
    try:
        data = json.loads(r.stdout or "[]")
    except ValueError:
        return {}
    if isinstance(data, dict):
        data = [data]
    return {x["n"]: {"zapnuta": x["s"] != "Disabled", "dalsi": x["d"]} for x in data}


def prehlad() -> dict:
    """Pre panel: úlohy, ich stav v Plánovači a posledný beh."""
    lin = linux()
    pl, st = (casovace_stav() if lin else planovac_stav()), citaj_stav()
    try:
        rows = __import__("dennik").citaj() if lin else []
    except OSError:
        rows = []
    ulohy = []
    for k, u in ULOHY.items():
        s = st.get(k) or {}
        p = pl.get(k) or {}
        last = {"posledny": s.get("posledny", ""), "vysledok": s.get("vysledok", ""), "sprava": s.get("sprava", "")}
        extra = {}
        if lin:
            d = posledny_z_dennika(k, rows)
            if d and d["posledny"] >= last["posledny"]:
                last = d
            elif not last["posledny"] and p.get("posledny"):
                last["posledny"] = p["posledny"]
            if not ma_casovac(k):
                p = {"zapnuta": True, "dalsi": ""}
                extra = {"bez_casovaca": True, "kedy": ULOHY[k].get("kedy_bez", "pri štarte panela a každých 6 h")}
            elif not p.get("nainstalovany", True):
                extra = {"chyba_casovaca": f"časovač lavide-{k}.timer nie je nainštalovaný"}
        ulohy.append({"id": k, "nazov": u["nazov"], "kedy": u["kedy"], "popis": u["popis"],
                      "zapnuta": bool(p.get("zapnuta")), "dalsi": p.get("dalsi", ""), **last, **extra})
    try:
        import yaml
        pc = (yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8")) or {}).get("publish") or {}
    except Exception:  # noqa: BLE001
        pc = {}
    return {"windows": sys.platform.startswith("win"), "linux": lin, "ulohy": ulohy, "bezi": zamok_drzi(),
            "rezim": "auto" if str(pc.get("schvalovanie") or "ano").lower() == "auto" else "ano",
            "chyby": sum(1 for u in ulohy if u["vysledok"] == "chyba")}


def main(argv: list[str]) -> None:
    if not argv:
        sys.exit(__doc__)
    cmd, rest = argv[0], [a for a in argv[1:] if not a.startswith("--")]
    if cmd == "spusti" and rest and rest[0] in ULOHY:
        tichy_beh()
        os.chdir(ROOT)
        print(spusti(rest[0], hned="--hned" in argv))
    elif cmd == "dobehni":
        tichy_beh()
        os.chdir(ROOT)
        print(f"{dt.datetime.now():%Y-%m-%d %H:%M} dobehni: {dobehni() or 'nič nezameškané'}")
    elif cmd in ("zapni", "vypni"):
        chyby = (zapni if cmd == "zapni" else vypni)(rest or None)
        print("\n".join(chyby) or "hotovo")
        sys.exit(1 if chyby else 0)
    elif cmd == "stav":
        for u in prehlad()["ulohy"]:
            print(f"{u['nazov']:18} {'ZAP' if u['zapnuta'] else 'vyp'}  ďalší {u['dalsi'] or '-':16} "
                  f"posledný {u['posledny'] or '-'} {u['vysledok']}")
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
