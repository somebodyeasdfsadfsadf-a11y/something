"""LaVide – ovládací panel. Spustíš dvojklikom na gui.bat (Mac: gui.command, Linux: ./gui.sh).

Otvorí sa v prehliadači na http://127.0.0.1:8766 (beží len na tvojom počítači, nikam nič neposiela).
Všetko sa robí klikaním:
  Čo potrebujem od teba  otázky modelu a skriptov (pole, súbor alebo ÁNO/NIE), aj čo chýba v nastavení
  Zábery                 hlasovanie ÁNO/NIE (to isté ako zabery.py) a tlačidlo „Nájsť nové zábery“
  Týždenná dávka         jedno tlačidlo, živý stav
  Videá                  náhľad hotových videí a popisov, ÁNO/NIE, potom „Pripraviť na mobil“
  Na mobil               čo a kedy zverejniť, popisy na kopírovanie
  Metriky                čísla z TikTok Studia (vložiť text alebo vpísať) a screenshoty
  Model                  stav modelu v pár vetách
  Audit                  týždenný audit projektu, návrhy na jedno kliknutie (Použiť / Zamietnuť), cieľ na 6 mesiacov
Pod kapotou volá tie isté príkazy ako terminál (lavide.py, zabery.py, tools/analyza.py), nič nové nevymýšľa.
"""
from __future__ import annotations

try:   # Windows: podprocesy bez cmd okien (bezokien.py); inde nerobí nič
    import bezokien
    bezokien.aplikuj()
except Exception:  # noqa: BLE001
    pass

import csv
import datetime as dt
import importlib.util
import itertools
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import unicodedata
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

import aktualizacia  # noqa: E402
import audit  # noqa: E402
import automat  # noqa: E402
import bezpecnost  # noqa: E402
import dennik  # noqa: E402
import dotazy  # noqa: E402
import stav  # noqa: E402

PORT = 8766
LAST_SEEN = 0.0  # čas posledného „žijem“ z okna panela (app.pyw podľa toho pozná, že je okno zavreté)
CLOSED_AT = 0.0  # čas, keď okno panela hlásilo zavretie (pagehide)
S = ROOT / "strategy"
ENV = ROOT / ".env"
CONFIG = ROOT / "config.yaml"
SCREENS = S / "metriky-screenshoty"
VIDEO_EXT = (".mp4", ".mov", ".m4v", ".webm")
IMG_EXT = (".png", ".jpg", ".jpeg", ".webp")
AUDIO_EXT = (".mp3", ".wav", ".m4a", ".flac")
MAX_UPLOAD = 2 << 30  # 2 GB (vlastné videá z mobilu)


# ------------------------------------------------------------------ pomocné


def norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", (s or "").lower())
    return "".join(c for c in s if not unicodedata.combining(c))


def read_csv(f: Path) -> list[dict]:
    if not f.exists():
        return []
    with open(f, encoding="utf-8-sig", newline="") as fh:
        return list(csv.DictReader(fh))


def load_cfg() -> dict:
    try:
        import yaml
    except ImportError:
        return {}
    try:
        return yaml.safe_load(CONFIG.read_text(encoding="utf-8")) or {}
    except (OSError, ValueError):
        return {}


def read_env() -> dict[str, str]:
    out = {}
    if ENV.exists():
        for line in ENV.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                out[k.strip()] = v.strip().strip('"').strip("'")
    return out


def tiktok_env() -> dict:
    return read_env() | {k: v for k, v in os.environ.items() if k.startswith("TIKTOK_")}


def tiktok_upload_ok(env: dict | None = None) -> bool:
    """Pripojené aj posielanie konceptov do TikTok schránky (video.upload)."""
    env = env if env is not None else tiktok_env()
    return tiktok_connected(env) and "video.upload" in env.get("TIKTOK_SCOPES", "")


def tiktok_connected(env: dict | None = None) -> bool:
    """TikTok metriky pripojené (Login Kit, scope video.list; tools/tiktok_login.py): views, likes, comments, shares sa sťahujú samy."""
    env = env if env is not None else read_env() | {k: v for k, v in os.environ.items() if k.startswith("TIKTOK_")}
    return bool(env.get("TIKTOK_CLIENT_KEY") and env.get("TIKTOK_CLIENT_SECRET")
                and any(v for k, v in env.items() if k.startswith("TIKTOK_REFRESH_TOKEN")))


def set_env(key: str, value: str, f: Path | None = None) -> None:
    """Zapíše KĽÚČ=hodnota do .env (vytvorí ho z .env.example, ak chýba). Ostatné riadky nechá."""
    f = f or ENV
    if not f.exists():
        ex = f.with_name(".env.example")
        f.write_text(ex.read_text(encoding="utf-8") if ex.exists() else "", encoding="utf-8")
    value = value.strip().replace("\n", "")
    lines = f.read_text(encoding="utf-8").splitlines()
    for i, line in enumerate(lines):
        if re.match(rf"\s*{re.escape(key)}\s*=", line):
            lines[i] = f"{key}={value}"
            break
    else:
        lines.append(f"{key}={value}")
    f.write_text("\n".join(lines) + "\n", encoding="utf-8")
    os.environ[key] = value


def set_config_value(text: str, section: str | None, key: str, value: str) -> str:
    """Prepíše jednu hodnotu v config.yaml a zachová komentáre. section=None = kľúč na najvyššej úrovni."""
    val = json.dumps(value, ensure_ascii=False) if value else '""'
    if section is None:
        pat = re.compile(rf"^({re.escape(key)}:[ \t]*)([^#\n]*?)([ \t]*#.*)?$", re.M)
        if pat.search(text):
            return pat.sub(lambda m: m.group(1) + val + (m.group(3) or ""), text, count=1)
        return text.rstrip("\n") + f"\n{key}: {val}\n"
    m = re.search(rf"^{re.escape(section)}:[ \t]*\n((?:[ \t]+.*\n|[ \t]*\n)*)", text, re.M)
    if not m:
        return text.rstrip("\n") + f"\n{section}:\n  {key}: {val}\n"
    block = m.group(1)
    pat = re.compile(rf"^([ \t]+{re.escape(key)}:[ \t]*)([^#\n]*?)([ \t]*#.*)?$", re.M)
    if pat.search(block):
        block2 = pat.sub(lambda x: x.group(1) + val + (x.group(3) or ""), block, count=1)
    else:
        block2 = f"  {key}: {val}\n" + block
    return text[:m.start(1)] + block2 + text[m.end(1):]


def publish_folder(cfg: dict) -> Path:
    v = Path(os.path.expandvars(os.path.expanduser((cfg.get("publish") or {}).get("folder") or "output/na-publikovanie")))
    return v if v.is_absolute() else (ROOT / v).resolve()


def songs() -> list[dict]:
    out = []
    for d in sorted((ROOT / "songs").glob("*/")):
        if not (d / "lyrics.txt").exists():
            continue
        title = d.name
        y = d / "song.yaml"
        if y.exists():
            m = re.search(r"^title:\s*(.+)$", y.read_text(encoding="utf-8"), re.M)
            if m:
                title = m.group(1).split("#")[0].strip().strip('"')
        audio = any((d / f"audio{e}").exists() for e in AUDIO_EXT)
        out.append({"id": d.name, "nazov": title, "audio": audio})
    return out


def has_module(name: str) -> bool:
    return importlib.util.find_spec(name) is not None


def inside(path: Path, roots: list[Path]) -> bool:
    try:
        rp = path.resolve()
    except OSError:
        return False
    for r in roots:
        try:
            rp.relative_to(r.resolve())
            return True
        except ValueError:
            continue
    return False


def safe_name(name: str, default: str = "subor") -> str:
    name = Path(name or "").name
    stem, ext = os.path.splitext(name)
    stem = re.sub(r"[^A-Za-z0-9_.-]+", "-", norm(stem)).strip("-.") or default
    return stem[:60] + ext.lower()[:6]


# ------------------------------------------------------------------ metriky: vložený text z TikTok Studia

METRIC_LABELS = [
    ("views", ("zhliadnut", "prehrat", "prehrani", "videnia", "zobrazen", "views", "plays")),
    ("likes", ("paci sa", "lajk", "likes", "like")),
    ("comments", ("koment", "comment")),
    ("shares", ("zdiela", "share")),
    ("saves", ("ulozen", "ulozil", "oblubene", "zalozk", "save", "favorit", "bookmark")),
]
NUM = re.compile(r"(\d{1,3}(?:[ \u00a0\u202f]\d{3})+|\d+(?:[.,]\d+)?)\s*(tis\.?|mil\.?|[kKmM])?(?![\w%:])")


def _num(m: re.Match) -> float:
    raw, suf = m.group(1), (m.group(2) or "").lower().rstrip(".")
    if re.search(r"[ \u00a0\u202f]", raw):
        val = float(re.sub(r"\s", "", raw.replace("\u00a0", "").replace("\u202f", "")))
    else:
        val = float(raw.replace(",", "."))
    return val * {"tis": 1e3, "k": 1e3, "mil": 1e6, "m": 1e6}.get(suf, 1)


def _label(line: str) -> str | None:
    n = norm(line)
    for key, words in METRIC_LABELS:
        if any(w in n for w in words):
            return key
    return None


def rozober_metriky(text: str) -> dict[str, float]:
    """Text skopírovaný z TikTok Studia (alebo len čísla) -> {views, likes, comments, shares, saves}.
    S popiskami (Zhliadnutia 1,2 tis.) sa číslo priradí k popisku na tom istom alebo nasledujúcom riadku.
    Bez popiskov sa čísla berú v poradí: zhliadnutia, lajky, komentáre, zdieľania, uloženia."""
    lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
    out: dict[str, float] = {}
    if any(_label(ln) for ln in lines):
        for i, ln in enumerate(lines):
            key = _label(ln)
            if not key or key in out:
                continue
            m = NUM.search(ln)
            if m:
                out[key] = _num(m)
            elif i + 1 < len(lines) and not _label(lines[i + 1]):
                m = NUM.search(lines[i + 1])
                if m:
                    out[key] = _num(m)
        return out
    nums = [_num(m) for m in NUM.finditer(" ".join(lines))]
    return {k: v for (k, _), v in zip(METRIC_LABELS, nums)}


def fmt_num(v: float) -> str:
    return str(int(v)) if float(v).is_integer() else str(round(v, 1))


# ------------------------------------------------------------------ stav modelu v pár vetách


def dosah_ucty() -> dict:
    """Stav TikTok účtov z tools/dosah.py (ok / podozrenie / potlacenie). Prázdne, ak niečo chýba."""
    try:
        import dosah
        return dosah.analyze(read_csv(S / "videa-log.csv"), read_csv(S / "metriky.csv"), load_cfg())["ucty"]
    except Exception:  # noqa: BLE001 – panel nesmie spadnúť kvôli dosahu
        return {}


def stav_modelu() -> dict:
    log, metrics, state = read_csv(S / "videa-log.csv"), read_csv(S / "metriky.csv"), read_csv(S / "fazy.csv")
    try:
        import fazy
        rates = fazy.video_rates(metrics)
        faza, explore, nxt = fazy.phase(len(rates))
    except Exception:  # noqa: BLE001 – prehľad nesmie spadnúť kvôli modelu
        fazy, rates, faza, explore, nxt = None, {}, 1, 0.0, 15
    made = len({r.get("video_id") for r in log if r.get("video_id")})
    posted = len({r.get("video_id") for r in log if r.get("stav") == "publikovane"})
    vety = []
    if not made:
        vety.append("Zatiaľ nebolo vyrobené ani naplánované žiadne video, model ešte nemá z čoho učiť.")
    else:
        vety.append(f"Vyrobených a naplánovaných videí: {made}, z toho spárovaných so zverejneným príspevkom: {posted}.")
    vety.append(f"Zmeraných videí (aspoň 100 zhliadnutí a čísla zo zdieľaní a uložení): {len(rates)}.")
    names = {"hacik": "háčiky", "nika": "niky", "styl_videa": "štýly videa", "caption_styl": "štýly popisu",
             "tag_set": "sady hashtagov", "zaber": "zdroje záberov"}
    act = {}
    for r in state:
        if r.get("stav") == "aktivne":
            act.setdefault(r.get("dim"), []).append(r.get("id"))
    if act:
        parts = [f"{len(v)} {names.get(k, k)}" for k, v in act.items() if k in names]
        vety.append("Teraz sa porovnáva: " + ", ".join(parts) + ".")
    if nxt:
        vety.append(f"Model je vo fáze {faza}: skúša málo možností naraz, aby sa z mála videí niečo dozvedel. "
                    f"Ďalšie možnosti pridá od {nxt} zmeraných videí (chýba {max(nxt - len(rates), 0)}).")
    else:
        vety.append(f"Model je v poslednej fáze {faza}: na nové nápady ide {explore:.0%} videí.")
    leader = ""
    if fazy and len(rates) >= 5:
        st = fazy.arm_stats(log, rates, "hook_id")
        arms = [a for a in act.get("hacik", []) if a in st] or list(st)
        pb = fazy.p_best(arms, st, seed="gui")
        if pb:
            best = max(pb, key=pb.get)
            hook_text = next((h.get("text") or h.get("uryvok") or "" for h in read_csv(S / "hooky.csv")
                              if h.get("lyric_ref") == best), "")
            leader = f"Zatiaľ najlepšie vyzerá háčik {best}" + (f" („{hook_text[:40]}“)" if hook_text else "") + \
                     f", šanca že je naozaj najlepší: {pb[best]:.0%}."
            if pb[best] < 0.6:
                leader += " To je ešte neisté, rozhodne až viac videí."
    vety.append(leader or "Na víťaza je zatiaľ málo dát, preto sa všetko strieda rovnomerne. To je v poriadku.")
    for a, s in dosah_ucty().items():
        if s["stav"] == "potlacenie":
            vety.append(f"Účet {a}: posledné videá majú takmer nulový dosah, pravdepodobne ho TikTok potlačil. "
                        "Model sa z nich neučí. Odporúčanie je v „Čo potrebujem od teba“.")
        elif s["stav"] == "podozrenie":
            vety.append(f"Účet {a}: {s['podozrive_5']} z posledných 5 videí má podozrivo nízky dosah. Model ich neučí, sleduje ďalšie.")
    return {"vety": vety, "faza": faza, "zmerane": len(rates), "vyrobene": made, "zverejnene": posted}


# ------------------------------------------------------------------ videá na schválenie


def latest_variants(cfg: dict, song: str) -> list[dict]:
    f = ROOT / (cfg.get("paths") or {}).get("output", "output") / song / "variants.json"
    try:
        return json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []


def approval_file(cfg: dict, song: str) -> Path:
    return ROOT / (cfg.get("paths") or {}).get("output", "output") / song / "schvalenie.json"


def read_approval(cfg: dict, song: str) -> dict:
    try:
        d = json.loads(approval_file(cfg, song).read_text(encoding="utf-8"))
        return d if isinstance(d.get("hlasy"), dict) else {"hlasy": {}}
    except (OSError, ValueError, AttributeError):
        return {"hlasy": {}}


def set_approval(cfg: dict, song: str, video_id: str, hlas: int | None, niky=None) -> dict:
    d = read_approval(cfg, song)
    if hlas is None:
        d["hlasy"].pop(video_id, None)
        (d.get("niky") or {}).pop(video_id, None)
    else:
        d["hlasy"][video_id] = int(hlas)
        if isinstance(niky, list) and niky:  # voliteľné značky z rýchleho hlasovania (1–9)
            d.setdefault("niky", {})[video_id] = [n for n in niky if isinstance(n, str) and re.fullmatch(r"[a-z_]+", n)][:10]
    f = approval_file(cfg, song)
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    return d


def vzorka_stav(cfg: dict, song: str) -> dict:
    """Skúšobné videá: ktorá dávka má nedorenderovaný zvyšok, koľko vzoriek je hotových a koľko schválených (ÁNO)."""
    out = {"batch": "", "zostava": 0, "vzoriek": 0, "schvalene": 0, "moze": False}
    if not re.fullmatch(r"[\w-]+", song or ""):
        return out
    d = approval_file(cfg, song).parent
    plany = sorted(d.glob("plan-*.json"), key=lambda f: f.stat().st_mtime)
    if not plany:
        return out
    b = plany[-1].stem.removeprefix("plan-")
    try:
        zostava = len(json.loads(plany[-1].read_text(encoding="utf-8")))
        vz = json.loads((d / f"variants-{b}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return out
    hlasy = read_approval(cfg, song)["hlasy"]
    ano = sum(hlasy.get(v.get("video_id")) == 1 for v in vz)
    return {"batch": b, "zostava": zostava, "vzoriek": len(vz), "schvalene": ano, "moze": zostava > 0 and ano > 0}


def published_ids() -> set[str]:
    return {r.get("video_id") for r in read_csv(S / "videa-log.csv") if r.get("video_id")}


def videos_for_review(cfg: dict, song: str) -> list[dict]:
    try:
        import lavide
        cap = lambda v, i: lavide.caption(cfg | {"_dir": ROOT}, v, i)  # noqa: E731
    except Exception:  # noqa: BLE001
        cap = lambda v, i: (v.get("caption_row") or {}).get("caption", "")  # noqa: E731
    ap = read_approval(cfg, song)["hlasy"]
    done = published_ids()
    rezim, okno = schvalovanie(cfg)
    haky = {r.get("lyric_ref"): r.get("uryvok_text", "") for r in read_csv(S / "hooky.csv") if r.get("lyric_ref")}
    out = []
    for i, v in enumerate(latest_variants(cfg, song)):
        f = Path(v.get("file", ""))
        try:
            text = cap(v, i)
        except Exception:  # noqa: BLE001
            text = ""
        out.append({"video_id": v["video_id"], "batch": v.get("batch", ""), "subor": rel_url(f) if f.exists() else "",
                    "text": v.get("overlay", ""), "popis": text, "styl": (v.get("style") or {}).get("name", ""),
                    "nika": (v.get("caption_row") or {}).get("niche", ""), "hlas": ap.get(v["video_id"]),
                    "tema": (v.get("caption_row") or {}).get("niche", "") or "bez témy", "hook": v.get("hook_id", ""),
                    "hook_text": v.get("uryvok_text") or haky.get(v.get("hook_id", ""), ""),
                    "format": (v.get("caption_row") or {}).get("format", ""), "pesnicka": v.get("title") or song,
                    "naplanovane": v["video_id"] in done,
                    "ide_od": (dt.datetime.fromtimestamp(f.stat().st_mtime) + dt.timedelta(hours=okno)).isoformat(timespec="minutes")
                    if rezim == "auto" and f.exists() else ""})
    # radenie podľa témy (stabilne: v rámci témy podľa hooku), aby bolo jasné, kde sa začína nová téma
    out.sort(key=lambda x: (x["tema"], x["hook"]))
    pocty: dict[str, int] = {}
    for x in out:
        pocty[x["tema"]] = pocty.get(x["tema"], 0) + 1
    poradie = {t: i + 1 for i, t in enumerate(pocty)}
    pos: dict[str, int] = {}
    for x in out:
        pos[x["tema"]] = pos.get(x["tema"], 0) + 1
        x.update({"tema_n": pocty[x["tema"]], "tema_i": pos[x["tema"]], "tema_poradie": poradie[x["tema"]], "tem_spolu": len(pocty)})
    return out


def schvalovanie(cfg: dict) -> tuple[str, float]:
    pc = cfg.get("publish") or {}
    return ("auto" if str(pc.get("schvalovanie") or "ano").lower() == "auto" else "ano"), float(pc.get("veto_okno_h", 20))


def rel_url(f: Path) -> str:
    return "/subor?p=" + str(f.resolve())


# ------------------------------------------------------------------ sprievodca prvým nastavením

CHECKS: dict[str, dict] = {}  # posledné overenie kľúčov v tomto behu panela {krok: {ok, text}}


def tiktok_account_names(cfg: dict) -> list[str]:
    ucty = ((cfg.get("publish") or {}).get("buffer") or {}).get("ucty") or []
    return [str(u.get("nazov")) for u in ucty if u.get("siet") == "tiktok" and u.get("nazov")]


def fill_buffer_channels(text: str, chans: list[dict]) -> tuple[str, int]:
    """Doplní prázdne `kanal: ""` v publish.buffer.ucty menami kanálov z Buffera (v poradí, podľa siete).
    Mená, ktoré už v configu sú, sa nepoužijú znova. Vráti (nový text, koľko doplnil)."""
    used = set(re.findall(r'^\s+kanal:\s*"([^"]+)"', text, re.M))
    free = {}
    for c in chans:
        if c.get("name") not in used and c.get("id") not in used:
            free.setdefault(c["service"], []).append(c.get("name") or c["id"])
    lines, siet, n = text.split("\n"), "", 0
    for i, line in enumerate(lines):
        m = re.match(r"^\s+(?:-\s+)?siet:\s*(\w+)", line)
        if re.match(r"^\s+-\s", line):
            siet = ""
        if m:
            siet = m.group(1)
        m2 = re.match(r'^(\s+kanal:\s*)""(.*)$', line)
        if m2 and siet and free.get(siet):
            lines[i] = f'{m2.group(1)}"{free[siet].pop(0)}"{m2.group(2)}'
            n += 1
    return "\n".join(lines), n


def setup_status(cfg: dict) -> dict:
    """Kroky prvého nastavenia: čo je hotové a čo ostáva (len veci, ktoré musí urobiť človek)."""
    env = read_env() | {k: v for k, v in os.environ.items() if v}
    names = tiktok_account_names(cfg)
    bc = buffer_cfg(cfg)
    tt = [{"ucet": n, "pripojeny": bool(env.get(_tt_key(n))), "overenie": CHECKS.get(f"tiktok:{n}")} for n in names]
    kroky = [
        {"id": "pixabay", "hotovo": bool(env.get("PIXABAY_API_KEY") or env.get("PEXELS_API_KEY")), "overenie": CHECKS.get("pixabay")},
        {"id": "pexels", "hotovo": bool(env.get("PEXELS_API_KEY")), "nepovinne": True, "overenie": CHECKS.get("pexels")},
        {"id": "buffer", "hotovo": not bc["enabled"] or bool(env.get("BUFFER_API_KEY")) and (CHECKS.get("buffer") or {}).get("ok", True),
         "kluc": bool(env.get("BUFFER_API_KEY")), "overenie": CHECKS.get("buffer"), "zapnuty": bc["enabled"]},
        {"id": "apify", "hotovo": bool(env.get("APIFY_TOKEN") and env.get("SPOTIFY_URLS")), "nepovinne": True,
         "maska": _maskuj(env.get("APIFY_TOKEN", "")), "odkazy": env.get("SPOTIFY_URLS", ""),
         "kluc": bool(env.get("APIFY_TOKEN")), "overenie": CHECKS.get("apify")},
        {"id": "tiktok_app", "hotovo": bool(env.get("TIKTOK_CLIENT_KEY") and env.get("TIKTOK_CLIENT_SECRET")), "nepovinne": True},
        {"id": "tiktok_ucty", "hotovo": bool(tt) and all(x["pripojeny"] for x in tt), "ucty": tt, "nepovinne": True},
        {"id": "zlozka", "hotovo": (cfg.get("publish") or {}).get("folder") not in (None, "", "output/na-publikovanie"),
         "nepovinne": True, "zlozka": str(publish_folder(cfg))},
        {"id": "skuska", "hotovo": (CHECKS.get("skuska") or {}).get("ok", False), "overenie": CHECKS.get("skuska")},
    ]
    zostava = [k["id"] for k in kroky if not k["hotovo"] and not k.get("nepovinne") and k["id"] != "skuska"]
    return {"kroky": kroky, "zostava": zostava, "ucty": names}


def _maskuj(token: str) -> str:
    """Token sa v paneli nikdy neukáže celý, len posledné 4 znaky."""
    t = (token or "").strip()
    return "" if not t else ("…" + t[-4:] if len(t) > 8 else "…")


def _tt_key(ucet: str) -> str:
    import publikovanie as pub
    return pub.tiktok_env_key(ucet)


def setup_save(cfg: dict, krok: str, body: dict) -> dict:
    """Uloží kľúč a hneď ho overí. Vráti {ok, text}."""
    sys.path.insert(0, str(ROOT / "tools"))
    import requests
    import overenie

    if krok == "pixabay":
        val = str(body.get("hodnota") or "").strip()
        o, t = overenie.pixabay(requests, val)
        if o:
            set_env("PIXABAY_API_KEY", val)
            dennik.zapis("nastavenie", "Kľúč Pixabay uložený", "", "info")
    elif krok == "pexels":
        val = str(body.get("hodnota") or "").strip()
        o, t = overenie.pexels(requests, val)
        if o:
            set_env("PEXELS_API_KEY", val)
            dennik.zapis("nastavenie", "Kľúč Pexels uložený", "", "info")
    elif krok == "buffer":
        val = str(body.get("hodnota") or "").strip() or buffer_key()
        o, t, chans = overenie.buffer(requests, val, buffer_cfg(cfg)["ucty"])
        if chans or o:
            set_env("BUFFER_API_KEY", val)
        if chans:
            txt, n = fill_buffer_channels(CONFIG.read_text(encoding="utf-8"), chans)
            if n:
                CONFIG.write_text(txt, encoding="utf-8")
                o, t, _ = overenie.buffer(requests, val, buffer_cfg(load_cfg())["ucty"])
                t += f" (doplnil som {n} účtov podľa Buffera, poradie: {', '.join(c.get('name', '') for c in chans)})"
        if o:
            dennik.zapis("nastavenie", "Buffer pripojený", t, "info")
    elif krok == "apify":
        val = str(body.get("hodnota") or "").strip()
        urls = ",".join(u.strip() for u in re.split(r"[,\s]+", str(body.get("odkazy") or "")) if u.strip())
        if urls and not all(re.match(r"https://open\.spotify\.com/", u) for u in urls.split(",")):
            return {"ok": False, "text": "odkazy majú začínať https://open.spotify.com/"}
        val = val or read_env().get("APIFY_TOKEN", "")
        o, t = overenie.apify(requests, val)
        if o:
            set_env("APIFY_TOKEN", val)
            if urls:
                set_env("SPOTIFY_URLS", urls)
            dennik.zapis("nastavenie", "Apify pripojený", "", "info")
    elif krok == "tiktok_app":
        for k, env_key in (("kluc", "TIKTOK_CLIENT_KEY"), ("tajne", "TIKTOK_CLIENT_SECRET")):
            if str(body.get(k) or "").strip():
                set_env(env_key, str(body[k]))
        env = read_env()
        o = bool(env.get("TIKTOK_CLIENT_KEY") and env.get("TIKTOK_CLIENT_SECRET"))
        t = "uložené, teraz pripoj účty" if o else "vlož Client key aj Client secret"
    elif krok == "tiktok_over":
        res = overenie.tiktok(requests, read_env() | dict(os.environ), tiktok_account_names(cfg))
        for n, oo, tt in res:
            CHECKS[f"tiktok:{n}"] = {"ok": oo, "text": tt}
        o = bool(res) and all(x[1] for x in res)
        t = " · ".join(f"{n}: {tt}" for n, _, tt in res)
    elif krok == "zlozka":
        val = str(body.get("hodnota") or "").strip().replace("\\", "/")
        CONFIG.write_text(set_config_value(CONFIG.read_text(encoding="utf-8"), "publish", "folder", val), encoding="utf-8")
        o, t = True, "zložka uložená"
    else:
        raise ValueError(krok)
    CHECKS[krok] = {"ok": o, "text": t}
    return {"ok": o, "text": t}


# ------------------------------------------------------------------ zložka na mobil


def mobile_items(cfg: dict, today: dt.date | None = None) -> dict:
    folder = publish_folder(cfg)
    today = today or dt.date.today()
    done = {}
    hf = folder / ".hotovo.json"
    if hf.exists():
        try:
            done = json.loads(hf.read_text(encoding="utf-8"))
        except ValueError:
            done = {}
    inbox = {}
    if (folder / ".tiktok-schranka.json").exists():
        try:
            inbox = json.loads((folder / ".tiktok-schranka.json").read_text(encoding="utf-8"))
        except ValueError:
            inbox = {}
    bf = buffer_record(folder)
    items = []
    if folder.exists():
        for day in sorted(folder.iterdir()):
            try:
                d = dt.date.fromisoformat(day.name)
            except ValueError:
                continue
            if not day.is_dir() or d < today - dt.timedelta(days=1):
                continue
            for mp4 in sorted(day.glob("*.mp4")):
                txt = mp4.with_suffix(".txt")
                parts = {}
                if txt.exists():
                    cur = None
                    for line in txt.read_text(encoding="utf-8").splitlines():
                        m = re.match(r"=== (.+?) ===", line)
                        if m:
                            cur = m.group(1)
                            parts[cur] = []
                        elif cur:
                            parts[cur].append(line)
                key = f"{day.name}/{mp4.name}"
                hhmm = mp4.name[:4]
                items.append({"kluc": key, "den": day.name, "cas": f"{hhmm[:2]}:{hhmm[2:]}" if hhmm.isdigit() else "",
                              "subor": rel_url(mp4), "texty": {k: "\n".join(v).strip() for k, v in parts.items()},
                              "hotovo": bool(done.get(key)), "v_schranke": key in inbox,
                              "v_bufferi": sorted({x.get("siet", u) for u, x in ((bf.get(key) or {}).get("kanaly") or {}).items()}),
                              "ucty_bufferu": sorted((bf.get(key) or {}).get("kanaly") or {})})
    default = (cfg.get("publish") or {}).get("folder") in (None, "", "output/na-publikovanie")
    return {"zlozka": str(folder), "predvolena": default, "polozky": items, "schranka": tiktok_upload_ok(),
            "buffer": buffer_status(cfg, bf)}


# ------------------------------------------------------------------ Buffer (zverejní samo, zadarmo)


def buffer_cfg(cfg: dict) -> dict:
    b = (cfg.get("publish") or {}).get("buffer") or {}
    return {"enabled": bool(b.get("enabled", False)),
            "platforms": [x for x in (b.get("platforms") or ["tiktok", "instagram", "youtube"])
                          if x in ("tiktok", "instagram", "youtube")],
            "limit": int(b.get("limit_na_kanal", 10)), "ucty": list(b.get("ucty") or [])}


def buffer_key() -> str:
    return os.environ.get("BUFFER_API_KEY") or read_env().get("BUFFER_API_KEY", "")


def buffer_record(folder: Path) -> dict:
    f = folder / ".buffer.json"
    try:
        return json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}
    except ValueError:
        return {}


def buffer_status(cfg: dict, rec: dict | None = None, now: dt.datetime | None = None) -> dict:
    """Stav pre kartu Buffer: zapnutý, kľúč, koľko čaká vo fronte na účet, posledné odoslanie."""
    bc = buffer_cfg(cfg)
    rec = buffer_record(publish_folder(cfg)) if rec is None else rec
    now = now or dt.datetime.now(dt.timezone.utc)
    ucty = [(str(u.get("nazov") or f"{u.get('siet')}-{i + 1}"), str(u.get("siet", ""))) for i, u in enumerate(bc["ucty"])] \
        or [(x, x) for x in bc["platforms"]]
    q = {n: 0 for n, _ in ucty}
    last = ""
    for e in rec.values():
        for u, x in (e.get("kanaly") or {}).items():
            last = max(last, x.get("odoslane", ""))
            try:
                if u in q and dt.datetime.fromisoformat(x["due"]) > now:
                    q[u] += 1
            except (KeyError, ValueError):
                pass
    return {"zapnuty": bc["enabled"], "kluc": bool(buffer_key()), "ucty": [{"nazov": n, "siet": s} for n, s in ucty],
            "platformy": sorted({s for _, s in ucty}), "limit": bc["limit"], "fronta": q,
            "posledne": last[:16].replace("T", " ")}


def set_mobile_done(cfg: dict, key: str, val: bool) -> None:
    folder = publish_folder(cfg)
    folder.mkdir(parents=True, exist_ok=True)
    hf = folder / ".hotovo.json"
    d = {}
    if hf.exists():
        try:
            d = json.loads(hf.read_text(encoding="utf-8"))
        except ValueError:
            d = {}
    if val:
        d[key] = dt.datetime.now().isoformat(timespec="minutes")
    else:
        d.pop(key, None)
    hf.write_text(json.dumps(d, indent=1), encoding="utf-8")


def open_folder(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    if sys.platform.startswith("win"):
        os.startfile(str(path))  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(path)])
    else:
        subprocess.Popen(["xdg-open", str(path)])


