#!/usr/bin/env python3
"""História TikTok účtov z Bufferu ako štartovacie dáta pre model (len čítanie, nič sa nezverejní ani nezmení).

  python tools/historia.py           # stiahne zverejnené posty z Bufferu -> strategy/historia-tiktok.csv + historia-prehlad.md
  python tools/historia.py --offline # len prepočíta prehľad z uloženého CSV

Čo sa uloží pre každý post: účet, čas (Europe/Bratislava), dĺžka videa (ak ju Buffer pozná), zhliadnutia, dosah,
lajky, komentáre, zdieľania, priemerný a celkový čas pozerania, dopozeranie = priemerný čas / dĺžka videa,
zdieľania a lajky na 1000 zhliadnutí, text a hashtagy. Uloženia Buffer pre TikTok nevracia.

Ako to používa model (história má nižšiu váhu, je to iné obdobie a iný obsah):
  - tools/fazy.py: prah úspechu videa = priemer zdieľaní na 1000 zhliadnutí vlastných videí, do ktorého história
    vstupuje ako PSEUDO „videí“ (nie všetkých 48), takže s pribúdajúcimi vlastnými videami jej vplyv mizne.
  - tools/dosah.py: kým účet nemá 5 vlastných videí, základ účtu (na rozpoznanie potlačeného dosahu) je medián
    zhliadnutí z histórie toho účtu.
Prehľad (hodiny, dni, dĺžka, slová a hashtagy) je len na čítanie: malé vzorky, iný obsah, berie sa ako hypotéza.
"""
from __future__ import annotations

import csv
import datetime as dt
import re
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
S = ROOT / "strategy"
CSV_F, REPORT = S / "historia-tiktok.csv", S / "historia-prehlad.md"
VAHA = 0.3           # váha histórie v porovnaní s vlastným videom (informatívne, v CSV)
PSEUDO = 5           # história vstupuje do prahu úspechu ako 5 videí
MIN_VIEWS = 100      # ako fazy.py: pod toľko zhliadnutí sa pomer nepočíta
RECENT_DAYS = 365    # prah úspechu len z posledného roka
FIELDS = ["post_id", "ucet", "kanal", "datum", "hodina", "den", "dlzka_s", "zhliadnutia", "dosah", "lajky",
          "komentare", "zdielania", "priem_pozeranie_s", "celk_pozeranie_s", "dopozeranie", "zdiel_na_1000",
          "lajky_na_1000", "engagement", "vaha", "hashtagy", "text", "odkaz"]
DNI = ["po", "ut", "st", "št", "pi", "so", "ne"]
STOP = {"a", "aj", "na", "v", "vo", "sa", "si", "je", "to", "ze", "že", "do", "z", "zo", "s", "so", "o", "ako", "ked",
        "keď", "ale", "len", "som", "mi", "ma", "ma", "the", "and", "you", "i", "of", "to", "in", "is", "it", "my", "me",
        "for", "this", "that", "on", "with", "co", "čo", "uz", "už", "ja", "ty", "by", "tak", "ani", "vsetko", "všetko"}

Q_POSTS = """query($o: OrganizationId!, $after: String) {
  posts(first: 50, after: $after, input: {organizationId: $o, filter: {status: [sent]}}) {
    pageInfo { hasNextPage endCursor }
    edges { node { id sentAt text externalLink channelId channelService
      metrics { type value }
      assets { ... on VideoAsset { video { durationMs } } } } } } }"""


def _f(x) -> float | None:
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def account_names(cfg: dict, chans: list[dict]) -> dict[str, str]:
    """id kanála v Bufferi -> názov účtu z config (publish.buffer.ucty), inak meno kanála."""
    out = {c["id"]: c.get("name") or c["id"] for c in chans}
    for u in ((cfg.get("publish") or {}).get("buffer") or {}).get("ucty") or []:
        k = str(u.get("kanal") or "").lower()
        for c in chans:
            if k and k in (c["id"].lower(), (c.get("name") or "").lower()):
                out[c["id"]] = str(u.get("nazov") or out[c["id"]])
    return out


