"""LaVide – samoaktualizácia panela z GitHubu (vetva main), bez obsluhy.

Panel (gui.py, app.pyw) volá `aktualizuj()` pri štarte a potom každých 10 minút, keď nič nebeží.
Pravidlá (aktualizácia sa nikdy nezablokuje a nič sa nestratí):
  - panel vždy skončí na origin/main (aj z inej vetvy, napr. claude/…),
  - predtým sa všetko lokálne zálohuje: commity, ktoré nie sú v main, do vetvy zaloha/<čas>; zmenené súbory (aj neuložené)
    a nesledované súbory, ktoré by main prepísal, do zaloha-aktualizacie/<čas>/ (mimo gitu),
  - lokálne zmeny sa potom vrátia: súbor, ktorý main nezmenil, ostane tvoj; zmenený na oboch stranách sa zlúči
    (dáta v strategy/: oba riadky; nastavenia .yaml: po riadkoch, pri spore tvoja hodnota; staršia kópia z main = main; kód: verzia z main, tvoja je v zálohe),
  - ignorované súbory (footage/, output/, .env, katalóg) sa nikdy nemažú ani neprepisujú.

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
ZALOHA = "zaloha-aktualizacie"           # kópie lokálnych súborov pred aktualizáciou (mimo gitu)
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
                       zmenene=r.get("zmenene", []), **{k: v for k, v in r.items() if k in ("vysledok", "sprava", "zaloha")}, **extra)


def _aktualizuj(root: Path, vetva: str, fetch: bool) -> dict:
    ciel_ref = f"refs/remotes/origin/{vetva}"
    if fetch:
        f = _git(root, "fetch", "--quiet", "origin", f"+refs/heads/{vetva}:{ciel_ref}", timeout=240)
        if f.returncode != 0:
            return {"vysledok": "chyba", "sprava": "Novinky z GitHubu sa nepodarilo stiahnuť (internet alebo prihlásenie): "
                    + (f.stderr or f.stdout).strip()[-200:]}
    head = _out(root, "rev-parse", "HEAD")
    ciel = _out(root, "rev-parse", ciel_ref)
    if not head or not ciel:
        return {"vysledok": "chyba", "sprava": f"Nenašiel som vetvu {vetva} na GitHube."}
    teraz_vetva = _out(root, "symbolic-ref", "--short", "-q", "HEAD")
    rozrobene = _rozrobene(root)
    if not rozrobene and (head == ciel or _je_predok(root, ciel, head)) \
            and (head == ciel or _len_data(_subory(root, ciel, head))):
        # aktuálne (prípadne s neodoslanými dátami panela, tie pošle synchronizácia)
        if teraz_vetva != vetva:   # rovnaký obsah, len iná vetva: prepnutie nemení ani jeden súbor
            _git(root, "checkout", "-q", "-B", vetva, timeout=60, check=True)
            _git(root, "branch", "-q", f"--set-upstream-to=origin/{vetva}", vetva)
            return {"vysledok": "aktualne", "sprava": f"Kód je aktuálny, panel prepnutý z vetvy {teraz_vetva or '(bez vetvy)'} na {vetva}."}
        if _out(root, "rev-parse", "--abbrev-ref", "-q", f"{vetva}@{{upstream}}") != f"origin/{vetva}":
            _git(root, "branch", "-q", f"--set-upstream-to=origin/{vetva}", vetva)
        return {"vysledok": "aktualne", "sprava": "Kód je aktuálny."}
    return _prejdi_na_main(root, vetva, ciel_ref, head, teraz_vetva, rozrobene)


def _citaj(p: Path) -> bytes | None:
    try:
        return p.read_bytes()
    except OSError:
        return None


def _blob(root: Path, rev: str, cesta: str) -> bytes | None:
    kw = {"creationflags": NO_WINDOW} if NO_WINDOW else {}
    r = subprocess.run(["git", "show", f"{rev}:{cesta}"], cwd=root, capture_output=True, timeout=60, **kw)
    return r.stdout if r.returncode == 0 else None


def _lf(b: bytes | None) -> bytes | None:
    return None if b is None else b.replace(b"\r\n", b"\n")


def _yaml_ok(b: bytes) -> bool:
    try:
        import yaml
        yaml.safe_load(b.decode("utf-8"))
        return True
    except ImportError:
        return True
    except Exception:  # noqa: BLE001
        return False


def _vyries_spory(text: bytes) -> bytes:
    """Spory v nastaveniach (výstup merge-file --diff3) po riadkoch: riadok, ktorý zmenil len PC, ostane z PC; ktorý zmenil
    len main, je z main; zmenený na oboch stranách = tvoje nastavenie z PC. Keď sa bloky líšia počtom riadkov, platí main."""
    out, blok, cast = [], {"o": [], "z": [], "m": []}, ""
    for riadok in text.split(b"\n"):
        if riadok.startswith(b"<<<<<<< ") and not cast:
            cast = "o"
        elif riadok.startswith(b"||||||| ") and cast == "o":
            cast = "z"
        elif riadok == b"=======" and cast in ("o", "z"):
            cast = "m"
        elif riadok.startswith(b">>>>>>> ") and cast == "m":
            o, z, m = blok["o"], blok["z"], blok["m"]
            if len(o) == len(m) == len(z):
                out += [oi if mi == zi else (mi if oi == zi else oi) for oi, zi, mi in zip(o, z, m)]
            elif len(o) == len(m):
                out += o
            else:
                out += m
            blok, cast = {"o": [], "z": [], "m": []}, ""
        elif cast:
            blok[cast].append(riadok)
        else:
            out.append(riadok)
    return b"\n".join(out)


def _stara_kopia(root: Path, ciel_ref: str, cesta: str, obsah: bytes) -> bool:
    """Lokálny súbor je len staršia verzia z histórie main (nie tvoja zmena)?"""
    hl = _lf(obsah)
    for h in _out(root, "log", "--format=%H", "-n", "300", ciel_ref, "--", cesta).splitlines():
        if _lf(_blob(root, h, cesta)) == hl:
            return True
    return False


def _zluc(root: Path, cesta: str, nase: bytes, baza: bytes | None, ich: bytes) -> tuple[bytes, str]:
    """Obe strany zmenili ten istý súbor. Dáta (strategy/): oba riadky ostanú (union). Nastavenia (.yaml/.json/.env…):
    3-cestné zlúčenie, pri spore vyhráva hodnota z PC (tvoje nastavenie). Kód: verzia z main (tvoja je v zálohe)."""
    import tempfile
    ext = Path(cesta).suffix.lower()
    data = cesta.startswith(DATA) and ext in (".csv", ".md", ".txt", ".tsv", ".jsonl", ".log")
    nastavenie = ext in (".yaml", ".yml", ".ini", ".cfg", ".toml")
    if not (data or nastavenie) or b"\0" in nase[:8000] or b"\0" in ich[:8000]:
        return ich, "z main (tvoja verzia je v zálohe)"
    with tempfile.TemporaryDirectory() as d:
        a, o, b = Path(d) / "a", Path(d) / "o", Path(d) / "b"
        a.write_bytes(_lf(nase)); o.write_bytes(_lf(baza) or b""); b.write_bytes(_lf(ich))
        kw = {"creationflags": NO_WINDOW} if NO_WINDOW else {}
        r = subprocess.run(["git", "merge-file", "-p", "--union" if data else "--diff3", str(a), str(o), str(b)],
                           capture_output=True, timeout=60, **kw)
        vysl = r.stdout if r.returncode >= 0 else b""
    if vysl and nastavenie:
        vysl = _vyries_spory(vysl)
    if not vysl or (nastavenie and not _yaml_ok(vysl)):
        return ich, "z main (zlúčenie nevyšlo, tvoja verzia je v zálohe)"
    if b"\r\n" in ich or b"\r\n" in nase:
        vysl = vysl.replace(b"\n", b"\r\n")
    return vysl, "zlúčené" if data else "zlúčené (pri spore tvoje nastavenie)"


def _prejdi_na_main(root: Path, vetva: str, ciel_ref: str, head: str, teraz_vetva: str, rozrobene: str) -> dict:
    """Nikdy nezostane zablokovaná: všetko lokálne sa zálohuje (git vetva + kópie súborov), panel prejde na main
    a lokálne zmeny sa do neho vrátia: nezmenené v main ostanú tvoje, zmenené na oboch stranách sa zlúčia."""
    znacka = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    zaloha = root / ZALOHA / znacka
    poznamky: list[str] = []
    if rozrobene:   # rozrobený rebase/zlúčenie z minulosti: obsah ostane v zálohe, git sa upratal
        for p in (["rebase", "--abort"], ["merge", "--abort"], ["cherry-pick", "--abort"]):
            _git(root, *p)
        poznamky.append(f"zrušený rozrobený {rozrobene}")
        head = _out(root, "rev-parse", "HEAD")
    baza = _out(root, "merge-base", head, ciel_ref) or head
    if not _je_predok(root, head, ciel_ref):   # commity, ktoré nie sú v main: ostanú vo vetve zálohy
        _git(root, "branch", "-q", "-f", f"zaloha/{znacka}", head)
        poznamky.append(f"commity z PC uložené vo vetve zaloha/{znacka}")
    lok_main = _out(root, "rev-parse", "--verify", "-q", f"refs/heads/{vetva}")
    if lok_main and teraz_vetva != vetva and not _je_predok(root, lok_main, ciel_ref):
        _git(root, "branch", "-q", "-f", f"zaloha/{znacka}-{vetva}", lok_main)
    # lokálne zmeny oproti spoločnému základu: neodoslané commity aj neuložené úpravy
    zmenene = [x for x in _out(root, "diff", "--name-only", "--no-renames", baza).splitlines() if x]
    lokalne = {c: _citaj(root / c) for c in zmenene}
    v_main = set(_out(root, "ls-tree", "-r", "--name-only", ciel_ref).splitlines())
    nesledovane = [x for x in _out(root, "ls-files", "--others", "--exclude-standard").splitlines() if x in v_main]
    for c in set(zmenene) | set(nesledovane):
        b = _citaj(root / c)
        if b is not None:
            (zaloha / c).parent.mkdir(parents=True, exist_ok=True)
            (zaloha / c).write_bytes(b)
    _git(root, "checkout", "-q", "-f", "-B", vetva, ciel_ref, timeout=300, check=True)
    _git(root, "branch", "-q", f"--set-upstream-to=origin/{vetva}", vetva)
    vratene, zlucene, z_main = [], [], []
    for c in zmenene:
        nase, zaklad, ich = lokalne[c], _blob(root, baza, c), _blob(root, ciel_ref, c)
        if _lf(nase) == _lf(ich):
            continue
        ciel = root / c
        if _lf(ich) == _lf(zaklad):          # main súbor nezmenil: platí verzia z PC
            if nase is None:
                ciel.unlink(missing_ok=True)
            else:
                ciel.parent.mkdir(parents=True, exist_ok=True)
                ciel.write_bytes(nase)
            vratene.append(c)
        elif _lf(nase) == _lf(zaklad):       # PC súbor nezmenil: platí main (už je na disku)
            continue
        elif nase is None or ich is None:     # jedna strana zmazala, druhá zmenila: platí main, PC je v zálohe
            z_main.append(c)
        elif _stara_kopia(root, ciel_ref, c, nase):   # na PC len staršia kópia z main: platí main
            z_main.append(c)
        else:
            obsah, ako = _zluc(root, c, nase, zaklad, ich)
            ciel.write_bytes(obsah)
            (zlucene if ako.startswith("zlúčené") else z_main).append(c)
    if nesledovane:
        z_main += nesledovane
    sprava = f"Aktualizované z {head[:7]} na {_out(root, 'rev-parse', '--short', 'HEAD')} (vetva {vetva})."
    if vratene:
        sprava += f" Tvoje zmeny ponechané: {', '.join(vratene[:6])}{' …' if len(vratene) > 6 else ''}."
    if zlucene:
        sprava += f" Zlúčené: {', '.join(zlucene[:6])}."
    if z_main:
        sprava += f" Prevzaté z main (tvoja verzia v {ZALOHA}/{znacka}): {', '.join(z_main[:6])}."
    if poznamky:
        sprava += " " + "; ".join(poznamky) + "."
    return {"vysledok": "aktualizovane", "z": head[:7], "sprava": sprava, "zaloha": str(zaloha) if zaloha.exists() else "",
            "zmenene": _subory(root, head, "HEAD")[:200]}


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