# ------------------------------------------------------------------ metriky (riadky na doplnenie)


def metric_rows(cfg: dict) -> list[dict]:
    """Riadky strategy/metriky-rucne.csv; najprv doplní riadky pre už zverejnené videá (ako týždenný beh)."""
    import publikovanie as pub

    mf = S / "metriky-rucne.csv"
    log = [r for r in read_csv(S / "videa-log.csv") if r.get("stav") in ("rucne", "publikovane") or r.get("postiz_post_id")]
    platforms = ["tiktok"]
    env = read_env() | dict(os.environ)
    pc = cfg.get("publish") or {}
    enabled = pc.get("platforms") or ["tiktok", "instagram", "youtube"]
    if "youtube" in enabled and not (env.get("YOUTUBE_API_KEY") and str(pc.get("youtube_channel_id", "")).startswith("UC")):
        platforms.append("youtube")
    if "instagram" in enabled and not env.get("IG_ACCESS_TOKEN"):
        platforms.append("instagram")
    if log:
        rows = pub.sync_manual(mf, log, [p for p in platforms if p in enabled])
    else:
        rows = pub.read_manual(mf)
    return rows


def save_metric_rows(updates: list[dict]) -> int:
    import publikovanie as pub

    mf = S / "metriky-rucne.csv"
    rows = pub.read_manual(mf)
    idx = {(r.get("platforma"), r.get("video_id")): r for r in rows}
    n = 0
    for u in updates:
        r = idx.get((u.get("platforma"), u.get("video_id")))
        if not r:
            continue
        for k in ("url", "views", "likes", "comments", "shares", "saves", "poznamka"):
            if k in u and str(u[k]).strip() != str(r.get(k) or "").strip():
                r[k] = str(u[k]).strip()
                n += 1
    with open(mf, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=pub.MANUAL_FIELDS, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
    return n


# ------------------------------------------------------------------ čo potrebujem od teba


def computed_asks(cfg: dict) -> list[dict]:
    """Otázky, ktoré panel vie zistiť sám (chýbajúce nastavenie, čakajúce hlasy, nevyplnené čísla)."""
    asks = []
    env = read_env() | {k: v for k, v in os.environ.items() if v}
    if not shutil.which("ffmpeg"):
        asks.append({"id": "_ffmpeg", "otazka": "Nainštalovať FFmpeg (program na skladanie videí)",
                     "preco": "Bez neho sa nedajú vyrobiť videá ani narezať tvoje zábery.",
                     "typ": "akcia", "akcia": "ffmpeg" if sys.platform.startswith("win") else "",
                     "navod": "" if sys.platform.startswith("win") else "Mac: v Termináli brew install ffmpeg. Potom panel zavri a otvor znova."})
    missing = [m for m in ("yaml", "requests") if not has_module(m)]
    if missing or not has_module("faster_whisper"):
        asks.append({"id": "_kniznice", "otazka": "Doinštalovať knižnice Pythonu",
                     "preco": "Panel ich potrebuje na výrobu videí a sťahovanie metrík. Stačí kliknúť, trvá pár minút.",
                     "typ": "akcia", "akcia": "kniznice"})
    st = setup_status(cfg)
    if st["zostava"]:
        n = len(st["zostava"])
        asks.append({"id": "_nastavenie", "otazka": f"Dokonči prvé nastavenie ({n} {'krok' if n == 1 else 'kroky' if n < 5 else 'krokov'}: účty a kľúče)",
                     "preco": "Jedna obrazovka, krok po kroku, s odkazmi. Každý kľúč sa hneď overí. Potom ide všetko samo.",
                     "typ": "karta", "karta": "nastavenie"})
    ws = cfg.get("weekly_song") or ""
    for s in songs():
        if s["id"] == ws and not s["audio"]:
            asks.append({"id": "_audio", "otazka": f"Nahraj nahrávku piesne {s['nazov']} (MP3 alebo WAV)",
                         "preco": "Týždenná dávka z nej strihá úryvky. Bez nej sa videá nevyrobia.",
                         "typ": "subor", "ciel": "audio", "piesen": s["id"], "prijima": ",".join(AUDIO_EXT)})
    try:
        import zabery
        con = zabery.connect()
        c = zabery.counts(con)
        con.close()
    except Exception:  # noqa: BLE001
        c = {"zostava": 0, "vlastne": 0}
    if c.get("zostava"):
        asks.append({"id": "_zabery", "otazka": f"Odhlasuj zábery ÁNO/NIE ({c['zostava']} čaká)",
                     "preco": "Do videí idú len zábery, ktoré schváliš. Model sa z hlasov učí, aké zábery chceš.",
                     "typ": "karta", "karta": "zabery"})
    for kat, nazov, popis in (("kapelove", "Kapelové zábery (kapela, nástroje, skúšky, koncerty)",
                               "Používajú sa len s textami z pohľadu poslucháča (nie tvrdenia o kapele) a len pri hudobných nikách."),
                              ("ambientne", "Ambientné zábery (izba, ulica, električka, dážď, noc)",
                               "Idú ku všetkým nikám. Kým sú obe zložky prázdne, berie sa stock z API, vždy so strihmi do rytmu.")):
        asks.append({"id": f"_vlastne_{kat}", "otazka": f"Nahraj {nazov}",
                     "preco": popis + " Stačia aj dlhé videá (napr. 4-minútový klip): samo sa nastrihajú na klipy 5–10 s na výšku.",
                     "typ": "subor", "ciel": "vlastne", "kat": kat, "prijima": ",".join(VIDEO_EXT), "nepovinne": True})
    if ws:
        rev = videos_for_review(cfg, ws)
        todo = [v for v in rev if v["hlas"] is None and not v["naplanovane"]]
        if todo:
            asks.append({"id": "_videa", "otazka": f"Pozri {len(todo)} nových videí a daj ÁNO/NIE",
                         "preco": "Na mobil idú len videá, ktoré schváliš.", "typ": "karta", "karta": "videa"})
    now = dt.datetime.now()
    empty = []
    tt_auto = tiktok_connected() or (buffer_cfg(cfg)["enabled"] and bool(buffer_key()))  # čísla idú z Buffera
    for r in read_csv(S / "metriky-rucne.csv"):
        if tt_auto and r.get("platforma") == "tiktok":
            continue  # čísla idú z API, uloženia sú nepovinné
        if any((r.get(k) or "").strip() for k in ("views", "likes", "comments", "shares", "saves")):
            continue
        try:
            t = dt.datetime.fromisoformat((r.get("planovane") or "").replace(" ", "T"))
        except ValueError:
            continue
        if now - t.replace(tzinfo=None) > dt.timedelta(days=2):
            empty.append(r)
    try:
        import dosah
        rada = dosah.ODPORUCANIE
    except Exception:  # noqa: BLE001
        rada = {}
    for a, s in dosah_ucty().items():
        if s["stav"] == "potlacenie":
            asks.append({"id": f"_dosah_{a}", "otazka": f"TikTok účet {a}: pravdepodobne potlačený dosah, daj mu 2–3 dni pauzu",
                         "preco": rada.get("potlacenie", ""), "typ": "karta", "karta": "model"})
        elif s["stav"] == "podozrenie":
            asks.append({"id": f"_dosah_{a}", "otazka": f"TikTok účet {a}: podozrivo nízky dosah ({s['podozrive_5']} z posledných 5)",
                         "preco": rada.get("podozrenie", ""), "typ": "karta", "karta": "model", "nepovinne": True})
    asks += audit_asks(cfg)
    if empty:
        asks.append({"id": "_metriky", "otazka": f"Doplň čísla pre {len(empty)} zverejnených videí (TikTok Studio)",
                     "preco": "Model sa učí len z čísel. Stačí vložiť text zo štatistík alebo screenshot.",
                     "typ": "karta", "karta": "metriky"})
    return asks


def audit_asks(cfg: dict, today: dt.date | None = None) -> list[dict]:
    """Úlohy z auditu, ktoré vie urobiť len kapela: smart link, bio účtov, kliky, pitch singla."""
    import odkazy
    today = today or dt.date.today()
    out = []
    links = odkazy.odkazy(cfg)
    multi = len(odkazy.ucty(cfg)) > 1
    if not odkazy.smart_link(cfg):
        out.append({"id": "_smartlink", "otazka": "Vlož smart link na Spotify (pieseň alebo profil LaVide)",
                    "preco": "Bez neho nevieme, či TikTok privádza ľudí na Spotify. Použi službu, ktorá ukazuje kliky podľa zdroja "
                             "(napr. Feature.fm alebo Linkfire). Panel z neho urobí odkaz pre každý účet do bio.",
                    "typ": "text"})
    elif not (cfg.get("odkazy") or {}).get("bio_hotovo"):
        zoznam = "  ".join(f"{u}: {l}" for u, l in links.items())
        out.append({"id": "_bio", "otazka": "Daj do bio každého TikTok účtu jeho odkaz" + (" a každému iné bio" if multi else ""),
                    "preco": ("Každý účet má vlastný odkaz, aby bolo vidno, ktorý privádza ľudí na Spotify. " +
                              ("Rôzne bio a zameranie chráni pred pravidlom TikToku proti sieťam podobných účtov. " if multi else "") +
                              "Odkazy: " + zoznam + ". Hotovo?"), "typ": "ano_nie"})
    elif odkazy.treba_kliky(cfg, today):
        out.append({"id": "_kliky", "otazka": "Koľko klikov mal smart link minulý týždeň (podľa účtu)?",
                    "preco": "Číslo nájdeš v štatistikách smart linku pri zdroji (utm_campaign). Napíš napr. „" +
                             ", ".join(f"{u} 12" for u in odkazy.ucty(cfg)) + "“. Z toho model ráta kliky na 1 000 zhliadnutí.",
                    "typ": "text", "nepovinne": True})
    rel = str(cfg.get("dalsie_vydanie") or "")
    try:
        d = dt.date.fromisoformat(rel)
    except ValueError:
        d = None
    if d and str(cfg.get("pitch_poslany") or "") != rel and d - dt.timedelta(days=28) <= today <= d - dt.timedelta(days=1):
        do = d - dt.timedelta(days=7)
        out.append({"id": "_pitch", "otazka": f"Pošli pitch singla ({cfg.get('dalsie_vydanie_nazov') or 'nový singel'}) v Spotify for Artists "
                                              f"najneskôr {do.day}. {do.month}.",
                    "preco": f"Vydanie je {d.day}. {d.month}. {d.year}. Pitch aspoň 7 dní vopred je jediná cesta do Release Radar "
                             "followerov a do redakčných playlistov. Poslal si ho?", "typ": "ano_nie"})
    return out


def all_asks(cfg: dict) -> list[dict]:
    stored = [{**r, "zdroj": r.get("zdroj") or "projekt"} for r in dotazy.otvorene()]
    return computed_asks(cfg) + stored


# ------------------------------------------------------------------ úlohy na pozadí (jedna naraz)

def vypni_vm(sila: bool = False) -> tuple[bool, str]:
    """Korektne vypne Linux VM (len v paneli vo VM). Vyžaduje sudoers pravidlo na `systemctl poweroff`, nič iné."""
    if not sys.platform.startswith("linux"):
        return False, "Vypnutie VM je len v paneli, ktorý beží vo VM."
    if (JOB["bezi"] or JOB_B["bezi"] or QUEUE) and not sila:
        return False, f"Práve beží úloha ({JOB['nazov'] or 'bez názvu'}). Počkaj, kým dobehne, alebo vypni aj tak."
    if subprocess.run(["sudo", "-n", "-l", "/usr/bin/systemctl", "poweroff"], capture_output=True).returncode != 0:
        return False, "Vo VM chýba povolenie na vypnutie (sudoers). Napíš to Claude."
    dennik.zapis("nastavenie", "VM sa vypína", "tlačidlo v paneli", "info")
    threading.Timer(3, lambda: subprocess.Popen(["sudo", "-n", "/usr/bin/systemctl", "poweroff"])).start()
    return True, "VM sa vypína. Tento panel sa o chvíľu odpojí."


JOB_LOCK = threading.Lock()
JOB: dict = {"id": 0, "nazov": "", "bezi": False, "krok": "", "pokrok": None, "riadky": [], "vysledok": "", "sprava": "", "fronta": [], "lane": "a"}
JOB_B: dict = {"id": 0, "nazov": "", "bezi": False, "krok": "", "pokrok": None, "riadky": [], "vysledok": "", "sprava": "", "lane": "b"}   # vedľajšia dráha: ľahká úloha popri sťahovaní
QUEUE: list[dict] = []   # čakajúce úlohy (spoločná fronta panela); pristupuje sa k nim len pod JOB_LOCK
_QSEQ = itertools.count(1)
# Skupiny úloh a ich poradie (prvá = najdôležitejšia). Poradie si používateľ mení v karte Stav, ukladá sa do fronta-nastavenie.json.
SKUPINY = {
    "buffer": ("Buffer (dopĺňanie fronty)", {"buffer"}),
    "render": ("Render (týždenná dávka, skúšobné videá)", {"tyzden", "vzorka", "dorenderuj"}),
    "nahrady": ("Náhrady za NIE", {"nahrad", "zamietni"}),
    "planovanie": ("Plánovanie, zverejnenie, metriky, model", {"zverejni", "schranka", "metriky", "model", "tiktok"}),
    "ostatne": ("Ostatné (synchronizácia, čistenie, inštalácie, skúška)", set()),
    "stahovanie": ("Sťahovanie záberov (vrátane CLIP tagovania)", {"zabery", "spotify"}),
}
PREDVOLENE_PORADIE = list(SKUPINY)
PAUZOVATELNE = {"stahovanie"}   # tieto úlohy sa dajú pozastaviť a dôležitejšia úloha ich sama preruší (po nej sa obnovia)
LIMIT_MIN = {"nahrad": 15, "zamietni": 20, "buffer": 15, "zabery": 60, "tyzden": 90, "vzorka": 30, "dorenderuj": 90, "git": 5, "tiktok": 15}
LIMIT_PREDVOLENY_MIN = 45
FRONTA_NASTAVENIE = ROOT / "fronta-nastavenie.json"
_PROC: dict = {"a": None, "b": None}
# Dvojice skupín, ktoré smú bežať SÚBEŽNE (ľahké úlohy: sieť a málo zápisov, popri dlhom sťahovaní). Všetko ostatné sa neprekrýva:
# render, náhrady (ffmpeg) a sťahovanie (obsahuje CLIP a rezanie) nikdy naraz, lebo by si brali ten istý procesor.
SUBEZNE = [("buffer", "stahovanie"), ("planovanie", "stahovanie")]


def fronta_nastavenie() -> dict:
    """{poradie: [id skupiny…], limity_min: {akcia: minúty}} – s doplnením chýbajúcich skupín a bez neznámych."""
    try:
        d = json.loads(FRONTA_NASTAVENIE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        d = {}
    por = [x for x in (d.get("poradie") or []) if x in SKUPINY]
    por += [x for x in PREDVOLENE_PORADIE if x not in por]
    lim = {k: int(v) for k, v in (d.get("limity_min") or {}).items() if isinstance(v, (int, float)) and v > 0}
    sub = [tuple(x) for x in (d.get("subezne") or SUBEZNE) if isinstance(x, (list, tuple)) and len(x) == 2 and all(i in SKUPINY for i in x)]
    return {"poradie": list(dict.fromkeys(por)), "limity_min": lim, "subezne": sub}


def smu_spolu(a: str, b: str) -> bool:
    """Smú úlohy skupín a a b bežať naraz?"""
    return any({a, b} == set(p) for p in fronta_nastavenie()["subezne"])


def uloz_fronta_nastavenie(poradie: list[str] | None = None, limity_min: dict | None = None) -> dict:
    d = fronta_nastavenie()
    if poradie is not None:
        d["poradie"] = fronta_nastavenie_poradie(poradie)
    if limity_min is not None:
        d["limity_min"] = {k: int(v) for k, v in limity_min.items() if v and int(v) > 0}
    FRONTA_NASTAVENIE.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    return d


def fronta_nastavenie_poradie(poradie: list[str]) -> list[str]:
    por = [x for x in poradie if x in SKUPINY]
    return list(dict.fromkeys(por + [x for x in PREDVOLENE_PORADIE if x not in por]))


def job_skupina(akcia: str) -> str:
    a = akcia.removeprefix("auto_")
    return next((k for k, (_, ak) in SKUPINY.items() if a in ak), "ostatne")


def prio_skupiny(skupina: str) -> int:
    por = fronta_nastavenie()["poradie"]
    return por.index(skupina) if skupina in por else len(por)


def job_limit_s(akcia: str) -> int:
    lim = fronta_nastavenie()["limity_min"]
    a = akcia.removeprefix("auto_")
    return int(lim.get(a) or LIMIT_MIN.get(a) or LIMIT_PREDVOLENY_MIN) * 60


def _zoradena() -> list[dict]:
    por = fronta_nastavenie()["poradie"]
    return sorted(QUEUE, key=lambda q: (por.index(q["skupina"]) if q["skupina"] in por else 99, q["seq"]))


def _fronta_snimka() -> list[dict]:
    return [{"poradie": i + 1, "id": q["seq"], "akcia": q["akcia"], "nazov": q["nazov"], "skupina": q["skupina"],
             "pozastavena": bool(q.get("pozastavena"))} for i, q in enumerate(_zoradena())]


FRIENDLY_ERRORS = [
    (r"ffmpeg|ffprobe", "Chýba FFmpeg. V okne „Čo potrebujem od teba“ ho nainštaluješ jedným klikom."),
    (r"No module named|ModuleNotFoundError", "Chýbajú knižnice. V okne „Čo potrebujem od teba“ klikni na Doinštalovať."),
    (r"audio\.(wav|mp3)|Chýba audio|nenašiel som audio|audio\*", "Chýba nahrávka piesne. Nahraj ju v okne „Čo potrebujem od teba“."),
    (r"Najprv spusti render", "Najprv vyrob dávku (karta Týždenná dávka)."),
    (r"ConnectionError|Max retries|getaddrinfo|timed out", "Nepodarilo sa pripojiť na internet. Skús znova o chvíľu."),
]


def git_ready() -> bool:
    return bool(shutil.which("git")) and (ROOT / ".git").exists()


def git_pull_steps() -> list[tuple]:
    return [("Sťahujem novinky z projektu", ["git", "pull", "--rebase", "--autostash"], True)] if git_ready() else []


def git_push_steps(msg: str) -> list[tuple]:
    if not git_ready():
        return []
    return [("Ukladám do projektu", ["git", "add", "strategy/"], True),
            ("Ukladám do projektu", ["git", "commit", "-m", msg], True),
            ("Ukladám do projektu", ["git", "push", "origin", "HEAD"], True)]


def py(*args: str) -> list[str]:
    return [sys.executable, *args]


def job_steps(akcia: str, piesen: str = "") -> tuple[str, list[tuple]]:
    if akcia == "zabery":
        return "Hľadám nové zábery", git_pull_steps() + [("Pripravujem zábery", py("zabery.py", "priprav"), False)]
    if akcia in ("vzorka", "dorenderuj"):   # skúšobné videá: len N rôznorodých, potom po schválení zvyšok dávky; bez plánovania a Buffera
        song, _, n = piesen.partition("|")
        n, _, rezim = n.partition("|")
        if not re.fullmatch(r"[\w-]*", song) or not (n or "0").isdigit() or rezim not in ("", "archiv"):
            raise ValueError("zlé údaje")
        pies = ["--piesen", song] if song else []
        if akcia == "vzorka":
            arch = ["--len-archiv"] if rezim else []   # len zábery z Internet Archive (tlačidlo „len archív“)
            return "Skúšobné videá" + (" (len archív)" if rezim else ""), git_pull_steps() + [
                ("Vyrábam skúšobné videá" + (" len z archívu" if rezim else ""),
                 py("lavide.py", "vzorka", *pies, "-n", str(min(max(int(n or 4), 1), 20)), *arch), False),
            ] + git_push_steps("Ovládací panel: skúšobné videá")
        return "Zvyšok dávky", git_pull_steps() + [
            ("Dorenderúvam zvyšok dávky", py("lavide.py", "dorenderuj", *pies), False),
        ] + git_push_steps("Ovládací panel: zvyšok dávky")
    if akcia == "tyzden":
        return "Týždenná dávka", git_pull_steps() + [
            ("Vyrábam týždennú dávku", py("lavide.py", "tyzden", "--bez-zverejnenia", *(["--piesen", piesen] if piesen else [])), False),
            ("Prepočítavam štatistiku", py("tools/analyza.py"), True),
        ] + git_push_steps("Ovládací panel: týždenná dávka, metriky, váhy")
    if akcia == "zverejni":
        return "Príprava na mobil", [
            ("Kopírujem schválené videá do zložky na mobil", py("lavide.py", "publish", piesen, "--confirm", "--len-schvalene"), False),
        ] + git_push_steps("Ovládací panel: plán zverejnenia")
    if akcia == "metriky":
        return "Spracovanie metrík", git_pull_steps() + [
            ("Načítavam čísla", py("lavide.py", "metrics"), False),
            ("Učím model", py("lavide.py", "weights"), True),
            ("Prepočítavam štatistiku", py("tools/analyza.py"), True),
        ] + git_push_steps("Ovládací panel: metriky")
    if akcia == "tiktok":
        extra = ["--nahravanie"] if piesen == "nahravanie" else []
        if piesen.startswith("ucet:"):
            u = piesen[5:]
            if u not in tiktok_account_names(load_cfg()):
                raise ValueError("neznámy účet")
            extra = ["--ucet", u]
        return "Pripojenie TikToku", [("Prihlásenie do TikToku v prehliadači", py("tools/tiktok_login.py", *extra), False)]
    if akcia == "schranka":
        cfg = load_cfg()
        if piesen not in {x["kluc"] for x in mobile_items(cfg)["polozky"]}:
            raise ValueError("neznáme video")
        return "Do TikTok schránky", [("Posielam koncept do TikTok schránky",
                                       py("tools/tiktok_schranka.py", str(publish_folder(cfg) / piesen)), False)]
    if akcia == "zamietni":  # NIE: stiahni z plánu a Buffera (ak ešte nevyšlo), potom vyrob náhradu
        return "Náhrada za NIE", git_pull_steps() + [("Ruším zamietnuté video v pláne a v Bufferi", py("lavide.py", "zrus", piesen), False),
                                  ("Vyrábam náhradné video za zamietnuté", py("lavide.py", "nahrad", piesen), False)]
    if akcia == "nahrad":
        return "Náhrada za NIE", git_pull_steps() + [("Vyrábam náhradné video za zamietnuté", py("lavide.py", "nahrad", piesen), False)]
    if akcia == "spotify":
        return "Zber Spotify čísel", [("Sťahujem verejné čísla zo Spotify (Apify)", py("tools/spotify_zber.py"), False)]
    if akcia == "skuska":
        return "Skúšobný beh", [("Kontrolujem celý reťazec (nič sa nezverejní)", py("tools/skuska.py"), False)]
    if akcia == "cistenie":
        return "Čistenie disku", [("Mažem nepotrebné a chybné súbory", py("cistenie.py", "--bez-dennika"), False)]
    if akcia == "cistenie_ukaz":
        return "Čistenie disku (len ukáž)", [("Zisťujem, čo by sa zmazalo (nič sa nemaže)", py("cistenie.py", "--ukaz", "--bez-dennika"), False)]
    if akcia == "buffer":
        return "Buffer", [("Dopĺňam frontu Buffera", py("tools/buffer_fronta.py"), False)]
    if akcia == "model":
        return "Týždenný model", git_pull_steps() + [
            ("Krok modelu (fázy, dosah)", py("tools/fazy.py", "krok"), False),
            ("Prepočítavam štatistiku", py("tools/analyza.py"), True),
        ] + git_push_steps("Automatika: týždenný model")
    if akcia.startswith("auto_") and akcia[5:] in automat.ULOHY:  # úloha automatiky spustená ručne z panela
        return automat.kroky(akcia[5:], sys.modules[__name__])
    if akcia == "ffmpeg":
        return "Inštalácia FFmpeg", [("Inštalujem FFmpeg", ["winget", "install", "-e", "--id", "Gyan.FFmpeg",
                                                            "--accept-source-agreements", "--accept-package-agreements"], False)]
    if akcia == "kniznice":
        return "Inštalácia knižníc", [("Inštalujem knižnice", py("-m", "pip", "install", "-r", "requirements.txt"), False)]
    if akcia == "git":
        return "Synchronizácia s projektom", git_pull_steps() + git_push_steps("Ovládací panel: odpovede a nastavenia")
    raise ValueError(akcia)


def friendly(lines: list[str]) -> str:
    tail = "\n".join(lines[-40:])
    for pat, msg in FRIENDLY_ERRORS:
        if re.search(pat, tail, re.I):
            return msg
    chyby = [ln.strip() for ln in lines if ln.strip().startswith("! ") or re.search(r"Error|Exception|Traceback", ln)]
    posl = (chyby or [ln.strip() for ln in lines if ln.strip() and not ln.startswith("──")] or [""])[-1][:300]
    return "Niečo sa nepodarilo" + (f": {posl}" if posl else "") + ". Podrobnosti sú nižšie."


JOB_TYP = {"zabery": "zabery", "model": "model", "tyzden": "davka", "vzorka": "davka", "dorenderuj": "davka", "zverejni": "zverejnenie", "metriky": "metriky", "tiktok": "nastavenie", "schranka": "zverejnenie", "buffer": "zverejnenie", "skuska": "nastavenie", "nahrad": "davka", "cistenie": "projekt", "cistenie_ukaz": "projekt",
           "ffmpeg": "nastavenie", "kniznice": "nastavenie", "git": "projekt"}
KEY_LINE = re.compile(r"Zmazan|Nič na zmazanie|Zmazalo|TikTok|->|dávka|fáza|spárovaných|ručné metriky|schválenie|Katalóg|katalóg záberov|^\s*!|zlyhal|Error|chyba", re.I)


def key_lines(lines: list[str], k: int = 6) -> str:
    """Pár riadkov, ktoré hovoria, čo sa stalo (do denníka)."""
    hits = [ln.strip() for ln in lines if ln.strip() and not ln.startswith("──") and KEY_LINE.search(ln)]
    return " · ".join(dict.fromkeys(hits[-k:]))


def popen_extra(skupina: str | None) -> dict:
    """Vlastná skupina procesov (aby sa dal ukončiť celý strom) a pre sťahovanie nižšia priorita procesu."""
    nizka = skupina in PAUZOVATELNE
    if sys.platform.startswith("win"):
        return {"creationflags": getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0x4000)} if nizka else {}
    return {"start_new_session": True, **({"preexec_fn": lambda: os.nice(10)} if nizka else {})}


def _zabi_strom(pr) -> None:
    """Ukončí podproces aj jeho deti (ffmpeg, git, sťahovače)."""
    if pr is None or pr.poll() is not None:
        return
    try:
        if sys.platform.startswith("win"):
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(pr.pid)], capture_output=True)
        else:
            import signal
            os.killpg(pr.pid, signal.SIGTERM)
            threading.Timer(5, lambda: pr.poll() is None and os.killpg(pr.pid, signal.SIGKILL)).start()
    except (OSError, subprocess.SubprocessError):
        try:
            pr.kill()
        except OSError:
            pass


