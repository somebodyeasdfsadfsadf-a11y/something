#!/usr/bin/env python3
"""Podozrenie na potlačený dosah (TikTok niekedy omylom pošle aj originálne video na ~0 zhliadnutí) a úroveň účtu.

  python tools/dosah.py        # prepočíta strategy/dosah.csv a strategy/dosah-prehlad.md

Nič neobchádza: len rozpozná, ktoré videá model nemá brať ako výsledok obsahu, a odporučí pomalšie tempo alebo pauzu.

Pravidlá (TikTok, každý účet zvlášť; účet videa sa určí podľa niky z publish.buffer.ucty, inak „tiktok“):
  - Video sa hodnotí až keď má aspoň MIN_AGE dní (posledná snímka metrík).
  - Základ účtu = medián zhliadnutí posledných BASE_K hodnotených, nepodozrivých videí toho účtu (aspoň BASE_MIN).
  - Podozrenie: zhliadnutia < max(ABS_FLOOR, REL_FLOOR x základ). Bez základu len < ABS_FLOOR.
  - Potlačenie účtu: RUN po sebe idúcich podozrivých videí na jednom účte.
  - Podozrivé videá dostanú stav „zasumene“ a bandity, fázy, váhy háčikov ani analýza sa z nich neučia.
  - Ak má jedno rameno (háčik, nika, preset ...) výrazne viac podozrivých videí ako účet celkovo, je to skôr obsah
    (napr. fajčenie v zábere) než chyba TikToku: fázy také rameno vyradia (tools/fazy.py, content_suspects).
Úroveň účtu = týždenný medián zhliadnutí nepodozrivých videí; relatívny dosah videa = zhliadnutia / základ účtu.
Úspech v modeli je pomer (zdieľania + uloženia na 1000 zhliadnutí), teda od dosahu účtu už z veľkej časti očistený.
"""
from __future__ import annotations

import csv
import datetime as dt
import math
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
S = ROOT / "strategy"
LOG, METRICS, OUT, REPORT = S / "videa-log.csv", S / "metriky.csv", S / "dosah.csv", S / "dosah-prehlad.md"
FIELDS = ["video_id", "ucet", "datum", "zhliadnutia", "vek_dni", "zaklad_uctu", "rel", "stav", "dovod"]

MIN_AGE = 1          # dní od zverejnenia, kým sa video hodnotí
BASE_K = 10          # koľko predchádzajúcich videí tvorí základ účtu
BASE_MIN = 5         # minimum videí na základ
ABS_FLOOR = 20       # pod toľko zhliadnutí po dni je podozrivé vždy
REL_FLOOR = 0.10     # ... alebo pod 10 % základu účtu
RUN = 3              # toľko podozrivých po sebe = potlačenie účtu
VIEW_LABELS = ("views", "impressions", "plays", "video views", "reach", "zhliadnutia")
DIMS = {"hook_id": "háčik", "nika": "nika", "styl": "vizuálny preset", "zdroj_zaberu": "zdroj záberov",
        "caption_styl": "štýl popisu", "tag_set": "sada hashtagov"}


