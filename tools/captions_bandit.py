#!/usr/bin/env python3
"""Popisy a hashtagy: generátor + Thompson sampling, bez tokenov (stdlib).

  python tools/captions_bandit.py weights              # prepočíta vaha v caption-styly.csv a hashtag-sady.csv
  python tools/captions_bandit.py gen <pieseň> N       # pridá N nových riadkov do strategy/captions.csv
  python tools/captions_bandit.py ensure <pieseň> N    # doplní, aby bolo aspoň N ešte nepoužitých riadkov
  (--dry = len vypíše)

Ramená (arms), ktoré sa optimalizujú, sú spoločné pre všetky niky a piesne, aby sa dáta nedelili na drobné:
  caption_styl  strategy/caption-styly.csv   (vyzva / priznanie / kratke)
  tag_set       strategy/hashtag-sady.csv    (vzor s {n1} {n2} = hashtagy niky z niky-tagy.csv)
Konkrétne texty (caption_tpl, screen_tpl) sa v rámci štýlu striedajú rovnomerne a len sa logujú.

Úspech videa = (zdieľania + uloženia) / 1000 zhliadnutí nad priemerom všetkých zmeraných videí
(rovnako ako váhy háčikov v lavide.py). Prvých 14 dní od prvého videa s daným stĺpcom rovnaké váhy,
potom Thompson sampling; `explore` (config weights.explore, 0,2) ide vždy rovnomerne na všetky ramená.
Rameno sa nikdy nevypína (je ich málo a sú lacné), dostane aspoň `floor`.
"""
from __future__ import annotations

import csv
import datetime as dt
import random
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
S = ROOT / "strategy"
CAPS, HOOKS, LOG, METRICS = S / "captions.csv", S / "hooky.csv", S / "videa-log.csv", S / "metriky.csv"
TPL, STYLY, SADY, NTAGY, HNIKY = (S / "caption-sablony.csv", S / "caption-styly.csv", S / "hashtag-sady.csv",
                                  S / "niky-tagy.csv", S / "hook-niky.csv")
FIELDS = ["song", "hook_id", "niche", "format", "on_screen_text", "caption", "hashtags", "slot", "lyric_ref",
          "cta_type", "screen_tpl", "caption_tpl", "caption_styl", "tag_set"]
FAZY, DOSAH = S / "fazy.csv", S / "dosah.csv"
ARM_FILES = {"caption_styl": STYLY, "tag_set": SADY}
FORMAT = {"share": "share_prompt", "save": "mood", "comment": "lyric_overlay", "follow": "discovery"}
ALIASES = {"views": ("views", "impressions", "plays", "video views", "zhliadnutia"),
           "shares": ("shares", "share", "zdielania", "zdieľania"),
           "saves": ("saves", "save", "bookmarks", "ulozenia", "uloženia")}


