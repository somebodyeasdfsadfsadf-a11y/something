#!/usr/bin/env python3
"""Fázy modelu: štart na malej, ohraničenej množine ramien a až potom postupné rozširovanie (stdlib).

  python tools/fazy.py krok      # prepočíta fázu, prípadne pridá/vyradí rameno, prepíše váhy (týždenne, volá ho
                                 # captions_bandit.py weights, teda aj `lavide.py tyzden`)
  python tools/fazy.py stav      # len vypíše stav, nič nezapisuje
  (--dry = nič nezapisuje)

Stav je v strategy/fazy.csv (dá sa ručne upraviť): dim, skupina, id, stav (aktivne / caka / vyradene),
rodic, start, od, poznamka. Poradie riadkov s `caka` = poradie, v akom sa ramená pridávajú.

Dimenzie (ramená sa vyhodnocujú každá zvlášť, rovnako ako v bandite):
  hacik         lyric_ref z hooky.csv, zvlášť pre každú pieseň (skupina = pieseň); váha = stĺpec vaha
  nika          niche z captions.csv; len zapína/vypína (generátor ich strieda rovnomerne)
  caption_styl  caption-styly.csv; váha = stĺpec vaha
  tag_set       hashtag-sady.csv; váha = stĺpec vaha
  styl_videa    vizuálny preset (render.styles v config.yaml); len zapína/vypína (lavide.py ich strieda rovnomerne)
  zaber         zdroj záberov (render.footage_mix: archive / stock / vlastne); len zapína/vypína

Obraz má veľký vplyv, preto štart obsahuje 3 vizuálne presety a 2 zdroje záberov naraz. Kombinácií by bolo priveľa
(3 háčiky x 3 niky x 2 x 2 x 3 x 2 = 216 buniek na ~15 videí týždenne), preto sa každá dimenzia hodnotí zvlášť
(aditívny model hlavných efektov: ~15 parametrov namiesto 216 buniek). Funguje to, lebo lavide.py strieda
dimenzie nezávisle (vyvážený, takmer faktorový dizajn), takže efekt obrazu sa nemieša s háčikom.

Pravidlá:
  1. Štart: len ramená so `start = 1`. Kým nie je zmeraných aspoň FAZY[1] videí, nič sa nepridáva.
  2. Rameno je „zmerané“, keď má aspoň MIN_N videí s ≥ 100 zhliadnutiami. Kým má nové rameno menej, je vyzývateľ.
  3. Dimenzia sa rozšíri o 1 rameno, keď sú všetky jej aktívne ramená zmerané a nemá vyzývateľa.
     Pridá sa najprv mutácia lídra (riadok s rodic = líder), potom potomok iného aktívneho ramena, potom podľa poradia.
  4. Strop: pri plnej dimenzii sa nové rameno pridá len za vyradené: aspoň RETIRE_N videí a P(najlepšie) < RETIRE_P.
     Inak sa čaká na dáta (nehádame).
  5. Vyzývatelia spolu dostanú podiel `explore` z fázy (FAZY), ostatok sa delí podľa váh banditu.
     Podiel rastie s počtom zmeraných videí: čím lepšie poznáme jadro, tým menej stojí skúšať nové.
"""
from __future__ import annotations

import csv
import datetime as dt
import math
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
S = ROOT / "strategy"
STATE, HOOKS, LOG, METRICS = S / "fazy.csv", S / "hooky.csv", S / "videa-log.csv", S / "metriky.csv"
STYLY, SADY, HNIKY, REPORT = S / "caption-styly.csv", S / "hashtag-sady.csv", S / "hook-niky.csv", S / "fazy-prehlad.md"
FIELDS = ["dim", "skupina", "id", "stav", "rodic", "start", "od", "poznamka"]

