#!/usr/bin/env python3
"""Týždenná štatistická analýza bez tokenov (iba stdlib).

Číta strategy/data/ (Spotify) a strategy/videa-log.csv + metriky.csv (TikTok/Reels/Shorts) a píše:
  strategy/model-prehlad.md   (blok medzi <!-- AUTO:START --> a <!-- AUTO:END -->: parameter, odhad, interval, n)
  strategy/tyzden-analyza.md  (čo sa zmenilo, čo je významné, čo dáta nepodporia, čo vyžaduje interpretáciu)
  strategy/model-historia.csv (história odhadov na porovnanie medzi týždňami)
"""
from __future__ import annotations

import csv
import datetime as dt
import itertools
import math
import random
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
Z95 = 1.959964
MIN_VIEWS = 100       # video pod týmto počtom zhliadnutí sa do TikTok analýz nepočíta
MIN_GROUP = 5         # minimum videí na skupinu (háčik/formát/niku), aby sa testovala
PERM = 10000
AUTO_START, AUTO_END = "<!-- AUTO:START -->", "<!-- AUTO:END -->"
RELEASE_SKIP = {"Inhalujem - Piano Version"}  # verzia bez vlastného stĺpca v master_denne.csv

# ------------------------------------------------------------------ štatistické základy


def wilson(k: int, n: int, z: float = Z95) -> tuple[float, float, float]:
    if n <= 0:
        return float("nan"), float("nan"), float("nan")
    ph = k / n
    d = 1 + z * z / n
    c = (ph + z * z / (2 * n)) / d
    h = z * math.sqrt(ph * (1 - ph) / n + z * z / (4 * n * n)) / d
    return ph, c - h, c + h


def two_prop_z(k1: int, n1: int, k2: int, n2: int) -> tuple[float, float]:
    """z a dvojstranná p-hodnota (združený odhad)."""
    if min(n1, n2) <= 0:
        return float("nan"), float("nan")
    p = (k1 + k2) / (n1 + n2)
    se = math.sqrt(p * (1 - p) * (1 / n1 + 1 / n2))
    if se == 0:
        return 0.0, 1.0
    z = (k1 / n1 - k2 / n2) / se
    return z, math.erfc(abs(z) / math.sqrt(2))


def ranks(xs: list[float]) -> list[float]:
    order = sorted(range(len(xs)), key=lambda i: xs[i])
    r = [0.0] * len(xs)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and xs[order[j + 1]] == xs[order[i]]:
            j += 1
        for k in range(i, j + 1):
            r[order[k]] = (i + j) / 2 + 1
        i = j + 1
    return r


def spearman(x: list[float], y: list[float]) -> float:
    rx, ry = ranks(x), ranks(y)
    mx, my = statistics.fmean(rx), statistics.fmean(ry)
    num = sum((a - mx) * (b - my) for a, b in zip(rx, ry))
    den = math.sqrt(sum((a - mx) ** 2 for a in rx) * sum((b - my) ** 2 for b in ry))
    return num / den if den else 0.0


def spearman_perm(x: list[float], y: list[float]) -> tuple[float, float, str]:
    """ρ a jednostranný permutačný p (smer podľa znamienka ρ); exaktný pre n ≤ 8, inak Monte Carlo."""
    n = len(x)
    rho = spearman(x, y)
    sign = 1 if rho >= 0 else -1
    obs = sign * rho - 1e-12
    if n <= 8:
        tot = hit = 0
        for perm in itertools.permutations(y):
            tot += 1
            hit += sign * spearman(x, list(perm)) >= obs
        return rho, hit / tot, f"exaktný ({tot} permutácií)"
    rng = random.Random(1)
    yy = list(y)
    hit = 0
    for _ in range(PERM):
        rng.shuffle(yy)
        hit += sign * spearman(x, yy) >= obs
    return rho, (hit + 1) / (PERM + 1), f"Monte Carlo ({PERM})"


def perm_diff(a: list[float], b: list[float], seed: int = 1) -> float:
    """Dvojstranný permutačný test rozdielu priemerov na úrovni videí (nie zhliadnutí)."""
    obs = abs(statistics.fmean(a) - statistics.fmean(b))
    pool = a + b
    rng = random.Random(seed)
    na, hit = len(a), 0
    for _ in range(PERM):
        rng.shuffle(pool)
        hit += abs(statistics.fmean(pool[:na]) - statistics.fmean(pool[na:])) >= obs - 1e-12
    return (hit + 1) / (PERM + 1)