def _koniec(dovod: str, pr=None, st: dict | None = None) -> None:
    """Dôvod, prečo sa bežiaca úloha ukončuje (cas | zrusene | prerusene | pozastavene); platí prvý."""
    st = st if st is not None else JOB
    st.setdefault("dovod_konca", dovod)
    _zabi_strom(pr or _PROC[st.get("lane", "a")])


KONIEC_SPRAVA = {"zrusene": "Úloha bola zrušená.", "prerusene": "Sťahovanie sa prerušilo kvôli dôležitejšej úlohe a po nej sa obnoví.",
                 "pozastavene": "Sťahovanie je pozastavené. Obnovíš ho v karte Stav."}


def _run(nazov: str, steps: list[tuple], akcia: str = "", st: dict | None = None) -> None:
    st = st if st is not None else JOB
    lane = st.get("lane", "a")
    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": "1", "LAVIDE_GUI": "1"}
    if sys.platform.startswith("win") and "pythonw" in Path(sys.executable).name.lower():
        # bez konzoly (panel ako appka, Plánovač úloh): podprocesy podprocesov (ffmpeg, git) nesmú otvárať cmd okná
        env["LAVIDE_BEZ_OKIEN"] = "1"
        env["PYTHONPATH"] = str(ROOT) + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    ok = True
    limit = job_limit_s(akcia)
    koniec = time.time() + limit
    for label, cmd, optional in steps:
        if st.get("dovod_konca"):
            ok = False
            break
        st.update(krok=label, pokrok=None)
        st["riadky"].append(f"── {label}")
        try:
            pr = subprocess.Popen(cmd, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env,
                                  text=True, encoding="utf-8", errors="replace", **popen_extra(st.get("skupina")))
        except OSError as e:
            st["riadky"].append(f"! {e}")
            if optional:
                continue
            ok = False
            break
        _PROC[lane] = pr
        if st.get("dovod_konca"):   # zrušenie prišlo, kým sa proces spúšťal
            _zabi_strom(pr)
        hlidac = threading.Timer(max(1.0, koniec - time.time()), _koniec, ("cas", pr, st))
        hlidac.daemon = True
        hlidac.start()
        for line in pr.stdout:  # type: ignore[union-attr]
            line = line.rstrip()
            st["riadky"].append(line)
            del st["riadky"][:-400]
            m = re.match(r"\s*(\d+)/(\d+) (.+)", line)
            if m and not line.lstrip().startswith("["):
                st["krok"] = f"{label}: {m.group(3)}"
            m = re.search(r"\[(\d+)/(\d+)\]", line)
            if m:
                st["pokrok"] = [int(m.group(1)), int(m.group(2))]
        pr.wait()
        hlidac.cancel()
        _PROC[lane] = None
        if st.get("dovod_konca"):
            ok = False
            break
        if pr.returncode and not optional:
            ok = False
            break
    dovod = st.pop("dovod_konca", "")
    if dovod == "cas":
        sprava = f"Prekročený čas ({limit // 60} min), úloha sa ukončila a ide ďalšia. Limit zmeníš v karte Stav."
        st["riadky"].append(f"! {sprava}")
    elif dovod:
        sprava = KONIEC_SPRAVA.get(dovod, "Úloha sa ukončila.")
    else:
        sprava = "Hotovo." if ok else friendly(st["riadky"])
    if dovod in ("prerusene", "pozastavene"):
        st["znova"] = {"pozastavena": dovod == "pozastavene"}
    if akcia == "skuska":
        CHECKS["skuska"] = {"ok": ok, "text": "Všetko pripravené." if ok else
                            " · ".join(ln.strip()[2:] for ln in st["riadky"] if ln.strip().startswith("! "))[:600]}
    st.update(bezi=False, vysledok="ok" if ok else ("prerusene" if dovod in ("prerusene", "pozastavene", "zrusene") else "chyba"),
               pokrok=None, sprava=sprava)
    try:
        detail = key_lines(st["riadky"])
        if not ok:
            detail = f"{st['sprava']} {detail}"
        info = dovod in ("prerusene", "pozastavene", "zrusene")
        dennik.zapis(JOB_TYP.get(akcia.removeprefix("auto_"), "projekt"), nazov, detail, "ok" if ok else ("info" if info else "chyba"))
    except OSError:
        pass
    if akcia.startswith("auto_"):
        automat.zaznamenaj(akcia[5:], "ok" if ok else "chyba", "" if ok else st["sprava"])


def _run_locked(nazov: str, steps: list[tuple], akcia: str, q: dict | None = None, st: dict | None = None) -> None:
    st = st if st is not None else JOB
    try:
        _run(nazov, steps, akcia, st)
    finally:
        znova = st.pop("znova", None)
        if st is JOB:   # zámok na automatiku drží len hlavná dráha
            automat.odomkni()
        with JOB_LOCK:
            if znova and q is not None:   # prerušené/pozastavené sťahovanie sa vráti do fronty (na svoje miesto)
                QUEUE.append({**q, "pozastavena": znova["pozastavena"]})
            JOB["fronta"] = _fronta_snimka()
            _pump_locked()   # hneď spusti ďalšiu úlohu z fronty


def _bezia_locked() -> list[dict]:
    return [d for d in (JOB, JOB_B) if d["bezi"]]


def _spusti_locked(q: dict, st: dict) -> None:
    QUEUE.remove(q)
    st.update(id=st["id"] + 1, nazov=q["nazov"], akcia=q["akcia"], piesen=q["piesen"], skupina=q["skupina"], bezi=True,
              pauzovatelna=q["skupina"] in PAUZOVATELNE, krok="Spúšťam …", pokrok=None, riadky=[], vysledok="", sprava="")
    st.pop("dovod_konca", None)
    JOB["fronta"] = _fronta_snimka()
    threading.Thread(target=_run_locked, args=(q["nazov"], q["steps"], q["akcia"], q, st), daemon=True).start()


def _pump_locked() -> None:
    """Spustí čakajúce úlohy podľa poradia skupín (potom podľa príchodu). Hlavná dráha berie zámok automatiky; vedľajšia dráha
    spustí popri bežiacej úlohe len takú, ktorá s ňou smie bežať súbežne (SUBEZNE). Volať pod JOB_LOCK."""
    for q in [x for x in _zoradena() if not x.get("pozastavena")]:
        bezia = _bezia_locked()
        if all(smu_spolu(q["skupina"], d["skupina"]) for d in bezia if d.get("skupina")) and len(bezia) < 2:
            if not JOB["bezi"]:
                if not automat.zamkni(q["nazov"]):
                    i = automat.zamok_info()   # zámok drží mŕtvy/náš vlastný zabudnutý záznam: uvoľni ho, inak úloha počká
                    if i and (i.get("mrtvy") or i.get("pid") == os.getpid()):
                        automat.odomkni()
                    if not automat.zamkni(q["nazov"]):
                        continue
                _spusti_locked(q, JOB)
                continue
            if not JOB_B["bezi"] and not JOB.get("dovod_konca"):
                _spusti_locked(q, JOB_B)


def pump() -> None:
    with JOB_LOCK:
        _pump_locked()


def _vytlac_locked() -> list[dict]:
    """Ak čaká dôležitejšia úloha, ktorá s bežiacou pozastaviteľnou (sťahovanie) nesmie bežať súbežne, sťahovanie sa preruší
    (po dôležitejšej úlohe sa obnoví). Vráti dráhy, ktoré treba ukončiť. Volať pod JOB_LOCK."""
    out = []
    for d in _bezia_locked():
        if d.get("dovod_konca") or d.get("skupina") not in PAUZOVATELNE:
            continue
        mine = prio_skupiny(d["skupina"])
        if any(prio_skupiny(q["skupina"]) < mine and not q.get("pozastavena") and not smu_spolu(q["skupina"], d["skupina"]) for q in QUEUE):
            d["dovod_konca"] = "prerusene"
            out.append(d)
    return out


def fronta_tick(every_s: float = 15) -> None:
    """Úloha čakajúca na zámok sa spustí, keď sa uvoľní (aj po páde držiteľa)."""
    while True:
        time.sleep(every_s)
        try:
            pump()
        except Exception:  # noqa: BLE001
            pass


def start_job(akcia: str, piesen: str = "") -> tuple[bool, str]:
    """Spustí úlohu, alebo ju zaradí do spoločnej fronty (už nič neodmieta). Správa „Zaradené …“ = čaká."""
    zabit: list[dict] = []
    with JOB_LOCK:
        nazov, steps = job_steps(akcia, piesen)
        q = next((x for x in QUEUE if x["akcia"] == akcia and x["piesen"] == piesen), None)   # rovnaká úloha už čaká
        if q is None:
            q = {"seq": next(_QSEQ), "akcia": akcia, "piesen": piesen, "nazov": nazov, "steps": steps, "skupina": job_skupina(akcia)}
            QUEUE.append(q)
            zabit = _vytlac_locked()
            JOB["fronta"] = _fronta_snimka()
            _pump_locked()
        if q in QUEUE:
            poradie = next(f["poradie"] for f in _fronta_snimka() if f["id"] == q["seq"])
            res = (True, f"Zaradené do fronty ({poradie}.): {nazov}.")
        else:
            res = (True, nazov)
    for d in zabit:
        _koniec("prerusene", st=d)
    return res


