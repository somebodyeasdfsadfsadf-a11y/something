"""PR-bezpečnosť obsahu: tvrdý filter textov na obrazovke, popisov, hashtagov a ník (pravidlá v bezpecnost.yaml).

    python bezpecnost.py kontrola    # prejde všetky texty projektu a vypíše, čo neprejde a prečo

Nie je to váha modelu: čo neprejde, do výberu sa nedostane, takže sa model nemá ako naučiť filter obchádzať.
- text na obrazovke neprejde -> video sa nevyrobí / nezverejní (automatika ho stiahne a vyrobí náhradu)
- popis alebo hashtagy neprejdú -> nahradia sa bezpečným popisom z bezpecnost.yaml
Každé zamietnutie sa zapíše do strategy/bezpecnost-log.csv (karta Bezpečnosť v paneli).
"""
from __future__ import annotations

import csv
import datetime as dt
import hashlib
import re
import sys
import unicodedata
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PRAVIDLA = ROOT / "bezpecnost.yaml"
LOG = ROOT / "strategy" / "bezpecnost-log.csv"
_LOG_PREDVOLENY = LOG
LOG_FIELDS = ["cas", "kde", "video_id", "text", "kategoria", "vzor", "akcia"]


def norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", (s or "").lower())
    return "".join(c for c in s if not unicodedata.combining(c))


@lru_cache(maxsize=4)
def _load(path: str, mtime: float) -> dict:
    import yaml
    d = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    kat = {}
    for k, v in (d.get("kategorie") or {}).items():
        kat[k] = {"popis": (v or {}).get("popis", k), "vzory": [(p, re.compile(p)) for p in (v or {}).get("vzory") or []]}
    return {"kategorie": kat, "zakazane_niky": {norm(x) for x in d.get("zakazane_niky") or []},
            "pravdive_fakty": [norm(x) for x in d.get("pravdive_fakty") or [] if x],
            "bezpecne_popisy": list(d.get("bezpecne_popisy") or ["{title} od LaVide"]),
            "bezpecne_hashtagy": str(d.get("bezpecne_hashtagy") or "#lavide")}


def pravidla(path: Path | None = None) -> dict:
    path = path or PRAVIDLA
    if not path.exists():  # bez súboru pravidiel by filter nič nechránil: radšej chyba
        raise FileNotFoundError(f"Chýba {path.name}: bez pravidiel bezpečnosti sa nič nezverejní.")
    return _load(str(path), path.stat().st_mtime)


def skontroluj(text: str, pr: dict | None = None) -> list[dict]:
    """[{kategoria, popis, vzor}] porušení; prázdne = text je v poriadku."""
    pr = pr or pravidla()
    t = norm(text)
    for f in pr["pravdive_fakty"]:  # overené pravdivé vety neblokujú pravidlo o vymyslených tvrdeniach
        t = t.replace(f, " ")
    out = []
    for k, c in pr["kategorie"].items():
        for p, rx in c["vzory"]:
            if rx.search(t):
                out.append({"kategoria": k, "popis": c["popis"], "vzor": p})
                break
    return out


def ok(text: str, pr: dict | None = None) -> bool:
    return not skontroluj(text, pr)


def nika_ok(nika: str, pr: dict | None = None) -> list[dict]:
    pr = pr or pravidla()
    n = norm(nika).replace("_", " ")
    out = skontroluj(n, pr)
    if norm(nika) in pr["zakazane_niky"] or n.replace(" ", "_") in pr["zakazane_niky"]:
        out.append({"kategoria": "zakazana_nika", "popis": "nika je na zozname zakázaných", "vzor": nika})
    return out


def bezpecny_popis(title: str, i: int = 0, pr: dict | None = None) -> str:
    pr = pr or pravidla()
    cands = [c.format(title=title) for c in pr["bezpecne_popisy"]]
    cands = [c for c in cands if ok(c, pr)] or [f"{title} od LaVide"]
    tags = pr["bezpecne_hashtagy"] if ok(pr["bezpecne_hashtagy"], pr) else "#lavide"
    return f"{cands[i % len(cands)]}\n\n{tags}"


