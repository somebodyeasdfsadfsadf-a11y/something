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

ALIAS = {
    "views": ("views", "impressions", "plays", "video views", "zhliadnutia"),
    "shares": ("shares", "share", "zdielania", "zdieľania"),
    "saves": ("saves", "save", "bookmarks", "favorites", "ulozenia", "uloženia"),
    "watch": ("average watch time", "avg watch time", "average_watch_time", "watch time", "priemerný čas pozerania"),
}


def video_table(log: list[dict], metrics: list[dict]) -> dict[str, dict]:
    latest: dict[tuple, tuple[str, float]] = {}
    for m in metrics:
        k = (m["video_id"], m.get("platforma", ""), (m.get("metrika") or "").strip().lower())
        if k not in latest or m.get("stiahnute", "") >= latest[k][0]:
            latest[k] = (m.get("stiahnute", ""), num(m.get("hodnota")))
    vids: dict[str, dict] = {}
    for (vid, _pl, lab), (_d, val) in latest.items():
        for key, names in ALIAS.items():
            if lab in names:
                v = vids.setdefault(vid, {"views": 0.0, "shares": 0.0, "saves": 0.0, "watch": []})
                if key == "watch":
                    v["watch"].append(val)
                else:
                    v[key] += val
    meta = {}
    for r in log:
        meta.setdefault(r.get("video_id"), r)
    out = {}
    for vid, v in vids.items():
        r = meta.get(vid)
        if not r:
            continue
        out[vid] = {"views": v["views"], "shares": v["shares"], "saves": v["saves"],
                    "watch": statistics.fmean(v["watch"]) if v["watch"] else float("nan"),
                    "hook": r.get("hook_id", ""), "format": f"{r.get('zdroj_zaberu', '')}|{r.get('styl', '')}",
                    "nika": r.get("nika", "") or "?", "batch": r.get("batch", "") or "?", "piesen": r.get("piesen", ""),
                    "caption_styl": r.get("caption_styl", "") or "?", "tag_set": r.get("tag_set", "") or "?"}
    return out


def tiktok(log: list[dict], metrics: list[dict]) -> tuple[list[dict], list[str], list[dict]]:
    rows, notes, sig = [], [], []
    vt = video_table(log, metrics)
    if not vt:
        return rows, ["TikTok/Reels/Shorts: zatiaľ žiadne metriky, parametre s, k, p čakajú na dáta."], sig
    ok = {k: v for k, v in vt.items() if v["views"] >= MIN_VIEWS}
    low = len(vt) - len(ok)
    notes.append(f"Zahrnuté {len(ok)} videí s aspoň {MIN_VIEWS} zhliadnutiami; vynechaných {low} (príliš málo zhliadnutí na stabilný pomer).")
    if not ok:
        return rows, notes, sig
    for key, label, f in (("share", "zdieľania / 1000 zhliadnutí", lambda v: v["shares"] / v["views"] * 1000),
                          ("save", "uloženia / 1000 zhliadnutí", lambda v: v["saves"] / v["views"] * 1000),
                          ("watch", "priem. čas pozerania (s)", lambda v: v["watch"])):
        for v in ok.values():
            v[key] = f(v)
    metr = [("share", "zdieľania/1000"), ("save", "uloženia/1000"), ("watch", "čas pozerania (s)")]
    for dim, title in (("hook", "háčik"), ("format", "formát (zdroj|štýl)"), ("nika", "nika"),
                       ("caption_styl", "štýl popisu"), ("tag_set", "sada hashtagov")):
        groups: dict[str, list[dict]] = {}
        for v in ok.values():
            groups.setdefault(v[dim] or "?", []).append(v)
        for g, vs in sorted(groups.items()):
            rest = [v for k, vv in groups.items() if k != g for v in vv]
            for key, mname in metr:
                xs = [v[key] for v in vs if not math.isnan(v[key])]
                ys = [v[key] for v in rest if not math.isnan(v[key])]
                if not xs:
                    continue
                m = statistics.fmean(xs)
                if len(xs) >= MIN_GROUP and len(ys) >= MIN_GROUP:
                    lo, hi = boot_ci(xs)
                    p = perm_diff(xs, ys)
                    iv, ptxt = f"{fmt(lo, 2)} – {fmt(hi, 2)} (bootstrap po videách)", pfmt(p)
                    if p < 0.05:
                        sig.append({"dim": title, "grp": g, "metric": mname, "mean": m, "rest": statistics.fmean(ys),
                                    "n": len(xs), "p": p})
                else:
                    iv, ptxt, p = "", "netestované (n < %d videí)" % MIN_GROUP, float("nan")
                rows.append({"parameter": f"{title} {g}: {mname}", "odhad": fmt(m, 2), "interval": iv, "n": f"{len(xs)} videí",
                             "metoda": f"permutačný test skupina vs. ostatné na úrovni videí, p = {ptxt}",
                             "key": f"tt_{dim}_{g}_{key}", "value": m})
    ntests = sum(1 for r in rows if r["metoda"].endswith("p = netestované") is False and "p = " in r["metoda"] and "netest" not in r["metoda"])
    if sig:
        notes.append(f"Významných (p < 0,05) je {len(sig)} z {ntests} testov; pri toľkých porovnaniach čakaj aj ~{fmt(0.05 * ntests, 1)} falošných. Berie sa ako podnet na overenie, nie ako dôkaz.")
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
    tt_rows, tt_notes, sig = tiktok(read_csv(st / "videa-log.csv"), read_csv(st / "metriky.csv"))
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