def priority_stav() -> dict:
    n = fronta_nastavenie()
    cakaju = {}
    with JOB_LOCK:
        for q in QUEUE:
            cakaju[q["skupina"]] = cakaju.get(q["skupina"], 0) + 1
        draha_b = {k: JOB_B.get(k) for k in ("bezi", "nazov", "krok", "pokrok", "skupina", "vysledok", "sprava")}
    return {"poradie": [{"id": k, "nazov": SKUPINY[k][0], "cakaju": cakaju.get(k, 0), "pauzovatelna": k in PAUZOVATELNE} for k in n["poradie"]],
            "limity_min": {a: int(job_limit_s(a) // 60) for a in sorted({*LIMIT_MIN, *n["limity_min"]})},
            "predvolene": n["poradie"] == PREDVOLENE_PORADIE, "bezi_pauzovatelna": bool(JOB.get("bezi") and JOB.get("pauzovatelna")),
            "subezne": [[SKUPINY[a][0], SKUPINY[b][0]] for a, b in n["subezne"]], "draha_b": draha_b}


def fronta_akcia(body: dict) -> dict:
    """Ovládanie fronty z karty Stav: poradie skupín, zrušiť/pozastaviť/obnoviť, uvoľniť zámok, limity."""
    akcia, zabit = body.get("akcia", ""), []
    draha = JOB_B if body.get("draha") == "b" else JOB
    if akcia in ("poradie", "predvolene"):
        uloz_fronta_nastavenie(poradie=PREDVOLENE_PORADIE if akcia == "predvolene" else [str(x) for x in body.get("poradie") or []])
        with JOB_LOCK:   # zmena platí aj pre už čakajúce úlohy; pozastaviteľné sťahovanie ustúpi dôležitejšej
            zabit = _vytlac_locked()
            JOB["fronta"] = _fronta_snimka()
    elif akcia == "limity":
        uloz_fronta_nastavenie(limity_min=body.get("limity_min") or {})
    elif akcia in ("zrus_beziacu", "pozastav_beziacu"):
        with JOB_LOCK:
            if not draha["bezi"] or draha.get("dovod_konca"):
                return {"ok": False, "sprava": "Nič nebeží."}
            if akcia == "pozastav_beziacu" and not draha.get("pauzovatelna"):
                return {"ok": False, "sprava": "Túto úlohu sa nedá pozastaviť, len zrušiť."}
            draha["dovod_konca"] = "zrusene" if akcia == "zrus_beziacu" else "pozastavene"
            zabit = [draha]
    elif akcia in ("zrus", "pozastav", "obnov"):
        with JOB_LOCK:
            q = next((x for x in QUEUE if x["seq"] == body.get("id")), None)
            if q is None:
                return {"ok": False, "sprava": "Úloha už nie je vo fronte."}
            if akcia == "zrus":
                QUEUE.remove(q)
            else:
                q["pozastavena"] = akcia == "pozastav"
            zabit = _vytlac_locked() if akcia == "obnov" else []
            JOB["fronta"] = _fronta_snimka()
            _pump_locked()
    elif akcia == "uvolni_zamok":
        i = automat.zamok_info()
        with JOB_LOCK:
            if JOB["bezi"]:
                return {"ok": False, "sprava": "Úloha beží, najprv ju zruš."}
            if i and not i["mrtvy"] and i.get("pid") not in (0, os.getpid()) and not body.get("sila"):
                return {"ok": False, "sprava": f"Zámok drží živý proces ({i['nazov']}). Uvoľniť ho aj tak?", "sila": True}
            automat.odomkni()
            _pump_locked()
    else:
        return {"ok": False, "sprava": "neznáma akcia"}
    for d in zabit:
        _koniec(d.get("dovod_konca") or "prerusene", st=d)
    return {"ok": True, "sprava": "Hotovo."}


# ------------------------------------------------------------------ prehľad


def overview(cfg: dict) -> dict:
    sl = songs()
    try:
        import zabery
        con = zabery.connect()
        c = zabery.counts(con)
        con.close()
    except Exception:  # noqa: BLE001
        c = {"spolu": 0, "ano": 0, "nie": 0, "zostava": 0, "vlastne": 0}
    try:
        import zabery
        fresh = zabery.cerstve_na_ucet(cfg)
    except Exception:  # noqa: BLE001
        fresh = {}
    env = read_env()
    return {"model": stav_modelu(), "zabery": c, "cerstve": fresh, "piesne": sl, "tyzdenna": cfg.get("weekly_song") or "",
            "nastavenia": {"pexels": bool(env.get("PEXELS_API_KEY")), "pixabay": bool(env.get("PIXABAY_API_KEY")),
                           "tiktok": tiktok_connected(env | {k: v for k, v in os.environ.items() if k.startswith("TIKTOK_")}),
                           "zlozka": str(publish_folder(cfg))},
            "dotazy": len(all_asks(cfg)), "git": git_ready()}


# ------------------------------------------------------------------ denník


def git_changes(n: int = 15) -> list[dict]:
    """Posledné zmeny v projekte (commity), aj tie, ktoré urobil projekt v Claude."""
    if not git_ready():
        return []
    try:
        out = subprocess.run(["git", "log", f"-{n}", "--date=format:%Y-%m-%d %H:%M", "--pretty=%ad\t%s"], cwd=ROOT,
                             capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    return [{"cas": a, "text": b} for a, _, b in (ln.partition("\t") for ln in out.splitlines()) if b]


def diary(cfg: dict | None = None) -> dict:
    rows = dennik.citaj()
    zdr = dennik.zdravie(rows)
    asks = [a for a in computed_asks(cfg if cfg is not None else load_cfg()) if not a.get("nepovinne")]
    if JOB["bezi"]:
        zdr.insert(0, {"stav": "ok", "text": f"Práve beží: {JOB['nazov']} ({JOB['krok']})." + (f" Vo fronte čaká: {len(JOB['fronta'])}." if JOB.get("fronta") else "")})
    if asks:
        zdr.append({"stav": "pozor", "text": f"V okne „Čo potrebujem od teba“ je niečo pre teba (počet: {len(asks)}, nič naliehavé)."})
    return {"zdravie": zdr, "suhrn": dennik.suhrn(rows), "zaznamy": list(reversed(rows[-200:])), "zmeny": git_changes()}


# ------------------------------------------------------------------ server


def make_server(port: int = PORT):
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    import zabery

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _html(self, b: bytes):
            self.send_response(200); self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)

        def _json(self, obj, code=200):
            zabery.send_json(self, obj, code)

        def do_GET(self):
            u = urlparse(self.path)
            q = {k: v[0] for k, v in parse_qs(u.query).items()}
            cfg = load_cfg()
            try:
                if u.path == "/api/zije":
                    global LAST_SEEN
                    LAST_SEEN = time.time()
                    return self._json({"ok": True, "app": "lavide"})
                if u.path in ("/", "/index.html"):
                    self._html(APP.encode())
                elif u.path == "/zabery":
                    self._html(zabery.page_html())
                elif zabery.handle_get(self, self.path):
                    pass
                elif u.path == "/api/vzorka":
                    self._json(vzorka_stav(cfg, q.get("piesen", "")))
                elif u.path == "/api/prehlad":
                    self._json(overview(cfg))
                elif u.path == "/api/uloha":
                    self._json({k: (v[-200:] if k == "riadky" else v) for k, v in JOB.items()})
                elif u.path == "/api/stav":
                    self._json(stav.prehlad(cfg, JOB) | {"priority": priority_stav()})
                elif u.path == "/api/verzia":
                    self._json(stav.verzia())
                elif u.path == "/api/videa":
                    s = q.get("piesen") or cfg.get("weekly_song") or ""
                    rz, ok_h = schvalovanie(cfg)
                    self._json({"piesen": s, "videa": videos_for_review(cfg, s), "rezim": rz, "okno_h": ok_h})
                elif u.path == "/api/nastavenie":
                    self._json(setup_status(cfg))
                elif u.path == "/api/mobil":
                    self._json(mobile_items(cfg))
                elif u.path == "/api/metriky":
                    self._json({"riadky": metric_rows(cfg)})
                elif u.path == "/api/dennik":
                    self._json(diary())
                elif u.path == "/api/dotazy":
                    self._json({"dotazy": all_asks(cfg)})
                elif u.path == "/api/audit":
                    self._json(audit_stav(cfg))
                elif u.path == "/api/automat":
                    self._json(auto_prehlad(cfg))
                elif u.path == "/api/vm":
                    self._json({"vm": sys.platform.startswith("linux")})
                elif u.path == "/api/zabery-model":
                    zb = importlib.import_module("zabery")
                    con = zb.connect()
                    try:
                        self._json(zb.model_stats(con))
                    finally:
                        con.close()
                elif u.path == "/api/bezpecnost":
                    self._json(bezpecnost.prehlad(cfg))
                elif u.path == "/api/zamietnute":
                    import zamietnute
                    con = zabery.connect()
                    try:
                        self._json(zamietnute.prehlad(con, cfg))
                    finally:
                        con.close()
                elif u.path == "/api/schvalene":
                    con = zabery.connect()
                    try:
                        self._json(zabery.schvalene(con, q.get("zdroj", ""), q.get("nika", "")))
                    finally:
                        con.close()
                elif u.path == "/api/zamietnute/nahlad":
                    import zamietnute
                    con = zabery.connect()
                    try:
                        b = zamietnute.nahlad_klip(con, q.get("id", ""))
                    finally:
                        con.close()
                    if not b:
                        self.send_error(404)
                    else:
                        self.send_response(200); self.send_header("Content-Type", "image/jpeg")
                        self.send_header("Cache-Control", "max-age=86400"); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
                elif u.path == "/subor":
                    f = Path(q.get("p", ""))
                    roots = [ROOT / "output", publish_folder(cfg)]
                    if not f.is_file() or not inside(f, roots) or f.suffix.lower() not in VIDEO_EXT:
                        self.send_error(404)
                    else:
                        zabery.send_file(self, f)
                else:
                    self.send_error(404)
            except Exception as e:  # noqa: BLE001
                self._json({"chyba": str(e)}, 500)

        def do_POST(self):
            u = urlparse(self.path)
            if u.path == "/api/zatvorene":
                global CLOSED_AT
                CLOSED_AT = time.time()
                self.rfile.read(int(self.headers.get("Content-Length", 0) or 0))
                return self._json({"ok": True})
            q = {k: v[0] for k, v in parse_qs(u.query).items()}
            n = int(self.headers.get("Content-Length", 0) or 0)
            if u.path == "/api/nahraj":
                return self._upload(q, n)
            if n > 5 << 20:
                return self._json({"chyba": "príliš veľké"}, 413)
            try:
                body = json.loads(self.rfile.read(n) or b"{}")
            except ValueError:
                return self._json({"chyba": "zlé dáta"}, 400)
            if zabery.handle_post(self, u.path, body):
                return
            cfg = load_cfg()
            try:
                self._post(u.path, body, cfg)
            except Exception as e:  # noqa: BLE001
                self._json({"chyba": str(e)}, 500)

        def _post(self, path: str, body: dict, cfg: dict):
            if path == "/api/vypni-vm":
                if self.headers.get("X-LaVide") != "1":
                    return self._json({"chyba": "chýba hlavička"}, 403)
                ok, msg = vypni_vm(bool(body.get("sila")))
                return self._json({"ok": ok, "sprava": msg}, 200 if ok else 409)
            if path == "/api/fronta":
                if self.headers.get("X-LaVide") != "1":
                    return self._json({"chyba": "chýba hlavička"}, 403)
                return self._json(fronta_akcia(body))
            if path == "/api/spusti":
                if body.get("akcia") == "zverejni":
                    h = read_approval(cfg, body.get("piesen", ""))["hlasy"]
                    dennik.zapis("zverejnenie", "Schválenie videí",
                                 f"{sum(v == 1 for v in h.values())} ÁNO, {sum(v == 0 for v in h.values())} NIE", "info")
                piesen = body.get("piesen", "")
                if body.get("akcia") == "vzorka":
                    piesen = f"{piesen}|{int(body.get('pocet') or 4)}" + ("|archiv" if body.get("len_archiv") else "")
                ok, msg = start_job(body.get("akcia", ""), piesen)
                self._json({"ok": ok, "sprava": msg}, 200 if ok else 409)
            elif path == "/api/schval":
                s, vid = body.get("piesen", ""), body.get("video_id", "")
                if not re.fullmatch(r"[\w-]+", s or "") or not vid or not (body.get("hlas") is None or type(body.get("hlas")) is int and body["hlas"] in (0, 1)):
                    return self._json({"chyba": "zlé dáta"}, 400)
                set_approval(cfg, s, vid, body.get("hlas"), body.get("niky"))
                nahrada = ""
                if body.get("hlas") == 0:  # NIE: stiahni z Buffera, ak ešte nevyšlo, a vyrob náhradu (iný záber/text)
                    ok, msg = start_job("zamietni", s)
                    nahrada = "Náhrada čaká vo fronte, vyrobí sa po aktuálnej úlohe." if msg.startswith("Zaradené") else "Vyrábam náhradné video."
                self._json({"ok": True, "nahrada": nahrada})
            elif path == "/api/mobil/hotovo":
                set_mobile_done(cfg, body.get("kluc", ""), bool(body.get("hotovo")))
                self._json({"ok": True})
            elif path == "/api/otvor":
                which = body.get("co")
                if which in ("kapelove", "ambientne"):
                    (ROOT / "footage" / "vstup" / which).mkdir(parents=True, exist_ok=True)
                open_folder(publish_folder(cfg) if which == "mobil" else
                            ROOT / "footage" / "vstup" / which if which in ("kapelove", "ambientne") else ROOT / "footage" / "vlastne")
                self._json({"ok": True})
            elif path == "/api/rozober":
                self._json({k: fmt_num(v) for k, v in rozober_metriky(body.get("text", "")).items()})
            elif path == "/api/metriky":
                n = save_metric_rows(body.get("riadky") or [])
                started = start_job("metriky")[0] if body.get("spracuj") else False
                self._json({"ulozene": n, "spustene": started})
            elif path == "/api/dotaz":
                self._answer(body, cfg)
            elif path == "/api/tiktok":
                for k, env_key in (("kluc", "TIKTOK_CLIENT_KEY"), ("tajne", "TIKTOK_CLIENT_SECRET")):
                    if str(body.get(k) or "").strip():
                        set_env(env_key, str(body[k]))
                env = read_env()
                if not (env.get("TIKTOK_CLIENT_KEY") and env.get("TIKTOK_CLIENT_SECRET")):
                    return self._json({"ok": False, "sprava": "Najprv vlož Client key a Client secret z developers.tiktok.com."})
                ok, msg = start_job("tiktok", "nahravanie" if body.get("nahravanie") else "")
                self._json({"ok": ok, "sprava": msg})
            elif path == "/api/tiktok/schranka":
                if not tiktok_upload_ok():
                    return self._json({"ok": False, "sprava": "Najprv pripoj TikTok so zaškrtnutým „aj do schránky“ (Model → Nastavenia)."})
                try:
                    ok, msg = start_job("schranka", str(body.get("kluc", "")))
                except ValueError as e:
                    return self._json({"ok": False, "sprava": str(e)}, 400)
                self._json({"ok": ok, "sprava": msg})
            elif path == "/api/nastavenie":
                try:
                    self._json(setup_save(cfg, str(body.get("krok", "")), body))
                except ValueError:
                    self._json({"chyba": "neznámy krok"}, 400)
            elif path == "/api/nastavenie/tiktok":
                u = str(body.get("ucet", ""))
                env = read_env()
                if not (env.get("TIKTOK_CLIENT_KEY") and env.get("TIKTOK_CLIENT_SECRET")):
                    return self._json({"ok": False, "sprava": "Najprv vlož Client key a Client secret (krok 3)."})
                try:
                    ok, msg = start_job("tiktok", f"ucet:{u}")
                except ValueError as e:
                    return self._json({"ok": False, "sprava": str(e)}, 400)
                self._json({"ok": ok, "sprava": msg})
            elif path == "/api/cistenie":
                ok, msg = start_job("cistenie_ukaz" if body.get("ukaz") else "cistenie")
                self._json({"ok": ok, "sprava": msg})
            elif path == "/api/buffer":
                if not buffer_key():
                    return self._json({"ok": False, "sprava": "Najprv vlož kľúč Buffer API (okno „Čo potrebujem od teba“)."})
                ok, msg = start_job("buffer")
                self._json({"ok": ok, "sprava": msg})
            elif path == "/api/automat":
                uloha, akcia = str(body.get("uloha") or ""), str(body.get("akcia") or "")
                if uloha and uloha not in automat.ULOHY:
                    return self._json({"chyba": "neznáma úloha"}, 400)
                if akcia == "spusti" and uloha:
                    if automat.linux():  # VM: spusti systemd službu, inak úlohu spustí panel sám
                        ok, msg = automat.spusti_sluzbu(uloha)
                        if ok:
                            return self._json({"ok": True, "sprava": msg})
                    ok, msg = start_job("auto_" + uloha)
                    return self._json({"ok": ok, "sprava": msg})
                if akcia == "rezim":
                    hod = "ano" if body.get("hodnota") == "ano" else "auto"
                    CONFIG.write_text(set_config_value(CONFIG.read_text(encoding="utf-8"), "publish", "schvalovanie", hod),
                                      encoding="utf-8")
                    dennik.zapis("nastavenie", "Schvaľovanie videí: " + ("čakať na ÁNO" if hod == "ano" else
                                 "predvolene schválené, NIE ich zastaví"), "", "info")
                    return self._json({"ok": True} | auto_prehlad(load_cfg()))
                if akcia not in ("zapni", "vypni"):
                    return self._json({"chyba": "neznáma akcia"}, 400)
                chyby = (automat.zapni if akcia == "zapni" else automat.vypni)([uloha] if uloha else None)
                dennik.zapis("nastavenie", f"Automatika: {'zapnutá' if akcia == 'zapni' else 'vypnutá'} "
                             f"{automat.ULOHY[uloha]['nazov'] if uloha else 'všetky úlohy'}", " · ".join(chyby),
                             "chyba" if chyby else "info")
                self._json({"ok": not chyby, "chyby": chyby} | auto_prehlad(load_cfg()))
            elif path == "/api/audit":
                try:
                    r = audit.rozhodni(str(body.get("id", "")), bool(body.get("prijat")))
                except KeyError:
                    return self._json({"chyba": "návrh sa nenašiel"}, 404)
                except ValueError as e:
                    return self._json({"chyba": str(e)}, 400)
                dennik.zapis("projekt", f"Audit: {'použité' if r['stav'] == 'prijate' else 'zamietnuté'}", r["nazov"], "info")
                if git_ready() and not JOB["bezi"]:
                    start_job("git")  # rozhodnutie hneď na GitHub, nech ho Claude vidí
                self._json({"ok": True, "stav": r["stav"]})
            elif path == "/api/zamietnute":
                import zamietnute
                typ = "film" if body.get("typ") == "film" else "klip"
                con = zabery.connect()
                try:
                    zamietnute.posud(con, typ, str(body.get("id", "")), bool(body.get("dobre")), str(body.get("dovod", "")))
                finally:
                    con.close()
                self._json({"ok": True})
            elif path == "/api/audit/videne":
                audit.videl(re.sub(r"[^\d-]", "", str(body.get("datum", "")))[:10])
                self._json({"ok": True})
            elif path == "/api/vypni":
                self._json({"ok": True})
                threading.Thread(target=self.server.shutdown, daemon=True).start()
            else:
                self.send_error(404)

        def _answer(self, body: dict, cfg: dict):
            id_, odp = body.get("id", ""), str(body.get("odpoved", "")).strip()
            if id_ == "_pexels":
                set_env("PEXELS_API_KEY", odp)
            elif id_ == "_folder" or id_ == "_zlozka":
                CONFIG.write_text(set_config_value(CONFIG.read_text(encoding="utf-8"), "publish", "folder", odp.replace("\\", "/")),
                                  encoding="utf-8")
            elif id_ == "_tyzdenna":
                if odp not in {s["id"] for s in songs()}:
                    return self._json({"chyba": "neznáma pieseň"}, 400)
                CONFIG.write_text(set_config_value(CONFIG.read_text(encoding="utf-8"), None, "weekly_song", odp), encoding="utf-8")
            elif id_ == "_pixabay":
                set_env("PIXABAY_API_KEY", odp)
            elif id_ == "_buffer":
                set_env("BUFFER_API_KEY", odp)
                os.environ["BUFFER_API_KEY"] = odp
            elif id_ == "_smartlink":
                if not re.match(r"https?://", odp):
                    return self._json({"chyba": "vlož celý odkaz (začína https://)"}, 400)
                CONFIG.write_text(audit.nastav_kluc(CONFIG.read_text(encoding="utf-8"), "smart_link", odp), encoding="utf-8")
            elif id_ == "_bio":
                if odp == "ÁNO":
                    txt = CONFIG.read_text(encoding="utf-8")
                    if "bio_hotovo:" not in txt:
                        txt = txt.replace("  smart_link:", "  bio_hotovo: false\n  smart_link:", 1)
                    CONFIG.write_text(audit.nastav_kluc(txt, "bio_hotovo", "true"), encoding="utf-8")
            elif id_ == "_kliky":
                import odkazy
                k = odkazy.rozober(odp, odkazy.ucty(cfg))
                if not k:
                    return self._json({"chyba": "nenašiel som čísla, napíš napr. " + ", ".join(f"{u} 12" for u in odkazy.ucty(cfg))}, 400)
                odkazy.zapis(k)
            elif id_ == "_pitch":
                if odp == "ÁNO":
                    txt = CONFIG.read_text(encoding="utf-8")
                    if "pitch_poslany:" not in txt:
                        txt = txt.replace("dalsie_vydanie_nazov:", 'pitch_poslany: ""\ndalsie_vydanie_nazov:', 1)
                    CONFIG.write_text(audit.nastav_kluc(txt, "pitch_poslany", str(cfg.get("dalsie_vydanie") or "")), encoding="utf-8")
            elif body.get("zrus"):
                dotazy.zrus(id_)
            elif not dotazy.odpovedz(id_, odp):
                return self._json({"chyba": "otázka sa nenašla"}, 404)
            if id_.startswith("_"):
                dennik.zapis("nastavenie", {"_pexels": "Kľúč Pexels uložený", "_pixabay": "Kľúč Pixabay uložený", "_buffer": "Kľúč Buffer uložený",
                                            "_zlozka": "Zložka na mobil nastavená", "_folder": "Zložka na mobil nastavená",
                                            "_tyzdenna": f"Pieseň na týždennú dávku: {odp}", "_smartlink": "Smart link uložený",
                                            "_bio": f"Bio účtov: {odp}", "_kliky": "Kliky zo smart linku zapísané",
                                            "_pitch": f"Pitch singla: {odp}"}.get(id_, id_), "", "info")
            else:
                dennik.zapis("projekt", f"Odpoveď na otázku {id_}", "nechcem odpovedať" if body.get("zrus") else odp[:200], "info")
            self._json({"ok": True})

        def _upload(self, q: dict, n: int):
            """Nahratie súboru (telo = súbor, názov v ?nazov=). ciel: audio | vlastne | screenshot | dotaz."""
            ciel, name = q.get("ciel", ""), safe_name(q.get("nazov", ""))
            ext = os.path.splitext(name)[1]
            if n <= 0 or n > MAX_UPLOAD:
                return self._json({"chyba": "súbor je prázdny alebo príliš veľký"}, 413)
            if ciel == "audio":
                song = q.get("piesen", "")
                if song not in {s["id"] for s in songs()} or ext not in AUDIO_EXT:
                    return self._json({"chyba": "pošli MP3 alebo WAV"}, 400)
                for old in (ROOT / "songs" / song).glob("audio.*"):
                    old.unlink()
                dst = ROOT / "songs" / song / f"audio{ext}"
            elif ciel == "vlastne":
                if ext not in VIDEO_EXT:
                    return self._json({"chyba": "pošli video (MP4 alebo MOV)"}, 400)
                nika = re.sub(r"[^a-z_]", "", q.get("nika", ""))
                kat = q.get("kat", "")
                if kat in ("kapelove", "ambientne"):  # dve databázy; vstup sa sám nareže na klipy 5–10 s, 9:16
                    d = ROOT / "footage" / "vstup" / kat
                else:
                    d = ROOT / "footage" / "vlastne" / nika if nika else ROOT / "footage" / "vlastne"
                dst = d / name
            elif ciel == "screenshot":
                if ext not in IMG_EXT:
                    return self._json({"chyba": "pošli obrázok (PNG alebo JPG)"}, 400)
                vid = re.sub(r"[^\w-]", "", q.get("video_id", ""))[:40] or "bez-videa"
                dst = SCREENS / f"{dt.date.today()}_{vid}_{int(time.time())}{ext}"
            elif ciel == "spotify_csv":  # export zo Spotify for Artists: uloží sa so dňom, nič sa neprepíše
                if ext != ".csv":
                    return self._json({"chyba": "pošli CSV export zo Spotify for Artists"}, 400)
                dst = ROOT / "strategy" / "data" / "raw" / f"{dt.date.today()}_{name}"
            elif ciel == "dotaz":
                id_ = dotazy.bezpecne_id(q.get("id", ""))
                if ext not in IMG_EXT + VIDEO_EXT + AUDIO_EXT + (".csv", ".txt", ".pdf", ".xlsx"):
                    return self._json({"chyba": "tento typ súboru neberiem"}, 400)
                dst = dotazy.ODPOVEDE / f"{id_}_{name}"
            else:
                return self._json({"chyba": "neznámy cieľ"}, 400)
            dst.parent.mkdir(parents=True, exist_ok=True)
            tmp = dst.with_name(dst.name + ".part")
            left = n
            with open(tmp, "wb") as fh:
                while left > 0:
                    chunk = self.rfile.read(min(1 << 20, left))
                    if not chunk:
                        break
                    fh.write(chunk)
                    left -= len(chunk)
            if left:
                tmp.unlink(missing_ok=True)
                return self._json({"chyba": "nahrávanie sa prerušilo"}, 400)
            tmp.replace(dst)
            dennik.zapis({"audio": "nastavenie", "vlastne": "zabery", "screenshot": "metriky", "dotaz": "projekt"}[ciel],
                         {"audio": "Nahraná nahrávka piesne", "vlastne": "Nahrané vlastné video", "screenshot": "Nahraný screenshot metrík",
                          "dotaz": "Nahraný súbor k otázke"}[ciel], dst.name, "info")
            if ciel == "dotaz":
                dotazy.odpovedz(q.get("id", ""), f"súbor: {dst.relative_to(ROOT).as_posix()}")
            if ciel == "spotify_csv":
                sys.path.insert(0, str(ROOT / "tools"))
                import spotify_import
                try:
                    zm = spotify_import.zluc()
                except (OSError, ValueError, KeyError, csv.Error):
                    zm = -1
                return self._json({"ok": True, "subor": dst.name, "zmeny": zm})
            self._json({"ok": True, "subor": dst.name})

    class Server(ThreadingHTTPServer):
        # Windows: SO_REUSEADDR dovolí dvom panelom počúvať na tom istom porte (druhý klik na ikonu).
        # Bez neho druhé spustenie zlyhá s OSError a len otvorí okno k bežiacemu panelu.
        allow_reuse_address = not sys.platform.startswith("win")

    return Server(("127.0.0.1", port), H)


def audit_stav(cfg: dict) -> dict:
    """Stav auditu vrátane kontroly textov: texty, ktoré neprešli, zvyšujú odznak (aj keď nie je nový audit)."""
    r = audit.stav() | {"ciel": ciel_stav()}
    try:
        r["texty"] = bezpecnost.kontrola_pravidiel(cfg)
    except Exception as e:  # noqa: BLE001
        r["texty"] = {"pravidla": [], "nepresli": [{"kde": "kontrola textov", "id": "", "text": str(e)[:200], "dovody": ["kontrola zlyhala"]}], "ok": False}
    r["stav_ok"] = r["texty"]["ok"] and not r["caka"]
    if not r["texty"]["ok"]:
        r["odznak"] += 1
    return r


def ciel_stav() -> list[dict]:
    """strategy/ciel.csv + aktuálna hodnota z master_denne.csv (posledný deň), ak má metrika stĺpec."""
    rows = read_csv(S / "ciel.csv")
    last = {}
    md = S / "data" / "master_denne.csv"
    if md.exists():
        with open(md, encoding="utf-8-sig", newline="") as fh:
            for last in csv.DictReader(fh):
                pass
    for r in rows:
        r["teraz"] = last.get(r.get("stlpec") or "", "") if r.get("stlpec") else ""
        r["k_datumu"] = last.get("datum", "") if r["teraz"] else ""
    return rows


def git_auto(every_h: float = 1 / 3) -> None:
    """Kým panel beží, každých 20 min stiahne novinky z projektu (opravy kódu, audit, návrhy) a pošle odpovede.
    (2026-12-16: predtým 3 h, panel tak dlho bežal so starým kódom.)"""
    time.sleep(60)
    while True:
        try:
            if git_ready() and not JOB["bezi"]:
                start_job("git")
        except Exception:  # noqa: BLE001
            pass
        time.sleep(every_h * 3600)


SERVER = None        # bežiaci server panela (kvôli reštartu po aktualizácii)
SPUSTAC: list[str] = []   # príkaz, ktorým sa panel spustí znova (nastaví app.pyw alebo main())


def panel_zaneprazdneny() -> str:
    """Čo práve beží (úloha panela, fronta, automatika so zámkom) – vtedy sa kód nemení ani panel nereštartuje."""
    if JOB.get("bezi"):
        return JOB.get("nazov") or "úloha"
    if JOB_B.get("bezi"):
        return JOB_B.get("nazov") or "úloha"
    if QUEUE:
        return "úlohy vo fronte"
    try:
        return automat.zamok_drzi()
    except Exception:  # noqa: BLE001
        return ""


def nova_verzia_ide() -> str:
    """Skúška pred reštartom: nová verzia sa musí dať načítať (inak by sa panel po reštarte nespustil). '' = v poriadku."""
    if aktualizacia.zmenene_od_startu(ROOT, "requirements.txt") and sys.prefix != getattr(sys, "base_prefix", sys.prefix):
        subprocess.run([sys.executable, "-m", "pip", "install", "-q", "-r", "requirements.txt"], cwd=ROOT,
                       capture_output=True, timeout=1800)
    try:
        r = subprocess.run([sys.executable, "-c", "import gui, stav, automat"], cwd=ROOT, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=180)
    except (OSError, subprocess.SubprocessError) as e:
        return str(e)
    return "" if r.returncode == 0 else (r.stderr or r.stdout).strip()[-300:]


def restartuj_panel() -> None:
    """Spustí panel znova s novým kódom. Okno ostane otvorené (pýta sa toho istého portu) a samo sa obnoví."""
    print(f"{dt.datetime.now():%H:%M:%S} reštart panela po aktualizácii", flush=True)
    # server sa nevypína cez shutdown(): hlavné vlákno by skončilo a zhodilo toto vlákno skôr, než spustí nový panel.
    # os._exit uvoľní port okamžite a nový panel sa naň pripája opakovane až 30 s.
    if os.environ.get("INVOCATION_ID"):   # systemd služba (VM): Restart=always ho spustí znova sám
        os._exit(0)
    cmd = (SPUSTAC or [sys.executable, str(ROOT / "gui.py"), "--bez-prehliadaca"]) + ["--restart"]
    kw: dict = {"cwd": ROOT, "close_fds": True}
    if os.name == "nt":
        kw["creationflags"] = 0x00000008 | 0x00000200   # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    else:
        kw["start_new_session"] = True
    subprocess.Popen(cmd, **kw)
    os._exit(0)


def aktualizacia_krok() -> dict:
    """Jedna kontrola: stiahne main (len dopredu), a keď sa zmenil kód a nič nebeží, reštartuje panel."""
    if (co := panel_zaneprazdneny()):
        return aktualizacia._zapis_stav(ROOT, odlozene=f"{aktualizacia.teraz()} · beží {co}")
    r = aktualizacia.aktualizuj(ROOT)
    aktualizacia._zapis_stav(ROOT, odlozene="")
    zmeny = aktualizacia.treba_restart(ROOT)
    if zmeny and not panel_zaneprazdneny():
        if (chyba := nova_verzia_ide()):
            return aktualizacia._zapis_stav(ROOT, vysledok="chyba", sprava="Nová verzia sa nedá spustiť, panel ostáva na starej: " + chyba)
        aktualizacia._zapis_stav(ROOT, restart=aktualizacia.teraz())
        restartuj_panel()
    return r


def aktualizacia_auto(every_min: float = 10) -> None:
    """Kým panel beží: pri štarte a potom každých 10 minút aktualizácia z main (keď niečo beží, skúša každú minútu)."""
    aktualizacia.zapamataj(ROOT)
    time.sleep(15)
    while True:
        r = {}
        try:
            r = aktualizacia_krok()
        except Exception as e:  # noqa: BLE001
            print("aktualizácia zlyhala:", e)
        time.sleep(60 if panel_zaneprazdneny() else every_min * 60)


def spusti_na_pozadi() -> None:
    """Vlákna, ktoré bežia, kým beží panel (rovnako z app.pyw aj z gui.py)."""
    for f in (buffer_auto, cistenie_auto, git_auto, straz_auto, fronta_tick, aktualizacia_auto):
        threading.Thread(target=f, daemon=True).start()


def auto_prehlad(cfg: dict) -> dict:
    """Prehľad automatiky pre kartu + stav fronty Buffera a čas posledného doplnenia."""
    return automat.prehlad() | {"buffer": buffer_status(cfg)}


def cistenie_auto(every_h: float = 6) -> None:
    """Kým panel beží, raz denne (po štarte a potom každých 6 h, ak je čistenie na rade) zmaže nepotrebné súbory."""
    time.sleep(90)
    while True:
        try:
            cfg = load_cfg()
            if (cfg.get("cleanup") or {}).get("enabled", True) is not False and not JOB["bezi"] \
                    and (not (automat.citaj_stav().get("cistenie") or {}).get("posledny_ok")
                         or automat.na_rade("cistenie", automat.citaj_stav(), cast=1.0)):
                start_job("auto_cistenie")
        except Exception:  # noqa: BLE001
            pass
        time.sleep(every_h * 3600)


def straz_auto(every_min: float = 10) -> None:
    """Strážca (straz.py): zaseknutý beh ukončí, známe chyby opraví a sťahovanie spustí znova; upozorní len keď sa nedá samo."""
    time.sleep(120)
    while True:
        try:
            import straz
            import zabery
            con = zabery.connect() if zabery.DB_PATH.exists() else None
            try:
                r = straz.kontrola(con=con)
            finally:
                if con is not None:
                    con.close()
            if "stahovanie" in r.get("restart", []) and not JOB["bezi"]:
                start_job("zabery")
        except Exception:  # noqa: BLE001
            pass
        time.sleep(every_min * 60)


def buffer_auto(every_h: float = 6) -> None:
    """Kým panel beží, dopĺňa frontu Buffera pri štarte a potom každých 6 h (Free drží len 10 na kanál)."""
    time.sleep(20)
    while True:
        try:
            if buffer_cfg(load_cfg())["enabled"] and buffer_key() and not JOB["bezi"]:
                start_job("buffer")
        except Exception:  # noqa: BLE001
            pass
        time.sleep(every_h * 3600)


def main() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    os.chdir(ROOT)
    for k, v in read_env().items():
        os.environ.setdefault(k, v)
    global SERVER
    url = f"http://127.0.0.1:{PORT}/"
    restart = "--restart" in sys.argv
    SPUSTAC[:] = [sys.executable, str(ROOT / "gui.py"), *[a for a in sys.argv[1:] if a != "--restart"]]
    for pokus in range(30 if restart else 1):   # po reštarte môže starý panel ešte chvíľu držať port
        try:
            srv = make_server(PORT)
            break
        except OSError:
            if pokus < (29 if restart else 0):
                time.sleep(1)
                continue
            import webbrowser   # panel už beží (druhý dvojklik): len otvor prehliadač
            webbrowser.open(url)
            return
    SERVER = srv
    spusti_na_pozadi()
    print(f"LaVide ovládací panel beží na {url}")
    print("Toto okno nechaj otvorené (môžeš ho minimalizovať). Zavrieš ho tlačidlom Vypnúť v paneli.")
    if "--bez-prehliadaca" not in sys.argv and not restart:
        import webbrowser
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


APP = r"""<!doctype html><html lang="sk"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>LaVide – ovládací panel</title><style>
:root{--bg:#111;--card:#1c1c1e;--line:#2c2c2e;--fg:#eee;--mut:#999;--ok:#27ae60;--no:#c0392b;--ac:#2980b9}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);font:15px system-ui,sans-serif}
nav{display:flex;flex-wrap:wrap;gap:4px;padding:10px 14px;border-bottom:1px solid var(--line);position:sticky;top:0;background:var(--bg);z-index:5;align-items:center}
nav b{margin-right:12px;font-size:17px}nav button{background:none;border:0;color:var(--mut);font-size:15px;padding:8px 12px;border-radius:8px;cursor:pointer}
nav button.on{background:var(--card);color:var(--fg)}.badge{background:var(--no);color:#fff;border-radius:10px;padding:1px 7px;font-size:12px;margin-left:4px}
main{max-width:1100px;margin:0 auto;padding:18px}section{display:none}section.on{display:block}
.card{background:var(--card);border-radius:12px;padding:16px;margin-bottom:12px}.mut{color:var(--mut);font-size:13px}
.big{font-size:18px;padding:14px 26px;border:0;border-radius:10px;cursor:pointer;background:var(--ac);color:#fff}
.btn{padding:8px 14px;border:0;border-radius:8px;cursor:pointer;background:#333;color:var(--fg);font-size:14px}
.yes{background:var(--ok);color:#fff}.no{background:var(--no);color:#fff}button:disabled{opacity:.4;cursor:default}
input[type=text],textarea,select{background:#000;color:var(--fg);border:1px solid var(--line);border-radius:8px;padding:8px;font:inherit}
textarea{width:100%}.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(250px,1fr));gap:12px}
.vid{background:var(--card);border-radius:12px;padding:10px;border:2px solid transparent}.vid.y{border-color:var(--ok)}.vid.n{border-color:var(--no);opacity:.55}
.vid video{width:100%;aspect-ratio:9/16;background:#000;border-radius:8px;object-fit:cover}
.pop{white-space:pre-wrap;font-size:13px;max-height:120px;overflow:auto;background:#000;padding:8px;border-radius:6px;margin:6px 0}
.row{display:flex;gap:8px;align-items:center;flex-wrap:wrap}.bar{height:10px;background:#333;border-radius:5px;overflow:hidden;margin:10px 0}
.bar i{display:block;height:100%;background:var(--ac);width:0;transition:width .4s}pre{white-space:pre-wrap;font-size:12px;max-height:300px;overflow:auto;background:#000;padding:10px;border-radius:8px}
iframe{width:100%;height:88vh;border:0;border-radius:12px;background:#111}table{width:100%;border-collapse:collapse;font-size:13px}
td,th{padding:6px;border-bottom:1px solid var(--line);text-align:left;vertical-align:top}td input{width:70px}
#job{position:fixed;right:14px;bottom:14px;width:340px;background:var(--card);border:1px solid var(--line);border-radius:12px;padding:12px;display:none;z-index:9}
.ask{border-left:4px solid var(--ac)}.ask.opt{border-left-color:#555}h2{margin:4px 0 12px;font-size:20px}a{color:#5dade2}ul{margin:6px 0;padding-left:20px}
</style>
<nav><b>LaVide</b>
<button data-t="nastavenie">Nastavenie<span id="ns" class="badge" hidden></span></button>
<button data-t="dotazy">Čo potrebujem od teba<span id="nd" class="badge" hidden></span></button>
<button data-t="stav">Stav</button><button data-t="zabery">Zábery</button><button data-t="tyzden">Týždenná dávka</button>
<button data-t="videa">Videá</button><button data-t="mobil">Na mobil</button><button data-t="buffer">Buffer</button>
<button data-t="metriky">Metriky</button><button data-t="model">Model</button><button data-t="audit">Audit<span id="na" class="badge" hidden></span></button><button data-t="automat">Automatika<span id="nau" class="badge" hidden></span></button><button data-t="zamietnute">Zamietnuté</button><button data-t="bezpecnost">Bezpečnosť</button><button data-t="dennik">Denník a postup</button><button onclick="stlmVsetko()" title="Zastaví a stlmí všetky prehrávače v paneli">🔇 Stlmiť</button>
<span style="flex:1"></span><span id="ver" class="mut" style="margin-right:10px;text-align:right"></span><button class="btn" id="off">Vypnúť panel</button></nav>
<main>
<section id="stav"><h2>Stav <span class="mut" id="st-cas" style="font-size:13px"></span></h2>
<div class="card" id="st-ver"></div><div class="card" id="st-beh"></div>
<div class="card" id="st-blok" hidden></div>
<div class="card" id="st-odh"></div>
<div class="grid" style="margin-bottom:12px"><div class="card" id="st-kat"></div><div class="card" id="st-dav"></div></div>
<div class="card" id="st-cis"></div>
<div class="card" id="st-err"></div></section>
<section id="nastavenie"><h2>Prvé nastavenie</h2>
<p class="mut">Len účty a kľúče, raz. Každý kľúč sa po vložení hneď overí. Povinné sú kroky 1 a 2. Potom ide všetko samo: týždenná dávka, zverejňovanie cez Buffer aj metriky zo všetkých TikTok účtov.</p>
<div class="card" id="k-pixabay"><h3>1. Kľúč Pixabay (stock zábery) <span class="st"></span></h3>
<ol><li>Na <a href="https://pixabay.com/accounts/register/" target="_blank">pixabay.com</a> si založ účet (zadarmo) a prihlás sa.</li><li>Otvor <a href="https://pixabay.com/api/docs/" target="_blank">pixabay.com/api/docs</a>, kľúč je hneď v časti <b>Parameters → key</b>. Skopíruj ho sem.</li></ol>
<p class="mut">Pexels momentálne nevydáva nové kľúče, preto je hlavným zdrojom Pixabay. Zábery pribúdajú aj z bezplatných archívov (Wikimedia Commons, len public domain) a z tvojich videí, bez kľúča.</p>
<div class="row"><input type="text" id="v-pixabay" placeholder="kľúč Pixabay" style="flex:1"><button class="btn yes" onclick="setS('pixabay',{hodnota:$('v-pixabay').value})">Uložiť a overiť</button></div><div class="mut ov"></div>
<details style="margin-top:8px"><summary class="mut">Mám aj kľúč Pexels (nepovinné) <span class="st" id="k-pexels-st"></span></summary>
<div class="row" id="k-pexels"><span class="st" hidden></span><input type="text" id="v-pexels" placeholder="kľúč Pexels" style="flex:1"><button class="btn" onclick="setS('pexels',{hodnota:$('v-pexels').value})">Uložiť a overiť</button><div class="mut ov"></div></div></details></div>

<div class="card" id="k-buffer"><h3>2. Buffer (zverejňovanie) <span class="st"></span></h3>
<ol><li>Založ si účet na <a href="https://buffer.com/" target="_blank">buffer.com</a> (plán Free).</li>
<li>Na <a href="https://publish.buffer.com/" target="_blank">publish.buffer.com</a> → <b>Channels / Connect channel</b> → TikTok. Pripoj postupne všetky 3 TikTok účty (pred každým sa na tiktok.com odhlás a prihlás ďalším účtom).</li>
<li>Na <a href="https://publish.buffer.com/settings/api" target="_blank">publish.buffer.com/settings/api</a> vytvor API kľúč a vlož ho sem. Účty sa priradia samé v poradí, v akom sú v Bufferi.</li></ol>
<div class="row"><input type="text" id="v-buffer" placeholder="Buffer API kľúč (prázdne = len znova overiť)" style="flex:1"><button class="btn yes" onclick="setS('buffer',{hodnota:$('v-buffer').value})">Uložiť a overiť</button></div><div class="mut ov"></div><div class="mut" id="bmap"></div></div>

<p class="mut" style="margin:14px 0 6px"><b>Metriky</b> (zhliadnutia, lajky, komentáre, zdieľania) chodia samé z Buffera zo všetkých 3 účtov, netreba nič pripájať. Buffer ich obnovuje 30 dní po zverejnení, model to stačí. Kroky 3 a 4 sú nepovinné: priamo z TikToku, ak by Buffer čísla nedával. Uloženia môžeš kedykoľvek vložiť v karte Metriky (text alebo screenshot z TikTok Studia), nie sú povinné.</p>
<details class="card" id="k-apify"><summary><b>Kľúče: Spotify čísla automaticky (Apify, nepovinné)</b> <span class="st"></span></summary>
<ol><li>Na <a href="https://console.apify.com/sign-up" target="_blank">apify.com</a> si založ účet a v <b>Settings → API &amp; Integrations</b> skopíruj <b>Personal API token</b>. Odporúčam v <b>Billing → Limits</b> dať mesačný limit 1 USD.</li>
<li>Vlož token sem a odkaz na seba na Spotify (profil umelca, prípadne aj odkazy na piesne, oddelené čiarkou). Token sa uloží len do súboru <code>.env</code> na tomto počítači, nikdy do Gitu, a panel ho ukáže iba zamaskovaný.</li></ol>
<p class="mut">Ide o verejné čísla (celkové prehratia, mesační poslucháči). Uloženia a poslucháčov piesne Spotify dáva len v Spotify for Artists exporte.</p>
<div class="row"><input type="password" id="v-apify" placeholder="Apify token" autocomplete="off" style="flex:1"><input type="text" id="v-apify-url" placeholder="odkaz(y) na Spotify" style="flex:1"><button class="btn yes" onclick="setS('apify',{hodnota:$('v-apify').value,odkazy:$('v-apify-url').value})">Uložiť a overiť</button></div>
<div class="row"><span class="mut">Raz týždenne CSV zo Spotify for Artists (Music → Songs, Audience → download):</span><input type="file" id="v-s4a" accept=".csv" multiple><button class="btn" onclick="s4a()">Nahrať CSV</button><span class="mut" id="s4a-ok"></span></div>
<div class="row"><span class="mut" id="apify-info"></span><span style="flex:1"></span><button class="btn" onclick="run('spotify')">Spustiť prvý zber</button></div><div class="mut ov"></div></details>

<details class="card" id="k-tiktok_app"><summary><b>3. TikTok aplikácia (nepovinné)</b> <span class="st"></span></summary>
<ol><li><a href="https://developers.tiktok.com/" target="_blank">developers.tiktok.com</a> → <b>Manage apps → Connect an app</b>. Hore prepni na <b>Sandbox</b>.</li>
<li><b>Products → Add products</b>: <b>Login Kit</b> (platforma Desktop, Redirect URI <code>http://127.0.0.1:3455/callback/</code>). Samostatný produkt Display API už portál nemá.</li>
<li>V časti <b>Scopes</b> skús <b>Add scopes</b> → <code>video.list</code>. Ak ho tam nevidíš, tento krok vynechaj: metriky idú z Buffera.</li>
<li><b>Sandbox settings → Target users</b>: pridaj všetky 3 TikTok účty. Skopíruj <b>Client key</b> a <b>Client secret</b> sem.</li>
<li><span class="mut">Content Posting API (video.upload) treba len na tlačidlo „Do TikTok schránky“, pri Bufferi nie.</span></li></ol>
<div class="row"><input type="text" id="v-ttk" placeholder="Client key"><input type="text" id="v-tts" placeholder="Client secret"><button class="btn" onclick="setS('tiktok_app',{kluc:$('v-ttk').value,tajne:$('v-tts').value})">Uložiť</button></div><div class="mut ov"></div></details>

<details class="card" id="k-tiktok_ucty"><summary><b>4. TikTok účty priamo (nepovinné)</b> <span class="st"></span></summary>
<p class="mut">Len ak máš krok 3 so scope video.list. Klikni pri účte, prihlás sa <b>tým</b> účtom a povoľ prístup. Pred ďalším účtom sa na tiktok.com odhlás.</p>
<div id="ttucty"></div><div class="row"><button class="btn" onclick="setS('tiktok_over',{})">Overiť všetky</button></div><div class="mut ov"></div></details>

<div class="card" id="k-zlozka"><h3>5. Zložka na mobil (nepovinné) <span class="st"></span></h3>
<p class="mut">Záloha, keby Buffer niečo odmietol. Cesta k zložke Google Drive / OneDrive, napr. C:/Users/ty/Google Drive/LaVide.</p>
<div class="row"><input type="text" id="v-zlozka" style="flex:1"><button class="btn" onclick="setS('zlozka',{hodnota:$('v-zlozka').value})">Uložiť</button></div><div class="mut ov"></div></div>

<div class="card" id="k-skuska"><h3>6. Skúšobný beh <span class="st"></span></h3>
<p class="mut">Prejde celý reťazec bez zverejnenia: knižnice, pieseň, zábery, kľúče, Buffer (čo by sa naplánovalo), metriky z každého účtu.</p>
<button class="big" onclick="run('skuska')">Spustiť skúšobný beh</button><div class="mut ov"></div></div></section>

<section id="dotazy"><h2>Čo potrebujem od teba</h2>
<p class="mut">Sem píše model, skripty aj projekt v Claude, keď niečo potrebujú. Nič nie je naliehavé, vráť sa, keď budeš chcieť. Sivé sú nepovinné.</p>
<div id="asks"></div></section>

<section id="zabery"><div class="row" style="margin-bottom:10px"><h2 style="margin:0">Zábery ÁNO / NIE</h2>
<button class="btn" onclick="run('zabery')">Nájsť nové zábery</button>
<button class="btn" onclick="post('/api/otvor',{co:'vlastne'})">Otvoriť zložku s mojimi videami</button>
<button class="btn" onclick="post('/api/otvor',{co:'kapelove'})">Kapelové zábery (zložka)</button>
<button class="btn" onclick="post('/api/otvor',{co:'ambientne'})">Ambientné zábery (zložka)</button></div>
<p class="mut">Platí pre všetky zábery: tvoje z mobilu, stock aj z internetu. „Nájsť nové zábery“ nareže tvoje videá a stiahne nových kandidátov. Šípky: → ÁNO, ← NIE.</p>
<details class="card" id="zmodel" ontoggle="if(this.open)loadZm()"><summary><b>Model záberov: čo sa oplatí sťahovať</b> <span class="mut" id="zmsum"></span></summary>
<p class="mut">Každý klip má skóre z tvojich ÁNO/NIE a z výkonu videí na TikToku, ktoré podobné zábery použili ((zdieľania + uloženia) na 1000 zhliadnutí). Na začiatku rozhodujú tvoje hlasy, s pribúdajúcimi metrikami rastie váha TikToku (najviac 70 %). Hľadania, ktoré dávajú schválené a úspešné zábery, idú dopredu; opakovane zamietané sa zrežú a kandidáti so slabým odhadom sa vôbec nestiahnu.</p>
<div id="zmstah" class="mut"></div><table><tbody id="zmzdr"></tbody></table><table><tbody id="zmdot"></tbody></table></details>
<details class="card" id="zschv" ontoggle="if(this.open)loadSchv()"><summary><b>Schválené zábery (ÁNO)</b> <span class="mut" id="schsum"></span></summary>
<div class="row" style="margin:6px 0"><select id="schz" onchange="loadSchv()"><option value="">všetky zdroje</option><option value="archive">archív</option><option value="stock">stock (Commons, Pixabay ...)</option><option value="vlastne">vlastné</option></select>
<select id="schn" onchange="loadSchv()"><option value="">všetky niky</option></select></div>
<div class="mut" id="schpocty" style="font-size:12px"></div><div id="schlist" style="display:flex;flex-wrap:wrap;gap:10px;margin-top:8px"></div></details>
<iframe id="zf" src="about:blank"></iframe></section>

<section id="tyzden"><h2>Týždenná dávka</h2><div class="card">
<p>Jedno tlačidlo: stiahne čísla, naučí model, vyrobí nové videá. Na mobil idú až po tvojom ÁNO v karte Videá.</p>
<div class="row">Pieseň: <select id="song" onchange="vzStav()"></select>
<button class="big" id="go" onclick="run('tyzden',{piesen:$('song').value})">Vyrobiť týždennú dávku</button></div>
<div class="row" style="margin-top:10px">Skúška: <input id="nvz" type="number" min="1" max="20" value="4" style="width:60px">
<button class="big" id="vz" onclick="run('vzorka',{piesen:$('song').value,pocet:+$('nvz').value||4})">Vyrobiť skúšobné videá</button>
<button class="big" id="vza" onclick="run('vzorka',{piesen:$('song').value,pocet:+$('nvz').value||4,len_archiv:1})" title="Len zábery z Internet Archive, bez Pixabay/Pexels a vlastných; 16:9 s čiernymi pásmi, rýchly strih">Skúšobné videá len z archívu</button>
<button class="big" id="dr" disabled onclick="run('dorenderuj',{piesen:$('song').value})">Dorenderovať zvyšok dávky</button></div>
<p class="mut" id="vzinfo">Skúšobné videá: vyrenderuje sa len zvolený počet z aktuálneho výberu, s rôznymi témami a účtami, rovno na schválenie v karte Videá (bez plánovania a Buffera). Po tvojom ÁNO sa odomkne dorenderovanie zvyšku. „Len z archívu“ = iba zábery z Internet Archive (z jedného filmu podľa témy), 16:9 s čiernymi pásmi hore a dole, rýchly strih na dobe, rovnaký filter; zvyšok dávky sa potom dorenderuje v tom istom režime.</p>
<p class="mut">Trvá to 10–40 minút podľa počítača. Panel môžeš nechať tak, stav vidíš vpravo dole.</p></div></section>

<div id="rv" style="display:none;position:fixed;inset:0;z-index:50;background:#000;color:#fff;flex-direction:column;align-items:center;justify-content:center">
<div id="rvtop" style="position:absolute;top:10px;left:16px;right:16px;display:flex;gap:16px;font-size:18px"><b id="rvcnt"></b><span style="flex:1"></span><span id="rvmsg"></span><button class="btn" onclick="rvClose()">Zavrieť (Esc)</button></div>
<video id="rvv" autoplay loop playsinline style="max-height:78vh;max-width:96vw;aspect-ratio:9/16;background:#111;border-radius:10px"></video>
<div id="rvdiv" style="display:none;position:absolute;inset:0;z-index:5;background:#0b1a2b;flex-direction:column;align-items:center;justify-content:center;text-align:center;gap:10px;padding:20px"></div>
<div id="rvtema" style="margin-top:6px;font-size:15px;opacity:.9;text-align:center;max-width:92vw"></div>
<div id="rvtxt" style="margin-top:8px;font-size:20px;text-align:center;max-width:90vw"></div>
<div id="rvpop" style="margin-top:4px;font-size:13px;opacity:.75;text-align:center;max-width:90vw;max-height:3.6em;overflow:hidden"></div>
<div id="rvchips" style="margin-top:6px;display:flex;flex-wrap:wrap;gap:6px;justify-content:center;max-width:90vw;font-size:13px"></div>
<div style="margin-top:8px;display:flex;gap:12px"><button class="btn no" onclick="rvVote(0)">A NIE</button><button class="btn" onclick="rvUndo()">W späť</button><button class="btn" onclick="rvSkip()">S preskoč</button><button class="btn yes" onclick="rvVote(1)">D ÁNO</button></div>
<div style="margin-top:8px;font-size:13px;opacity:.8;text-align:center;max-width:94vw"><b>D</b> ÁNO · <b>A</b> NIE · <b>S</b> preskočiť · <b>W</b> späť · <b>Q</b> znova · <b>medzerník</b>/<b>E</b> pauza · <b>1–9</b> niky · <b>Z</b>/<b>X</b>/<b>C</b> pomalšie/rýchlejšie/1× · <b>M</b> zvuk · deliaca obrazovka témy: ľubovoľná kláves · šípky → ÁNO, ← NIE · Esc zavrieť</div>
<div id="rvend" style="display:none;font-size:28px;text-align:center">Hotovo. Žiadne ďalšie videá na schválenie.</div></div>
<section id="videa"><div class="row" style="margin-bottom:10px"><h2 style="margin:0">Videá na schválenie</h2>
<span class="mut" id="vsum"></span><span style="flex:1"></span>
<button class="btn" id="rvbtn" onclick="rvOpen()" title="Celá obrazovka, jednou rukou: D ÁNO, A NIE, S preskočiť, W späť, Q znova, medzerník pauza">⚡ Rýchle hlasovanie</button>
<button class="btn" onclick="run('nahrad',{piesen:VS})" title="Za každé video s NIE vyrobí nové (iný záber alebo text). Zamietnutý záber sa už nepoužije.">Doplniť náhrady za NIE</button>
<button class="big" id="pub" onclick="run('zverejni',{piesen:VS})">Pripraviť schválené na mobil</button></div>
<p class="mut" id="vrez"></p><div class="grid" id="vids"></div></section>

<section id="mobil"><div class="row" style="margin-bottom:10px"><h2 style="margin:0">Na mobil</h2><span style="flex:1"></span>
<button class="btn" onclick="post('/api/otvor',{co:'mobil'})">Otvoriť zložku</button></div>
<p class="mut" id="mfold"></p><div id="mitems"></div></section>

<section id="buffer"><div class="row" style="margin-bottom:10px"><h2 style="margin:0">Buffer</h2><span style="flex:1"></span>
<button class="big" id="bfgo" onclick="bfRun()">Doplniť frontu teraz</button></div>
<div class="card" id="bfstav"></div>
<p class="mut">Buffer zverejní videá sám v uvedenom čase, verejne. Zadarmo drží najviac 10 naplánovaných na sieť, preto panel frontu dopĺňa sám pri spustení a každých 6 hodín (alebo denne buffer.bat). TikTok cez Buffer má zvuk „original sound“: zhliadnutia sa nepripočítajú k oficiálnej skladbe LaVide. Ak niečo zlyhá, video aj popisy sú nižšie na ručné nahratie.</p>
<div id="bfitems"></div></section>

<section id="metriky"><h2>Metriky</h2>
<div class="card"><b>Rýchlo:</b> v TikTok Studiu otvor štatistiky videa, označ a skopíruj text (alebo len napíš čísla: zhliadnutia, lajky, komentáre, zdieľania, uloženia sú nepovinné), vyber video a vlož sem.
Ak je TikTok pripojený (Model → Nastavenia), čísla sa stiahnu samy a nemusíš robiť nič.
<div class="row" style="margin-top:8px"><select id="mrow"></select></div>
<textarea id="mpaste" rows="4" placeholder="napr. Zhliadnutia 1,2 tis.  Páči sa mi to 85 ... alebo: 1200 85 4 12 30"></textarea>
<div class="row"><button class="btn" onclick="paste()">Vložiť do riadku</button>
<span class="mut">alebo screenshot:</span><input type="file" id="mshot" accept="image/*" multiple onchange="shots()"><span id="mshotok" class="mut"></span></div>
<p class="mut">Screenshoty sa uložia do projektu a Claude ich pri ďalšej analýze prepíše do čísel.</p></div>
<div class="card"><table><thead><tr><th>Kedy</th><th>Kde</th><th>Video</th><th>Zhliad.</th><th>Lajky</th><th>Koment.</th><th>Zdieľ.</th><th>Ulož. (nepov.)</th><th>Odkaz</th></tr></thead><tbody id="mtab"></tbody></table>
<div class="row" style="margin-top:10px"><button class="big" onclick="saveM()">Uložiť a naučiť model</button><span id="msaved" class="mut"></span></div></div></section>

<section id="model"><h2>Stav modelu</h2><div class="card" id="mvety"></div>
<div class="card"><b>Zábery</b><div id="zstat" class="mut"></div></div>
<div class="card"><b>Nastavenia</b><div class="mut" id="nast"></div>
<div class="row" style="margin-top:8px">Pieseň na týždennú dávku: <select id="wsong"></select><button class="btn" onclick="setW()">Uložiť</button></div>
<div class="row" style="margin-top:8px"><input type="text" id="pix" placeholder="kľúč Pixabay (nepovinné)"><button class="btn" onclick="setPix()">Uložiť</button></div>
<div class="row" style="margin-top:8px"><b>TikTok metriky automaticky</b> <span class="mut">(návod v README: Metriky → TikTok automaticky)</span></div>
<div class="row"><input type="text" id="ttk" placeholder="Client key"><input type="password" id="tts" placeholder="Client secret"><label class="mut"><input type="checkbox" id="ttu"> aj posielanie videí do TikTok schránky</label><button class="btn" onclick="setTT()">Pripojiť TikTok</button></div></div></section>
<section id="audit"><h2>Audit projektu</h2>
<p class="mut">Raz týždenne (pondelok) Claude prejde celý projekt. Návrhy potvrdíš jedným klikom: Použiť zmenu hneď zapne, Zamietnuť ju zahodí. Úlohy, ktoré vieš urobiť len ty, sú v okne „Čo potrebujem od teba“.</p>
<div class="card"><b>Kontrola textov <span id="atxst"></span></b><div class="mut">Počíta sa do stavu auditu. Overuje:</div><table><tbody id="atxpr"></tbody></table><b>Texty, ktoré neprešli</b><table><tbody id="atxkon"></tbody></table></div>
<div class="card"><b>Cieľ na 6 mesiacov</b><table><tbody id="aciel"></tbody></table></div>
<div id="anav"></div>
<div class="card"><div class="row"><b id="adat">Najnovší audit</b><span style="flex:1"></span><button class="btn" onclick="run('git')">Stiahnuť novinky</button></div><div id="atext" class="pop" style="max-height:none;font-size:14px"></div></div>
<details class="card"><summary><b>Rozhodnuté návrhy</b></summary><table><tbody id="aold"></tbody></table></details>
<details class="card"><summary><b>Staršie audity</b></summary><div id="ahist"></div></details></section>
<section id="automat"><h2>Automatika na pozadí</h2>
<p class="mut">Tieto úlohy bežia samé na pozadí, aj keď je panel zavretý. Zameškané sa dobehnú po zapnutí stroja. Každý beh je v Denníku, chyba sa ukáže tu červeno. Týždenná dávka nič nezverejní sama, čaká na tvoje ÁNO v karte Videá.</p>
<div class="card"><div class="row"><b id="austav">Načítavam …</b><span style="flex:1"></span><button class="btn yes" onclick="auto('zapni')">Zapnúť všetko</button><button class="btn no" onclick="auto('vypni')">Vypnúť všetko</button></div><div id="auchyby" class="mut"></div></div>
<div class="card"><b>Schvaľovanie videí</b><div class="row" style="margin-top:6px"><label><input type="radio" name="rez" value="auto" onchange="rezim('auto')"> Predvolene schválené (von ide všetko, čo do okna nezamietneš)</label></div>
<div class="row"><label><input type="radio" name="rez" value="ano" onchange="rezim('ano')"> Čakať na moje ÁNO</label></div><div class="mut" id="rezok"></div></div>
<div class="card" id="vmcard" hidden><div class="row"><b>Virtuálny stroj</b><span style="flex:1"></span><button class="btn no" onclick="vypniVm()">Vypnúť VM</button></div><div class="mut" id="vmsprava">Korektne vypne VM, v ktorej tento panel beží. Kým je vypnutá, nebežia úlohy LaVide. Zapneš ju ikonou LaVide panel na PC.</div></div>
<div class="card" id="aubuf" hidden></div><div id="aulist"></div></section>
<section id="zamietnute"><h2>Zamietnuté zábery a filmy</h2>
<p class="mut">Len prehľad, nič sa nemení samo. Pri každom dôvode vidíš vzorku; klip sa prehrá, keď naň prejdeš myšou (alebo ▶). „Toto bolo dobré“ pustí klip do hlasovania (film sa pri ďalšom sťahovaní spracuje bez filtra obsahu). Keď vrátiš viac ako 30 % z aspoň 5 posúdených, ukážem návrh uvoľniť prah.</p>
<div id="zam"></div></section>
<section id="bezpecnost"><h2>Bezpečnosť obsahu</h2>
<p class="mut">Tvrdý filter: text na obrazovke, popis, hashtagy aj nika musia prejsť týmito pravidlami, inak sa nezverejnia. Popis sa nahradí bezpečným, video s nevhodným textom sa stiahne aj z Buffera a vyrobí sa náhrada. Model sa ho nemá ako naučiť obísť, lebo nevhodné texty sa do výberu vôbec nedostanú. Pravidlá sú v súbore bezpecnost.yaml.</p>
<div class="card"><b>Zakázané témy</b><table><tbody id="bzkat"></tbody></table><div class="mut" id="bznik"></div></div>
<div class="card"><b>Čo filter zamietol</b><table><tbody id="bzlog"></tbody></table></div></section>
<section id="dennik"><h2>Denník a postup</h2><p class="mut">Len na kontrolu. Čo systém robil a zlepšil, nič od teba nečaká.</p>
<div class="card"><b>Zdravie</b><div id="dzdr"></div></div>
<div class="card"><b>Posledných 7 dní</b><div id="dsum"></div></div>
<div class="card"><div class="row"><b>Záznamy</b><select id="dfil" onchange="loadDen()"><option value="">všetko</option><option value="chyba">len chyby</option>
<option value="davka">dávky</option><option value="zverejnenie">na mobil</option><option value="metriky">metriky</option><option value="model">model</option>
<option value="zabery">zábery</option><option value="nastavenie">nastavenia</option><option value="projekt">projekt</option></select></div>
<table><tbody id="dtab"></tbody></table></div>
<div class="card"><b>Zmeny v projekte</b> <span class="mut">(aj tie, čo urobil Claude v projekte)</span><table><tbody id="dgit"></tbody></table></div></section>
</main>
<div id="job"><b id="jn"></b><div id="jk" class="mut"></div><div class="bar"><i id="jb"></i></div><div id="jm"></div>
<details><summary class="mut">podrobnosti</summary><pre id="jl"></pre></details><button class="btn" onclick="$('job').style.display='none'">Skryť</button></div>
<script>
const $=id=>document.getElementById(id);let VS='',lastJob=0,curTab='dotazy',MROWS=[];
async function get(u){const r=await fetch(u);return r.json()}
async function post(u,b){const r=await fetch(u,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(b||{})});return r.json()}
function esc(s){return (s??'').toString().replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]))}
document.querySelectorAll('nav button[data-t]').forEach(b=>b.onclick=()=>tab(b.dataset.t));
function tab(t){curTab=t;document.querySelectorAll('section:not(#'+t+') video').forEach(v=>v.pause());document.querySelectorAll('nav button[data-t]').forEach(b=>b.classList.toggle('on',b.dataset.t===t));
 document.querySelectorAll('section').forEach(s=>s.classList.toggle('on',s.id===t));
 if(t==='zabery'){if($('zf').src.endsWith('blank'))$('zf').src='/zabery';else{const w=$('zf').contentWindow;const d=w&&w.document.getElementById('done');if(d&&d.style.display==='block'&&w.load)w.load()}}if(t==='zabery')$('zf').contentWindow.focus();
 ({stav:loadStav,nastavenie:loadSet,dotazy:loadAsks,videa:loadVids,mobil:loadMob,buffer:loadBuf,metriky:loadMet,model:loadOv,tyzden:loadOv,dennik:loadDen,audit:loadAud,automat:loadAuto,bezpecnost:loadBz,zamietnute:loadZam})[t]?.()}
$('off').onclick=async()=>{if(!confirm('Vypnúť panel?'))return;await post('/api/vypni');document.body.innerHTML='<p style="padding:40px">Panel je vypnutý. Znova ho spustíš dvojklikom na gui.bat.</p>'};
let PORADIE=[];async function fr(b){const r=await fetch('/api/fronta',{method:'POST',headers:{'Content-Type':'application/json','X-LaVide':'1'},body:JSON.stringify(b)});let j=await r.json();if(j.sila&&confirm(j.sprava))j=await (await fetch('/api/fronta',{method:'POST',headers:{'Content-Type':'application/json','X-LaVide':'1'},body:JSON.stringify(Object.assign({sila:true},b))})).json();else if(j.sprava&&!j.ok&&!j.sila)alert(j.sprava);loadStav();poll()}
async function frPor(i,d){const j=await get('/api/stav');const p=j.priority.poradie.map(x=>x.id);const k=i+d;if(k<0||k>=p.length)return;[p[i],p[k]]=[p[k],p[i]];await fr({akcia:'poradie',poradie:p})}
async function run(a,extra){const j=await post('/api/spusti',Object.assign({akcia:a},extra||{}));if(!j.ok||(j.sprava||'').startsWith('Zaradené'))alert(j.sprava);poll()}
async function poll(){const j=await get('/api/uloha');if(!j.id)return;$('job').style.display='block';$('jn').textContent=j.nazov+(j.bezi?' …':'');
 $('jk').textContent=(j.krok||'')+((j.fronta||[]).length?' · vo fronte: '+j.fronta.map(f=>f.poradie+'. '+f.nazov).join(', '):'');$('jm').textContent=j.sprava||'';$('jm').style.color=j.vysledok==='chyba'?'#e74c3c':'#2ecc71';
 $('jb').style.width=j.bezi?(j.pokrok?(100*j.pokrok[0]/j.pokrok[1])+'%':'15%'):'100%';$('jl').textContent=(j.riadky||[]).join('\n');
 document.querySelectorAll('.big').forEach(b=>{b.disabled=false;b.title=j.bezi?`Teraz beží: ${j.nazov}. Ďalšia úloha sa zaradí do fronty.`:'';
  let h=b.nextElementSibling&&b.nextElementSibling.classList.contains('beh')?b.nextElementSibling:null;
  if(j.bezi){if(!h){h=document.createElement('div');h.className='mut beh';b.after(h)}h.textContent=`Teraz beží „${j.nazov}“ (priebeh vpravo dole). Ak klikneš, úloha sa zaradí do fronty.`}else if(h)h.remove()});
 if(j.bezi)setTimeout(poll,1500);else if(lastJob!==j.id){lastJob=j.id;tab(curTab);refreshBadge()}}
async function loadOv(){const o=await get('/api/prehlad');
 $('mvety').innerHTML=o.model.vety.map(v=>'<p>'+esc(v)+'</p>').join('');
 const z=o.zabery;$('zstat').textContent=`${z.spolu} záberov v katalógu: ${z.ano} schválených, ${z.nie} zamietnutých, ${z.zostava} čaká na hlas, ${z.vlastne} tvojich.`+(o.cerstve&&Object.keys(o.cerstve).length?' Čerstvé zábery na účet (ešte nepoužité): '+Object.entries(o.cerstve).map(([k,v])=>k+' '+v).join(', ')+'.':'');
 const opts=o.piesne.map(s=>`<option value="${esc(s.id)}" ${s.id===o.tyzdenna?'selected':''}>${esc(s.nazov)}${s.audio?'':' (chýba nahrávka)'}</option>`).join('');
 $('song').innerHTML=opts;$('wsong').innerHTML=opts;
 $('nast').innerHTML=`Kľúč Pixabay: ${o.nastavenia.pixabay?'✓':'chýba'} · Pexels (voliteľný): ${o.nastavenia.pexels?'✓':'nie'} · TikTok metriky: ${o.nastavenia.tiktok?'✓ automaticky':'ručne'}<br>Zložka na mobil: ${esc(o.nastavenia.zlozka)}<br>Synchronizácia s projektom: ${o.git?'zapnutá':'vypnutá (nevadí)'}`;
 badge(o.dotazy);vzStav()}
async function vzStav(){const j=await get('/api/vzorka?piesen='+encodeURIComponent($('song').value||''));$('dr').disabled=!j.moze;
 $('dr').title=j.moze?'':(j.zostava?'Najprv schváli aspoň jednu skúšobnú vzorku (ÁNO) v karte Videá.':'Nie je čo dorenderovať.');
 $('vzinfo').textContent=j.batch&&j.zostava?`Dávka ${j.batch}: ${j.vzoriek} skúšobných videí, ${j.schvalene} schválených (ÁNO), zvyšok ${j.zostava} videí čaká. `+(j.moze?'Zvyšok môžeš dorenderovať.':'Zvyšok sa odomkne po prvom ÁNO v karte Videá.'):'Skúšobné videá: vyrenderuje sa len zvolený počet z aktuálneho výberu, s rôznymi témami a účtami, rovno na schválenie v karte Videá (bez plánovania a Buffera). Po tvojom ÁNO sa odomkne dorenderovanie zvyšku.'}
function badge(n){$('nd').hidden=!n;$('nd').textContent=n}
async function refreshBadge(){const j=await get('/api/dotazy');badge(j.dotazy.length)}
async function setW(){await post('/api/dotaz',{id:'_tyzdenna',odpoved:$('wsong').value});loadOv()}
async function setTT(){const j=await post('/api/tiktok',{kluc:$('ttk').value,tajne:$('tts').value,nahravanie:$('ttu').checked});$('ttk').value='';$('tts').value='';if(!j.ok)alert(j.sprava);poll();loadOv()}
async function setPix(){/* Pixabay: rovnaký mechanizmus ako Pexels */await post('/api/dotaz',{id:'_pixabay',odpoved:$('pix').value});$('pix').value='';loadOv()}
async function loadAsks(){const j=await get('/api/dotazy');badge(j.dotazy.length);
 if(!j.dotazy.length){$('asks').innerHTML='<div class="card">Nič nepotrebujem. Všetko beží. 🙂</div>';return}
 $('asks').innerHTML=j.dotazy.map((d,i)=>{let a='';
  if(d.typ==='text')a=`<div class="row"><input type="text" id="a${i}" style="flex:1"><button class="btn yes" onclick="ans(${i})">Uložiť</button></div>`;
  else if(d.typ==='ano_nie')a=`<div class="row"><button class="btn yes" onclick="ans(${i},'ÁNO')">ÁNO</button><button class="btn no" onclick="ans(${i},'NIE')">NIE</button></div>`;
  else if(d.typ==='subor')a=`<div class="row">${d.ciel==='vlastne'&&!d.kat?'<select id="n'+i+'"><option value="">nika: neviem</option>'+NIKY.map(n=>'<option>'+n+'</option>').join('')+'</select>':''}<input type="file" id="a${i}" ${d.ciel==='vlastne'?'multiple':''} accept="${esc(d.prijima||'')}"><button class="btn yes" onclick="up(${i})">Nahrať</button><span id="u${i}" class="mut"></span></div>`;
  else if(d.typ==='akcia')a=d.akcia?`<button class="btn yes" onclick="run('${d.akcia}')">Urobiť</button>`:`<p class="mut">${esc(d.navod)}</p>`;
  else if(d.typ==='karta')a=`<button class="btn yes" onclick="tab('${d.karta}')">Otvoriť</button>`;
  const z=d.id.startsWith('_')?'':`<button class="btn" style="float:right" onclick="ans(${i},'',true)">Nechcem odpovedať</button>`;
  return `<div class="card ask ${d.nepovinne?'opt':''}">${z}<b>${esc(d.otazka)}</b><p class="mut">${esc(d.preco)}${d.zdroj?' · od: '+esc(d.zdroj):''}</p>${a}</div>`}).join('');window.ASKS=j.dotazy}
const NIKY=['introvert','rano_po','piatok_vecer','situationship','red_flags','zly_den','skuskove','silvester','muzikanti','sk_cz_hudba'];
async function ans(i,val,zrus){const d=ASKS[i];const v=val!==undefined?val:$('a'+i).value;
 const j=await post('/api/dotaz',{id:d.ciel==='folder'?'_zlozka':d.id,odpoved:v,zrus:!!zrus});if(j.chyba)alert(j.chyba);loadAsks()}
async function upload(file,params){const u='/api/nahraj?'+new URLSearchParams(Object.assign({nazov:file.name},params));
 const r=await fetch(u,{method:'POST',body:file});return r.json()}
async function up(i){const d=ASKS[i];const files=[...$('a'+i).files];if(!files.length)return;
 for(const [k,f] of files.entries()){$('u'+i).textContent=`nahrávam ${k+1}/${files.length} …`;
  const p=d.ciel==='audio'?{ciel:'audio',piesen:d.piesen}:d.ciel==='vlastne'?{ciel:'vlastne',nika:d.kat?'':$('n'+i).value,kat:d.kat||''}:{ciel:'dotaz',id:d.id};
  const j=await upload(f,p);if(j.chyba){alert(j.chyba);return}}
 $('u'+i).textContent='hotovo';if(d.ciel==='vlastne'&&confirm('Nahraté. Narezať ich hneď na klipy na hlasovanie?'))run('zabery');setTimeout(loadAsks,800)}
async function loadVids(){const j=await get('/api/videa');VS=j.piesen;const v=j.videa;
 const y=v.filter(x=>x.hlas===1&&!x.naplanovane).length,c=v.filter(x=>x.hlas==null&&!x.naplanovane).length;
 $('vsum').textContent=v.length?`${v.length} videí · ${y} schválených · ${c} `+(j.rezim==='auto'?'pôjde von samo':'čaká'):'';
 $('vrez').textContent=j.rezim==='auto'?`Predvolene schválené: video bez hlasu ide von samo ${j.okno_h} h po výrobe (automatika ho zaradí do Buffera). NIE ho kedykoľvek pred zverejnením stiahne, aj z Buffera, a vyrobí náhradu s iným záberom alebo textom. Režim zmeníš v karte Automatika.`:'Čaká sa na tvoje ÁNO: von ide len to, čo schváliš. NIE = nikdy sa nezverejní a hneď sa vyrobí náhrada. Režim zmeníš v karte Automatika.';$('pub').disabled=!y;$('pub').textContent=`Pripraviť schválené na mobil (${y})`;
 if(!v.length){$('vids').innerHTML='<div class="card">Zatiaľ tu nie sú žiadne videá. Vyrob ich v karte Týždenná dávka.</div>';return}
 let lt=null;$('vids').innerHTML=v.map(x=>{const hd=x.tema!==lt?`<h3 style="grid-column:1/-1;width:100%;margin:14px 0 4px;border-top:2px solid var(--ac);padding-top:8px">Nová téma ${x.tema_poradie}/${x.tem_spolu}: ${esc(x.tema)} · ${x.tema_n} videí</h3>`:'';lt=x.tema;return hd+`<div class="vid ${x.hlas===1?'y':x.hlas===0?'n':''}">${x.subor?`<video src="${esc(x.subor)}" controls preload="metadata" playsinline></video>`:'<p class="mut">video chýba</p>'}
  <div class="mut"><b>${esc(x.tema)}</b> · ${esc(x.hook)} · ${esc(x.styl)} ${x.naplanovane?' · už v pláne':x.hlas==null&&x.ide_od?' · ide von od '+esc(x.ide_od.replace('T',' ')):''}</div><div><b>${esc(x.text)}</b></div><div class="pop">${esc(x.popis)}</div>
  <div class="row"><button class="btn no" onclick="sch('${esc(x.video_id)}',0)">✗ NIE</button><button class="btn yes" onclick="sch('${esc(x.video_id)}',1)">✓ ÁNO</button>${x.hlas!=null?`<button class="btn" onclick="sch('${esc(x.video_id)}',null)">↶</button>`:''}</div></div>`}).join('')}
async function sch(id,h){const j=await post('/api/schval',{piesen:VS,video_id:id,hlas:h});loadVids();refreshBadge();if(j.nahrada)poll()}
let RV={q:[],i:0,done:[],pend:null,lock:0,open:false};
async function rvOpen(){const j=await get('/api/videa');VS=j.piesen;
 RV={q:j.videa.filter(x=>x.hlas==null&&!x.naplanovane&&x.subor),i:0,done:[],pend:null,lock:0,open:true,t0:Date.now(),n:0,sel:new Set()};
 $('rv').style.display='flex';rvShow();window.focus();clearInterval(RV.iv);RV.iv=setInterval(rvRate,5000)}
function rvRate(){const m=(Date.now()-RV.t0)/60000;return RV.n?` · ${RV.n} hlasov · ${(RV.n/Math.max(m,.2)).toFixed(0)}/min`:''}
function rvChips(){const x=RV.q[RV.i];RV.sel=new Set(x&&x.niky_hlas||[]);rvPaintChips()}
function rvPaintChips(){$('rvchips').innerHTML=NIKY.map((n,i)=>`<span style="padding:4px 9px;border-radius:12px;background:${RV.sel.has(n)?'#2980b9':'#333'}">${i<9?(i+1)+' ':''}${esc(n)}</span>`).join('')}
function rvTag(i){const x=RV.q[RV.i];if(!x||i>=NIKY.length)return;const n=NIKY[i];RV.sel.has(n)?RV.sel.delete(n):RV.sel.add(n);x.niky_hlas=[...RV.sel];rvPaintChips()}
function rvDiv(x){const d=$('rvdiv'),same=RV.q.filter(y=>y.tema===x.tema);const hs=[...new Set(same.map(y=>y.hook+(y.hook_text?' – '+y.hook_text.split('/')[0].trim():'')))].slice(0,6);
 d.innerHTML=`<div style="opacity:.7;font-size:18px">Nová téma ${x.tema_poradie} z ${x.tem_spolu}</div><div style="font-size:44px;font-weight:700">${esc(x.tema)}</div><div style="font-size:22px">${same.length} videí na schválenie (v téme celkom ${x.tema_n})</div><div style="font-size:15px;opacity:.8;max-width:80vw">Hooky: ${hs.map(esc).join(' · ')}</div><div style="margin-top:14px;opacity:.7">Skontroluj, či skript, tón a estetika sedia téme. Pokračuj ľubovoľnou klávesou (W = späť).</div>`;d.style.display='flex'}
function rvShow(){const x=RV.q[RV.i],v=$('rvv');$('rvcnt').textContent=`Zostáva ${RV.q.length-RV.i}${rvRate()}`;rvChips();
 const pr=RV.q[RV.i-1];RV.div=!!(x&&(!pr||pr.tema!==x.tema)&&RV.dv!==RV.i);if(RV.div){RV.dv=RV.i;rvDiv(x);v.pause()}else $('rvdiv').style.display='none';
 $('rvtema').innerHTML=x?`<b>Téma: ${esc(x.tema)}</b> (${x.tema_i}/${x.tema_n}) · ${esc(x.hook)} · ${esc(x.pesnicka)}${x.format?' · '+esc(x.format):''}${x.styl?' · '+esc(x.styl):''}<br><span style="opacity:.75">${esc((x.hook_text||'').replace(/\n/g,' / '))}</span>`:'';$('rvpop').textContent=x?x.popis:'';
 $('rvend').style.display=x?'none':'block';v.style.display=x?'':'none';$('rvtxt').textContent=x?x.text:'';
 if(x){v.src=x.subor;v.muted=!!RV.muted;v.playbackRate=RVSP[RV.sp||0];if(!RV.div)v.play().catch(()=>{})}else v.removeAttribute('src')}
const RVSP=[1,1.5,2,3,4];
function rvSpeed(d){RV.sp=d===0?0:Math.max(0,Math.min(RVSP.length-1,(RV.sp||0)+d));$('rvv').playbackRate=RVSP[RV.sp];rvMsg('Rýchlosť '+RVSP[RV.sp]+'×')}
function rvMsg(t){$('rvmsg').textContent=t}
async function rvSend(id,h,niky){const j=await post('/api/schval',{piesen:VS,video_id:id,hlas:h,niky});if(j.nahrada)poll();refreshBadge()}
function rvFlush(){if(RV.pend){clearTimeout(RV.pend.t);const p=RV.pend;RV.pend=null;rvSend(p.id,p.h,p.niky)}}
function rvVote(h){const x=RV.q[RV.i];if(!x||Date.now()<RV.lock)return;RV.lock=Date.now()+300;rvFlush();
 RV.done.push({id:x.video_id,h,sent:h===1});RV.i++;RV.n++;
 if(h===1){rvSend(x.video_id,1,x.niky_hlas);rvMsg('ÁNO ✓ (Z = späť)')}
 else{const p={id:x.video_id,h:0,niky:x.niky_hlas};p.t=setTimeout(()=>{if(RV.pend===p){RV.pend=null;RV.done.forEach(d=>{if(d.id===p.id)d.sent=true});rvSend(p.id,0,p.niky)}},2500);RV.pend=p;rvMsg('NIE ✗ (Z do 2,5 s = späť)')}
 rvShow()}
function rvSkip(){if(!RV.q[RV.i]||Date.now()<RV.lock)return;RV.lock=Date.now()+300;RV.done.push({id:RV.q[RV.i].video_id,h:undefined});RV.i++;rvMsg('Preskočené');rvShow()}
function rvUndo(){const d=RV.done.pop();if(!d)return;RV.i--;if(d.h!==undefined)RV.n=Math.max(0,RV.n-1);
 if(d.h===undefined){}
 else if(RV.pend&&RV.pend.id===d.id){clearTimeout(RV.pend.t);RV.pend=null}
 else rvSend(d.id,null);
 rvMsg('Vrátené');rvShow()}
function rvClose(){rvFlush();RV.open=false;clearInterval(RV.iv);$('rv').style.display='none';const rv=$('rvv');rv.pause();rv.removeAttribute('src');rv.load();loadVids()}
addEventListener('keydown',e=>{if(!RV.open)return;const t=e.target&&e.target.tagName;
 if(/INPUT|TEXTAREA|SELECT/.test(t)||e.ctrlKey||e.metaKey||e.altKey)return;
 if(RV.div&&e.key!=='Escape'&&(e.key.length===1||/^(Arrow|Enter)/.test(e.key))){e.preventDefault();if(e.repeat)return;RV.div=false;$('rvdiv').style.display='none';if(e.key.toLowerCase()==='w'){rvUndo();return}$('rvv').play().catch(()=>{});return}
 const k=e.key,pa=()=>{const v=$('rvv');v.paused?v.play():v.pause()},m={ArrowRight:()=>rvVote(1),d:()=>rvVote(1),y:()=>rvVote(1),ArrowLeft:()=>rvVote(0),a:()=>rvVote(0),n:()=>rvVote(0),w:rvUndo,z:()=>rvSpeed(-1),x:()=>rvSpeed(1),c:()=>rvSpeed(0),s:rvSkip,q:()=>{const v=$('rvv');v.currentTime=0;v.play()},e:pa,' ':pa,m:()=>{RV.muted=!RV.muted;$('rvv').muted=RV.muted;rvMsg(RV.muted?'Zvuk vypnutý':'Zvuk zapnutý')},Escape:rvClose}[k.length===1?k.toLowerCase():k]||(/^[1-9]$/.test(k)?()=>rvTag(+k-1):null);
 if(!m)return;e.preventDefault();if(!e.repeat)m()});
async function loadMob(){const j=await get('/api/mobil');
 $('mfold').innerHTML=`Zložka: ${esc(j.zlozka)}`+(j.predvolena?' · <b>Tip:</b> nastav zložku Google Drive/OneDrive v okne „Čo potrebujem od teba“, potom máš videá rovno v mobile.':'');
 if(!j.polozky.length){$('mitems').innerHTML='<div class="card">Nič na zverejnenie. Schváľ videá v karte Videá a klikni „Pripraviť na mobil“.</div>';return}
 let last='';$('mitems').innerHTML=j.polozky.map((x,i)=>{const h=x.den!==last?`<h3>${new Date(x.den).toLocaleDateString('sk',{weekday:'long',day:'numeric',month:'numeric'})}</h3>`:'';last=x.den;
  const t=Object.entries(x.texty).map(([k,v],m)=>`<div class="mut">${esc(k)} <button class="btn" onclick="cp(this,${i},${m})">Kopírovať</button></div><div class="pop">${esc(v)}</div>`).join('');
  return h+`<div class="card row" style="align-items:flex-start;${x.hotovo?'opacity:.5':''}"><video src="${esc(x.subor)}" controls preload="metadata" style="width:150px;aspect-ratio:9/16;background:#000;border-radius:8px"></video>
  <div style="flex:1"><b>${esc(x.cas)}</b> <label><input type="checkbox" ${x.hotovo?'checked':''} onchange="post('/api/mobil/hotovo',{kluc:'${esc(x.kluc)}',hotovo:this.checked}).then(loadMob)"> zverejnené</label>${x.v_bufferi.length?` <span class="mut">v Bufferi: ${x.v_bufferi.map(p=>PLN[p]).join(', ')} ✓ (zverejní sa samo)</span>`:''}${j.schranka?(x.v_schranke?' <span class="mut">v TikTok schránke ✓</span>':` <button class="btn" onclick="inbox(${i})">Do TikTok schránky</button>`):''}${t}</div></div>`}).join('');window.MOB=j.polozky}
const PLN={tiktok:'TikTok',instagram:'Instagram',youtube:'YouTube'};
async function loadBuf(){const j=await get('/api/mobil');const b=j.buffer;
 $('bfstav').innerHTML=!b.zapnuty?'Buffer je vypnutý (config.yaml → publish.buffer.enabled).':!b.kluc?'Chýba kľúč Buffer API: vlož ho v okne „Čo potrebujem od teba“.':
  'Vo fronte: '+b.ucty.map(u=>`${esc(u.nazov===u.siet?PLN[u.siet]:u.nazov+' ('+PLN[u.siet]+')')} <b>${b.fronta[u.nazov]||0}</b>/${b.limit}`).join(' · ')+(b.posledne?` · naposledy doplnené ${esc(b.posledne)}`:'');
 $('bfgo').disabled=!(b.zapnuty&&b.kluc);
 const it=j.polozky.filter(x=>!x.hotovo);
 if(!it.length){$('bfitems').innerHTML='<div class="card">Nič nečaká. Schváľ videá v karte Videá a klikni „Pripraviť schválené“.</div>';return}
 $('bfitems').innerHTML=it.map(x=>{const i=j.polozky.indexOf(x);
  const st=b.platformy.map(p=>x.v_bufferi.includes(p)?`<span style="color:var(--ok)">${PLN[p]} ✓</span>`:`<span class="mut">${PLN[p]} čaká</span>`).join(' · ');
  const t=Object.entries(x.texty).map(([k,v],m)=>`<div class="mut">${esc(k)} <button class="btn" onclick="cp(this,${i},${m})">Kopírovať</button></div><div class="pop">${esc(v)}</div>`).join('');
  return `<div class="card row" style="align-items:flex-start"><video src="${esc(x.subor)}" controls preload="metadata" style="width:150px;aspect-ratio:9/16;background:#000;border-radius:8px"></video>
  <div style="flex:1"><b>${esc(x.den)} ${esc(x.cas)}</b> · ${st}${t}</div></div>`}).join('');window.MOB=j.polozky}
async function bfRun(){const j=await post('/api/buffer');if(!j.ok)alert(j.sprava);else poll()}
async function loadSet(){const j=await get('/api/nastavenie');
 j.kroky.forEach(k=>{const c=$('k-'+k.id);if(!c)return;c.querySelector('.st').innerHTML=k.hotovo?'<span style="color:var(--ok)">✓</span>':(k.nepovinne?'<span class="mut">nepovinné</span>':k.id==='skuska'?'<span style="color:var(--ac)">ešte nespustený, klikni na modré tlačidlo nižšie</span>':'<span style="color:var(--ac)">treba spraviť</span>');
  if(k.overenie)c.querySelector('.ov').innerHTML=`<span style="color:${k.overenie.ok?'var(--ok)':'#e74c3c'}">${esc(k.overenie.text)}</span>`;
  if(k.id==='apify')$('apify-info').textContent=k.kluc?`Token uložený (${k.maska}). Odkazy: ${k.odkazy||'zatiaľ žiadne'}`:'';
  if(k.id==='zlozka'&&!$('v-zlozka').value)$('v-zlozka').placeholder=k.zlozka;
  if(k.id==='tiktok_ucty')$('ttucty').innerHTML=k.ucty.map(u=>`<div class="row"><b style="min-width:110px">${esc(u.ucet)}</b>${u.pripojeny?'<span style="color:var(--ok)">pripojený ✓</span>':'<span class="mut">nepripojený</span>'}
   <button class="btn" onclick="ttAcc('${esc(u.ucet)}')">${u.pripojeny?'Pripojiť znova':'Pripojiť'}</button>${u.overenie?` <span class="mut">${esc(u.overenie.text)}</span>`:''}</div>`).join('')||'<p class="mut">V config.yaml nie sú TikTok účty (publish.buffer.ucty).</p>';});
 $('ns').hidden=!j.zostava.length;$('ns').textContent=j.zostava.length}
async function setS(k,b){const c=$('k-'+(k==='tiktok_over'?'tiktok_ucty':k));c.querySelector('.ov').textContent='overujem …';
 const j=await post('/api/nastavenie',Object.assign({krok:k},b));c.querySelectorAll('input').forEach(i=>i.value='');
 c.querySelector('.ov').innerHTML=`<span style="color:${j.ok?'var(--ok)':'#e74c3c'}">${esc(j.text||j.chyba)}</span>`;setTimeout(loadSet,300);refreshBadge()}
async function s4a(){const fs=[...$('v-s4a').files];let n=0,z=0;for(const f of fs){const j=await upload(f,{ciel:'spotify_csv'});if(j.chyba){$('s4a-ok').textContent=j.chyba;return}n++;z+=Math.max(j.zmeny||0,0)}
 $('s4a-ok').textContent=n?`${n} uložené ✓, do tabuľky pribudlo ${z} hodnôt`:'vyber súbor';$('v-s4a').value=''}
async function ttAcc(u){const j=await post('/api/nastavenie/tiktok',{ucet:u});if(!j.ok)alert(j.sprava);poll()}
async function inbox(i){const j=await post('/api/tiktok/schranka',{kluc:MOB[i].kluc});if(!j.ok)alert(j.sprava);else poll()}
function cp(b,i,m){navigator.clipboard.writeText(Object.values(MOB[i].texty)[m]);b.textContent='Skopírované ✓'}
async function loadMet(){const j=await get('/api/metriky');MROWS=j.riadky;
 $('mrow').innerHTML=MROWS.map((r,i)=>`<option value="${i}">${esc(r.planovane)} · ${esc(r.platforma)} · ${esc((r.text_na_obrazovke||'').slice(0,40))}</option>`).join('')||'<option>zatiaľ nie sú zverejnené videá</option>';
 $('mtab').innerHTML=MROWS.map((r,i)=>`<tr><td>${esc(r.planovane)}</td><td>${esc(r.platforma)}</td><td>${esc((r.text_na_obrazovke||'').slice(0,40))}</td>`+
  ['views','likes','comments','shares','saves'].map(k=>`<td><input type="text" data-i="${i}" data-k="${k}" value="${esc(r[k])}"></td>`).join('')+
  `<td><input type="text" data-i="${i}" data-k="url" value="${esc(r.url)}" style="width:120px" placeholder="nepovinné"></td></tr>`).join('')}
async function paste(){const i=+$('mrow').value;if(isNaN(i))return;const v=await post('/api/rozober',{text:$('mpaste').value});
 if(!Object.keys(v).length){alert('V texte som nenašiel čísla.');return}
 for(const [k,x] of Object.entries(v)){const e=document.querySelector(`#mtab input[data-i="${i}"][data-k="${k}"]`);if(e)e.value=x}$('mpaste').value='';$('msaved').textContent='Vložené, nezabudni Uložiť.'}
async function shots(){const files=[...$('mshot').files];const r=MROWS[+$('mrow').value]||{};
 for(const f of files){const j=await upload(f,{ciel:'screenshot',video_id:r.video_id||''});if(j.chyba){alert(j.chyba);return}}$('mshotok').textContent=`${files.length} uložené ✓`}
async function saveM(){const rows=MROWS.map(r=>({platforma:r.platforma,video_id:r.video_id}));
 document.querySelectorAll('#mtab input').forEach(e=>rows[+e.dataset.i][e.dataset.k]=e.value);
 const j=await post('/api/metriky',{riadky:rows,spracuj:true});$('msaved').textContent=j.spustene?'Uložené, model sa učí (vpravo dole).':'Uložené. Model sa naučí, keď dobehne aktuálna úloha.';poll()}
async function audBadge(){const j=await get('/api/audit');const b=$('na');b.hidden=!j.odznak;b.textContent=j.odznak;return j}
async function loadAud(){const j=await audBadge();
 const t=j.texty;$('atxst').textContent=t.ok?'✅ všetko prešlo':'⚠ neprešlo '+t.nepresli.length;
 $('atxpr').innerHTML=t.pravidla.map(p=>`<tr><td>${p.pocet?'❌':'✅'}</td><td>${esc(p.popis)}</td><td class="mut">${p.pocet?p.pocet+'×':'v poriadku'}</td></tr>`).join('');
 $('atxkon').innerHTML=t.nepresli.map(x=>`<tr><td>${esc(x.kde)} <span class="mut">${esc(x.id)}</span></td><td>${esc(x.text)}</td><td>${x.dovody.map(esc).join('; ')}</td></tr>`).join('')||'<tr><td>✅ Všetky texty prešli.</td></tr>';
 $('aciel').innerHTML='<tr><th>metrika</th><th>teraz</th><th>cieľ</th><th>do</th><th></th></tr>'+j.ciel.map(c=>`<tr><td>${esc(c.metrika)}</td><td>${esc(c.teraz||'–')}</td><td><b>${esc(c.ciel)}</b></td><td>${esc(c.termin)}</td><td class="mut">${esc(c.poznamka)}</td></tr>`).join('');
 const nv=j.navrhy.filter(n=>n.stav==='navrh');
 $('anav').innerHTML=nv.length?nv.map(n=>`<div class="card ask"><b>${esc(n.nazov)}</b><p>${esc(n.preco)}</p><p class="mut">Čo sa stane: ${esc(n.dosledok)}</p>
  <div class="row"><button class="btn yes" onclick="audR('${esc(n.id)}',true)">Použiť zmenu</button><button class="btn no" onclick="audR('${esc(n.id)}',false)">Zamietnuť</button></div></div>`).join(''):'<div class="card">Žiadne nové návrhy. 🙂</div>';
 $('aold').innerHTML=j.navrhy.filter(n=>n.stav!=='navrh').reverse().map(n=>`<tr><td>${n.stav==='prijate'?'✅':'✖️'}</td><td>${esc(n.nazov)}</td><td class="mut">${esc(n.vybavene.replace('T',' '))}</td></tr>`).join('')||'<tr><td class="mut">Zatiaľ nič.</td></tr>';
 const a=j.audity[0];$('adat').textContent=a?'Audit '+a.datum:'Zatiaľ žiadny audit';$('atext').textContent=a?a.text:'';
 $('ahist').innerHTML=j.audity.slice(1).map(x=>`<details><summary>${esc(x.datum)}</summary><div class="pop" style="max-height:none">${esc(x.text)}</div></details>`).join('')||'<p class="mut">Zatiaľ žiadne.</p>';
 if(a&&j.novy_audit){await post('/api/audit/videne',{datum:a.datum});audBadge()}}
function auRow(u){const st=u.vysledok==='chyba'?'❌':u.vysledok==='ok'?'✅':'·';
 return `<div class="card${u.vysledok==='chyba'?' ask':''}"><div class="row"><b>${esc(u.nazov)}</b><span class="mut">${esc(u.kedy)}</span><span style="flex:1"></span>
 ${u.bez_casovaca?'':`<button class="btn ${u.zapnuta?'no':'yes'}" onclick="auto('${u.zapnuta?'vypni':'zapni'}','${u.id}')">${u.zapnuta?'Vypnúť':'Zapnúť'}</button>`}<button class="btn" onclick="auto('spusti','${u.id}')">Spustiť teraz</button></div>
 <p class="mut">${esc(u.popis)}</p>${u.chyba_casovaca?`<p style="color:#e74c3c">${esc(u.chyba_casovaca)}</p>`:''}<p>${u.bez_casovaca?'Beží samo: '+esc(u.kedy):u.zapnuta?'Zapnutá'+(u.dalsi?', ďalší beh '+esc(u.dalsi.replace('T',' ')):''):'Vypnutá'} · posledný beh: ${u.posledny?st+' '+esc(u.posledny.replace('T',' ')):'zatiaľ nebežala'}</p>
 ${u.vysledok==='chyba'?`<p style="color:#e74c3c">${esc(u.sprava)}</p>`:''}</div>`}
async function auBadge(j){j=j||await get('/api/automat');const b=$('nau');b.hidden=!j.chyby;b.textContent=j.chyby;return j}
async function loadAuto(j){j=await auBadge(j);const z=j.ulohy.filter(u=>u.zapnuta).length;
 $('austav').textContent=(z?`Zapnuté ${z} z ${j.ulohy.length} úloh`:'Automatika je vypnutá')+(j.linux?' (časovače systemd)':'')+(j.bezi?' · práve beží: '+j.bezi:'');
 const bf=j.buffer;$('aubuf').hidden=!bf||!j.linux;if(bf)$('aubuf').innerHTML='<b>Fronta Buffera</b> <span class="mut">'+(bf.zapnuty?'zapnutý':'vypnutý')+(bf.kluc?'':' · chýba kľúč')+'</span><p>'+(Object.entries(bf.fronta||{}).map(([k,v])=>esc(k)+': '+v+' / '+bf.limit).join(' · ')||'prázdna')+'</p><p class="mut">Posledné doplnenie: '+esc(bf.posledne||'zatiaľ nebolo')+'</p>';
 document.querySelectorAll('input[name=rez]').forEach(e=>e.checked=e.value===j.rezim);
 $('aulist').innerHTML=j.ulohy.map(auRow).join('')}
async function loadZam(){const j=await get('/api/zamietnute');$('zam').innerHTML=!j.dovody.length?'<p class="mut">Zatiaľ nič zamietnuté.</p>':
 `<p class="mut">Spolu zamietnuté: ${j.spolu}, ručne vrátených: ${j.povolenych}</p>`+j.dovody.map((g,gi)=>`<div class="card"><b>${esc(g.kategoria)}</b> <span class="mut">${g.pocet}× (dobré ${g.dobre}, správne ${g.spravne})</span>
 ${g.navrh?`<p style="color:#f1c40f">⚠ ${esc(g.navrh)}</p>`:''}
 <div style="display:flex;flex-wrap:wrap;gap:8px;margin-top:8px">${g.vzorka.map(v=>`<div style="width:320px" id="zv-${gi}-${esc(v.id)}">${v.video?`<video src="${esc(v.video)}" poster="${esc(v.nahlad)}" muted loop playsinline controls preload="none" onmouseenter="this.play().catch(()=>{})" onmouseleave="this.pause()" style="width:320px;height:180px;object-fit:contain;background:#000;border-radius:6px"></video>`:`<img loading="lazy" src="${esc(v.nahlad)}" style="width:320px;height:180px;object-fit:contain;background:#222;border-radius:6px" onerror="this.alt='bez náhľadu'">`}
 <div style="font-size:12px"><span class="mut">${v.odkaz?`<a href="${esc(v.odkaz)}" target="_blank">${esc(v.id.slice(0,40))}</a>`:esc(v.id.slice(0,40))}</span><br><b>Dôvod:</b> ${esc((v.veta||v.dovod).slice(0,220))}</div>
 <button class="btn yes" onclick="zamPosud(this,'${v.typ}','${esc(v.id)}',true,'${esc(v.dovod.replace(/'/g,''))}')">Toto bolo dobré</button> <button class="btn" onclick="zamPosud(this,'${v.typ}','${esc(v.id)}',false,'${esc(v.dovod.replace(/'/g,''))}')">Správne zamietnuté</button></div>`).join('')}</div></div>`).join('')}
async function loadSchv(){const z=$('schz').value,n=$('schn').value;const j=await get('/api/schvalene?zdroj='+encodeURIComponent(z)+'&nika='+encodeURIComponent(n));
 $('schsum').textContent='· '+j.spolu+' klipov';const sel=$('schn'),cur=sel.value;sel.innerHTML='<option value="">všetky niky</option>'+j.niky.map(x=>`<option${x===cur?' selected':''}>${esc(x)}</option>`).join('');
 $('schpocty').innerHTML='Podľa zdroja (ÁNO / NIE / čaká): '+Object.entries(j.pocty).map(([k,v])=>esc(k)+' '+v.ano+'/'+v.nie+'/'+v.caka).join(' · ');
 const farba={vlastne:'#2e7d32',archive:'#1565c0',stock:'#c62828'},meno={vlastne:'vlastný',archive:'archív',stock:'stock'};
 $('schlist').innerHTML=j.klipy.map(x=>`<div style="width:300px"><video src="/video/${encodeURIComponent(x.id)}" poster="/api/zamietnute/nahlad?id=${encodeURIComponent(x.id)}" muted loop playsinline controls preload="none" onmouseenter="this.play().catch(()=>{})" onmouseleave="this.pause()" style="width:300px;height:170px;object-fit:contain;background:#000;border-radius:6px"></video>
 <div style="font-size:12px"><span style="background:${farba[x.druh]};padding:1px 8px;border-radius:8px;font-weight:700">${meno[x.druh]}${x.druh==='stock'?': '+esc(x.poskytovatel||x.zdroj):''}</span> <span class="mut">${esc(x.id.slice(0,36))} · ${esc(x.rozmer)}</span><br><span class="mut">${esc(x.niky.join(', '))}</span></div>
 <button class="btn" onclick="schHlas(this,'${esc(x.id)}',null)">Vrátiť do hlasovania</button> <button class="btn no" onclick="schHlas(this,'${esc(x.id)}',0)">Zamietnuť</button></div>`).join('')||'<p class="mut">Nič.</p>'}
async function schHlas(b,id,h){b.parentElement.style.opacity=.3;await post('/api/hlas',{id,hlas:h});b.parentElement.remove()}
function stlmVsetko(){document.querySelectorAll('video,audio').forEach(v=>{v.pause();v.muted=true});try{const w=$('zf').contentWindow;w.document.querySelectorAll('video').forEach(v=>v.muted=true)}catch(e){}}
// naraz hrá najviac jedno video; prehrávač rýchleho hlasovania sa pri zatvorení naozaj zastaví (predtým hral ďalej bez obrazu)
document.addEventListener('play',e=>{document.querySelectorAll('video,audio').forEach(v=>{if(v!==e.target)v.pause()})},true);
async function zamPosud(b,typ,id,dobre,dovod){b.parentElement.style.opacity=.3;await post('/api/zamietnute',{typ,id,dobre,dovod});b.parentElement.remove()}
async function loadZm(){const j=await get('/api/zabery-model');const st=j.stahovanie;const pc=x=>x==null?'–':Math.round(x*100)+' %';
 $('zmsum').textContent=`· ${j.hlasov} hlasov, ${j.zmeranych_klipov} klipov zmeraných na TikToku, váha TikToku ${pc(j.vaha_tiktok)}`;
 $('zmstah').textContent=`Za 30 dní: stiahnutých ${st.stiahnute}, preskočených predfiltrom ${st.preskocene}`+(st.s_na_klip?`, ${st.s_na_klip} s na klip (${st.mb_s} MB/s)`:'')+(st.predfilter?'':' · predfilter sa zapne po 20 hlasoch');
 $('zmzdr').innerHTML='<tr><th>zdroj</th><th>ÁNO</th><th>NIE</th><th>úspešnosť</th></tr>'+j.zdroje.map(z=>`<tr><td>${esc(z.zdroj)}</td><td>${z.ano}</td><td>${z.nie}</td><td>${pc(z.podiel)}</td></tr>`).join('');
 $('zmdot').innerHTML='<tr><th>hľadanie</th><th>ÁNO / NIE</th><th>TikTok dobré / slabé</th><th>odhad</th></tr>'+j.dotazy.map(d=>`<tr><td>${esc(d.hladanie)}${d.zrezane?' <span class="mut">(zrezané)</span>':''}</td><td>${d.ano} / ${d.nie}</td><td>${d.tt_ok} / ${d.tt_zle}</td><td>${pc(d.podiel)}</td></tr>`).join('')}
async function loadBz(){const j=await get('/api/bezpecnost');const kat=Object.fromEntries(j.kategorie.map(k=>[k.id,k.popis]));
 $('bzkat').innerHTML=j.kategorie.map(k=>`<tr><td>🚫</td><td>${esc(k.popis)}</td><td class="mut">${k.vzorov} pravidiel</td></tr>`).join('');
 $('bznik').textContent='Zakázané niky: '+j.zakazane_niky.join(', ')+(j.pravdive_fakty?` · overené pravdivé tvrdenia: ${j.pravdive_fakty}`:'');
 $('bzlog').innerHTML=j.log.map(r=>`<tr><td class="mut">${esc(r.cas.replace('T',' '))}</td><td>${esc(r.kde)}</td><td>${esc(r.text)}</td><td>${esc(kat[r.kategoria]||r.kategoria)}</td><td class="mut">${esc(r.akcia)}</td></tr>`).join('')||'<tr><td class="mut">Zatiaľ nič.</td></tr>'}
async function vypniVm(sila){if(!sila&&!confirm('Vypnúť VM? Kým je vypnutá, nebežia úlohy LaVide.'))return;
 const r=await fetch('/api/vypni-vm',{method:'POST',headers:{'Content-Type':'application/json','X-LaVide':'1'},body:JSON.stringify({sila:!!sila})});const j=await r.json();
 $('vmsprava').textContent=j.sprava||j.chyba||'';
 if(r.status===409&&j.sprava&&j.sprava.startsWith('Práve beží')&&confirm(j.sprava+' Vypnúť aj tak?'))return vypniVm(true)}
get('/api/vm').then(j=>{$('vmcard').hidden=!j.vm}).catch(()=>{});
async function rezim(h){const j=await post('/api/automat',{akcia:'rezim',hodnota:h});$('rezok').textContent=j.ok?'Uložené.':(j.chyba||'');}
async function auto(akcia,uloha){$('auchyby').textContent=akcia==='spusti'?'':'Nastavujem automatiku …';
 const j=await post('/api/automat',{akcia:akcia,uloha:uloha||''});
 if(akcia==='spusti'){$('auchyby').textContent=j.sprava||'';poll();return loadAuto()}
 $('auchyby').textContent=j.chyba||(j.chyby&&j.chyby.length?'Nepodarilo sa: '+j.chyby.join(' · '):'Hotovo.');if(j.ulohy)loadAuto(j)}
async function audR(id,ok){const j=await post('/api/audit',{id:id,prijat:ok});if(j.chyba)alert(j.chyba);loadAud();poll()}
async function loadDen(){const j=await get('/api/dennik');const ic={ok:'✅',pozor:'⚠️',chyba:'❌',info:'·'};
 $('dzdr').innerHTML=j.zdravie.map(z=>`<p>${ic[z.stav]} ${esc(z.text)}</p>`).join('');$('dsum').innerHTML=j.suhrn.map(x=>`<p>${esc(x)}</p>`).join('');
 const f=$('dfil').value;const rows=j.zaznamy.filter(r=>!f||(f==='chyba'?r.vysledok==='chyba':r.typ===f));
 $('dtab').innerHTML=rows.map(r=>`<tr><td style="white-space:nowrap">${esc(r.cas.replace('T',' '))}</td><td>${ic[r.vysledok]||''}</td><td><b>${esc(r.udalost)}</b><div class="mut">${esc(r.detail)}</div></td></tr>`).join('')||'<tr><td class="mut">Zatiaľ prázdne.</td></tr>';
 $('dgit').innerHTML=j.zmeny.map(c=>`<tr><td style="white-space:nowrap">${esc(c.cas)}</td><td>${esc(c.text)}</td></tr>`).join('')||'<tr><td class="mut">Synchronizácia s projektom nie je zapnutá.</td></tr>'}
const FAZ_IC={stahovanie:'⬇️',tagovanie:'🏷️',rezanie:'✂️',render:'🎬',planovanie:'🗓️'};
async function loadStav(){const j=await get('/api/stav');if(j.chyba){$('st-cas').textContent=j.chyba;return}
 $('st-cas').textContent='· aktualizované '+j.teraz.slice(11)+' (obnovuje sa každé 3 s)';const v=j.verzia,b=j.beh;
 $('st-ver').innerHTML=`<b>Verzia panela:</b> ${esc(v.commit||'bez git')} · kód z ${esc(v.cas_commitu||v.cas_suboru||'?')} <span class="mut">(súbory zmenené ${esc(v.cas_suboru||'?')})</span>`+(v.bezi_stary?' <b style="color:#e67e22">⚠ panel beží starší kód, reštartuje sa sám, keď nič nebeží</b>':'')+akHtml(v);
 let h='<b>Čo práve beží</b>';
 h+=b.bezi?`<p style="font-size:17px">${FAZ_IC[b.faza]||'⚙️'} ${esc(b.nazov)}<br><span class="mut">${esc(b.krok)}${b.od?' · od '+esc(b.od):''}${b.zdroj==='tep'?' · spustené z príkazového riadka/automatiky':b.zdroj==='proces'?' · zistené podľa procesu':''}</span></p>`+(b.percent!=null?`<div class="bar"><i style="width:${b.percent}%"></i></div><div class="mut">${b.hotovo}/${b.celkom} (${b.percent} %)</div>`:'<div class="bar"><i style="width:15%"></i></div>'):
  `<p class="mut">Nič nebeží.${b.na_pozadi?` Na pozadí (automatika): <b>${esc(b.na_pozadi)}</b>.`:''}${b.posledny_vysledok?` Posledná úloha: ${b.posledny_vysledok==='ok'?'✅ hotovo':'❌ '+esc(b.sprava)}.`:''}</p>`;
 if(j.behy.length>1)h+='<div class="mut">'+j.behy.map(x=>`${FAZ_IC[x.faza]||'⚙️'} ${esc(x.nazov)}${x.celkom?` ${x.hotovo||0}/${x.celkom}`:''}`).join(' · ')+'</div>';
 const pz=b.zdroj==='panel'&&b.bezi;
 if(pz)h+=`<div class="row"><button class="btn" onclick="fr({akcia:'zrus_beziacu'})">Zrušiť bežiacu úlohu</button>${j.priority.bezi_pauzovatelna?`<button class="btn" onclick="fr({akcia:'pozastav_beziacu'})">Pozastaviť sťahovanie</button>`:''}</div>`;
 const db=j.priority.draha_b;
 if(db&&db.bezi)h+=`<div class="mut">Súbežne beží (ľahká úloha popri sťahovaní): <b>${esc(db.nazov)}</b> · ${esc(db.krok||'')} <button class="btn" onclick="fr({akcia:'zrus_beziacu',draha:'b'})">Zrušiť</button></div>`;
 else if(db&&db.vysledok&&db.nazov)h+=`<div class="mut">Súbežná úloha „${esc(db.nazov)}“: ${db.vysledok==='ok'?'✅ hotovo':esc(db.sprava)}</div>`;
 if(j.priority.subezne.length)h+=`<div class="mut">Súbežne smú bežať: ${j.priority.subezne.map(x=>esc(x[0])+' + '+esc(x[1])).join(' · ')}. Ostatné idú po jednej (render, náhrady a sťahovanie s CLIP sa neprekrývajú).</div>`;
 const zk=b.zamok;
 if(zk&&zk.nazov)h+=`<div class="mut">Zámok drží: <b>${esc(zk.nazov)}</b>${zk.pid?' (proces '+zk.pid+(zk.zije===false?', už nežije':'')+')':''}${zk.od_s!=null?', už '+Math.round(zk.od_s/60)+' min':''}, posledný tep pred ${zk.tep_s} s${zk.mrtvy?' · <b style="color:#e67e22">mŕtvy zámok, uvoľní sa sám</b>':''}${!b.bezi?` <button class="btn" onclick="fr({akcia:'uvolni_zamok'})">Uvoľniť zámok</button>`:''}</div>`;
 if((j.fronta||[]).length)h+='<div><b>Vo fronte (čaká na dokončenie bežiacej úlohy)</b><ol>'+j.fronta.map(f=>`<li>${esc(f.nazov)}${f.pozastavena?' <span class="mut">(pozastavená)</span>':''} <button class="btn" onclick="fr({akcia:'${f.pozastavena?'obnov':'pozastav'}',id:${f.id}})">${f.pozastavena?'▶ Obnoviť':'⏸ Pozastaviť'}</button> <button class="btn" onclick="fr({akcia:'zrus',id:${f.id}})">✖ Zrušiť</button></li>`).join('')+'</ol></div>';
 const pr=j.priority;h+='<div><b>Priorita úloh</b> <span class="mut">(hore = ide prvé; zmena platí aj pre čakajúce, pozastaviteľné sťahovanie ustúpi dôležitejšej úlohe a po nej sa obnoví)</span><ol>'+pr.poradie.map((x,i)=>`<li>${esc(x.nazov)}${x.cakaju?` <span class="mut">(čaká ${x.cakaju})</span>`:''} <button class="btn" ${i?'':'disabled'} onclick="frPor(${i},-1)">↑</button><button class="btn" ${i<pr.poradie.length-1?'':'disabled'} onclick="frPor(${i},1)">↓</button></li>`).join('')+'</ol>'+(pr.predvolene?'':`<button class="btn" onclick="fr({akcia:'predvolene'})">Predvolené poradie</button> `)+`<span class="mut">Najdlhší čas úlohy (min): ${Object.entries(pr.limity_min).map(([k,v])=>esc(k)+' '+v).join(', ')}. Po limite sa úloha ukončí a ide ďalšia; zmena v súbore fronta-nastavenie.json (limity_min).</span></div>`;
 if(j.procesy.length)h+=`<div class="mut">Živé procesy: ${j.procesy.map(p=>`${esc(p.druh)} #${p.pid}`).join(', ')}</div>`;
 h+='<div class="row mut">'+j.fazy.map(f=>{const on=b.bezi&&b.faza===f.k,pb=j.posledne_behy[f.k];return `<span style="padding:3px 9px;border-radius:12px;background:${on?'var(--ac)':'#333'};color:${on?'#fff':'inherit'}">${FAZ_IC[f.k]} ${esc(f.n)}${pb?` <small>(posledne ${esc(pb.cas.slice(5))}${pb.vysledok==='chyba'?' ❌':''})</small>`:''}</span>`}).join('')+'</div>';
 $('st-beh').innerHTML=h;
const OR=x=>`<p><b>${esc(x.nazov)}</b><br><span class="mut">${esc(x.text)}</span></p>`,od=j.odhad;
 $('st-odh').innerHTML='<b>Kedy čo dobehne (orientačne)</b>'+(od.behy.length?'<div><b>Beží</b>'+od.behy.map(x=>OR({nazov:(FAZ_IC[x.faza]||'⚙️')+' '+x.nazov,text:x.text})).join('')+'</div>':'<p class="mut">Teraz nič nebeží.</p>')+
  (od.ty.length?'<div><b>Čaká na teba</b>'+od.ty.map(OR).join('')+'</div>':'')+(od.plan.length?'<div><b>Plánované</b>'+od.plan.map(OR).join('')+'</div>':'')+`<div class="mut">${esc(od.poznamka)}</div>`;
 $('st-blok').hidden=!j.blokatory.length;$('st-blok').innerHTML='<b>⛔ Blokuje</b>'+j.blokatory.map(x=>`<p>${esc(x.text)} <a href="#" onclick="tab('${x.kam}');return false">otvoriť</a></p>`).join('');
 const k=j.katalog,pc=k.spolu?Math.round(100*k.otagovane/k.spolu):0;
 $('st-kat').innerHTML=`<b>Katalóg záberov</b>${k.stav!=='ok'?`<p class="mut">${esc(k.stav)}</p>`:''}<p>Klipov: <b>${k.spolu}</b> · ÁNO ${k.ano} · čaká na hlas ${k.caka_na_hlas}</p>
  <div class="mut">CLIP otagované: ${k.otagovane}/${k.spolu} (${pc} %)</div><div class="bar"><i style="width:${pc}%"></i></div>
  <div class="mut">Surové filmy na rezanie: ${k.surove_nespracovane} · posledné sťahovanie: ${esc(k.posledne_stahovanie||'nikdy')}</div>`;
 const d=j.davky,f=j.buffer;
 $('st-dav').innerHTML=`<b>Videá</b><p>Čaká na schválenie: <b>${d.caka_na_schvalenie}</b> · schválené: ${d.schvalene} · zamietnuté: ${d.zamietnute}</p>
  <p>V rade na zverejnenie: <b>${d.v_rade}</b> <span class="mut">(v Bufferi naplánované: ${f.spolu}${f.zapnuty?'':', Buffer vypnutý'}${f.posledne?', posledné odoslanie '+esc(f.posledne):''})</span></p>
  <div class="mut">${d.piesne.map(p=>`${esc(p.piesen)}: ${p.spolu} videí`).join(' · ')||'Zatiaľ žiadna dávka.'}</div>`;
 const c=j.cistenie,cp=c.posledne,cu=c.ukaz;
 $('st-cis').innerHTML=`<b>Čistenie disku</b> <span class="mut">(raz denne samo)</span>`+(cp.cas?`<p>Posledné čistenie: <b>${esc(cp.cas.replace('T',' '))}</b> · zmazaných ${cp.pocet} súborov, uvoľnené <b>${cp.mb} MB</b>${cp.volne_gb!=null?` · voľné miesto ${cp.volne_gb} GB`:''}</p>`+Object.entries(cp.kategorie||{}).map(([k,v])=>`<span class="mut">${esc(k)}: ${v.pocet} (${v.mb} MB) </span>`).join(''):'<p class="mut">Zatiaľ nebežalo.</p>')+
  (cu.cas?`<p class="mut">Posledné „len ukáž“ (${esc(cu.cas.replace('T',' '))}): ${esc(cu.sprava)}</p>`:'')+
  `<div class="row"><button class="btn" onclick="cistiTeraz(false)">Vyčistiť teraz</button> <button class="btn" onclick="cistiTeraz(true)">Len ukáž, čo by sa zmazalo</button> <span class="mut" id="cis-msg"></span></div>`;
 const e=j.chyby,ch=x=>`<p>❌ <span class="mut">${esc(x.cas)}</span> <b>${esc(x.udalost)}</b> ${esc(x.detail)}</p>`;
 $('st-err').innerHTML=`<b>Chyby za posledných ${e.hranica_h} h</b>`+(e['denník'].length?e['denník'].slice().reverse().map(ch).join(''):'<p class="mut">Žiadne nové chyby.</p>')+
  (e.log.length?`<details><summary class="mut">app.log (zmenený ${esc(e.log_cas)})</summary><pre>${esc(e.log.join('\n'))}</pre></details>`:'')+
  ((e.stare.length||e.log_stary.length)?`<details><summary class="mut">Staré chyby (staršie než ${e.hranica_h} h, už neplatia)</summary>${e.stare.slice().reverse().map(ch).join('')}${e.log_stary.length?`<pre>${esc(e.log_stary.join('\n'))}</pre>`:''}</details>`:'')}
async function cistiTeraz(ukaz){const j=await post('/api/cistenie',{ukaz:ukaz});$('cis-msg').textContent=j.sprava||''}
function akHtml(v){const a=v.aktualizacia||{},ok={aktualne:'✅ aktuálne',aktualizovane:'✅ aktualizované',zablokovane:'⚠️ zastavené',chyba:'❌ chyba',bez_git:'vypnutá'};
 return `<div class="mut">Vetva: <b>${esc(v.vetva||'?')}</b>${v.vetva&&v.vetva!=='main'?' <b style="color:#e67e22">(nie main)</b>':''} · Posledná kontrola aktualizácie: <b>${esc((a.posledna_kontrola||'ešte nebola').replace('T',' '))}</b>${a.vysledok?' · '+(ok[a.vysledok]||esc(a.vysledok)):''}${a.sprava?' · '+esc(a.sprava):''}${a.posledna_aktualizacia?` · naposledy aktualizované ${esc(a.posledna_aktualizacia.replace('T',' '))} (${esc(a.z||'')} → ${esc(a.na||'')})`:''}${a.odlozene?` · odložené ${esc(a.odlozene.replace('T',' '))}`:''} <span>(kontroluje sa sám pri štarte a každých 10 min)</span></div>`}
let VER0='';async function loadVer(){const v=await get('/api/verzia');if(v.nacitany){if(VER0&&VER0!==v.nacitany){location.reload();return}VER0=v.nacitany}
 const a=v.aktualizacia||{};$('ver').innerHTML=`verzia <b>${esc(v.commit||'?')}</b> · kód ${esc(v.cas_commitu||v.cas_suboru||'?')}`+(a.posledna_kontrola?` · kontrola ${esc(a.posledna_kontrola.slice(11,16))}`:'')+(v.bezi_stary?' <b style="color:#e67e22">⚠ starší kód v pamäti</b>':'')}
setInterval(()=>{if(curTab==='stav'&&!document.hidden)loadStav()},3000);loadVer();setInterval(loadVer,15000);
get('/api/nastavenie').then(j=>tab(j.zostava.length?'nastavenie':'dotazy'));loadOv();poll();audBadge();setInterval(audBadge,600000);auBadge();setInterval(()=>auBadge(),300000);
const zije=()=>fetch('/api/zije').catch(()=>{});zije();setInterval(zije,4000);
addEventListener('pagehide',()=>navigator.sendBeacon('/api/zatvorene'));addEventListener('pageshow',zije);
</script></html>"""


if __name__ == "__main__":
    main()