MIN_VIEWS = 100       # rovnako ako lavide.py a analyza.py
MIN_N = 5             # videí na rameno, kým sa o ňom niečo tvrdí (model-prehlad.md: minimum ≥ 5 videí na variant)
RETIRE_N = 8          # vyradiť kvôli miestu sa dá až po toľkých videách
RETIRE_P = 0.05       # ... a keď P(najlepšie) < 5 %
WEAK_FRAC = 0.5       # slabé video = (zdieľania + uloženia) / 1000 zhliadnutí pod 50 % mediánu všetkých zmeraných videí
PENALTY = 1           # slabé video sa v posteriori počíta ako 1 + PENALTY neúspechov (penalizácia)
WEAK_SHARE = 0.5      # rameno je opakovane slabé, keď dolná hranica 95 % intervalu podielu slabých videí > 50 %
START_HOOKS = 3       # nová pieseň bez riadkov vo fazy.csv: prvé 3 háčiky z hooky.csv sú štart
# (od koľkých zmeraných videí, číslo fázy, podiel videí pre vyzývateľov)
FAZY = [(0, 1, 0.0), (15, 2, 0.15), (45, 3, 0.25), (90, 4, 0.33)]
LOG_TO_DIM = {"hook_id": "hacik", "nika": "nika", "caption_styl": "caption_styl", "tag_set": "tag_set",
              "styl": "styl_videa", "zdroj_zaberu": "zaber"}
DIMS = {  # stĺpec v videa-log.csv, strop aktívnych ramien, súbor s váhami a stĺpec s id
    "hacik": {"log": "hook_id", "cap": 4, "file": "HOOKS", "key": "lyric_ref"},
    "nika": {"log": "nika", "cap": 4},
    "caption_styl": {"log": "caption_styl", "cap": 3, "file": "STYLY", "key": "id"},
    "tag_set": {"log": "tag_set", "cap": 3, "file": "SADY", "key": "id"},
    "styl_videa": {"log": "styl", "cap": 4},
    "zaber": {"log": "zdroj_zaberu", "cap": 3},
}
PLATFORM_WEIGHT = {"tiktok": 1.0, "instagram": 0.5}  # ako lavide.py: YouTube nemá zdieľania/uloženia
ALIASES = {"views": ("views", "impressions", "plays", "video views", "zhliadnutia"),
           "shares": ("shares", "share", "zdielania", "zdieľania"),
           "saves": ("saves", "save", "bookmarks", "ulozenia", "uloženia")}


