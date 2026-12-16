"""LaVide – odhady dokončenia pre kartu „Stav“. IBA ČÍTA a počíta, nič nemení ani nespúšťa.

Tri druhy odhadov (všetky ORIENTAČNÉ, vždy ako rozsah „od – do“):
  1. bežiace úlohy (sťahovanie, CLIP, rezanie, render): z reálnej rýchlosti doterajšieho postupu (kroky za minútu):
     priemer od začiatku merania, kĺzavý priemer z posledných minút a rýchlosť z predošlých behov tej istej fázy (stav-beh/posledne.json);
  2. kroky na používateľovi: koľko klipov čaká na hlas, koľko hlasov ešte treba, aby sa model naučil, koľko videí čaká na schválenie
     (čas z reálneho tempa tvojho hlasovania v hlasy_log);
  3. plánované veci: najbližšie termíny zverejnenia a zahriatie účtov (podľa config.yaml schedule).
"""
from __future__ import annotations

import datetime as dt
import json
import statistics
from pathlib import Path

ROOT = Path(__file__).resolve().parent
OKNO_S = 300            # kĺzavý priemer: posledných 5 minút
MIN_MERANIE_S = 20      # kratšie meranie je šum
MIN_ROZPATIE = 0.2      # rozsah je aspoň ±20 % okolo odhadu
MODEL_ZACNE, MODEL_PREDFILTER, MODEL_PLNY = 4, 20, 40   # zabery.Model (n>=4), PREDFILTER_MIN_HLASOV, a=min(1, n/40)
VZORKY_MAX = 300
DNI = ("po", "ut", "st", "št", "pi", "so", "ne")
_vzorky: dict[tuple, list[tuple[float, int]]] = {}
_videne: dict[tuple, float] = {}


# ---------------------------------------------------------------- formát
def trvanie(s: float) -> str:
    s = max(0.0, s)
    if s < 90:
        return f"{round(s / 10) * 10 or 10} s" if s >= 10 else "pár sekúnd"
    m = s / 60
    if m < 90:
        return f"{round(m)} min"
    h = m / 60
    if h < 36:
        return f"{h:.1f} h".replace(".", ",").replace(",0 h", " h")
    return f"{round(h / 24)} dní"


def rozsah(lo_s: float, hi_s: float) -> str:
    a, b = trvanie(lo_s), trvanie(hi_s)
    return a if a == b else f"{a} – {b}"


def kedy(now: dt.datetime, lo_s: float, hi_s: float) -> str:
    a, b = now + dt.timedelta(seconds=lo_s), now + dt.timedelta(seconds=hi_s)
    f = (lambda x: x.strftime("%H:%M")) if (b - now).total_seconds() < 12 * 3600 and a.date() == b.date() else (lambda x: x.strftime("%d.%m. %H:%M"))
    return f(a) if f(a) == f(b) else f"{f(a)} – {f(b)}"


# ---------------------------------------------------------------- bežiace úlohy
def zaznamenaj(kluc: tuple, t: float, hotovo: int) -> list[tuple[float, int]]:
    """Zapamätá si (čas, hotovo) bežiaceho kroku. Pokles = nový krok, meranie sa začne odznova."""
    v = _vzorky.setdefault(kluc, [])
    if v and hotovo < v[-1][1]:
        v.clear()
    if not v or hotovo != v[-1][1] or t - v[-1][0] >= 10:
        v.append((t, hotovo))
        if len(v) > VZORKY_MAX:
            del v[1]            # prvý vzorok ostáva (priemer od začiatku)
    _videne[kluc] = t
    for k in [k for k, ts in _videne.items() if t - ts > 3600]:
        _videne.pop(k, None)
        _vzorky.pop(k, None)
    return v