def zapis(kde: str, video_id: str, text: str, porusenia: list[dict], akcia: str, f: Path | None = None) -> None:
    """Zápis do logu, každá kombinácia (kde, video/text, kategória) len raz."""
    f = f or LOG
    old = set()
    if f.exists():
        with open(f, encoding="utf-8-sig", newline="") as fh:
            old = {(r["kde"], r["video_id"], r["text"], r["kategoria"]) for r in csv.DictReader(fh)}
    rows = [{"cas": dt.datetime.now().isoformat(timespec="minutes"), "kde": kde, "video_id": video_id,
             "text": " ".join(text.split())[:200], "kategoria": p["kategoria"], "vzor": p["vzor"], "akcia": akcia}
            for p in porusenia]
    rows = [r for r in rows if (r["kde"], r["video_id"], r["text"], r["kategoria"]) not in old]
    if not rows:
        return
    if f == _LOG_PREDVOLENY:  # filter je záloha: zásah znamená, že zdroj textu treba opraviť, preto chyba v Denníku
        try:
            import dennik
            dennik.zapis("chyba", f"Filter zachytil text zo zdroja ({kde})", f"{video_id}: {rows[0]['text']} · "
                         f"{rows[0]['kategoria']}. Oprav zdroj textu (captions.csv, šablóny).", "chyba")
        except Exception:  # noqa: BLE001
            pass
    f.parent.mkdir(parents=True, exist_ok=True)
    new = not f.exists()
    with open(f, "a", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=LOG_FIELDS)
        if new:
            w.writeheader()
        w.writerows(rows)


def citaj_log(f: Path | None = None) -> list[dict]:
    f = f or LOG
    if not f.exists():
        return []
    with open(f, encoding="utf-8-sig", newline="") as fh:
        return list(csv.DictReader(fh))


# ------------------------------------------------------------------ použitie v reťazci


def filtruj_texty(hook_id: str, texty: list[tuple[str, dict | None]], pr: dict | None = None,
                  log: bool = True) -> list[tuple[str, dict | None]]:
    """Pri plánovaní dávky: texty na obrazovke, ktoré neprejdú, vypadnú; popis riadku, ktorý neprejde, sa
    označí (nahradí sa pri zverejnení). Nika riadku musí prejsť, inak vypadne celý riadok."""
    pr = pr or pravidla()
    out = []
    for text, row in texty:
        por = skontroluj(text, pr) + (nika_ok((row or {}).get("niche", ""), pr) if row else [])
        if por:
            if log:
                zapis("text na obrazovke", hook_id, text, por, "vyradené z dávky")
            continue
        out.append((text, row))
    return out


_PRIDELENE: dict[str, str] = {}   # kľúč popisu -> účet; platí počas behu, aby dva účty nedostali rovnaký popis ani v jednej dávke
_SPOJKY = ["dnes", "znova", "potichu", "večer", "cez týždeň", "o polnoci", "po dlhom dni", "bez slov"]


def ucet_niky(cfg: dict) -> dict[str, str]:
    """nika -> účet z publish.buffer.ucty."""
    out: dict[str, str] = {}
    for u in ((cfg.get("publish") or {}).get("buffer") or {}).get("ucty") or []:
        for n in u.get("niky") or []:
            out.setdefault(str(n), str(u.get("nazov")))
    return out


def popisy_ostatnych(cfg: dict, ucet: str) -> set[str]:
    """Kľúče (normalizované, bez hashtagov) popisov, ktoré už sú na INÝCH účtoch: captions.csv, videa-log.csv a pridelené v tomto behu."""
    acc = ucet_niky(cfg)
    S = ROOT / "strategy"
    out = {k for k, u in _PRIDELENE.items() if u != ucet}
    for f, col, cnika in ((S / "captions.csv", "caption", "niche"), (S / "videa-log.csv", "popis", "nika")):
        if not f.exists():
            continue
        with open(f, encoding="utf-8-sig", newline="") as fh:
            for r in csv.DictReader(fh):
                u = acc.get(r.get(cnika) or "")
                if u and u != ucet and r.get(col):
                    k = _kluc_textu(r[col])
                    if len(k) >= 8:
                        out.add(k)
    return out