def read(p: Path) -> list[dict]:
    if not p.exists():
        return []
    with open(p, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def write(p: Path, rows: list[dict], fields: list[str]) -> None:
    tmp = p.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
    tmp.replace(p)


def active(dim: str, state: list[dict] | None = None) -> set[str] | None:
    """Aktívne ramená dimenzie; None = fazy.csv chýba alebo dimenziu neobmedzuje."""
    rows = [r for r in (read(STATE) if state is None else state) if r.get("dim") == dim]
    act = {r["id"] for r in rows if r.get("stav") == "aktivne"}
    return act or None


# ------------------------------------------------------------------ meranie


def consistent_saves(per: dict) -> dict:
    """Uloženia sú nepovinné. Na platforme, kde ich nemá každé video, sa vynechajú všetkým jej videám,
    aby videá s vyplnenými uloženiami neboli zvýhodnené. Úspech je potom len zo zdieľaní na 1000 zhliadnutí."""
    for pl in {p for _v, p in per}:
        cells = [c for (_v, p), c in per.items() if p == pl]
        if not all("saves" in c for c in cells):
            for c in cells:
                c.pop("saves", None)
    return per


def video_rates(metrics: list[dict]) -> dict[str, float]:
    """(zdieľania + uloženia) / 1000 zhliadnutí na video, z poslednej snímky, len TikTok/IG (ako lavide.video_totals)."""
    latest: dict[tuple, tuple[str, float]] = {}
    for m in metrics:
        try:
            val = float(m.get("hodnota") or 0)
        except ValueError:
            continue
        k = (m.get("video_id"), (m.get("platforma") or "").lower(), (m.get("metrika") or "").strip().lower())
        if k not in latest or m.get("stiahnute", "") >= latest[k][0]:
            latest[k] = (m.get("stiahnute", ""), val)
    per: dict[tuple, dict] = {}
    for (vid, plat, lab), (_d, val) in latest.items():
        for key, names in ALIASES.items():
            if lab in names:
                per.setdefault((vid, plat), {})[key] = val
    consistent_saves(per)
    tot: dict[str, dict] = {}
    for (vid, plat), c in per.items():
        w = next((x for k, x in PLATFORM_WEIGHT.items() if k in plat), 0.0)
        if w <= 0 or ("shares" not in c and "saves" not in c):
            continue
        t = tot.setdefault(vid, {"views": 0.0, "shares": 0.0, "saves": 0.0})
        for key in t:
            t[key] += w * c.get(key, 0.0)
    return {v: (t["shares"] + t["saves"]) / t["views"] * 1000 for v, t in tot.items() if t["views"] >= MIN_VIEWS}


def threshold(rates: dict[str, float], prior: tuple[float, float] | None = None) -> float:
    """Prah úspechu = priemer zmeraných videí; história účtov (tools/historia.py) vstupuje ako `prior` =
    (priemer, váha v počte videí), takže s pribúdajúcimi vlastnými videami jej vplyv mizne."""
    m, k = prior if prior else (0.0, 0.0)
    return (sum(rates.values()) + k * m) / (len(rates) + k)


def arm_stats(log: list[dict], rates: dict[str, float], col: str,
              prior: tuple[float, float] | None = None) -> dict[str, list[int]]:
    """{rameno: [úspechy, neúspechy]}; úspech = video nad priemerom všetkých zmeraných videí; video sa počíta raz."""
    if not rates:
        return {}
    mean = threshold(rates, prior)
    seen, st = set(), {}
    for r in log:
        vid, arm = r.get("video_id"), (r.get(col) or "").strip()
        if not arm or vid in seen or vid not in rates:
            continue
        seen.add(vid)
        st.setdefault(arm, [0, 0])[0 if rates[vid] > mean else 1] += 1
    return st


def arm_stats3(log: list[dict], rates: dict[str, float], col: str,
               prior: tuple[float, float] | None = None) -> dict[str, list[int]]:
    """{rameno: [úspechy, neúspechy, z toho slabé]}. Slabé = pod WEAK_FRAC x medián; dostanú penalizáciu v p_best."""
    if not rates:
        return {}
    mean = threshold(rates, prior)
    weak = WEAK_FRAC * sorted(rates.values())[len(rates) // 2]
    seen, st = set(), {}
    for r in log:
        vid, arm = r.get("video_id"), (r.get(col) or "").strip()
        if not arm or vid in seen or vid not in rates:
            continue
        seen.add(vid)
        x = st.setdefault(arm, [0, 0, 0])
        x[0 if rates[vid] > mean else 1] += 1
        x[2] += rates[vid] < weak
    return st


def _ab(x: list[int]) -> tuple[int, float]:
    """Beta(1 + úspechy, 1 + neúspechy + PENALTY x slabé)."""
    return 1 + x[0], 1 + x[1] + (PENALTY * x[2] if len(x) > 2 else 0)


def score(x: list[int]) -> float:
    """Penalizovaný priemer posteriori (na výber lídra a víťazov)."""
    a, b = _ab(x)
    return a / (a + b)


def p_best(arms: list[str], st: dict[str, list[int]], draws: int = 4000, seed: str = "") -> dict[str, float]:
    if not arms:
        return {}
    rnd = random.Random(seed or "fazy")
    wins = {a: 0 for a in arms}
    for _ in range(draws):
        d = {a: rnd.betavariate(*_ab(st.get(a, [0, 0, 0]))) for a in arms}
        wins[max(d, key=d.get)] += 1
    return {a: w / draws for a, w in wins.items()}


def wilson(k: int, n: int, z: float = 1.959964) -> tuple[float, float]:
    if n <= 0:
        return 0.0, 1.0
    ph = k / n
    d = 1 + z * z / n
    c = (ph + z * z / (2 * n)) / d
    h = z * math.sqrt(ph * (1 - ph) / n + z * z / (4 * n * n)) / d
    return max(0.0, c - h), min(1.0, c + h)


def phase(n_videos: int) -> tuple[int, float, int]:
    """(číslo fázy, podiel pre vyzývateľov, prah ďalšej fázy alebo 0)."""
    cur = FAZY[0]
    nxt = 0
    for i, f in enumerate(FAZY):
        if n_videos >= f[0]:
            cur = f
            nxt = FAZY[i + 1][0] if i + 1 < len(FAZY) else 0
    return cur[1], cur[2], nxt


# ------------------------------------------------------------------ krok


def init_song(state: list[dict], hooks: list[dict], song: str, today: dt.date) -> list[str]:
    """Pieseň, ktorá vo fazy.csv ešte nie je: prvé START_HOOKS háčikov s textom a vaha > 0 sú štart, ostatné čakajú."""
    if not song or any(r["dim"] == "hacik" and r["skupina"] == song for r in state):
        return []
    cand = [h for h in hooks if h.get("piesen") == song and (h.get("uryvok_text") or "").strip()
            and float(h.get("vaha") or 0) > 0]
    for i, h in enumerate(cand):
        st = i < START_HOOKS
        state.append({"dim": "hacik", "skupina": song, "id": h["lyric_ref"], "stav": "aktivne" if st else "caka",
                      "rodic": "", "start": "1" if st else "0", "od": str(today) if st else "",
                      "poznamka": "štart (prvé v hooky.csv)" if st else ""})
    return [f"{song}: nová pieseň, štart = {', '.join(h['lyric_ref'] for h in cand[:START_HOOKS])}"] if cand else []


def tie_niches(state: list[dict], hook_niches: dict[str, list[str]], today: dt.date) -> list[str]:
    """Každý aktívny háčik musí mať aspoň 1 aktívnu niku, inak by k nemu nebol žiadny popis."""
    notes = []
    for h in [r for r in state if r["dim"] == "hacik" and r["stav"] == "aktivne"]:
        ns = hook_niches.get(h["id"]) or []
        act = active("nika", state) or set()
        if not ns or set(ns) & act:
            continue
        row = next((r for r in state if r["dim"] == "nika" and r["id"] == ns[0]), None)
        if row is None:
            row = {"dim": "nika", "skupina": "", "id": ns[0], "rodic": "", "start": "0"}
            state.append(row)
        row.update(stav="aktivne", od=str(today), poznamka=f"spolu s háčikom {h['id']}")
        notes.append(f"nika {ns[0]}: zapnutá spolu s háčikom {h['id']}")
    return notes


def step(state: list[dict], hooks: list[dict], log: list[dict], metrics: list[dict], today: dt.date,
         hook_niches: dict[str, list[str]], song: str = "",
         available: dict[str, set[str]] | None = None, noisy: set[str] | None = None,
         suspects: list[dict] | None = None, prior: tuple[float, float] | None = None) -> tuple[list[str], dict]:
    """Upraví `state` na mieste. Vráti (poznámky, report pre fazy-prehlad.md).
    noisy = videá s podozrením na potlačený dosah (tools/dosah.py): neučia sa. suspects = ramená s veľa ~0 videami."""
    notes = init_song(state, hooks, song, today)
    all_rates = video_rates(metrics)
    rates = {v: r for v, r in all_rates.items() if v not in (noisy or set())}
    n_all = len(rates)
    num, explore, nxt = phase(n_all)
    report = {"n": n_all, "faza": num, "explore": explore, "next": nxt, "dims": [],
              "vynechane": len(all_rates) - len(rates), "prah": threshold(rates, prior) if rates else None,
              "historia": prior}
    sus = {(LOG_TO_DIM.get(c["dim"]), c["rameno"]): c for c in suspects or []}
    hook_w = {h["lyric_ref"]: float(h.get("vaha") or 0) for h in hooks}
    reachable = {n for r in state if r["dim"] == "hacik" and r["stav"] == "aktivne" for n in hook_niches.get(r["id"], [])}
    for dim, spec in DIMS.items():
        st = arm_stats3(log, rates, spec["log"], prior)
        for grp in dict.fromkeys(r["skupina"] for r in state if r["dim"] == dim):
            rows = [r for r in state if r["dim"] == dim and r["skupina"] == grp]
            if dim == "hacik":  # háčik, ktorý lavide.py vyradil (0 úspechov po 6 videách) alebo ručne vypnutý
                for r in rows:
                    if r["stav"] == "aktivne" and hook_w.get(r["id"], 1) <= 0:
                        r.update(stav="vyradene", poznamka=f"váha 0 v hooky.csv ({today})")
                        notes.append(f"{grp} {r['id']}: vyradený (váha 0 v hooky.csv)")
            label = f"{dim}" + (f" ({grp})" if grp else "")
            # opakovane slabé (penalizácia) alebo opakovane ~0 dosah (obsah) -> von, aj keď dimenzia nie je plná
            for r in [r for r in rows if r["stav"] == "aktivne"]:
                x = st.get(r["id"], [0, 0, 0])
                nn, lo = x[0] + x[1], wilson(x[2], x[0] + x[1])[0]
                why_out = ""
                if nn >= RETIRE_N and lo > WEAK_SHARE:
                    why_out = f"opakovane slabé: {x[2]} z {nn} videí pod {WEAK_FRAC:.0%} mediánu (dolná hranica {lo:.0%})"
                elif (dim, r["id"]) in sus:
                    c = sus[(dim, r["id"])]
                    why_out = f"opakovane ~0 dosah: {c['podozrive']} z {c['videi']} videí (skôr obsah než chyba TikToku)"
                if why_out and sum(1 for q in rows if q["stav"] == "aktivne") > 1:
                    r.update(stav="vyradene", poznamka=f"vyradené {today}: {why_out}")
                    notes.append(f"{label} {r['id']}: vyradené ({why_out})")
            act = [r for r in rows if r["stav"] == "aktivne"]
            ids = [r["id"] for r in act]
            n = {i: sum(st.get(i, [0, 0, 0])[:2]) for i in ids}
            pb = p_best(ids, st, seed=f"{dim}-{grp}-{today}")
            ch = [r["id"] for r in act if r.get("start") != "1" and n[r["id"]] < MIN_N]
            leader = max(ids, key=lambda i: (score(st.get(i, [0, 0, 0])), n[i]), default="")
            # víťazi = aktívne ramená s penalizovaným skóre aspoň mediánovým; nové ramená sú len ich mutácie
            sc = sorted(score(st.get(i, [0, 0, 0])) for i in ids)
            winners = {i for i in ids if sc and score(st.get(i, [0, 0, 0])) >= sc[(len(sc) - 1) // 2]}
            why = ""
            if num < 2:
                why = f"fáza 1: čaká sa na {FAZY[1][0]} zmeraných videí (teraz {n_all})"
            elif ch:
                why = f"vyzývateľ {', '.join(ch)} ešte nemá {MIN_N} zmeraných videí"
            elif any(n[i] < MIN_N for i in ids):
                why = f"nie všetky ramená majú {MIN_N} zmeraných videí"
            else:
                pool = [r for r in rows if r["stav"] == "caka" and (dim != "nika" or r["id"] in reachable)
                        and (not r.get("rodic") or r["rodic"] in winners)
                        and (dim != "hacik" or r["id"] in hook_w)
                        and (dim not in (available or {}) or r["id"] in available[dim])]
                if not pool:
                    why = "nie je čo pridať (čakajú len potomkovia slabších ramien)" if any(
                        r["stav"] == "caka" for r in rows) else "nie je čo pridať"
                else:
                    out = None
                    if len(act) >= spec["cap"]:
                        worst = [i for i in ids if n[i] >= RETIRE_N and pb[i] < RETIRE_P and i != leader]
                        if worst:
                            out = min(worst, key=lambda i: pb[i])
                        else:
                            why = f"plné ({spec['cap']}) a žiadne rameno nie je jasne horšie, čaká sa na dáta"
                    if not why:
                        if out:
                            r = next(r for r in act if r["id"] == out)
                            r.update(stav="vyradene", poznamka=f"vyradené {today}: P(najlepšie) {pb[out]:.0%} po {n[out]} videách")
                            notes.append(f"{label} {out}: vyradené (P(najlepšie) {pb[out]:.0%}, {n[out]} videí)")
                        live = set(ids) - {out}
                        pool.sort(key=lambda r: (0 if r.get("rodic") == leader else 1 if r.get("rodic") in live else 2))
                        pool = [r for r in pool if not r.get("rodic") or r["rodic"] in live] or pool
                        new = pool[0]
                        how = ("mutácia lídra " if new.get("rodic") == leader else "potomok ") + new["rodic"] \
                            if new.get("rodic") in live else "ďalšie v poradí"
                        new.update(stav="aktivne", od=str(today), poznamka=f"pridané {today}: {how}")
                        notes.append(f"{label} {new['id']}: pridané ({how})")
                        why = f"pridané {new['id']}"
                        if dim == "hacik":
                            notes += tie_niches(state, hook_niches, today)
            act = [r for r in rows if r["stav"] == "aktivne"]
            report["dims"].append({"label": label, "dim": dim, "grp": grp, "why": why, "rows": rows, "st": st,
                                   "pb": p_best([r["id"] for r in act], st, seed=f"{dim}-{grp}-{today}")})
    notes += tie_niches(state, hook_niches, today)
    return notes, report


def allocate(ids: list[str], base: dict[str, float], challengers: list[str], explore: float) -> dict[str, float]:
    """Váhy aktívnych ramien (priemer 1). Vyzývatelia spolu `explore`, jadro (1 - explore) podľa váh banditu."""
    if not ids:
        return {}
    core = [i for i in ids if i not in challengers] if challengers and explore > 0 else ids
    if not core:
        core, challengers = ids, []
    b = {i: base.get(i, 0) if base.get(i, 0) > 0 else 1.0 for i in core}
    tb = sum(b.values())
    share = explore if challengers and core != ids else 0.0
    w = {i: (1 - share) * b[i] / tb for i in core}
    for c in [i for i in ids if i not in core]:
        w[c] = share / (len(ids) - len(core))
    return {i: w[i] * len(ids) for i in ids}


def bandit_weights(ids: list[str], pb: dict[str, float], explore: float, floor: float = 0.1) -> dict[str, float]:
    """Thompson s penalizáciou: (1 - explore) x P(najlepšie) + explore rovnomerne (config weights.explore)."""
    if not ids:
        return {}
    raw = {i: max(floor / len(ids), pb.get(i, 0)) for i in ids}
    tot = sum(raw.values())
    return {i: ((1 - explore) * raw[i] / tot + explore / len(ids)) * len(ids) for i in ids}


def apply_weights(state: list[dict], tables: dict[str, list[dict]], st_by_dim: dict[str, dict], explore: float,
                  pb_by: dict[tuple, dict] | None = None, bandit_explore: float = 0.2) -> None:
    """Zapíše vaha do hooky.csv / caption-styly.csv / hashtag-sady.csv (riadky, ktoré fazy.csv pozná).
    pb_by[(dim, skupina)] = penalizované P(najlepšie); bez neho (fáza 1) sa berú váhy z banditov."""
    for dim, spec in DIMS.items():
        if "file" not in spec:
            continue
        rows, key = tables[spec["file"]], spec["key"]
        st = st_by_dim.get(dim, {})
        for grp in dict.fromkeys(r["skupina"] for r in state if r["dim"] == dim):
            srows = [r for r in state if r["dim"] == dim and r["skupina"] == grp]
            ids = [r["id"] for r in srows if r["stav"] == "aktivne"]
            ch = [r["id"] for r in srows if r["stav"] == "aktivne" and r.get("start") != "1"
                  and sum(st.get(r["id"], [0, 0, 0])[:2]) < MIN_N]
            target = [t for t in rows if (dim != "hacik" or t.get("piesen") == grp)]
            base = {t[key]: float(t.get("vaha") or 0) for t in target}
            if pb_by and (dim, grp) in pb_by:  # jadro podľa penalizovaného banditu z fáz (prebije lavide/captions)
                core = [i for i in ids if i not in ch]
                base = bandit_weights(core, pb_by[(dim, grp)], bandit_explore)
            w = allocate(ids, base, ch, explore)
            known = {r["id"] for r in srows}
            for t in target:
                if t[key] in w:
                    t["vaha"] = f"{w[t[key]]:.2f}"
                elif t[key] in known:
                    t["vaha"] = "0"


def default_state() -> list[dict]:
    """Štartová množina pre Špaky (zdôvodnenie v strategy/model-prehlad.md). Ostatné piesne: init_song."""
    rows = []

    def add(dim, ids, pool, grp=""):
        for i in ids:
            rows.append({"dim": dim, "skupina": grp, "id": i, "stav": "aktivne", "rodic": "", "start": "1",
                         "od": "", "poznamka": "štart"})
        for i, parent in pool:
            rows.append({"dim": dim, "skupina": grp, "id": i, "stav": "caka", "rodic": parent, "start": "0",
                         "od": "", "poznamka": ""})
    add("hacik", ["SP-L1", "SP-L3", "SP-L5"], [("SP-L2", "SP-L1"), ("SP-L6", "SP-L5"), ("SP-L4", "SP-L1")], "Špaky")
    add("nika", ["introvert", "rano_po", "situationship"],
        [("piatok_vecer", "introvert"), ("sk_cz_hudba", "introvert"), ("muzikanti", "rano_po"),
         ("silvester", "rano_po"), ("red_flags", "situationship"), ("zly_den", "introvert"), ("skuskove", "introvert")])
    add("caption_styl", ["vyzva", "priznanie"], [("kratke", "priznanie")])
    add("tag_set", ["N2_SK", "N1_SKCZ"], [("N2_CZ", "N2_SK"), ("N1_ZANER", "N1_SKCZ")])
    add("styl_videa", ["veta-vers", "len-vers", "karaoke-jemne"],
        [("len-veta", "veta-vers"), ("A-dennik", "veta-vers"), ("B-vers", "len-vers"), ("C-pribeh", "veta-vers"),
         ("rytmus-4", "A-dennik"), ("rytmus-6", "rytmus-4")])
    add("zaber", ["archive", "stock"], [("vlastne", "")])
    return rows


# ------------------------------------------------------------------ výstup


def write_report(f: Path, notes: list[str], rep: dict, today: dt.date) -> None:
    L = [f"# Fázy modelu ({today})", "",
         f"_Automaticky z `tools/fazy.py`. Zmeraných videí (≥ {MIN_VIEWS} zhliadnutí): {rep['n']}. "
         f"Fáza {rep['faza']}, nové ramená dostávajú spolu {rep['explore']:.0%} videí."
         + (f" Ďalšia fáza od {rep['next']} zmeraných videí." if rep["next"] else "") + "_", "",
         f"Úspech = video nad priemerom (zdieľania + uloženia na 1000 zhliadnutí). Kým má rameno menej ako {MIN_N} videí, "
         "interval je taký široký, že sa o ňom nič netvrdí; P(najlepšie) je vtedy skoro náhoda.",
         f"Slabé video = pod {WEAK_FRAC:.0%} mediánu; v P(najlepšie) sa počíta ako {1 + PENALTY} neúspechy (penalizácia). "
         f"Rameno s ≥ {RETIRE_N} videami, ktorého podiel slabých má dolnú hranicu 95 % intervalu nad {WEAK_SHARE:.0%}, vypadne. "
         "Nové ramená sú len mutácie ramien s aspoň mediánovým skóre."
         + (f" Vynechaných {rep['vynechane']} videí s podozrením na potlačený dosah (`dosah-prehlad.md`)." if rep.get("vynechane") else "")
         + (f" História účtov (`historia-prehlad.md`) vstupuje do prahu ako {rep['historia'][1]:.0f} videí s priemerom "
            f"{rep['historia'][0]:.1f}" + (f"; aktuálny prah {rep['prah']:.1f}." if rep.get("prah") is not None else ".")
            if rep.get("historia") else ""),
         ""]
    if notes:
        L += ["## Zmeny", ""] + [f"- {n}" for n in notes] + [""]
    for d in rep["dims"]:
        L += [f"## {d['label']}", "", f"Rozšírenie: {d['why'] or '–'}", "",
              "| rameno | stav | videí | úspechy | úspešnosť (95 % interval) | slabé | P(najlepšie) | poznámka |",
              "|---|---|---|---|---|---|---|---|"]
        for r in d["rows"]:
            s, fl, wk = (d["st"].get(r["id"], [0, 0, 0]) + [0])[:3]
            n = s + fl
            lo, hi = wilson(s, n)
            ci = f"{s / n:.0%} ({lo:.0%} – {hi:.0%})" if n else "–"
            if n and n < MIN_N:
                ci += " málo dát"
            pb = d["pb"].get(r["id"])
            L.append(f"| {r['id']} | {r['stav']} | {n} | {s} | {ci} | {wk if n else ''} | {'–' if pb is None or n < MIN_N else f'{pb:.0%}'} | {r.get('poznamka', '')} |")
        L.append("")
    f.write_text("\n".join(L), encoding="utf-8")


def load_cfg() -> dict:
    try:
        import yaml
        return yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8")) or {}
    except Exception:
        return {}


def available_visuals(cfg: dict) -> dict[str, set[str]]:
    """Čo sa dá naozaj zapnúť: presety z render.styles a neprázdne priečinky záberov."""
    out: dict[str, set[str]] = {}
    rc = cfg.get("render") or {}
    if rc.get("styles"):
        out["styl_videa"] = {s.get("name", "") for s in rc["styles"]}
    fd = ROOT / ((cfg.get("paths") or {}).get("footage") or "footage")
    if fd.exists():
        out["zaber"] = {d.name for d in fd.iterdir() if d.is_dir() and any(
            f.suffix.lower() in {".mp4", ".mov", ".m4v", ".webm", ".mkv", ".jpg", ".jpeg", ".png", ".webp"}
            for f in d.rglob("*"))}
    return out


def weekly_song(cfg: dict | None = None) -> str:
    cfg = load_cfg() if cfg is None else cfg
    ws = str(cfg.get("weekly_song") or "")
    meta = ROOT / "songs" / ws / "song.yaml"
    try:
        import yaml
        return str((yaml.safe_load(meta.read_text(encoding="utf-8")) or {}).get("title") or ws) if ws else ""
    except Exception:
        return ws


def run(today: dt.date | None = None, dry: bool = False, song: str | None = None) -> list[str]:
    today = today or dt.date.today()
    state = read(STATE) or default_state()
    for r in state:
        for k in FIELDS:
            r.setdefault(k, "")
    tables = {"HOOKS": read(HOOKS), "STYLY": read(STYLY), "SADY": read(SADY)}
    hn = {r["lyric_ref"]: [x.strip() for x in r["niches"].split(";") if x.strip()] for r in read(HNIKY)}
    log, metrics = read(LOG), read(METRICS)
    cfg = load_cfg()
    try:  # podozrenie na potlačený dosah: tieto videá sa neučia (tools/dosah.py)
        import dosah
        dres = dosah.run(today, dry=dry) if (dosah.LOG == LOG) else dosah.analyze(log, metrics, cfg)
        noisy, suspects = dosah.noisy(dres["videa"]), dres["obsah"]
    except Exception as e:  # noqa: BLE001 – fázy nesmú spadnúť kvôli dosahu
        noisy, suspects = set(), []
        print(f"  ! dosah: {e}")
    try:  # história účtov z Bufferu (tools/historia.py) ako štartovací prah úspechu s nízkou váhou
        import historia
        prior = historia.prior(today=today)
    except Exception as e:  # noqa: BLE001
        prior = None
        print(f"  ! história: {e}")
    notes, rep = step(state, tables["HOOKS"], log, metrics, today, hn, weekly_song(cfg) if song is None else song,
                      available_visuals(cfg), noisy, suspects, prior)
    st_by_dim = {x["dim"]: x["st"] for x in rep["dims"]}
    pb_by = {(x["dim"], x["grp"]): x["pb"] for x in rep["dims"]} if rep["faza"] >= 2 else None
    apply_weights(state, tables, st_by_dim, rep["explore"], pb_by,
                  float((cfg.get("weights") or {}).get("explore", 0.2)))
    if not dry:
        write(STATE, state, FIELDS)
        for name, p in (("HOOKS", HOOKS), ("STYLY", STYLY), ("SADY", SADY)):
            if tables[name]:
                write(p, tables[name], list(tables[name][0].keys()))
        write_report(REPORT, notes, rep, today)
    head = f"fáza {rep['faza']}: {rep['n']} zmeraných videí, nové ramená {rep['explore']:.0%} videí"
    return [head] + notes + [f"{d['label']}: {d['why']}" for d in rep["dims"] if d["why"]]


def main(argv: list[str]) -> None:
    args = [a for a in argv if not a.startswith("--")]
    if not args or args[0] not in ("krok", "stav"):
        sys.exit(__doc__)
    for line in run(dry="--dry" in argv or args[0] == "stav"):
        print("  " + line)


if __name__ == "__main__":
    main(sys.argv[1:])