def rychlosti(vzorky: list[tuple[float, int]], hist: float | None = None) -> list[float]:
    """Rýchlosti v krokoch za sekundu z rôznych zdrojov: od začiatku merania, kĺzavé okno, predošlé behy."""
    out: list[float] = []
    if len(vzorky) >= 2:
        (t0, h0), (t1, h1) = vzorky[0], vzorky[-1]
        if t1 - t0 >= MIN_MERANIE_S and h1 > h0:
            out.append((h1 - h0) / (t1 - t0))
        w = [s for s in vzorky if s[0] >= t1 - OKNO_S]
        if len(w) >= 2 and w[-1][0] - w[0][0] >= MIN_MERANIE_S and w[-1][1] > w[0][1]:
            out.append((w[-1][1] - w[0][1]) / (w[-1][0] - w[0][0]))
    if hist and hist > 0:
        out.append(hist)
    return out


def eta_rozsah(zostava: float, rates: list[float]) -> tuple[float, float] | None:
    """(najskôr_s, najneskôr_s) alebo None, keď ešte nie je z čoho odhadovať."""
    if zostava <= 0 or not rates:
        return None
    lo, hi = min(rates), max(rates)
    if hi / lo < 1 + 2 * MIN_ROZPATIE:        # zdroje sa zhodujú: aj tak ukáž rozsah
        stred = (lo * hi) ** 0.5
        lo, hi = stred * (1 - MIN_ROZPATIE), stred * (1 + MIN_ROZPATIE)
    return zostava / hi, zostava / lo


def _cas(s: str) -> dt.datetime | None:
    try:
        return dt.datetime.fromisoformat((s or "").replace(" ", "T"))
    except ValueError:
        return None


def historia(rows: list[dict], faza: str, n: int = 5) -> dict:
    """Z predošlých úspešných behov tej istej fázy: medián rýchlosti (krokov/s) a medián trvania."""
    rate, dur = [], []
    for r in [r for r in rows if r.get("faza") == faza and r.get("vysledok") == "ok"][-n:]:
        a, b = _cas(r.get("start", "")), _cas(r.get("koniec", ""))
        if not a or not b or (b - a).total_seconds() < 10:
            continue
        d = (b - a).total_seconds()
        dur.append(d)
        if r.get("hotovo") and r["hotovo"] > 0:
            rate.append(r["hotovo"] / d)
    return {"rychlost": statistics.median(rate) if rate else None, "trvanie": statistics.median(dur) if dur else None, "n": len(dur)}


def odhad_ulohy(nazov: str, faza: str, hotovo, celkom, kluc: tuple, t: float, now: dt.datetime, rows: list[dict],
                start: str = "") -> dict:
    """Jeden riadok odhadu pre bežiacu úlohu. Vždy vráti text; bez údajov povie, že ešte zbiera."""
    h = historia(rows, faza)
    out = {"nazov": nazov, "faza": faza, "orientacne": True}
    if hotovo is not None and celkom:
        v = zaznamenaj(kluc, t, int(hotovo))
        e = eta_rozsah(celkom - hotovo, rychlosti(v, h["rychlost"]))
        if hotovo >= celkom:
            out["text"] = "dokončuje sa"
        elif e:
            out["text"] = (f"hotovo {hotovo}/{celkom} · zostáva asi {rozsah(*e)} (cca {kedy(now, *e)}) · orientačne"
                           f" · tempo {rozsah_tempa(rychlosti(v, h['rychlost']))}")
            out.update(min_s=round(e[0]), max_s=round(e[1]))
        else:
            out["text"] = f"hotovo {hotovo}/{celkom} · zbieram údaje o tempe (odhad bude o chvíľu)"
        return out
    st = _cas(start)
    bezi = (now - st).total_seconds() if st else None
    if h["trvanie"]:
        t = f"bez merania postupu · podobný beh trval typicky {trvanie(h['trvanie'])} (z {h['n']} predošlých)"
        if bezi is not None:
            t += f" · beží už {trvanie(bezi)}"
            lo, hi = h["trvanie"] * .6 - bezi, h["trvanie"] * 1.5 - bezi
            if hi > 0:
                t += f", zostáva asi {rozsah(max(lo, 0), hi)}"
        out["text"] = t + " · orientačne"
    else:
        out["text"] = "bez merania postupu a bez predošlých behov, odhad zatiaľ nie je z čoho spraviť"
    return out