def bezpecny_popis_ucet(title: str, ucet: str, pouzite: set[str], i: int = 0, pr: dict | None = None) -> str:
    """Bezpečný popis vlastný pre účet: poradie zoznamu sa pre každý účet začína inde a popis použitý na inom účte sa preskočí.
    Keď zoznam dôjde, z predlohy sa vygeneruje nový unikátny variant (spojka + predloha). Výsledok sa zapamätá pre ten účet."""
    pr = pr or pravidla()
    base = [c.format(title=title) for c in pr["bezpecne_popisy"]]
    base = [c for c in base if ok(c, pr)] or [f"{title} od LaVide"]
    tags = pr["bezpecne_hashtagy"] if ok(pr["bezpecne_hashtagy"], pr) else "#lavide"
    h = int(hashlib.sha1(ucet.encode()).hexdigest(), 16)
    n = len(base)
    kandidati = [base[(h + i + j) % n] for j in range(n)]
    for kolo in range(1, 50):
        kandidati += [f"{sp}: {c}" if kolo == 1 else f"{sp} {kolo}: {c}" for sp in _SPOJKY for c in base]
    for c in kandidati:
        k = _kluc_textu(c)
        if k not in pouzite and ok(c, pr):
            _PRIDELENE[k] = ucet
            return f"{c}\n\n{tags}"
    raise RuntimeError("nepodarilo sa vygenerovať unikátny popis")


def oprav_popis(cfg: dict, v: dict, cap: str, i: int = 0, pr: dict | None = None) -> str:
    """Pri zverejnení: popis + hashtagy, ktoré neprejdú pravidlami ALEBO sú rovnaké ako na inom účte, nahradí
    bezpečným popisom vlastným pre účet (a zapíše prečo)."""
    pr = pr or pravidla()
    por = skontroluj(cap, pr)
    ucet = ucet_niky(cfg).get((v.get("caption_row") or {}).get("niche", ""))
    if not por and ucet:
        k = _kluc_textu(cap)
        if len(k) >= 8 and k in popisy_ostatnych(cfg, ucet):
            por = [{"kategoria": "duplicita", "vzor": "rovnaký popis na inom účte"}]
        else:
            _PRIDELENE.setdefault(k, ucet)
    if not por:
        return cap
    if ucet:
        nove = bezpecny_popis_ucet(v.get("title", "LaVide"), ucet, popisy_ostatnych(cfg, ucet) | {_kluc_textu(cap)}, i, pr)
    else:  # náhrada sa vyberá podľa videa (nie podľa poradia)
        h = int(hashlib.sha1(str(v.get("video_id", "")).encode()).hexdigest(), 16)
        nove = bezpecny_popis(v.get("title", "LaVide"), h + i, pr)
    zapis("popis", v.get("video_id", ""), cap, por, "nahradené bezpečným popisom")
    return nove


def over_popisy_planu(cfg: dict, popisy: list[tuple[str, str]]) -> list[dict]:
    """Kontrola pri plánovaní: (účet, popis) – rovnaký popis na dvoch účtoch (v dávke aj v histórii) je CHYBA.
    Vracia [{text, ucty}]; prázdne = v poriadku."""
    videne: dict[str, set[str]] = {}
    text_k: dict[str, str] = {}
    for ucet, t in popisy:
        k = _kluc_textu(t)
        if len(k) < 8:
            continue
        videne.setdefault(k, set()).add(ucet)
        text_k.setdefault(k, t.strip()[:120])
    for ucet in {u for u, _ in popisy}:
        for k in popisy_ostatnych(cfg, ucet) & {k for k, us in videne.items() if ucet in us}:
            # zhoda s históriou: popisy_ostatnych nezahŕňa vlastné pridelené z tohto účtu, takže je to naozaj iný účet
            videne[k].add("(iný účet v histórii)")
    return [{"text": text_k[k], "ucty": sorted(us)} for k, us in videne.items() if len(us) > 1]