def boot_ci(xs: list[float], seed: int = 2) -> tuple[float, float]:
    rng = random.Random(seed)
    ms = sorted(statistics.fmean(rng.choices(xs, k=len(xs))) for _ in range(2000))
    return ms[int(0.025 * len(ms))], ms[int(0.975 * len(ms)) - 1]


def fmt(x: float, d: int = 1) -> str:
    return "–" if x is None or (isinstance(x, float) and math.isnan(x)) else f"{x:.{d}f}".replace(".", ",")


def pct(x: float) -> str:
    return "–" if math.isnan(x) else fmt(100 * x) + " %"


def pfmt(p: float) -> str:
    return "–" if math.isnan(p) else ("< 0,001" if p < 0.001 else fmt(p, 3))


# ------------------------------------------------------------------ načítanie


def read_csv(f: Path) -> list[dict]:
    if not f.exists():
        return []
    with open(f, encoding="utf-8-sig", newline="") as fh:
        return list(csv.DictReader(fh))


def num(x) -> float:
    try:
        return float(str(x).replace(",", "."))
    except (TypeError, ValueError):
        return 0.0


# ------------------------------------------------------------------ Spotify časť


def spotify(data: Path) -> tuple[list[dict], list[str]]:
    """Vráti riadky tabuľky parametrov [{parameter, odhad, interval, n, metoda, key, value}] a poznámky."""
    rows: list[dict] = []
    notes: list[str] = []
    songs = read_csv(data / "piesne_suhrn.csv")
    daily = read_csv(data / "master_denne.csv")

    def add(parameter, odhad, interval, n, metoda, key="", value=float("nan")):
        rows.append({"parameter": parameter, "odhad": odhad, "interval": interval, "n": n, "metoda": metoda,
                     "key": key, "value": value})

    # 1. save rate po piesňach (12 mes.)
    tot_l = tot_s = 0
    per = []
    for s in songs:
        n, k = int(num(s["posluchaci_1year"])), int(num(s["ulozenia_1year"]))
        if n > 0:
            ph, lo, hi = wilson(k, n)
            per.append((s["piesen"], k, n))
            add(f"Save rate {s['piesen']} (uloženia / poslucháči, 12 mes.)", pct(ph), f"{pct(lo)} – {pct(hi)}",
                f"{n} posl.", "Wilson 95 %", f"save_{s['piesen']}", ph)
    for name in ("Špaky",):
        mine = [(k, n) for (nm, k, n) in per if nm == name]
        rest = [(k, n) for (nm, k, n) in per if nm != name]
        if mine and rest:
            k1, n1 = mine[0]
            k2, n2 = sum(k for k, _ in rest), sum(n for _, n in rest)
            ph, lo, hi = wilson(k2, n2)
            add(f"Save rate ostatné piesne spolu (bez {name})", pct(ph), f"{pct(lo)} – {pct(hi)}", f"{n2} posl.",
                "Wilson; poslucháči sa medzi piesňami prekrývajú → interval je príliš úzky", "save_rest", ph)
            z, p = two_prop_z(k1, n1, k2, n2)
            add(f"Rozdiel {name} vs. ostatné", f"{fmt(100 * (k1 / n1 - k2 / n2))} p. b.", f"z = {fmt(z)}; p {pfmt(p)}",
                "", "test dvoch podielov; nezávislosť porušená, nehovorí o príčine (kvalita vs. zloženie publika)",
                "save_diff", k1 / n1 - k2 / n2)

    # 2. dátumy vydaní a denné rady
    dates = [r["datum"] for r in daily]
    idx = {d: i for i, d in enumerate(dates)}
    rel = []
    for s in songs:
        col = f"streamy_{s['piesen']}"
        if s["piesen"] in RELEASE_SKIP or not daily or col not in daily[0] or s["datum_vydania"] not in idx:
            continue
        if dt.date.fromisoformat(s["datum_vydania"]) <= dt.date.fromisoformat(dates[0]) + dt.timedelta(days=28):
            continue  # vydanie pred začiatkom dát nemá čistý štart
        rel.append((s["datum_vydania"], s["piesen"], col, idx[s["datum_vydania"]]))
    rel.sort()
    series = lambda col: [num(r[col]) for r in daily]  # noqa: E731

    first_week, ret = [], []
    for d, nm, col, i in rel:
        ys = series(col)
        fw = sum(ys[i:i + 7])
        first_week.append(fw)
        late = ys[i + 28:i + 90]
        if len(ys) >= i + 91 and fw > 0:
            ret.append((nm, statistics.fmean(late) / (fw / 7)))
    if len(first_week) >= 3:
        rho, p, how = spearman_perm(list(range(len(first_week))), first_week)
        small = " n je príliš malé na spoľahlivý záver; jedna odľahlá hodnota by ho zmenila." if len(first_week) < 8 else ""
        add("Streamy v 1. týždni po vydaní (proxy pre S)", ", ".join(str(int(x)) for x in first_week), "", f"{len(first_week)} vydaní",
            f"Spearman ρ = {fmt(rho, 2)} vs. poradie vydania, {how}, jednostranný p = {pfmt(p)}.{small}",
            "first_week_rho", rho)
        add("  p-hodnota trendu S", pfmt(p), "", f"{len(first_week)} vydaní", how, "first_week_p", p)
        if len(first_week) < 6:
            notes.append(f"Trend 1. týždňa: n = {len(first_week)} vydaní, závery sú orientačné (nízka sila testu).")
    if ret:
        vals = [v for _, v in ret]
        add("Retencia (priem. denné streamy dni 29–90 / 1. týždeň)", f"medián {fmt(statistics.median(vals), 2)}",
            f"rozsah {fmt(min(vals), 2)} – {fmt(max(vals), 2)}", f"{len(vals)} vydaní",
            "bez intervalu spoľahlivosti; konzistentné s R < 1, ak hlboko pod 1", "retencia", statistics.median(vals))

    # 3. konverzia fanúšikov a zdvih predchádzajúcej piesne
    sv, fol = series("ucet_ulozenia"), series("ucet_followeri")
    conv_lines = []
    for j, (d, nm, col, i) in enumerate(rel):
        if i < 29 or i + 7 > len(sv):
            continue
        base = statistics.fmean(sv[i - 29:i - 1])
        excess = sum(sv[i - 1:i + 7]) - 8 * base
        before = fol[i - 1]
        conv = excess / before if before > 0 else float("nan")
        lift = float("nan")
        if j > 0 and i + 28 <= len(sv):
            pc, pi = rel[j - 1][2], i
            ps = series(pc)
            pre, post = sum(ps[pi - 28:pi]), sum(ps[pi:pi + 28])
            lift = post / pre if pre > 0 else float("nan")
        conv_lines.append((d, nm, excess, before, conv, rel[j - 1][1] if j else "–", lift))
        add(f"Konverzia fanúšikov {nm} ({d})", fmt(conv, 2), "", "",
            f"nadbytočné uloženia dni −1…+6 ({fmt(excess, 0)}) / followeri pred vydaním ({int(before)}); počíta uloženia, nie ľudí",
            f"fanconv_{nm}", conv)
        if j > 0:
            add(f"Zdvih predchádzajúcej piesne {rel[j - 1][1]} po {nm}", fmt(lift, 2), "", "",
                "streamy 28 dní po / 28 dní pred; mätúci faktor: prirodzený pokles starej piesne", f"lift_{nm}", lift)
    if len(conv_lines) < 8:
        notes.append(f"Konverzia fanúšikov a zdvih: n = {len(conv_lines)} vydaní, len popis, bez intervalov.")
    return rows, notes