def row_from_post(p: dict, names: dict[str, str], chan_names: dict[str, str], tz) -> dict | None:
    """Jeden post z Buffer API -> riadok histórie. Bez dátumu zverejnenia alebo bez zhliadnutí None."""
    if (p.get("channelService") or "").lower() != "tiktok" or not p.get("sentAt"):
        return None
    m = {x["type"]: x.get("value") for x in p.get("metrics") or []}
    views = _f(m.get("views"))
    if views is None:
        return None
    t = dt.datetime.fromisoformat(p["sentAt"].replace("Z", "+00:00")).astimezone(tz)
    dur = next((a["video"]["durationMs"] / 1000 for a in p.get("assets") or []
                if isinstance(a, dict) and (a.get("video") or {}).get("durationMs")), None)
    avg, shares, likes = _f(m.get("averageTimeWatched")), _f(m.get("shares")) or 0.0, _f(m.get("reactions")) or 0.0
    text = re.sub(r"\s+", " ", p.get("text") or "").strip()
    per_k = lambda x: f"{x / views * 1000:.1f}" if views >= MIN_VIEWS else ""  # noqa: E731
    return {
        "post_id": p["id"], "ucet": names.get(p.get("channelId"), "tiktok"), "kanal": chan_names.get(p.get("channelId"), ""),
        "datum": t.strftime("%Y-%m-%d %H:%M"), "hodina": t.hour, "den": DNI[t.weekday()],
        "dlzka_s": f"{dur:.1f}" if dur else "", "zhliadnutia": int(views), "dosah": int(_f(m.get("reach")) or 0),
        "lajky": int(likes), "komentare": int(_f(m.get("comments")) or 0), "zdielania": int(shares),
        "priem_pozeranie_s": f"{avg:.2f}" if avg else "", "celk_pozeranie_s": f"{_f(m.get('totalTimeWatched')) or 0:.1f}",
        "dopozeranie": f"{min(1.0, avg / dur):.2f}" if avg and dur else "",
        "zdiel_na_1000": per_k(shares), "lajky_na_1000": per_k(likes),
        "engagement": m.get("engagementRate", ""), "vaha": VAHA,
        "hashtagy": " ".join(sorted(set(h.lower() for h in re.findall(r"#\w+", text)))),
        "text": text[:200], "odkaz": p.get("externalLink") or "",
    }


def fetch(rq, key: str, cfg: dict, tz) -> list[dict]:
    sys.path.insert(0, str(ROOT))
    import publikovanie as P
    org = P.bf_org(rq, key)
    chans = P.bf_channels(rq, key, org)
    names, chan_names = account_names(cfg, chans), {c["id"]: c.get("name") or "" for c in chans}
    rows, after = [], None
    for _ in range(40):  # max 2000 postov
        d = P.bf_gql(rq, key, Q_POSTS, {"o": org, "after": after})["posts"]
        for e in d["edges"]:
            r = row_from_post(e["node"], names, chan_names, tz)
            if r:
                rows.append(r)
        if not d["pageInfo"]["hasNextPage"]:
            break
        after = d["pageInfo"]["endCursor"]
    return sorted(rows, key=lambda r: r["datum"])


def read(f: Path = CSV_F) -> list[dict]:
    if not f.exists():
        return []
    with open(f, encoding="utf-8-sig", newline="") as fh:
        return list(csv.DictReader(fh))


