"""LaVide – strážca (watchdog). Čistý kód, žiadne volanie AI. Beží z panela každých 10 min (alebo `python straz.py`).

Čo robí sám:
  1. Zaseknutý beh (proces žije, ale tep je starší ako limit) -> ukončí ho a označí na opätovné spustenie.
  2. Opakované chyby sťahovania -> opraví známu príčinu (chýbajúce stĺpce v ia_filmy) a označí na opätovné spustenie.
  3. Nulový prírastok nových klipov po dobu X hodín, hoci sťahovanie dobehlo -> upozornenie.
  4. Raz denne zapíše stručný stav (stav-beh/straz-denne.txt).
Upozornenie v paneli sa objaví len keď sa problém nevyriešil sám. Výsledok: stav-beh/straz.json (číta ho karta Stav).
"""
from __future__ import annotations

import datetime as dt
import json
import os
import signal
import sys
from pathlib import Path

import beh

NULOVY_PRIRASTOK_H = 24
MIN_NA_HLASOVANIE = 50     # pod týmto počtom nehlasovaných (a naozaj zobraziteľných) klipov sa sťahovanie spustí samo
PAUZA_HLADANIA_MIN = 20    # najskôr po takomto čase sa spustí ďalšie hľadanie, aby sa nezacyklilo
CHYBY_V_RADE = 3


def _citaj(f: Path):
    try:
        return json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _stav_subor(d: Path) -> Path:
    return d / "straz.json"


def zaseknute(d: Path, now: dt.datetime) -> list[dict]:
    """Behy so žijúcim procesom a starým tepom."""
    out = []
    for f in sorted(d.glob("*.json")) if d.is_dir() else []:
        if f.name in ("posledne.json", "straz.json"):
            continue
        r = _citaj(f)
        try:
            vek = (now - dt.datetime.fromisoformat(r["tep"])).total_seconds()
            pid = int(r.get("pid") or 0)
        except (TypeError, ValueError, KeyError):
            continue
        if vek > beh.ZIVY_MAX_S and beh.pid_zije(pid) and pid != os.getpid():
            out.append({"pid": pid, "faza": r.get("faza", ""), "nazov": r.get("nazov", ""), "subor": f})
    return out


def ukonci(pid: int) -> bool:
    try:
        os.kill(pid, signal.SIGTERM)
        return True
    except OSError:
        return False


def chyby_za_sebou(posledne: list[dict], faza: str = "stahovanie", n: int = CHYBY_V_RADE) -> list[dict]:
    rows = [r for r in posledne if r.get("faza") == faza][-n:]
    return rows if len(rows) == n and all(r.get("vysledok") == "chyba" for r in rows) else []


def oprav_schemu(con=None) -> bool:
    """Známa príčina tichého pádu hľadania: tabuľka ia_filmy bez stĺpcov zhoda/tagy/kolekcia."""
    try:
        import iarchiv
        import zabery
        con = con or zabery.connect()
        con.execute(iarchiv.SCHEMA)
        iarchiv._stlpce(con)
        con.commit()
        return True
    except Exception:  # noqa: BLE001
        return False


def posledny_prirastok(con) -> dt.datetime | None:
    try:
        r = con.execute("SELECT MAX(pridane) FROM klipy WHERE poskytovatel='internet-archive'").fetchone()[0]
        return dt.datetime.fromisoformat(r) if r else None
    except Exception:  # noqa: BLE001
        return None


def treba_hladat(con, d: Path, now: dt.datetime, prah: int = MIN_NA_HLASOVANIE) -> str:
    """Neprázdny text = treba spustiť hľadanie: málo klipov na hlasovanie a nič nebeží. Prázdny text = netreba."""
    if con is None:
        return ""
    try:
        import zabery
        zostava = zabery.counts(con)["zostava"]
    except Exception:  # noqa: BLE001
        return ""
    if zostava >= prah:
        return ""
    if beh.zive(d, now):
        return ""            # niečo už beží
    posl = (_citaj(_stav_subor(d)) or {}).get("posledne_hladanie", "")
    try:
        if posl and (now - dt.datetime.fromisoformat(posl)).total_seconds() < PAUZA_HLADANIA_MIN * 60:
            return ""
    except ValueError:
        pass
    return f"na hlasovanie je len {zostava} klipov (prah {prah}) a nič nebeží, spúšťam hľadanie"