# ------------------------------------------------------------------ TikTok / Reels / Shorts časť

ALIAS = {  # labely z Postizu sa líšia po platformách, preto aliasy
    "views": ("views", "impressions", "plays", "video views", "reach", "zhliadnutia"),
    "likes": ("likes", "like", "lajky"),
    "shares": ("shares", "share", "zdielania", "zdieľania"),
    "saves": ("saves", "save", "bookmarks", "favorites", "ulozenia", "uloženia"),
    "watch": ("average watch time", "avg watch time", "average_watch_time", "watch time", "priemerný čas pozerania"),
}
K_SHRINK = 3          # w = n / (n + k): čiastočné zmenšenie efektu háčika (empirický Bayes)
EPS = 1.0
SHARE_PLATFORMS = ("tiktok", "instagram")  # zdieľania/uloženia sú len tu, YouTube ich nevracia


def plat_key(p: str) -> str:
    p = (p or "").lower()
    for k in ("tiktok", "instagram", "youtube"):
        if k in p:
            return k
    return p or "?"


def consistent_saves(per: dict) -> dict:
    """Uloženia sú nepovinné. Na platforme, kde ich nemá každé video, sa vynechajú všetkým jej videám,
    aby videá s vyplnenými uloženiami neboli zvýhodnené. Úspech je potom len zo zdieľaní na 1000 zhliadnutí."""
    for pl in {p for _v, p in per}:
        cells = [c for (_v, p), c in per.items() if p == pl]
        if not all("saves" in c for c in cells):
            for c in cells:
                c.pop("saves", None)
    return per