def read(p: Path) -> list[dict]:
    if not p.exists():
        return []
    with open(p, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def write(p: Path, rows: list[dict], fields: list[str]) -> None:
    with open(p, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)


def explore_share() -> float:
    try:
        import yaml
        cfg = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8")) or {}
        return float((cfg.get("weights") or {}).get("explore", 0.2))
    except Exception:
        return 0.2


# ------------------------------------------------------------------ váhy


def consistent_saves(per: dict) -> dict:
    """Uloženia sú nepovinné. Na platforme, kde ich nemá každé video, sa vynechajú všetkým jej videám,
    aby videá s vyplnenými uloženiami neboli zvýhodnené. Úspech je potom len zo zdieľaní na 1000 zhliadnutí."""
    for pl in {p for _v, p in per}:
        cells = [c for (_v, p), c in per.items() if p == pl]
        if not all("saves" in c for c in cells):
            for c in cells:
                c.pop("saves", None)
    return per


def video_rates(log: list[dict], metrics: list[dict], min_views: int = 100) -> dict[str, float]:
    latest: dict[tuple, tuple[str, float]] = {}
    for m in metrics:
        try:
            val = float(m.get("hodnota") or 0)
        except ValueError:
            continue
        k = (m.get("video_id"), m.get("platforma", ""), (m.get("metrika") or "").strip().lower())
        if k not in latest or m.get("stiahnute", "") >= latest[k][0]:
            latest[k] = (m.get("stiahnute", ""), val)
    per: dict[tuple, dict] = {}
    for (vid, plat, lab), (_d, val) in latest.items():
        for key, names in ALIASES.items():
            if lab in names:
                per.setdefault((vid, plat), {})[key] = val
    tot: dict[str, dict] = {}
    for (vid, _p), c in consistent_saves(per).items():
        t = tot.setdefault(vid, {"views": 0.0, "shares": 0.0, "saves": 0.0})
        for key, val in c.items():
            t[key] += val
    return {v: (t["shares"] + t["saves"]) / t["views"] * 1000 for v, t in tot.items() if t["views"] >= min_views}


def arm_stats(log: list[dict], rates: dict[str, float], col: str) -> dict[str, list[int]]:
    """{rameno: [úspechy, neúspechy]} – jedno video sa počíta raz, aj keď je na viacerých platformách."""
    if not rates:
        return {}
    mean = sum(rates.values()) / len(rates)
    seen, st = set(), {}
    for r in log:
        vid, arm = r.get("video_id"), (r.get(col) or "").strip()
        if not arm or vid in seen or vid not in rates:
            continue
        seen.add(vid)
        st.setdefault(arm, [0, 0])[0 if rates[vid] > mean else 1] += 1
    return st


def thompson(arms: list[str], st: dict[str, list[int]], explore: float, floor: float = 0.1,
             draws: int = 4000, seed: str = "") -> dict[str, float]:
    """Váha ramena (priemer = 1): (1 - explore) * P(najlepšie) + explore rovnomerne."""
    rnd = random.Random(seed or "arms")
    wins = Counter({a: 0 for a in arms})
    for _ in range(draws):
        d = {a: rnd.betavariate(1 + st.get(a, [0, 0])[0], 1 + st.get(a, [0, 0])[1]) for a in arms}
        wins[max(d, key=d.get)] += 1
    raw = {a: max(floor / len(arms), wins[a] / draws) for a in arms}
    tot = sum(raw.values())
    return {a: ((1 - explore) * raw[a] / tot + explore / len(arms)) * len(arms) for a in arms}


def recompute(log: list[dict], metrics: list[dict], today: dt.date, explore: float,
              warmup_days: int = 14) -> dict[str, list[str]]:
    try:  # videá s podozrením na potlačený dosah sa neučia (tools/dosah.py)
        import dosah
        bad = dosah.noisy(dosah.read(DOSAH))
    except Exception:  # noqa: BLE001
        bad = set()
    rates = {v: r for v, r in video_rates(log, metrics).items() if v not in bad}
    notes: dict[str, list[str]] = {}
    for col, f in ARM_FILES.items():
        rows = read(f)
        arms = [r["id"] for r in rows]
        dates = [r["datum"][:10] for r in log if r.get(col) and r.get("datum")]
        n = notes.setdefault(col, [])
        if not dates or (today - dt.date.fromisoformat(min(dates))).days < warmup_days:
            for r in rows:
                r["vaha"] = "1.0"
            n.append(f"{col}: prvých {warmup_days} dní (alebo žiadne videá) rovnaké váhy")
        else:
            st = arm_stats(log, rates, col)
            w = thompson(arms, st, explore, seed=f"{col}-{today}")
            for r in rows:
                r["vaha"] = f"{w[r['id']]:.2f}"
                s, fl = st.get(r["id"], [0, 0])
                n.append(f"{col} {r['id']}: váha {r['vaha']} (úspechy {s}/{s + fl})")
        write(f, rows, list(rows[0].keys()) if rows else ["id", "vaha"])
    return notes


# ------------------------------------------------------------------ generátor


def verse(t: str) -> str:
    parts = [x.strip() for x in t.split("/") if x.strip()]
    return " / ".join(parts[:2]).lower()


def pick_balanced(rows: list[dict], used: Counter, rnd: random.Random) -> dict:
    """Vyvážený výber úmerný váhe (smooth weighted round robin): rameno s najmenším použitím na jednotku váhy.
    Pri málo videách je to lepšie ako náhodné žrebovanie, lebo každé rameno dostane svoj podiel hneď."""
    live = [r for r in rows if float(r.get("vaha") or 0) > 0] or rows
    return min(live, key=lambda r: ((used[r["id"]] + 1) / max(float(r.get("vaha") or 0), 1e-9), rnd.random()))


SEASON = {"silvester": ((12, 20), (1, 3))}  # nika: (od (mesiac, deň), do) – mimo sezóny sa negeneruje


def in_season(niche: str, d: dt.date) -> bool:
    if niche not in SEASON:
        return True
    a, b = SEASON[niche]
    md = (d.month, d.day)
    return a <= md or md <= b if a > b else a <= md <= b


def niche_filter() -> set[str] | None:
    """Aktívne niky zo strategy/fazy.csv (tools/fazy.py); None = bez obmedzenia."""
    import fazy
    return fazy.active("nika", read(FAZY)) if FAZY.exists() else None


def generate(song: str, n: int, seed: str = "", today: dt.date | None = None,
             existing_rows: list[dict] | None = None) -> list[dict]:
    hooks = [h for h in read(HOOKS) if h.get("piesen") == song and (h.get("uryvok_text") or "").strip()
             and float(h.get("vaha") or 1) > 0]
    if not hooks:
        sys.exit(f"V hooky.csv nie sú aktívne úryvky pre '{song}'.")
    hn = {r["lyric_ref"]: [x.strip() for x in r["niches"].split(";") if x.strip()] for r in read(HNIKY)}
    tpl, styly, sady = read(TPL), read(STYLY), read(SADY)
    act_niche = niche_filter()
    ntag = {r["niche"]: r for r in read(NTAGY)}
    # `existing_rows` lets the moderation UI generate drafts without writing them into
    # the active captions.csv. Approved captions remain the only rows used by the renderer.
    caps = list(existing_rows) if existing_rows is not None else read(CAPS)
    used = {(c.get("on_screen_text"), c.get("caption")) for c in caps}
    niche_use = Counter(c.get("niche") for c in caps if c.get("song") == song)
    arm_use = Counter(c.get("caption_styl") for c in caps) + Counter(c.get("tag_set") for c in caps)
    tpl_use = Counter(c.get("screen_tpl") for c in caps) + Counter(c.get("caption_tpl") for c in caps)
    prefix = hooks[0]["lyric_ref"].split("-")[0]
    ids = [int(c["hook_id"].rsplit("-", 1)[-1]) for c in caps
           if c.get("hook_id", "").startswith(prefix + "-") and c["hook_id"].rsplit("-", 1)[-1].isdigit()]
    nxt = max(ids, default=0) + 1
    rnd = random.Random(seed or f"{song}-{len(caps)}")
    today = today or dt.date.today()
    out: list[dict] = []
    tries = 0
    while len(out) < n and tries < n * 50:
        tries += 1
        h = rnd.choice(hooks)
        niches = [x for x in (hn.get(h["lyric_ref"]) or ["sk_cz_hudba"]) if in_season(x, today)] or ["sk_cz_hudba"]
        if act_niche is not None:
            niches = [x for x in niches if x in act_niche] or niches[:1]
        niche = min(niches, key=lambda x: (niche_use[x], rnd.random()))
        styl = pick_balanced(styly, arm_use, rnd)["id"]  # optimalizované rameno
        sada = pick_balanced(sady, arm_use, rnd)         # optimalizované rameno
        screens = [t for t in tpl if t["niche"] == niche and t["kind"] == "screen"]
        capts = [t for t in tpl if t["niche"] == niche and t["kind"] == "caption" and t["styl"] == styl]
        if not screens or not capts:
            continue
        s = min(screens, key=lambda t: (tpl_use[t["id"]], rnd.random()))
        c = min(capts, key=lambda t: (tpl_use[t["id"]], rnd.random()))
        ost = f'{s["text"]}|{verse(h["uryvok_text"])}'
        cap = c["text"].format(title=song)
        if (ost, cap) in used:
            tpl_use[s["id"]] += 1  # skús inú kombináciu
            continue
        nt = ntag.get(niche, {"n1": "", "n2": ""})
        tags = " ".join(dict.fromkeys(sada["vzor"].format(n1=nt["n1"], n2=nt["n2"]).split()))
        late = c["cta_type"] not in ("follow",)
        day = "weekend" if len(out) % 3 == 2 else "weekday"
        out.append({"song": song, "hook_id": f"{prefix}-{nxt:02d}", "niche": niche,
                    "format": FORMAT.get(c["cta_type"], "lyric_overlay"), "on_screen_text": ost, "caption": cap,
                    "hashtags": tags, "slot": f"{day}_{'late' if late else 'midday'}", "lyric_ref": h["lyric_ref"],
                    "cta_type": c["cta_type"], "screen_tpl": s["id"], "caption_tpl": c["id"], "caption_styl": styl,
                    "tag_set": sada["id"]})
        used.add((ost, cap))
        niche_use[niche] += 1
        tpl_use[s["id"]] += 1
        tpl_use[c["id"]] += 1
        arm_use[styl] += 1
        arm_use[sada["id"]] += 1
        nxt += 1
    if len(out) < n:
        print(f"Pozor: len {len(out)} z {n} nových kombinácií. Pridaj šablóny do caption-sablony.csv.", file=sys.stderr)
    return out


def append(rows: list[dict]) -> None:
    caps = read(CAPS)
    write(CAPS, caps + rows, FIELDS)  # prepíše celý súbor, aby mali aj staré riadky nové stĺpce


def unused(song: str) -> int:
    done = {r.get("caption_id") for r in read(LOG) if r.get("caption_id")}
    return sum(1 for c in read(CAPS) if c.get("song") == song and c.get("hook_id") not in done)


def main(argv: list[str]) -> None:
    dry = "--dry" in argv
    args = [a for a in argv if not a.startswith("--")]
    if not args:
        sys.exit(__doc__)
    if args[0] == "weights":
        for col, ns in recompute(read(LOG), read(METRICS), dt.date.today(), explore_share()).items():
            for x in ns:
                print("  " + x)
        import fazy  # štartová množina a postupné rozširovanie: zapne/vypne ramená a prepíše váhy
        for x in fazy.run():
            print("  " + x)
        return
    if args[0] in ("gen", "ensure") and len(args) == 3:
        song, n = args[1], int(args[2])
        if args[0] == "ensure":
            n = max(0, n - unused(song))
            if not n:
                print(f"  {song}: dosť nepoužitých popisov, nič negenerujem")
                return
        rows = generate(song, n)
        if dry:
            w = csv.DictWriter(sys.stdout, fieldnames=FIELDS)
            w.writeheader()
            w.writerows(rows)
        else:
            append(rows)
            print(f"  {song}: pridaných {len(rows)} riadkov do {CAPS.name}")
        return
    sys.exit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