def kontrola(d: Path | None = None, now: dt.datetime | None = None, con=None, ukonci_fn=ukonci, oprav_fn=oprav_schemu,
             limit_h: float = NULOVY_PRIRASTOK_H) -> dict:
    """Jedna kontrola. Vráti {'upozornenia': [...], 'opravy': [...], 'restart': [fazy]}; zapíše straz.json."""
    d = d or beh.DIR
    now = now or dt.datetime.now()
    upoz, opravy, restart = [], [], []
    for z in zaseknute(d, now):
        if ukonci_fn(z["pid"]):
            z["subor"].unlink(missing_ok=True)
            opravy.append(f"zaseknutý beh „{z['nazov']}“ (pid {z['pid']}) ukončený")
            restart.append(z["faza"])
        else:
            upoz.append(f"beh „{z['nazov']}“ je zaseknutý a nepodarilo sa ho ukončiť (pid {z['pid']})")
    posl = beh.posledne(d)
    zle = chyby_za_sebou(posl)
    if zle:
        prev = (_citaj(_stav_subor(d)) or {}).get("opravene_chyby_do", "")
        if zle[-1].get("koniec", "") > prev and oprav_fn():
            opravy.append("sťahovanie 3× zlyhalo: doplnená schéma ia_filmy, spustí sa znova")
            restart.append("stahovanie")
            prev = zle[-1].get("koniec", "")
        else:
            upoz.append("sťahovanie zlyháva opakovane: " + (zle[-1].get("sprava") or "bez správy"))
    else:
        prev = (_citaj(_stav_subor(d)) or {}).get("opravene_chyby_do", "")
    ok_stah = [r for r in posl if r.get("faza") == "stahovanie" and r.get("vysledok") == "ok"]
    if ok_stah and con is not None:
        p = posledny_prirastok(con)
        koniec = dt.datetime.fromisoformat(ok_stah[-1]["koniec"])
        if (now - koniec).total_seconds() < 3600 * limit_h and p is not None and (now - p).total_seconds() > 3600 * limit_h:
            upoz.append(f"sťahovanie beží, ale posledných {limit_h:g} h nepribudol žiadny nový klip")
    old = _citaj(_stav_subor(d)) or {}
    posledne_hladanie = old.get("posledne_hladanie", "")
    dovod = treba_hladat(con, d, now) if "stahovanie" not in restart else ""
    if dovod:
        opravy.append(dovod)
        restart.append("stahovanie")
    if "stahovanie" in restart:
        posledne_hladanie = now.isoformat(timespec="seconds")
    res = {"cas": now.isoformat(timespec="seconds"), "upozornenia": upoz, "opravy": opravy, "restart": restart,
           "opravene_chyby_do": prev, "posledne_hladanie": posledne_hladanie}
    res["denne"] = old.get("denne", "")
    if res["denne"] != now.date().isoformat() and now.hour >= 7:
        res["denne"] = now.date().isoformat()
        riadky = [f"LaVide strážca {res['denne']}",
                  f"behy sťahovania: {sum(1 for r in posl if r.get('faza') == 'stahovanie' and r.get('koniec', '') >= (now - dt.timedelta(days=1)).isoformat())} za 24 h",
                  f"upozornenia: {'; '.join(upoz) or 'žiadne'}", f"opravené samo: {'; '.join(opravy) or 'nič netreba'}"]
        try:
            (d / "straz-denne.txt").write_text("\n".join(riadky) + "\n", encoding="utf-8")
        except OSError:
            pass
    try:
        d.mkdir(parents=True, exist_ok=True)
        _stav_subor(d).write_text(json.dumps(res, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass
    return res


def citaj_stav(d: Path | None = None) -> dict:
    return _citaj(_stav_subor(d or beh.DIR)) or {"upozornenia": [], "opravy": []}


if __name__ == "__main__":
    import zabery
    c = zabery.connect() if zabery.DB_PATH.exists() else None
    print(json.dumps(kontrola(con=c), ensure_ascii=False, indent=1))