def platform_rows(log: list[dict], metrics: list[dict]) -> list[dict]:
    """Jeden riadok = (video_id, platforma): views, likes, shares, saves, watch + metadáta z logu."""
    latest: dict[tuple, tuple[str, float]] = {}
    for m in metrics:
        k = (m["video_id"], plat_key(m.get("platforma", "")), (m.get("metrika") or "").strip().lower())
        if k not in latest or m.get("stiahnute", "") >= latest[k][0]:
            latest[k] = (m.get("stiahnute", ""), num(m.get("hodnota")))
    cell: dict[tuple, dict] = {}
    for (vid, pl, lab), (_d, val) in latest.items():
        for key, names in ALIAS.items():
            if lab in names:
                c = cell.setdefault((vid, pl), {})
                # viac labelov pre tú istú metriku (views a reach=0): najvyššia hodnota, nie posledná
                c[key] = max(val, c.get(key, val))
    consistent_saves(cell)
    meta = {}
    for r in log:
        meta.setdefault(r.get("video_id"), r)
    zab = zabery_log()
    out = []
    for (vid, pl), c in cell.items():
        r = meta.get(vid)
        if r and c.get("views", 0) > 0:
            out.append({"video_id": vid, "platform": pl, **c, "hook": r.get("hook_id", ""),
                        "format": f"{r.get('zdroj_zaberu', '')}|{r.get('styl', '')}", "nika": r.get("nika", "") or "?",
                        "batch": r.get("batch", "") or "?",
                        "caption_styl": r.get("caption_styl", "") or "?", "tag_set": r.get("tag_set", "") or "?",
                        "strih": zab.get(vid, {}).get("strih", "") or "?", "zaber_typ": zab.get(vid, {}).get("zaber_typ", "") or "?"})
    return out


def zabery_log() -> dict[str, dict]:
    """strategy/zabery-log.csv (zabery.py): strih (jeden/dva/rytmus) a typ záberu (noc-pohyb ...) podľa video_id."""
    f = ROOT / "strategy" / "zabery-log.csv"
    if not f.exists():
        return {}
    with open(f, encoding="utf-8") as fh:
        return {r["video_id"]: r for r in csv.DictReader(fh)}


def rel(x: float, med: float) -> float:
    return math.log((x + EPS) / (med + EPS))


def pooled_creatives(rows: list[dict]) -> tuple[dict[str, dict], dict]:
    """Kľúč kreatívy = video_id. Metriky sa normalizujú v rámci platformy: rel = log((x+ε)/medián platformy).
    Spoločné skóre = priemer rel cez metriky dostupné na VŠETKÝCH platformách s dátami (views, likes/1000 views,
    watch ak ho vrátia všetky). Skóre zdieľaní+uložení sa pooluje len cez TikTok+IG. Vracia (kreatívy, platformové mediány)."""
    plats = sorted({r["platform"] for r in rows})
    metrics_def = {"views": lambda r: r["views"],
                   "likes": lambda r: r["likes"] / r["views"] * 1000 if "likes" in r else None,
                   "watch": lambda r: r["watch"] if "watch" in r else None,
                   "shsv": lambda r: (r.get("shares", 0) + r.get("saves", 0)) / r["views"] * 1000
                   if ("shares" in r or "saves" in r) else None}
    meds: dict[tuple, float] = {}
    for pl in plats:
        for mk, f in metrics_def.items():
            xs = [f(r) for r in rows if r["platform"] == pl and r["views"] >= MIN_VIEWS and f(r) is not None]
            if len(xs) >= 3:
                meds[(pl, mk)] = statistics.median(xs)
    common = [mk for mk in ("views", "likes", "watch") if all((pl, mk) in meds for pl in plats)]
    share_pl = [pl for pl in plats if pl in SHARE_PLATFORMS and (pl, "shsv") in meds]
    cre: dict[str, dict] = {}
    for r in rows:
        if r["views"] < MIN_VIEWS:
            continue
        c = cre.setdefault(r["video_id"], {"hook": r["hook"], "format": r["format"], "nika": r["nika"], "batch": r["batch"],
                                           "caption_styl": r["caption_styl"], "tag_set": r["tag_set"],
                                           "strih": r.get("strih", "?"), "zaber_typ": r.get("zaber_typ", "?"),
                                           "common": [], "shsv": [], "platforms": set()})
        c["platforms"].add(r["platform"])
        for mk in common:
            v = metrics_def[mk](r)
            if v is not None:
                c["common"].append(rel(v, meds[(r["platform"], mk)]))
        if r["platform"] in share_pl:
            c["shsv"].append(rel(metrics_def["shsv"](r), meds[(r["platform"], "shsv")]))
    for c in cre.values():
        c["score"] = statistics.fmean(c["common"]) if c["common"] else float("nan")
        c["shsv_score"] = statistics.fmean(c["shsv"]) if c["shsv"] else float("nan")
    info = {"plats": plats, "meds": meds, "common": common, "share_pl": share_pl}
    return cre, info