def rozsah_tempa(rates: list[float]) -> str:
    if not rates:
        return "?"
    lo, hi = min(rates) * 60, max(rates) * 60
    f = lambda x: f"{x:.1f}".replace(".", ",").replace(",0", "")  # noqa: E731
    return f"{f(lo)}–{f(hi)}/min" if f(lo) != f(hi) else f"{f(lo)}/min"


# ---------------------------------------------------------------- kroky na používateľovi
def tempo_hlasovania(con, n: int = 150) -> tuple[float, float, float] | None:
    """(rýchle, medián, pomalé) sekundy na jeden hlas z posledných hlasov v hlasy_log (čas rozhodnutia ms)."""
    try:
        ms = sorted(r[0] for r in con.execute("SELECT ms FROM hlasy_log WHERE hlas IN (0,1) AND ms>0 AND ms<60000 ORDER BY rowid DESC LIMIT ?", (n,)))
    except Exception:  # noqa: BLE001
        return None
    if len(ms) < 8:
        return None
    q = statistics.quantiles(ms, n=4)
    return q[0] / 1000, statistics.median(ms) / 1000, q[2] / 1000


def pocty_hlasov() -> dict:
    """Hlasy na klipoch a tempo hlasovania z katalógu (bez katalógu prázdne)."""
    out = {"hlasov": None, "tempo": None}
    try:
        import zabery
        if not zabery.DB_PATH.exists():
            return out
        con = zabery.connect()
        try:
            r = con.execute(f"SELECT COUNT(*) n FROM klipy WHERE hlas IN (0,1) AND {zabery.zdroj_sql()}").fetchone()
            out["hlasov"] = r["n"] or 0
            out["tempo"] = tempo_hlasovania(con)
        finally:
            con.close()
    except Exception:  # noqa: BLE001
        pass
    return out


def odhad_hlasov(caka: int, hlasov: int | None, tempo) -> list[dict]:
    """Koľko klipov čaká na hlas a koľko hlasov treba, aby sa model naučil (+ čas z tvojho tempa)."""
    rad = []

    def cas(n: int) -> str:
        if not tempo or n <= 0:
            return ""
        lo, mid, hi = tempo
        return f" ≈ {rozsah(n * lo, n * hi)} čistého hlasovania (tvoje tempo ~{mid:.1f} s na klip)"
    rad.append({"nazov": "Klipy čakajúce na tvoj hlas",
                "text": f"{caka} klipov" + (cas(caka) if caka else " · nič nečaká") + " · orientačne"})
    if hlasov is not None:
        if hlasov < MODEL_ZACNE:
            ciel, co = MODEL_ZACNE, "model sa začne učiť"
        elif hlasov < MODEL_PREDFILTER:
            ciel, co = MODEL_PREDFILTER, "model začne vyraďovať slabé klipy ešte pred sťahovaním"
        elif hlasov < MODEL_PLNY:
            ciel, co = MODEL_PLNY, "model bude mať plnú váhu pri výbere záberov"
        else:
            ciel, co = 0, ""
        if ciel:
            n = ciel - hlasov
            rad.append({"nazov": "Hlasy na naučenie modelu",
                        "text": f"máš {hlasov} hlasov, do {ciel} treba ešte {n} ({co})" + (cas(n) if n <= caka else "")
                                + ("" if n <= caka else f" · pozor: čaká len {caka} klipov, treba aj nové sťahovanie")})
        else:
            rad.append({"nazov": "Hlasy na naučenie modelu", "text": f"máš {hlasov}, model je naučený na plnú váhu (viac hlasov ho už len ladí)"})
    return rad


