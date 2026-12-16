"""LaVide – samoaktualizácia panela z GitHubu (vetva main), bez obsluhy.

Panel (gui.py, app.pyw) volá `aktualizuj()` pri štarte a potom každých 10 minút, keď nič nebeží.
Pravidlá (bezpečnosť má prednosť pred aktualizáciou):
  - kód sa posúva LEN dopredu na origin/main (fast-forward); vlastné commity kódu na PC sa nikdy neprepíšu, aktualizácia sa
    vtedy zastaví a v karte Stav je dôvod,
  - jediná výnimka: commity panela s dátami (len súbory v strategy/, napr. „Ovládací panel: …“), ktoré ešte nie sú v main,
    sa preložia na main (rebase) a pošlú do main; pri akomkoľvek konflikte sa všetko vráti, ako bolo,
  - neuložené zmeny v sledovaných súboroch (config.yaml, strategy/…) sa odložia a po aktualizácii vrátia; keď sa nedajú vrátiť
    bez konfliktu, celá aktualizácia sa vráti späť a zmeny ostanú presne ako boli,
  - nesledované a ignorované súbory (footage/, output/, .env, katalóg) git nikdy nemaže ani neprepisuje; keď by ich nová
    verzia prepísala, git aktualizáciu odmietne,
  - panel, ktorý beží na inej vetve (napr. claude/…), sa prepne na main, len keď je jej obsah už celý v main.

Výsledok poslednej kontroly je v aktualizacia-stav.json (karta Stav ukazuje čas kontroly a verziu).

Ručne (prvé nasadenie alebo keď panel nebeží):
    python aktualizacia.py teraz      # počká, kým panel nič nerobí, aktualizuje a panel reštartuje
    python aktualizacia.py kontrola   # len aktualizuje kód, panel nereštartuje
"""
from __future__ import annotations

import datetime as dt
import json
import os
import subprocess
import sys
import time
from pathlib import Path

try:
    ROOT = Path(__file__).resolve().parent
except NameError:   # spustené cez exec (prvé nasadenie: kód zo vzdialeného main, priečinok = aktuálny)
    ROOT = Path.cwd()

VETVA = "main"
STAV_NAZOV = "aktualizacia-stav.json"
DATA = ("strategy/",)                    # dáta panela: commity len s týmito súbormi smú prejsť cez rebase
BEZ_RESTARTU = ("strategy/", "docs/")    # zmena len tu (a v .md) nepotrebuje reštart panela
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) if os.name == "nt" else 0
_NACITANY: dict[str, str] = {}           # commit, z ktorého bol kód panela načítaný (pri štarte)


class Chyba(Exception):
    pass


def _git(root: Path, *args: str, timeout: float = 120, check: bool = False) -> subprocess.CompletedProcess:
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0", GIT_MERGE_AUTOEDIT="no", LC_ALL="C", LANG="C")
    kw = {"creationflags": NO_WINDOW} if NO_WINDOW else {}
    r = subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, encoding="utf-8", errors="replace",
                       timeout=timeout, env=env, **kw)
    if check and r.returncode != 0:
        raise Chyba(f"git {args[0]}: {(r.stderr or r.stdout).strip()[:300]}")
    return r


def _out(root: Path, *args: str, timeout: float = 60) -> str:
    r = _git(root, *args, timeout=timeout)
    return r.stdout.strip() if r.returncode == 0 else ""


def _identita(root: Path) -> list[str]:
    """Stash a rebase vytvárajú commity: bez nastaveného mena v gite by zlyhali."""
    if _out(root, "config", "user.email") and _out(root, "config", "user.name"):
        return []
    return ["-c", "user.name=LaVide panel", "-c", "user.email=lavide-panel@localhost"]


def _je_predok(root: Path, a: str, b: str) -> bool:
    return _git(root, "merge-base", "--is-ancestor", a, b).returncode == 0


def _subory(root: Path, a: str, b: str) -> list[str]:
    return [x for x in _out(root, "diff", "--name-only", a, b).splitlines() if x]


def _len_data(subory: list[str]) -> bool:
    return bool(subory) and all(s.startswith(DATA) for s in subory)


def _rozrobene(root: Path) -> str:
    gd = Path(_out(root, "rev-parse", "--absolute-git-dir") or root / ".git")
    for n, txt in (("rebase-merge", "rebase"), ("rebase-apply", "rebase"), ("MERGE_HEAD", "zlúčenie"), ("CHERRY_PICK_HEAD", "cherry-pick")):
        if (gd / n).exists():
            return txt
    return ""