def write(rows: list[dict], f: Path = CSV_F) -> None:
    f.parent.mkdir(parents=True, exist_ok=True)
    with open(f, "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=FIELDS, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)


# --------------------------------------------------------------------------- pre model

def rates(rows: list[dict]) -> list[float]:
    """Zdieľania na 1000 zhliadnutí (len posty s aspoň MIN_VIEWS)."""
    return [float(r["zdiel_na_1000"]) for r in rows if (r.get("zdiel_na_1000") or "") != ""]


def recent(rows: list[dict], today: dt.date | None = None, days: int = RECENT_DAYS) -> list[dict]:
    """Len posty z posledného roka: staršie boli iný obsah (napr. 2025 virálne #fyp videá) a skresľovali by prah."""
    od = ((today or dt.date.today()) - dt.timedelta(days=days)).isoformat()
    return [r for r in rows if (r.get("datum") or "")[:10] >= od]


def prior(rows: list[dict] | None = None, today: dt.date | None = None) -> tuple[float, float] | None:
    """(priemer zdieľaní na 1000 za posledný rok, váha v počte videí) pre prah úspechu vo fazy.py; bez histórie None."""
    xs = rates(recent(read() if rows is None else rows, today))
    return (sum(xs) / len(xs), float(PSEUDO)) if len(xs) >= 5 else None


def account_bases(rows: list[dict] | None = None, min_n: int = 5) -> dict[str, float]:
    """Medián zhliadnutí na účet (posledných 20 postov) pre tools/dosah.py, kým účet nemá vlastné videá."""
    rows = recent(read() if rows is None else rows)
    by: dict[str, list[float]] = {}
    for r in sorted(rows, key=lambda r: r.get("datum", "")):
        v = _f(r.get("zhliadnutia"))
        if v is not None and v >= 20:  # ~0 zhliadnutí = podozrenie na potlačenie, nie úroveň účtu
            by.setdefault(r.get("ucet", "tiktok"), []).append(v)
    return {a: statistics.median(xs[-20:]) for a, xs in by.items() if len(xs) >= min_n}


# --------------------------------------------------------------------------- prehľad

def _q(xs: list[float]) -> tuple[float, float, float]:
    xs = sorted(xs)
    if len(xs) < 2:
        return (xs[0], xs[0], xs[0]) if xs else (0.0, 0.0, 0.0)
    q = statistics.quantiles(xs, n=4)
    return q[0], statistics.median(xs), q[2]


def group(rows: list[dict], key, min_n: int = 3) -> list[dict]:
    """Skupiny podľa key(row): počet, medián zhliadnutí, medián a kvartily zdieľaní na 1000, dopozeranie."""
    g: dict[str, list[dict]] = {}
    for r in rows:
        k = key(r)
        for kk in (k if isinstance(k, (list, set, tuple)) else [k]):
            if kk not in (None, ""):
                g.setdefault(str(kk), []).append(r)
    out = []
    for k, xs in g.items():
        if len(xs) < min_n:
            continue
        rs = rates(xs)
        dop = [float(x["dopozeranie"]) for x in xs if x.get("dopozeranie")]
        out.append({"k": k, "n": len(xs), "views": statistics.median(float(x["zhliadnutia"]) for x in xs),
                    "rate": _q(rs) if rs else None, "mean": sum(rs) / len(rs) if rs else None, "dop": statistics.median(dop) if dop else None,
                    "avg_w": statistics.median([float(x["priem_pozeranie_s"]) for x in xs if x.get("priem_pozeranie_s")] or [0])})
    return out


def hour_bucket(r: dict) -> str:
    h = int(r["hodina"])
    return "06–11" if 6 <= h < 12 else "12–16" if h < 17 and h >= 12 else "17–20" if 17 <= h < 21 else "21–01" if h >= 21 or h < 2 else "02–05"


def words(r: dict) -> set[str]:
    t = re.sub(r"#\w+", " ", (r.get("text") or "").lower())
    return {w for w in re.findall(r"[a-záäčďéíĺľňóôŕšťúýž]{4,}", t) if w not in STOP}


def summary(rows: list[dict]) -> dict:
    rs = rates(rows)
    lo, med, hi = _q(rs) if rs else (0, 0, 0)
    base = {"n": len(rows), "n_rate": len(rs), "rate": (lo, med, hi), "mean": sum(rs) / len(rs) if rs else 0.0,
            "views": _q([float(r["zhliadnutia"]) for r in rows]) if rows else (0, 0, 0),
            "od": rows[0]["datum"][:10] if rows else "", "do": rows[-1]["datum"][:10] if rows else ""}
    lift = []
    for key, name in ((lambda r: r.get("hashtagy", "").split(), "hashtag"), (words, "slovo")):
        for x in group(rows, key, min_n=4):
            if x["rate"]:
                lift.append({**x, "typ": name, "lift": (x["mean"] / base["mean"]) if base["mean"] else 0})
    lift.sort(key=lambda x: -x["lift"])
    top = sorted((r for r in rows if r.get("zdiel_na_1000")), key=lambda r: -float(r["zdiel_na_1000"]))[:5]
    return {"base": base, "ucty": group(rows, lambda r: r["ucet"], 1), "hodiny": group(rows, hour_bucket),
            "dni": group(rows, lambda r: r["den"]), "dlzka": group(rows, lambda r: "" if not r.get("dlzka_s") else
                                                                    "do 10 s" if float(r["dlzka_s"]) < 10 else
                                                                    "10–20 s" if float(r["dlzka_s"]) < 20 else "nad 20 s"),
            "obdobie": group(rows, lambda r: r["datum"][:4] + ("-H1" if r["datum"][5:7] <= "06" else "-H2")),
            "lift": lift, "top": top}


def _fmt_rate(x) -> str:
    return f"{x[1]:.1f} ({x[0]:.1f}–{x[2]:.1f})" if x else "–"


def _pct(x) -> str:
    return "–" if x is None else f"{x:.0%}"


def _table(title: str, items: list[dict], order=None) -> list[str]:
    if not items:
        return []
    items = sorted(items, key=order or (lambda x: -(x["mean"] or 0)))
    out = [f"\n## {title}\n", "| skupina | postov | medián zhliadnutí | zdieľania / 1000: priemer | medián (kvartily) | priem. pozeranie s | dopozeranie |",
           "|---|---|---|---|---|---|---|"]
    out += [f"| {x['k']} | {x['n']} | {x['views']:.0f} | {x['mean'] if x['mean'] is None else round(x['mean'], 1)} | "
            f"{_fmt_rate(x['rate'])} | {x['avg_w']:.1f} | {_pct(x['dop'])} |"
            for x in items]
    return out


def write_report(rows: list[dict], f: Path = REPORT, today: dt.date | None = None) -> dict:
    sm = summary(rows)
    b = sm["base"]
    pr, ab = prior(rows, today), account_bases(rows)
    L = [f"# História TikTok účtov (z Bufferu, {today or dt.date.today()})\n",
         f"_Automaticky z `tools/historia.py`. {b['n']} zverejnených TikTokov ({b['od']} až {b['do']}), "
         f"pomer počítaný pri {b['n_rate']} postoch s aspoň {MIN_VIEWS} zhliadnutiami. Uloženia Buffer nevracia, "
         f"preto sa porovnávajú zdieľania na 1000 zhliadnutí. História je iný obsah a iné obdobie: model ju berie "
         f"ako {PSEUDO} videí v prahu úspechu a ako základ účtu, kým nie sú vlastné videá. Malé skupiny sú šum._\n",
         f"- Zdieľania na 1000 zhliadnutí: medián **{b['rate'][1]:.1f}**, kvartily {b['rate'][0]:.1f}–{b['rate'][2]:.1f}, "
         f"priemer {b['mean']:.1f}.",
         f"- Prah úspechu pre model (priemer za posledný rok, váha {PSEUDO} videí): "
         + (f"**{pr[0]:.1f}** zdieľaní na 1000." if pr else "málo dát, nepoužije sa."),
         f"- Základ účtu pre rozpoznanie potlačeného dosahu (medián zhliadnutí za posledný rok): "
         + (", ".join(f"{k} {v:.0f}" for k, v in sorted(ab.items())) or "málo dát") + ".",
         f"- Zhliadnutia: medián {b['views'][1]:.0f}, kvartily {b['views'][0]:.0f}–{b['views'][2]:.0f}."]
    L += _table("Účty", sm["ucty"])
    L += _table("Hodina zverejnenia (Bratislava)", sm["hodiny"], order=lambda x: x["k"])
    L += _table("Deň v týždni", sm["dni"], order=lambda x: DNI.index(x["k"]) if x["k"] in DNI else 9)
    L += _table("Dĺžka videa", sm["dlzka"], order=lambda x: x["k"])
    L += _table("Obdobie", sm["obdobie"], order=lambda x: x["k"])
    if sm["lift"]:
        L += ["\n## Slová a hashtagy (aspoň 4 posty)\n", "| typ | výraz | postov | zdieľania / 1000 | priemer oproti všetkým |",
              "|---|---|---|---|---|"]
        for x in sm["lift"][:8] + [x for x in sm["lift"][-4:] if x not in sm["lift"][:8]]:
            L.append(f"| {x['typ']} | {x['k']} | {x['n']} | {_fmt_rate(x['rate'])} | {x['lift']:.1f}× |")
    if sm["top"]:
        L += ["\n## Najviac zdieľané (na 1000 zhliadnutí)\n", "| dátum | účet | zhliadnutia | zdieľania / 1000 | text |",
              "|---|---|---|---|---|"]
        for r in sm["top"]:
            L.append(f"| {r['datum'][:10]} | {r['ucet']} | {r['zhliadnutia']} | {r['zdiel_na_1000']} | "
                     f"{(r.get('text') or '')[:80].replace('|', '/')} |")
    f.write_text("\n".join(L) + "\n", encoding="utf-8")
    return sm


def main(argv: list[str]) -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    sys.path.insert(0, str(ROOT))
    if "--offline" not in argv:
        import requests
        import yaml
        from zoneinfo import ZoneInfo

        import gui
        key = gui.read_env().get("BUFFER_API_KEY", "")
        if not key:
            sys.exit("Chýba BUFFER_API_KEY (Nastavenie, krok 2).")
        cfg = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8")) or {}
        tz = ZoneInfo((cfg.get("schedule") or {}).get("timezone", "Europe/Bratislava"))
        rows = fetch(requests, key, cfg, tz)
        write(rows)
        print(f"  -> {len(rows)} postov v {CSV_F}")
    rows = read()
    sm = write_report(rows)
    b = sm["base"]
    print(f"  -> {REPORT}: zdieľania na 1000 medián {b['rate'][1]:.1f}, priemer {b['mean']:.1f} ({b['n_rate']} postov)")


if __name__ == "__main__":
    main(sys.argv[1:])