def read(p: Path) -> list[dict]:
    if not p.exists():
        return []
    with open(p, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def wilson(k: int, n: int, z: float = 1.959964) -> tuple[float, float]:
    if n <= 0:
        return 0.0, 1.0
    ph = k / n
    d = 1 + z * z / n
    c = (ph + z * z / (2 * n)) / d
    h = z * math.sqrt(ph * (1 - ph) / n + z * z / (4 * n * n)) / d
    return max(0.0, c - h), min(1.0, c + h)


def accounts_by_niche(cfg: dict) -> dict[str, str]:
    """nika -> názov TikTok účtu (publish.buffer.ucty). Prázdne = jeden účet „tiktok“."""
    out = {}
    for u in ((cfg.get("publish") or {}).get("buffer") or {}).get("ucty") or []:
        if str(u.get("siet", "")).lower() == "tiktok":
            for n in u.get("niky") or []:
                out.setdefault(str(n), str(u.get("nazov") or "tiktok"))
    return out


def _date(s: str) -> dt.date | None:
    try:
        return dt.date.fromisoformat((s or "")[:10])
    except ValueError:
        return None


def videos(log: list[dict], metrics: list[dict], niche_acc: dict[str, str]) -> list[dict]:
    """TikTok videá: posledná snímka zhliadnutí, vek v dňoch, účet."""
    latest: dict[str, tuple[str, float]] = {}
    for m in metrics:
        if "tiktok" not in (m.get("platforma") or "").lower():
            continue
        if (m.get("metrika") or "").strip().lower() not in VIEW_LABELS:
            continue
        try:
            val = float(m.get("hodnota") or 0)
        except ValueError:
            continue
        vid, snap = m.get("video_id"), m.get("stiahnute", "")
        # Viac labelov zhliadnutí v tej istej snímke (napr. views a reach=0 z Bufferu): ber najvyššiu hodnotu,
        # inak by neskorší nulový „reach“ prepísal skutočné zhliadnutia a video by vyzeralo ako potlačené.
        if vid not in latest or snap > latest[vid][0]:
            latest[vid] = (snap, val)
        elif snap == latest[vid][0]:
            latest[vid] = (snap, max(val, latest[vid][1]))
    out, seen = [], set()
    for r in log:
        vid = r.get("video_id")
        if vid in seen or vid not in latest or "tiktok" not in (r.get("platforma") or "tiktok").lower():
            continue
        posted, snap = _date(r.get("datum", "")), _date(latest[vid][0])
        if not posted or not snap:
            continue
        seen.add(vid)
        out.append({"video_id": vid, "ucet": niche_acc.get(r.get("nika", ""), "tiktok"), "datum": r["datum"],
                    "zhliadnutia": latest[vid][1], "vek_dni": (snap - posted).days, "row": r})
    return sorted(out, key=lambda v: (v["ucet"], v["datum"]))


def classify(vs: list[dict], history_base: dict[str, float] | None = None) -> list[dict]:
    """Doplní zaklad_uctu, rel, stav (ok / podozrenie / zasumene / mlade) a dovod. Videá sú zoradené podľa účtu a času.
    history_base = medián zhliadnutí účtu z histórie (tools/historia.py), použije sa, kým účet nemá BASE_MIN videí."""
    prev: dict[str, list[float]] = {}
    for v in vs:
        acc = v["ucet"]
        hist = prev.setdefault(acc, [])
        base = statistics.median(hist[-BASE_K:]) if len(hist) >= BASE_MIN else (history_base or {}).get(acc)
        v["zaklad_uctu"] = round(base) if base else ""
        v["rel"] = f"{v['zhliadnutia'] / base:.2f}" if base else ""
        if v["vek_dni"] < MIN_AGE:
            v["stav"], v["dovod"] = "mlade", f"menej ako {MIN_AGE} deň od zverejnenia"
            continue
        thr = max(ABS_FLOOR, REL_FLOOR * base) if base else ABS_FLOOR
        if v["zhliadnutia"] < thr:
            v["stav"] = "podozrenie"
            v["dovod"] = (f"{v['zhliadnutia']:.0f} zhliadnutí < {thr:.0f} "
                          + (f"({REL_FLOOR:.0%} základu účtu {base:.0f})" if base else "(účet ešte nemá základ)"))
        else:
            v["stav"], v["dovod"] = "ok", ""
            hist.append(v["zhliadnutia"])
    # séria RUN podozrivých po sebe na účte = potlačenie účtu
    by_acc: dict[str, list[dict]] = {}
    for v in vs:
        if v["stav"] != "mlade":
            by_acc.setdefault(v["ucet"], []).append(v)
    for acc, xs in by_acc.items():
        i = 0
        while i < len(xs):
            j = i
            while j < len(xs) and xs[j]["stav"] == "podozrenie":
                j += 1
            if j - i >= RUN:
                for v in xs[i:j]:
                    v["stav"], v["dovod"] = "zasumene", f"séria {j - i} videí s ~0 dosahom na účte {acc}; " + v["dovod"]
            i = max(j, i + 1)
    return vs


def account_status(vs: list[dict]) -> dict[str, dict]:
    """Stav každého účtu podľa posledných hodnotených videí: ok / podozrenie / potlacenie."""
    out = {}
    for acc in dict.fromkeys(v["ucet"] for v in vs):
        xs = [v for v in vs if v["ucet"] == acc and v["stav"] != "mlade"]
        last = xs[-RUN:]
        bad5 = sum(1 for v in xs[-5:] if v["stav"] in ("podozrenie", "zasumene"))
        if len(last) == RUN and all(v["stav"] in ("podozrenie", "zasumene") for v in last):
            st = "potlacenie"
        elif bad5:
            st = "podozrenie"
        else:
            st = "ok"
        ok = [v["zhliadnutia"] for v in xs if v["stav"] == "ok"]
        out[acc] = {"stav": st, "videi": len(xs), "podozrive_5": bad5, "median": statistics.median(ok) if ok else None,
                    "posledne": xs[-1]["datum"][:10] if xs else ""}
    return out


def weekly_levels(vs: list[dict]) -> list[dict]:
    """Úroveň účtu: týždenný medián zhliadnutí nepodozrivých videí (ISO týždeň zverejnenia)."""
    agg: dict[tuple, list[float]] = {}
    bad: dict[tuple, int] = {}
    for v in vs:
        d = _date(v["datum"])
        if v["stav"] == "mlade" or not d:
            continue
        k = (v["ucet"], f"{d.isocalendar()[0]}-W{d.isocalendar()[1]:02d}")
        if v["stav"] == "ok":
            agg.setdefault(k, []).append(v["zhliadnutia"])
        else:
            bad[k] = bad.get(k, 0) + 1
    keys = sorted(set(agg) | set(bad))
    return [{"ucet": a, "tyzden": w, "videi": len(agg.get((a, w), [])), "median": statistics.median(agg[(a, w)])
             if agg.get((a, w)) else None, "podozrive": bad.get((a, w), 0)} for a, w in keys]


def content_suspects(vs: list[dict], min_bad: int = 3) -> list[dict]:
    """Ramená s podozrivo veľa ~0 videami: dolná hranica 95 % intervalu ich podielu > 2x podiel účtov celkovo.
    Vtedy je príčina skôr obsah (rameno), nie náhodná chyba TikToku."""
    rated = [v for v in vs if v["stav"] != "mlade"]
    if not rated:
        return []
    bad_all = sum(1 for v in rated if v["stav"] != "ok")
    base = bad_all / len(rated)
    out = []
    for col, name in DIMS.items():
        groups: dict[str, list[int]] = {}
        for v in rated:
            arm = (v["row"].get(col) or "").strip()
            if arm:
                g = groups.setdefault(arm, [0, 0])
                g[0] += v["stav"] != "ok"
                g[1] += 1
        for arm, (b, n) in groups.items():
            lo, hi = wilson(b, n)
            others_b, others_n = bad_all - b, len(rated) - n
            other = others_b / others_n if others_n else base
            if b >= min_bad and lo > 2 * other:
                out.append({"dim": col, "nazov": name, "rameno": arm, "podozrive": b, "videi": n, "lo": lo, "hi": hi,
                            "ostatne": other})
    return out


ODPORUCANIE = {
    "potlacenie": ("Na tomto účte daj 2–3 dni pauzu, potom pokračuj pomalšie (1 video denne) a 1 týždeň nemeň nič iné, "
                   "aby bolo vidno, či to pomohlo. V TikToku pozri Nastavenia → Účet → Stav účtu: ak je tam porušenie, "
                   "ktoré nesedí, podaj odvolanie priamo v appke. Videá nemaž a nenahrávaj tie isté znova "
                   "(opakovaný obsah môže potlačenie predĺžiť). Ostatné účty pokračujú normálne."),
    "podozrenie": ("Zatiaľ len podozrenie (1–2 videá). Nič nemeň, model tieto videá neučí. Ak budú ďalšie 3 po sebe "
                   "s ~0 zhliadnutiami, odporučí pauzu."),
}


def noisy(rows: list[dict] | None = None) -> set[str]:
    """video_id, z ktorých sa model nemá učiť (podozrenie aj zasumene). Číta strategy/dosah.csv."""
    return {r["video_id"] for r in (read(OUT) if rows is None else rows) if r.get("stav") in ("podozrenie", "zasumene")}


def load_cfg() -> dict:
    try:
        import yaml
        return yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8")) or {}
    except Exception:
        return {}


def analyze(log: list[dict], metrics: list[dict], cfg: dict, history_base: dict[str, float] | None = None) -> dict:
    vs = classify(videos(log, metrics, accounts_by_niche(cfg)), history_base)
    return {"videa": vs, "ucty": account_status(vs), "tyzdne": weekly_levels(vs), "obsah": content_suspects(vs)}


def write_report(f: Path, res: dict, today: dt.date) -> None:
    names = {"ok": "v poriadku", "podozrenie": "podozrenie", "potlacenie": "pravdepodobne potlačený dosah"}
    L = [f"# Dosah a úroveň účtov ({today})", "",
         f"_Automaticky z `tools/dosah.py`. Podozrivé = po ≥ {MIN_AGE} dni menej ako max({ABS_FLOOR}, "
         f"{REL_FLOOR:.0%} mediánu posledných {BASE_K} videí účtu) zhliadnutí. {RUN} po sebe = potlačený účet. "
         "Z týchto videí sa model neučí. Je to odhad: TikTok potlačenie nepotvrdzuje._", "", "## Účty", "",
         "| účet | stav | hodnotených videí | podozrivých z posledných 5 | medián zhliadnutí (ok videá) | posledné video |",
         "|---|---|---|---|---|---|"]
    for a, s in res["ucty"].items():
        med = "" if s["median"] is None else f"{s['median']:.0f}"
        L.append(f"| {a} | {names[s['stav']]} | {s['videi']} | {s['podozrive_5']} | {med} | {s['posledne']} |")
    for a, s in res["ucty"].items():
        if s["stav"] != "ok":
            L += ["", f"**{a}:** {ODPORUCANIE[s['stav']]}"]
    L += ["", "## Úroveň účtu po týždňoch", "",
          "Oddeľuje účet od obsahu: ak klesne celý týždeň na účte, je to účet (alebo TikTok), nie háčik či preset.", "",
          "| účet | týždeň | ok videí | medián zhliadnutí | podozrivých |", "|---|---|---|---|---|"]
    for w in res["tyzdne"]:
        L.append(f"| {w['ucet']} | {w['tyzden']} | {w['videi']} | {'' if w['median'] is None else round(w['median'])} | {w['podozrive']} |")
    L += ["", "## Ramená s podozrivo veľa ~0 videami (skôr obsah než chyba TikToku)", ""]
    if res["obsah"]:
        L += ["| dimenzia | rameno | ~0 videí / videí | 95 % interval | ostatné videá |", "|---|---|---|---|---|"]
        for c in res["obsah"]:
            L.append(f"| {c['nazov']} | {c['rameno']} | {c['podozrive']} / {c['videi']} | {c['lo']:.0%} – {c['hi']:.0%} | {c['ostatne']:.0%} |")
        L += ["", "Tieto ramená fázy vyradia. Skontroluj zábery (fajčenie, alkohol a pod. TikTok obmedzuje pre mladších)."]
    else:
        L.append("Žiadne (potrebné aspoň 3 také videá a dolná hranica intervalu nad 2x zvyškom).")
    L += ["", "## Podozrivé videá", "", "| video | účet | dátum | zhliadnutia | základ | stav | dôvod |", "|---|---|---|---|---|---|---|"]
    for v in res["videa"]:
        if v["stav"] in ("podozrenie", "zasumene"):
            L.append(f"| {v['video_id']} | {v['ucet']} | {v['datum'][:10]} | {v['zhliadnutia']:.0f} | {v['zaklad_uctu']} | {v['stav']} | {v['dovod']} |")
    f.write_text("\n".join(L) + "\n", encoding="utf-8")


def run(today: dt.date | None = None, dry: bool = False) -> dict:
    try:  # základ účtu z histórie (tools/historia.py), kým nie je 5 vlastných videí
        import historia
        hb = historia.account_bases()
    except Exception:  # noqa: BLE001
        hb = None
    res = analyze(read(LOG), read(METRICS), load_cfg(), hb)
    if not dry:
        with open(OUT, "w", encoding="utf-8", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=FIELDS, extrasaction="ignore")
            w.writeheader()
            w.writerows({**v, "zhliadnutia": f"{v['zhliadnutia']:.0f}"} for v in res["videa"])
        write_report(REPORT, res, today or dt.date.today())
    return res


def main() -> None:
    res = run(dry="--dry" in sys.argv)
    bad = sum(1 for v in res["videa"] if v["stav"] in ("podozrenie", "zasumene"))
    print(f"  dosah: {len(res['videa'])} TikTok videí, {bad} podozrivých (model sa z nich neučí)")
    for a, s in res["ucty"].items():
        if s["stav"] != "ok":
            print(f"  ! účet {a}: {s['stav']} – {ODPORUCANIE[s['stav']]}")


if __name__ == "__main__":
    main()