def stav_subor(root: Path = ROOT) -> Path:
    return root / STAV_NAZOV


def citaj_stav(root: Path = ROOT) -> dict:
    try:
        return json.loads(stav_subor(root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _zapis_stav(root: Path, **kw) -> dict:
    st = citaj_stav(root) | kw
    try:
        tmp = stav_subor(root).with_suffix(".tmp")
        tmp.write_text(json.dumps(st, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(stav_subor(root))
    except OSError:
        pass
    return st


def teraz() -> str:
    return dt.datetime.now().isoformat(timespec="seconds")


def git_pripraveny(root: Path = ROOT) -> bool:
    try:
        return (root / ".git").exists() and _git(root, "--version", timeout=20).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def zapamataj(root: Path = ROOT) -> str:
    """Zapamätá commit, z ktorého panel práve načítal kód (volá sa pri štarte panela)."""
    try:
        _NACITANY["commit"] = _out(root, "rev-parse", "HEAD") if git_pripraveny(root) else ""
    except (OSError, subprocess.SubprocessError):
        _NACITANY["commit"] = ""
    return _NACITANY["commit"]


def treba_restart(root: Path = ROOT) -> list[str]:
    """Súbory s kódom, ktoré sa zmenili od štartu panela (prázdne = reštart netreba)."""
    start = _NACITANY.get("commit")
    if not start:
        return []
    head = _out(root, "rev-parse", "HEAD")
    if not head or head == start:
        return []
    return [s for s in _subory(root, start, head) if not s.startswith(BEZ_RESTARTU) and not s.endswith(".md")]


def zmenene_od_startu(root: Path, subor: str) -> bool:
    start, head = _NACITANY.get("commit"), _out(root, "rev-parse", "HEAD")
    return bool(start and head and start != head and subor in _subory(root, start, head))


# ------------------------------------------------------------------ samotná aktualizácia


def aktualizuj(root: Path = ROOT, vetva: str = VETVA, fetch: bool = True) -> dict:
    """Jedna kontrola a (ak treba) aktualizácia na origin/<vetva>. Nikdy nevyhodí výnimku, vráti a uloží výsledok:
    {vysledok: aktualne|aktualizovane|zablokovane|chyba|bez_git, sprava, commit, vetva, zmenene}."""
    if not git_pripraveny(root):
        return _zapis_stav(root, posledna_kontrola=teraz(), vysledok="bez_git", sprava="Priečinok nie je git projekt, aktualizácia je vypnutá.")
    try:
        r = _aktualizuj(root, vetva, fetch)
    except subprocess.TimeoutExpired:
        r = {"vysledok": "chyba", "sprava": "Git neodpovedal včas (pomalý internet?). Skúsim znova o 10 minút."}
    except (Chyba, OSError, subprocess.SubprocessError) as e:
        r = {"vysledok": "chyba", "sprava": str(e)[:300]}
    head = _out(root, "rev-parse", "--short", "HEAD")
    extra = {"posledna_aktualizacia": teraz(), "z": r.get("z", ""), "na": head} if r["vysledok"] == "aktualizovane" else {}
    return _zapis_stav(root, posledna_kontrola=teraz(), commit=head, vetva=_out(root, "symbolic-ref", "--short", "-q", "HEAD"),
                       zmenene=r.get("zmenene", []), **{k: v for k, v in r.items() if k in ("vysledok", "sprava")}, **extra)


def _aktualizuj(root: Path, vetva: str, fetch: bool) -> dict:
    ciel_ref = f"refs/remotes/origin/{vetva}"
    if fetch:
        f = _git(root, "fetch", "--quiet", "origin", f"+refs/heads/{vetva}:{ciel_ref}", timeout=240)
        if f.returncode != 0:
            return {"vysledok": "chyba", "sprava": "Novinky z GitHubu sa nepodarilo stiahnuť (internet alebo prihlásenie): "
                    + (f.stderr or f.stdout).strip()[-200:]}
    if (rr := _rozrobene(root)):
        return {"vysledok": "zablokovane", "sprava": f"V projekte je rozrobený {rr} (git). Aktualizácia čaká, kým sa dokončí."}
    head = _out(root, "rev-parse", "HEAD")
    ciel = _out(root, "rev-parse", ciel_ref)
    if not head or not ciel:
        return {"vysledok": "chyba", "sprava": f"Nenašiel som vetvu {vetva} na GitHube."}
    teraz_vetva = _out(root, "symbolic-ref", "--short", "-q", "HEAD")
    lok_main = _out(root, "rev-parse", "--verify", "-q", f"refs/heads/{vetva}")
    if teraz_vetva != vetva and lok_main and not _je_predok(root, lok_main, head) and not _je_predok(root, lok_main, ciel):
        return {"vysledok": "zablokovane", "sprava": f"Lokálna vetva {vetva} má vlastné commity a panel beží na {teraz_vetva or 'odpojenom commite'}. "
                "Nič som nemenil, treba to vyriešiť v projekte."}

    if head == ciel or _je_predok(root, ciel, head):
        rezim = "nic"           # aktuálne (prípadne s neodoslanými dátami panela, tie pošle synchronizácia)
        if head != ciel and not _len_data(_subory(root, ciel, head)):
            return {"vysledok": "zablokovane", "sprava": "Na PC sú commity kódu, ktoré nie sú v main. Nič som nemenil."}
    elif _je_predok(root, head, ciel):
        rezim = "ff"
    else:
        baza = _out(root, "merge-base", head, ciel)
        if not baza or not _len_data(_subory(root, baza, head)):
            return {"vysledok": "zablokovane", "sprava": "Na PC sú vlastné zmeny kódu, ktoré nie sú v main (vetva "
                    f"{teraz_vetva or '?'}). Nič som neprepísal; aktualizácia čaká na vyriešenie v projekte."}
        rezim = "rebase"

    if rezim == "nic":
        if teraz_vetva != vetva:   # rovnaký obsah, len iná vetva: prepnutie nemení ani jeden súbor
            _git(root, "checkout", "-q", "-B", vetva, timeout=60, check=True)
            _git(root, "branch", "-q", f"--set-upstream-to=origin/{vetva}", vetva)
            return {"vysledok": "aktualne", "sprava": f"Kód je aktuálny, panel prepnutý z vetvy {teraz_vetva or '(bez vetvy)'} na {vetva}."}
        if _out(root, "rev-parse", "--abbrev-ref", "-q", f"{vetva}@{{upstream}}") != f"origin/{vetva}":
            _git(root, "branch", "-q", f"--set-upstream-to=origin/{vetva}", vetva)
        return {"vysledok": "aktualne", "sprava": "Kód je aktuálny."}

    ident = _identita(root)
    spinave = bool(_out(root, "status", "--porcelain", "--untracked-files=no"))
    if spinave:
        _git(root, *ident, "stash", "push", "-q", "-m", "lavide-aktualizacia", timeout=120, check=True)

    def vrat(dovod: str) -> dict:
        """Všetko späť: pôvodná vetva, pôvodný commit, lokálna main, neuložené zmeny."""
        if _rozrobene(root) == "rebase":
            _git(root, "rebase", "--abort")
        if teraz_vetva:
            _git(root, "checkout", "-q", "-f", teraz_vetva)
            _git(root, "reset", "-q", "--hard", head)
        else:
            _git(root, "checkout", "-q", "-f", head)
        if teraz_vetva != vetva:
            if lok_main:
                _git(root, "branch", "-q", "-f", vetva, lok_main)
            else:
                _git(root, "branch", "-q", "-D", vetva)
        if spinave:
            _git(root, "stash", "pop", "-q")
        return {"vysledok": "zablokovane", "sprava": dovod}

    try:
        if rezim == "ff":
            if teraz_vetva == vetva:
                _git(root, "merge", "-q", "--ff-only", ciel_ref, timeout=180, check=True)
            else:
                _git(root, "checkout", "-q", "-B", vetva, ciel_ref, timeout=180, check=True)
        else:
            _git(root, *ident, "rebase", "-q", ciel_ref, timeout=300, check=True)
            if teraz_vetva != vetva:
                _git(root, "checkout", "-q", "-B", vetva, timeout=60, check=True)
    except Chyba as e:
        return vrat("Nová verzia by prepísala súbory na PC, nič som nezmenil. " + str(e)[:200])
    _git(root, "branch", "-q", f"--set-upstream-to=origin/{vetva}", vetva)
    if spinave:
        a = _git(root, "stash", "apply", "-q", timeout=120)
        if a.returncode != 0:
            _git(root, "reset", "-q", "--hard")   # konfliktné odloženie sa zahodí z pracovnej kópie; odložené ostáva v stash
            return vrat("Tvoje neuložené zmeny (napr. config.yaml) sa bijú s novou verziou. Nechal som všetko po starom.")
        _git(root, "stash", "drop", "-q")
    out = {"vysledok": "aktualizovane", "z": head[:7], "zmenene": _subory(root, head, "HEAD")[:200]}
    if rezim == "rebase":   # dáta panela, ktoré neboli v main, idú hneď do main (inak ich synchronizácia pošle neskôr)
        p = _git(root, "push", "-q", "origin", f"HEAD:refs/heads/{vetva}", timeout=180)
        out["sprava"] = "Aktualizované; dáta panela preložené na main" + ("." if p.returncode == 0 else " (odošlú sa pri synchronizácii).")
    else:
        out["sprava"] = f"Aktualizované z {head[:7]} na {_out(root, 'rev-parse', '--short', 'HEAD')}."
    return out


# ------------------------------------------------------------------ ručné spustenie (prvé nasadenie)


def _panel(url: str, cesta: str, data: bytes | None = None, timeout: float = 8) -> dict | None:
    import urllib.request
    try:
        req = urllib.request.Request(url + cesta, data=data, method="POST" if data is not None else "GET",
                                     headers={"Content-Type": "application/json", "X-LaVide": "1"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8") or "{}")
    except Exception:  # noqa: BLE001
        return None


def _panel_bezi_uloha(url: str) -> bool | None:
    """None = panel nebeží, True = robí úlohu, False = nič nerobí."""
    j = _panel(url, "api/stav", timeout=20)
    if j is None:
        return None if _panel(url, "api/zije") is None else True
    b = j.get("beh") or {}
    return bool(b.get("bezi") or j.get("fronta"))


def _spusti_panel(root: Path) -> None:
    if os.name == "nt":
        exe = root / ".venv" / "Scripts" / "pythonw.exe"
        if not exe.exists():
            exe = Path(sys.executable).with_name("pythonw.exe")
        subprocess.Popen([str(exe), str(root / "app.pyw")], cwd=root, close_fds=True,
                         creationflags=0x00000008 | 0x00000200)   # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    else:
        print("Panel spusti znova (Linux/VM: služba lavide-panel sa po vypnutí spustí sama).")


def _zavri_stare_okno() -> None:
    """Okno panela (Edge s profilom LaVide\\okno) zostalo napojené na vypnutý panel: zavrie sa, nový panel otvorí nové."""
    if os.name != "nt":
        return
    ps = ("Get-CimInstance Win32_Process -Filter \"Name='msedge.exe' OR Name='chrome.exe'\" | "
          "Where-Object { $_.CommandLine -like '*LaVide\\okno*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }")
    subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, timeout=60, creationflags=NO_WINDOW)


def cli(argv: list[str]) -> int:
    prikaz = argv[0] if argv else "teraz"
    root = ROOT
    url = "http://127.0.0.1:8766/"
    if prikaz not in ("teraz", "kontrola"):
        print(__doc__)
        return 2
    if prikaz == "teraz":
        t0 = time.time()
        while _panel_bezi_uloha(url) and time.time() - t0 < 4 * 3600:
            print(f"{time.strftime('%H:%M')} Panel práve robí úlohu, počkám, kým skončí (okno nechaj otvorené) ...")
            time.sleep(60)
    r = aktualizuj(root)
    print(f"Aktualizácia: {r.get('vysledok')} · {r.get('sprava')} · verzia {r.get('commit')} (vetva {r.get('vetva') or '?'})")
    if r.get("vysledok") in ("zablokovane", "chyba", "bez_git"):
        print("Panel som nereštartoval. Pošli tento výpis Claude v projekte.")
        return 1
    if prikaz == "kontrola":
        return 0
    if _panel_bezi_uloha(url) is not None:
        print("Vypínam panel so starým kódom ...")
        _panel(url, "api/vypni", b"{}")
        for _ in range(60):
            time.sleep(1)
            if _panel(url, "api/zije") is None:
                break
        _zavri_stare_okno()
        time.sleep(2)
    print("Spúšťam panel s novým kódom ...")
    _spusti_panel(root)
    print("Hotovo. Odteraz sa panel aktualizuje sám (pri štarte a každých 10 minút). Toto okno môžeš zavrieť.")
    return 0


if __name__ == "__main__":
    sys.exit(cli(sys.argv[1:]))