def video_ok(v: dict, pr: dict | None = None, log: bool = True) -> list[dict]:
    """Text na obrazovke a nika hotového videa (záchranná kontrola pred zverejnením)."""
    pr = pr or pravidla()
    nika = (v.get("caption_row") or {}).get("niche", "")
    por = skontroluj(v.get("overlay", ""), pr) + (nika_ok(nika, pr) if nika else [])
    if por and log:
        zapis("hotové video", v.get("video_id", ""), v.get("overlay", ""), por, "nezverejní sa, vyrobí sa náhrada")
    return por


def kontrola_projektu(cfg: dict) -> list[dict]:
    """Všetky texty projektu: captions.csv, caption-sablony.csv, popisy v config.yaml, niky účtov."""
    pr = pravidla()
    S = ROOT / "strategy"
    out = []

    def add(kde: str, ident: str, text: str, por: list[dict]) -> None:
        if por:
            out.append({"kde": kde, "id": ident, "text": text[:200], "porusenia": por})

    for f, cols in ((S / "captions.csv", ("on_screen_text", "caption", "hashtags", "niche")),
                    (S / "caption-sablony.csv", ("text", "niche"))):
        if f.exists():
            with open(f, encoding="utf-8-sig", newline="") as fh:
                for i, r in enumerate(csv.DictReader(fh), 2):
                    for c in cols:
                        t = r.get(c) or ""
                        if t:
                            add(f"{f.name} ({c})", r.get("hook_id") or r.get("id") or f"riadok {i}", t,
                                nika_ok(t, pr) if c == "niche" else skontroluj(t, pr))
    hf = S / "hooky.csv"  # len text na obrazovke háčikov; úryvky textu piesne sú text piesne, nie tvrdenia
    if hf.exists():
        with open(hf, encoding="utf-8-sig", newline="") as fh:
            for r in csv.DictReader(fh):
                m = re.search(r'text na obrazovke:\s*"+([^"]+)', r.get("format") or "")
                if m:
                    add("hooky.csv (text na obrazovke)", r.get("lyric_ref", ""), m.group(1), skontroluj(m.group(1), pr))
    for i, c in enumerate(pr["bezpecne_popisy"]):
        add("bezpecnost.yaml (bezpecne_popisy)", str(i + 1), c.format(title="Pieseň"), skontroluj(c.format(title="Pieseň"), pr))
    try:
        import yaml
        for sf in sorted((ROOT / "songs").glob("*/song.yaml")):
            d = yaml.safe_load(sf.read_text(encoding="utf-8")) or {}
            texts = [str(x) for x in (d.get("captions") or [])] + [str(x) for x in (d.get("overlays_all") or [])]
            for v in (d.get("overlays") or {}).values():
                texts += [str(x) for x in (v if isinstance(v, list) else [v])]
            for t in texts:
                add(f"{sf.parent.name}/song.yaml", "", t, skontroluj(t.format(title=d.get("title", "Pieseň")) if "{" in t else t, pr))
    except Exception:  # noqa: BLE001
        pass
    for i, c in enumerate(cfg.get("captions") or []):
        add("config.yaml (captions)", str(i + 1), c, skontroluj(c, pr))
    add("config.yaml (hashtags)", "", str(cfg.get("hashtags") or ""), skontroluj(str(cfg.get("hashtags") or ""), pr))
    for u in ((cfg.get("publish") or {}).get("buffer") or {}).get("ucty") or []:
        for n in u.get("niky") or []:
            add("zameranie účtu", str(u.get("nazov")), str(n), nika_ok(str(n), pr))
    # dedup podľa (kde, id, text)
    seen, uniq = set(), []
    for x in out:
        k = (x["kde"], x["id"], x["text"])
        if k not in seen:
            seen.add(k)
            uniq.append(x)
    return uniq


def _kluc_textu(t: str) -> str:
    """Text bez hashtagov, diakritiky a interpunkcie: na zistenie rovnakých textov."""
    t = re.sub(r"#\w+", " ", norm(t))
    return " ".join(re.sub(r"[^a-z0-9 ]+", " ", t).split())