def shrunk_effects(cre: dict[str, dict], dim: str, score: str) -> dict[str, tuple[float, int, float]]:
    """Efekt skupiny (háčik/formát/nika) = μ + w (m − μ), w = n/(n+k); vracia {skupina: (zmenšený, n, surový)}."""
    vals = [c[score] for c in cre.values() if not math.isnan(c[score])]
    if not vals:
        return {}
    mu = statistics.fmean(vals)
    groups: dict[str, list[float]] = {}
    for c in cre.values():
        if not math.isnan(c[score]):
            groups.setdefault(c[dim] or "?", []).append(c[score])
    return {g: (mu + len(x) / (len(x) + K_SHRINK) * (statistics.fmean(x) - mu), len(x), statistics.fmean(x))
            for g, x in groups.items()}


def tiktok(log: list[dict], metrics: list[dict]) -> tuple[list[dict], list[str], list[dict]]:
    """Analýza TikTok + Reels + Shorts spolu (poolovanie cez platformy) a po platformách."""
    rows, notes, sig = [], [], []
    pr = platform_rows(log, metrics)
    if not pr:
        return rows, ["TikTok/Reels/Shorts: zatiaľ žiadne metriky, parametre s, k, p čakajú na dáta."], sig
    cre, info = pooled_creatives(pr)
    plats = info["plats"]
    low = sum(1 for r in pr if r["views"] < MIN_VIEWS)
    notes.append(f"Platformy v dátach: {', '.join(plats)}. Vynechaných {low} záznamov pod {MIN_VIEWS} zhliadnutí; v spoločných skóre {len(cre)} kreatív.")
    notes.append("Spoločné skóre = priemer log-normalizovaných metrík dostupných na všetkých platformách: "
                 + (", ".join(info["common"]) or "žiadna spoločná metrika")
                 + (f"; zdieľania+uloženia len {', '.join(info['share_pl'])}" if info["share_pl"] else "; zdieľania/uloženia zatiaľ nie sú")
                 + ". Dopozeranie sa použije, až ho vrátia všetky platformy.")
    # po platformách
    for pl in plats:
        sub = [r for r in pr if r["platform"] == pl and r["views"] >= MIN_VIEWS]
        if not sub:
            continue
        vs = [r["views"] for r in sub]
        rows.append({"parameter": f"[{pl}] zhliadnutia (medián)", "odhad": fmt(statistics.median(vs), 0), "interval": "",
                     "n": f"{len(sub)} videí", "metoda": "efekt platformy: úroveň sa nepoolovala, normalizuje sa",
                     "key": f"plat_{pl}_views", "value": statistics.median(vs)})
        lk = [r["likes"] / r["views"] * 1000 for r in sub if "likes" in r]
        if lk:
            rows.append({"parameter": f"[{pl}] lajky / 1000 zhliadnutí (medián)", "odhad": fmt(statistics.median(lk), 1), "interval": "",
                         "n": f"{len(lk)} videí", "metoda": "po platforme", "key": f"plat_{pl}_likes", "value": statistics.median(lk)})
        if pl in SHARE_PLATFORMS:
            sh = [(r.get("shares", 0) + r.get("saves", 0)) / r["views"] * 1000 for r in sub if "shares" in r or "saves" in r]
            if sh:
                lo, hi = boot_ci(sh) if len(sh) >= MIN_GROUP else (float("nan"),) * 2
                rows.append({"parameter": f"[{pl}] zdieľania+uloženia / 1000 zhliadnutí (priemer)", "odhad": fmt(statistics.fmean(sh), 1),
                             "interval": f"{fmt(lo, 1)} – {fmt(hi, 1)}" if not math.isnan(lo) else "", "n": f"{len(sh)} videí",
                             "metoda": "bootstrap po videách", "key": f"plat_{pl}_shsv", "value": statistics.fmean(sh)})
    # pooled: zmenšený efekt + permutačný test na úrovni kreatív
    ntests = 0
    for dim, title in (("hook", "háčik"), ("format", "formát (zdroj|štýl)"), ("nika", "nika"),
                       ("caption_styl", "štýl popisu"), ("tag_set", "sada hashtagov"),
                       ("strih", "strih (jeden/dva/rytmus)"), ("zaber_typ", "typ záberu (svetlo-pohyb)")):
        for score, sname in (("score", "spoločné skóre (log, všetky platformy)"), ("shsv_score", "zdieľania+uloženia (log, TikTok+IG)")):
            eff = shrunk_effects(cre, dim, score)
            for g, (sh, n, raw) in sorted(eff.items()):
                xs = [c[score] for c in cre.values() if (c[dim] or "?") == g and not math.isnan(c[score])]
                ys = [c[score] for c in cre.values() if (c[dim] or "?") != g and not math.isnan(c[score])]
                if n >= MIN_GROUP and len(ys) >= MIN_GROUP:
                    lo, hi = boot_ci(xs)
                    p = perm_diff(xs, ys)
                    ntests += 1
                    iv, ptxt = f"{fmt(lo, 2)} – {fmt(hi, 2)} (bootstrap po kreatívach; surový priemer)", pfmt(p)
                    if p < 0.05:
                        sig.append({"dim": title, "grp": g, "metric": sname, "mean": raw, "rest": statistics.fmean(ys), "n": n, "p": p})
                else:
                    iv, ptxt = "", f"netestované (n < {MIN_GROUP} kreatív)"
                rows.append({"parameter": f"{title} {g}: {sname}", "odhad": f"{fmt(sh, 2)} (zmenšený, w = {fmt(n / (n + K_SHRINK), 2)})",
                             "interval": iv, "n": f"{n} kreatív",
                             "metoda": f"empirický Bayes k = {K_SHRINK}; permutačný test skupina vs. ostatné, p = {ptxt}",
                             "key": f"tt_{dim}_{g}_{score}", "value": sh})
    if sig:
        notes.append(f"Významných (p < 0,05) je {len(sig)} z {ntests} testov; pri toľkých porovnaniach čakaj aj ~{fmt(0.05 * ntests, 1)} falošných. Podnet na overenie, nie dôkaz.")
    return rows, notes, sig