def odhad_videi(caka: int, rezim: str = "", okno_h: float | None = None) -> dict:
    t = f"{caka} videí čaká na tvoje ÁNO/NIE"
    if caka and rezim == "auto" and okno_h:
        t += f" · v režime auto pôjdu samy von {okno_h:g} h po výrobe, ak ich nezamietneš"
    return {"nazov": "Videá na schválenie", "text": t if caka else "nič nečaká na schválenie"}


# ---------------------------------------------------------------- plánované veci
def _rozbeh_zaciatok(cfg: dict, root: Path) -> dt.date | None:
    rb = (cfg.get("schedule") or {}).get("rozbeh") or {}
    try:
        if rb.get("zaciatok"):
            return dt.date.fromisoformat(str(rb["zaciatok"]))
        return dt.date.fromisoformat(json.loads((root / "strategy" / "rozbeh.json").read_text(encoding="utf-8"))["zaciatok"])
    except (OSError, ValueError, KeyError, TypeError):
        return None


def odhad_planu(cfg: dict, root: Path = ROOT, now: dt.datetime | None = None) -> list[dict]:
    """Najbližšie termíny zverejnenia a postup zahriatia účtov podľa schedule v config.yaml (jitter ±min posúva časy)."""
    now = now or dt.datetime.now()
    sc = cfg.get("schedule") or {}
    rad: list[dict] = []
    try:
        import lavide
        accs = lavide.tiktok_accounts(cfg)[0]
        cil = int(sc.get("na_ucet_denne") or 0)
        casy = sc.get("casy_uctov") or sc.get("times") or []
        if not cil or not casy:
            return rad
        z = _rozbeh_zaciatok(cfg, root)
        zz = z or now.date()
        shift = int(sc.get("posun_uctov_min", 15))
        jit = int(sc.get("jitter_min", 0))
        # najbližšie termíny: prvých `limit` časov každého účtu, zajtrajšok tiež
        ter: list[dt.datetime] = []
        for d in range(3):
            day = now.date() + dt.timedelta(days=d)
            for i, _a in enumerate(accs):
                lim = lavide.limit_uctu(cfg, day, i, len(accs), zz)
                for t in casy[:lim]:
                    c = dt.datetime.combine(day, dt.time.fromisoformat(t)) + dt.timedelta(minutes=shift * i)
                    if c > now:
                        ter.append(c)
        ter.sort()
        if ter:
            rad.append({"nazov": "Najbližšie zverejnenie",
                        "text": " · ".join(f"{DNI[c.weekday()]} {c.strftime('%d.%m. %H:%M')}" for c in ter[:4])
                        + (f" (±{jit} min)" if jit else "") + " · podľa plánu v config.yaml, orientačne"})
        rb = sc.get("rozbeh") or {}
        if rb:
            if not z:
                rad.append({"nazov": "Zahriatie účtov", "text": "ešte sa nezačalo, začne sa prvým naplánovaním videí"})
            else:
                dni = int(rb.get("rozbeh_dni", 7))
                plny = next((z + dt.timedelta(days=k) for k in range(0, 120)
                             if all(lavide.limit_uctu(cfg, z + dt.timedelta(days=k), i, len(accs), z) >= cil for i in range(len(accs)))), None)
                k = (now.date() - z).days
                dnes = sum(lavide.limit_uctu(cfg, now.date(), i, len(accs), z) for i in range(len(accs)))
                t = (f"deň {k + 1} od {z.strftime('%d.%m.')}, dnes {dnes} videí naprieč účtami"
                     + (f" · prvý týždeň (rozbeh) končí {(z + dt.timedelta(days=dni)).strftime('%d.%m.')}" if k < dni else "")
                     + (f" · plný výkon {cil * len(accs)} denne od {plny.strftime('%d.%m.')}" + ("" if plny > now.date() else " (už dosiahnutý)") if plny else ""))
                rad.append({"nazov": "Zahriatie účtov", "text": t})
    except Exception:  # noqa: BLE001
        pass
    return rad