def duplicity(cfg: dict, historia: bool = True) -> list[dict]:
    """Rovnaký popis alebo text na obrazovke použitý na VIAC ÚČTOCH = signál spamu (TikTok: siete účtov s podobným
    obsahom, strategy/tiktok-detekcia-spamu.md). Kontroluje captions.csv (nika -> účet z publish.buffer.ucty)
    a históriu strategy/videa-log.csv. Na jednom účte opakovanie hlási tiež, ak ide o ten istý text v inom videu
    toho istého dňa. Vracia [{typ, text, ucty}]."""
    acc_of = {}
    for u in ((cfg.get("publish") or {}).get("buffer") or {}).get("ucty") or []:
        for n in u.get("niky") or []:
            acc_of[str(n)] = str(u.get("nazov"))
    S = ROOT / "strategy"
    seen: dict[tuple[str, str], set[str]] = {}

    def add(typ: str, text: str, niche: str) -> None:
        k = _kluc_textu(text)
        if len(k) < 8 or niche not in acc_of:
            return
        seen.setdefault((typ, k), set()).add(acc_of[niche])
        seen.setdefault((typ + "_t", k), set()).add(text.strip()[:120])

    for f, ctext, cnika in ((S / "captions.csv", ("caption", "on_screen_text"), "niche"),
                            (S / "videa-log.csv", ("popis", "text_na_obrazovke"), "nika")):
        if f.exists() and (historia or f.name != "videa-log.csv"):
            with open(f, encoding="utf-8-sig", newline="") as fh:
                for r in csv.DictReader(fh):
                    for c, typ in zip(ctext, ("popis", "text na obrazovke")):
                        if r.get(c):
                            add(typ, r[c], r.get(cnika) or "")
    out = []
    for (typ, k), ucty in seen.items():
        if not typ.endswith("_t") and len(ucty) > 1:
            out.append({"typ": typ, "text": sorted(seen[(typ + "_t", k)])[0], "ucty": sorted(ucty)})
    return out


MAX_NA_OBRAZOVKE = 120   # znakov textu na obrazovke (čitateľný za pár sekúnd)
MAX_POPIS = 150          # znakov popisu bez hashtagov
_ANGL = {"the", "and", "you", "your", "is", "are", "with", "this", "that", "for", "not", "have", "what", "when", "love", "but", "was"}


def _je_anglicky(t: str) -> bool:
    slova = re.findall(r"[a-zA-Z']+", t.lower())
    return sum(w in _ANGL for w in slova) >= 2 and not re.search(r"[áäčďéíĺľňóôŕšťúýž]", t.lower())


def _texty(cfg: dict) -> list[tuple[str, str, str, str]]:
    """(kde, id, druh, text) pre texty na obrazovke a popisy; druh = obraz | popis."""
    out = []
    f = ROOT / "strategy" / "captions.csv"
    if f.exists():
        with open(f, encoding="utf-8-sig", newline="") as fh:
            for i, r in enumerate(csv.DictReader(fh), 2):
                for c, druh in (("on_screen_text", "obraz"), ("caption", "popis")):
                    if r.get(c):
                        out.append((f"captions.csv ({c})", r.get("hook_id") or f"riadok {i}", druh, r[c]))
    for i, c in enumerate(cfg.get("captions") or []):
        out.append(("config.yaml (captions)", str(i + 1), "popis", str(c)))
    return out