# ------------------------------------------------------------------ výstup


def table(rows: list[dict]) -> str:
    L = ["| Parameter | Odhad | Interval | n | Metóda / poznámka |", "| --- | --- | --- | --- | --- |"]
    for r in rows:
        L.append(f"| {r['parameter']} | {r['odhad']} | {r['interval']} | {r['n']} | {r['metoda']} |")
    return "\n".join(L)


def write_prehlad(f: Path, rows: list[dict], today: dt.date) -> None:
    block = f"{AUTO_START}\n_Automaticky generované `tools/analyza.py`, {today}. Intervaly 95 %. Ručné poznámky pod blokom sa nemenia._\n\n{table(rows)}\n{AUTO_END}"
    txt = f.read_text(encoding="utf-8") if f.exists() else "# Model – prehľad parametrov\n\n"
    if AUTO_START in txt and AUTO_END in txt:
        a, b = txt.index(AUTO_START), txt.index(AUTO_END) + len(AUTO_END)
        txt = txt[:a] + block + txt[b:]
    else:
        head, _, rest = txt.partition("\n\n")
        txt = head + "\n\n" + block + "\n\n" + rest
    f.write_text(txt, encoding="utf-8")


def history_changes(f: Path, rows: list[dict], today: dt.date) -> list[str]:
    old = read_csv(f)
    last: dict[str, tuple[str, float]] = {}
    for r in old:
        last[r["key"]] = (r["datum"], num(r["hodnota"]))
    changes = []
    for r in rows:
        if r["key"] and not math.isnan(r["value"]) and r["key"] in last:
            d0, v0 = last[r["key"]]
            if d0 != today.isoformat() and abs(r["value"] - v0) > max(1e-9, 0.05 * abs(v0)):
                changes.append(f"{r['parameter']}: {fmt(v0, 3)} → {fmt(r['value'], 3)} (od {d0})")
    new = not f.exists()
    with open(f, "a", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        if new:
            w.writerow(["datum", "key", "hodnota"])
        for r in rows:
            if r["key"] and not math.isnan(r["value"]):
                w.writerow([today.isoformat(), r["key"], f"{r['value']:.6g}"])
    return changes


def write_analyza(f: Path, today: dt.date, changes: list[str], notes: list[str], sig: list[dict],
                  sp_rows: list[dict], tt_rows: list[dict]) -> None:
    L = [f"# Týždenná analýza {today}", "",
         "Automaticky z `tools/analyza.py`. Tabuľky s odhadmi a intervalmi: `strategy/model-prehlad.md`.", ""]
    L += ["## Čo sa zmenilo od minulého behu", ""] + ([f"- {c}" for c in changes] or ["- nič, čo by sa líšilo o viac ako 5 % (alebo ide o prvý beh)"]) + [""]
    L += ["## Čo je štatisticky významné", ""]
    if sig:
        for s in sorted(sig, key=lambda x: x["p"]):
            L.append(f"- {s['dim']} **{s['grp']}**, {s['metric']}: {fmt(s['mean'], 2)} vs. {fmt(s['rest'], 2)} ostatné, "
                     f"n = {s['n']} videí, p = {pfmt(s['p'])}")
    else:
        L.append("- žiadny rozdiel medzi háčikmi, formátmi, nikami, štýlmi popisu ani sadami hashtagov nie je významný (p < 0,05)" if tt_rows
                 else "- zatiaľ nie sú TikTok dáta, nie je čo testovať")
    L += ["", "## Čo dáta nepodporia", ""]
    L += [f"- {n}" for n in notes] or ["- nič"]
    L += ["- Príčinu rozdielu medzi piesňami (kvalita vs. zloženie publika) Spotify dáta neodlíšia.",
          "- R (organické) sa z týchto dát odhadnúť nedá bez zdrojov streamov podľa zdroja.", ""]
    L += ["## Vyžaduje interpretáciu (analytické vlákno)", ""]
    flags = []
    if any(r["key"] == "save_Špaky" for r in sp_rows):
        flags.append("Save rate Špakov je možno skreslený výberom (verní fanúšikovia); porovnať s cudzími poslucháčmi z TikToku.")
    flags.append("Zhliadnutia sú silne zhlukované po videách; jednotka vzorky je video, nie zhliadnutie.")
    if sig:
        flags.append("Významné výsledky vyššie vznikli pri veľa porovnaniach naraz; overiť na novej dávke videí.")
    L += [f"- {x}" for x in flags]
    f.write_text("\n".join(L) + "\n", encoding="utf-8")


def main(root: Path = ROOT, today: dt.date | None = None) -> None:
    today = today or dt.date.today()
    st = root / "strategy"
    sp_rows, sp_notes = spotify(st / "data")
    bad = {r["video_id"] for r in read_csv(st / "dosah.csv") if r.get("stav") in ("podozrenie", "zasumene")}
    met = [m for m in read_csv(st / "metriky.csv") if m.get("video_id") not in bad]
    tt_rows, tt_notes, sig = tiktok(read_csv(st / "videa-log.csv"), met)
    if bad:
        tt_notes.append(f"Vynechaných {len(bad)} videí s podozrením na potlačený dosah (strategy/dosah-prehlad.md): "
                        "nie sú výsledkom obsahu.")
    rows = sp_rows + tt_rows
    write_prehlad(st / "model-prehlad.md", rows, today)
    changes = history_changes(st / "model-historia.csv", rows, today)
    write_analyza(st / "tyzden-analyza.md", today, changes, sp_notes + tt_notes, sig, sp_rows, tt_rows)
    print(f"  -> {st / 'model-prehlad.md'}\n  -> {st / 'tyzden-analyza.md'} ({len(rows)} parametrov, {len(sig)} významných)")


if __name__ == "__main__":
    try:
        main()
    except Exception as e:  # analýza nikdy nesmie zhodiť týždenný beh
        print(f"  ! analýza zlyhala: {e}")
        sys.exit(0)