def kontrola_pravidiel(cfg: dict) -> dict:
    """Jedna kontrola textov podľa všetkých pravidiel: zakázané slová, duplicity, dĺžka, jazyk, text mimo spodných 300 px.
    Vracia {pravidla: [{id, popis, pocet}], nepresli: [{kde, id, text, dovody}], ok}."""
    nepresli: dict[tuple, dict] = {}
    pocty = {"slova": 0, "duplicity": 0, "dlzka": 0, "jazyk": 0, "spodok": 0}

    def pridaj(kde: str, ident: str, text: str, kluc: str, dovod: str) -> None:
        pocty[kluc] += 1
        e = nepresli.setdefault((kde, ident, text[:200]), {"kde": kde, "id": ident, "text": text[:200], "dovody": []})
        e["dovody"].append(dovod)

    for x in kontrola_projektu(cfg):
        for p in x["porusenia"]:
            pridaj(x["kde"], x["id"], x["text"], "slova", f"zakázané: {p['popis']}")
    for d in duplicity(cfg):
        pridaj("duplicita medzi účtami", ", ".join(d["ucty"]), d["text"], "duplicity", f"rovnaký {d['typ']} na viacerých účtoch")
    for kde, ident, druh, t in _texty(cfg):
        holy = re.sub(r"#\w+", "", t).strip()
        lim = MAX_NA_OBRAZOVKE if druh == "obraz" else MAX_POPIS
        if len(holy) > lim:
            pridaj(kde, ident, t, "dlzka", f"dlhé: {len(holy)} znakov, limit {lim}")
        if _je_anglicky(holy):
            pridaj(kde, ident, t, "jazyk", "nevyzerá po slovensky (angličtina)")
    try:  # text mimo spodných 300 px: najhorší prípad (blok nízko, veľa riadkov) sa musí posunúť nad hranicu
        from pohyb import SAFE_BOTTOM, safe_y
        for riadkov, velkost in ((1, 40), (3, 60), (5, 80)):
            y = safe_y(1900, riadkov, velkost)
            if y + int(riadkov * velkost * 1.25) > 1920 - SAFE_BOTTOM:
                pridaj("rozloženie textu", f"{riadkov} riadkov", f"y={y}", "spodok", "zasahuje do spodných 300 px")
    except Exception as e:  # noqa: BLE001
        pridaj("rozloženie textu", "", str(e), "spodok", "kontrola sa nedala spustiť")
    pravidla_ = [("slova", "Zakázané slová a témy (politika, náboženstvo, vulgarity, ragebait, vymyslené tvrdenia …)"),
                 ("duplicity", "Rovnaký popis alebo text na obrazovke na viacerých účtoch (signál spamu)"),
                 ("dlzka", f"Dĺžka: text na obrazovke najviac {MAX_NA_OBRAZOVKE} znakov, popis najviac {MAX_POPIS} (bez hashtagov)"),
                 ("jazyk", "Jazyk: texty majú byť po slovensky"),
                 ("spodok", "Text je mimo spodných 300 px (tam je rozhranie TikToku)")]
    return {"pravidla": [{"id": k, "popis": p, "pocet": pocty[k]} for k, p in pravidla_],
            "nepresli": list(nepresli.values()), "ok": not nepresli}


def prehlad(cfg: dict) -> dict:
    """Pre panel: pravidlá, posledné zamietnutia, kontrola textov a ník."""
    pr = pravidla()
    return {"kategorie": [{"id": k, "popis": c["popis"], "vzorov": len(c["vzory"])} for k, c in pr["kategorie"].items()],
            "zakazane_niky": sorted(pr["zakazane_niky"]), "pravdive_fakty": len(pr["pravdive_fakty"]),
            "log": list(reversed(citaj_log()[-150:])), "kontrola": kontrola_projektu(cfg)}


def main(argv: list[str]) -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    if not argv or argv[0] != "kontrola":
        sys.exit(__doc__)
    sys.path.insert(0, str(ROOT))
    import lavide
    hits = kontrola_projektu(lavide.load_config(ROOT / "config.yaml"))
    for h in hits:
        print(f"  ! {h['kde']} {h['id']}: {', '.join(p['kategoria'] for p in h['porusenia'])} · {h['text'][:90]}")
    for d in duplicity(lavide.load_config(ROOT / "config.yaml")):
        print(f"  ! duplicita ({d['typ']}) na účtoch {', '.join(d['ucty'])}: {d['text'][:90]}")
    print(f"  bezpečnosť: {len(hits)} textov neprejde (pri zverejnení sa nahradia alebo vyradia)")


if __name__ == "__main__":
    main(sys.argv[1:])
