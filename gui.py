"""LaVide – lokálny pracovný panel. Spustíš dvojklikom na gui.bat.

Hlavná navigácia je zámerne krátka: Prehľad, Vytvárať videá, Kontrola videí,
Knižnica záberov, Publikovanie a Pipeline a história. Staršie a pokročilé nástroje
sú zbalené v časti Ďalšie nástroje. Testovacie centrum umožňuje najprv lokálnu
kontrolu pripravenosti a potom jeden testovací render bez publikovania.

Panel beží lokálne na 127.0.0.1. Každý dlhší beh zapisuje kroky a výsledky do
Pipeline, aby sa dalo zistiť, čo sa vykonalo a kde prípadne vznikla chyba.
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
import beat_editor  # noqa: E402
import diagnostika  # noqa: E402
import dotazy  # noqa: E402
import pipeline_runs  # noqa: E402
import publishing_engine  # noqa: E402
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


def song_root(cfg: dict | None = None) -> Path:
    """Resolve the song library from config.yaml, relative to the project root."""
    cfg = cfg if cfg is not None else load_cfg()
    raw = ((cfg.get("paths") or {}).get("songs") or "songs")
    value = Path(os.path.expandvars(os.path.expanduser(str(raw))))
    return value.resolve() if value.is_absolute() else (ROOT / value).resolve()


def songs(cfg: dict | None = None) -> list[dict]:
    """List song folders from the configured library and expose missing prerequisites.

    A folder is discoverable when it contains lyrics, an audio file, or song.yaml.
    This keeps incomplete projects visible in the UI instead of silently showing an
    empty dropdown, while `ready` makes the requirements for rendering explicit.
    """
    root = song_root(cfg)
    if not root.is_dir():
        return []

    out = []
    try:
        folders = sorted((d for d in root.iterdir() if d.is_dir() and not d.name.startswith(".")),
                         key=lambda d: d.name.casefold())
    except OSError:
        return []

    for d in folders:
        try:
            children = list(d.iterdir())
        except OSError:
            continue
        lyrics = any(f.is_file() and f.name.casefold() == "lyrics.txt" for f in children)
        audio_files = [f for f in children if f.is_file() and f.suffix.lower() in AUDIO_EXT]
        # Prefer the conventional audio.* name, but accept a manually named track too.
        audio = any((d / f"audio{ext}").is_file() for ext in AUDIO_EXT) or bool(audio_files)
        meta = next((f for f in children if f.is_file() and f.name.casefold() == "song.yaml"), None)
        if not (lyrics or audio or meta):
            continue

        title = d.name
        if meta:
            try:
                raw_meta = meta.read_text(encoding="utf-8-sig")
                try:
                    import yaml
                    parsed = yaml.safe_load(raw_meta) or {}
                    candidate = parsed.get("title") if isinstance(parsed, dict) else None
                    if isinstance(candidate, str) and candidate.strip():
                        title = candidate.strip()
                except Exception:  # noqa: BLE001 - malformed optional metadata must not hide a song
                    m = re.search(r"^title:\s*(.+)$", raw_meta, re.M)
                    if m:
                        title = m.group(1).split("#")[0].strip().strip('"').strip("'") or d.name
            except OSError:
                pass

        missing = []
        if not lyrics:
            missing.append("lyrics.txt")
        if not audio:
            missing.append("audio")
        out.append({"id": d.name, "nazov": title, "audio": audio, "lyrics": lyrics,
                    "ready": lyrics and audio, "missing": missing})
    return out


def song_catalog(cfg: dict | None = None) -> dict:
    """Diagnostics for the song dropdown; safe to expose because it contains no file contents."""
    cfg = cfg if cfg is not None else load_cfg()
    root = song_root(cfg)
    items = songs(cfg)
    exists = root.is_dir()
    try:
        folders = sum(1 for d in root.iterdir() if d.is_dir() and not d.name.startswith(".")) if exists else 0
    except OSError:
        folders = 0
    ready = sum(1 for item in items if item["ready"])
    if not exists:
        message = "Priečinok piesní neexistuje. Vytvor ho alebo oprav paths.songs v config.yaml."
    elif not items:
        message = "V priečinku nie sú rozpoznané piesne. Každá skladba má mať vlastný podpriečinok a aspoň lyrics.txt, audio súbor alebo song.yaml."
    elif not ready:
        message = "Piesne sa našli, ale žiadna zatiaľ nemá súčasne lyrics.txt aj audio súbor."
    else:
        message = f"Načítaných {len(items)} piesní; {ready} pripravených na render."
    try:
        display_root = str(root.relative_to(ROOT))
    except ValueError:
        display_root = str(root)
    return {"piesne": items, "priecinok": display_root, "priecinok_existuje": exists,
            "priecinok_zlozky": folders, "pripravene": ready, "tyzdenna": cfg.get("weekly_song") or "",
            "sprava": message}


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
        # Lokálna knižnica a render fungujú bez externého stock API.
        {"id": "pixabay", "hotovo": bool(env.get("PIXABAY_API_KEY") or env.get("PEXELS_API_KEY")),
         "nepovinne": True, "overenie": CHECKS.get("pixabay")},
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
        c = {"zostava": 0, "vlastne": 0, "kniznica": 0}
    if c.get("zostava"):
        asks.append({"id": "_zabery", "otazka": f"Odhlasuj zábery ÁNO/NIE ({c['zostava']} čaká)",
                     "preco": "Do videí idú len zábery, ktoré schváliš. Model sa z hlasov učí, aké zábery chceš.",
                     "typ": "karta", "karta": "zabery"})
    # Starý workflow dlhých vlastných videí je voliteľný a v predvolenom nastavení vypnutý.
    # Nepýtaj od používateľa tieto uploady, keď hlavnou cestou je hotová knižnica footage/library/.
    if bool((cfg.get("zabery") or {}).get("vlastne", False)):
        for kat, nazov, popis in (("kapelove", "Kapelové zábery (kapela, nástroje, skúšky, koncerty)",
                                   "Používajú sa len s textami z pohľadu poslucháča (nie tvrdenia o kapele) a len pri hudobných nikách."),
                                  ("ambientne", "Ambientné zábery (izba, ulica, električka, dážď, noc)",
                                   "Idú ku všetkým nikám ako samostatný lokálny zdroj.")):
            asks.append({"id": f"_vlastne_{kat}", "otazka": f"Nahraj {nazov}",
                         "preco": popis + " Stačia aj dlhé videá: starý import ich rozreže na kratšie klipy.",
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

# Content generation is a lightweight, independent background job. It writes
# reviewable drafts only; live captions change only after explicit approval.
CONTENT_JOB_LOCK = threading.Lock()
CONTENT_JOB: dict = {"running": False, "status": "idle", "song": "", "idea": "", "started_at": "",
                     "finished_at": "", "draft_id": "", "error": "", "message": ""}


def content_job_snapshot() -> dict:
    with CONTENT_JOB_LOCK:
        return dict(CONTENT_JOB)


def start_content_generation(song: str, idea: str, count: int) -> tuple[bool, str]:
    with CONTENT_JOB_LOCK:
        if CONTENT_JOB.get("running"):
            return False, "Content generation už beží."
        CONTENT_JOB.update({"running": True, "status": "running", "song": song, "idea": idea,
                            "started_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
                            "finished_at": "", "draft_id": "", "error": "",
                            "message": "Generujem návrhy; výsledok sa uloží ako draft na schválenie."})

    def worker():
        import content_engine
        try:
            draft = content_engine.generate_draft(ROOT, song, idea, count)
            with CONTENT_JOB_LOCK:
                CONTENT_JOB.update({"running": False, "status": "ok", "draft_id": draft["draft_id"],
                                    "finished_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
                                    "message": f"Vytvorený draft s {len(draft.get('items') or [])} návrhmi.", "error": ""})
        except Exception as exc:  # noqa: BLE001 - surfaced as a short local UI error
            with CONTENT_JOB_LOCK:
                CONTENT_JOB.update({"running": False, "status": "error",
                                    "finished_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
                                    "error": str(exc)[:700], "message": "Content generation zlyhal."})

    threading.Thread(target=worker, name="LaVide-ContentGeneration", daemon=True).start()
    return True, "Content generation spustený. Priebeh uvidíš v Pipeline."

# Skupiny úloh a ich poradie (prvá = najdôležitejšia). Poradie si používateľ mení v karte Stav, ukladá sa do fronta-nastavenie.json.
SKUPINY = {
    "buffer": ("Buffer (publikovanie)", {"buffer", "buffer-sync", "buffer-preview"}),
    "render": ("Render (týždenná dávka, skúšobné videá)", {"tyzden", "vzorka", "test-render", "dorenderuj"}),
    "nahrady": ("Náhrady za NIE", {"nahrad", "zamietni"}),
    "planovanie": ("Plánovanie, zverejnenie, metriky, model", {"zverejni", "schranka", "metriky", "model", "tiktok"}),
    "ostatne": ("Ostatné (synchronizácia, čistenie, inštalácie, skúška)", set()),
    "stahovanie": ("Médiá (lokálny import a voliteľné získavanie)", {"library-import", "import-own", "zabery", "spotify"}),
}
PREDVOLENE_PORADIE = list(SKUPINY)
PAUZOVATELNE = {"stahovanie"}   # tieto úlohy sa dajú pozastaviť a dôležitejšia úloha ich sama preruší (po nej sa obnovia)
LIMIT_MIN = {"nahrad": 15, "zamietni": 20, "buffer": 15, "buffer-sync": 10, "buffer-preview": 10, "library-import": 30, "import-own": 30, "zabery": 60, "tyzden": 90, "vzorka": 30, "test-render": 45, "dorenderuj": 90, "git": 5, "tiktok": 15}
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


def _ziskavanie_zapnute() -> bool:
    try:
        return bool((load_cfg().get("zabery") or {}).get("ziskavanie", True))
    except Exception:  # noqa: BLE001
        return False


def job_steps(akcia: str, piesen: str = "") -> tuple[str, list[tuple]]:
    if akcia == "library-import":
        return "Import lokálnej knižnice", [("Zaevidujem hotové klipy z footage/library", py("zabery.py", "library-import"), False)]
    if akcia in ("import-own", "zabery") and not _ziskavanie_zapnute():
        # Získavanie je vypnuté: staré tlačidlá namiesto sťahovania/rezania len zaevidujú ručnú knižnicu.
        return "Import lokálnej knižnice (automatické získavanie je vypnuté)", [
            ("Zaevidujem hotové klipy z footage/library", py("zabery.py", "library-import"), False)]
    if akcia == "import-own":
        return "Import vlastných videí", [("Spracujem iba lokálne videá z footage/vstup a footage/vlastne", py("zabery.py", "import"), False)]
    if akcia == "zabery":
        return "Hľadám nové zábery", git_pull_steps() + [("Pripravujem zábery", py("zabery.py", "priprav"), False)]
    if akcia == "test-render":
        song, sep, n_raw = piesen.partition("|")
        if not sep or not re.fullmatch(r"[\w-]+", song):
            raise ValueError("Vyber platnú pieseň pre testovací render.")
        if song not in {x["id"] for x in songs()}:
            raise ValueError("Vybraná pieseň neexistuje v songs/.")
        if not n_raw.isdigit() or not 1 <= int(n_raw) <= 3:
            raise ValueError("Testovací render podporuje 1 až 3 videá.")
        return "Testovací render (bez publikovania)", [
            ("Vyrábam lokálnu skúšobnú vzorku (bez Buffera, TikToku a Git synchronizácie)",
             py("lavide.py", "vzorka", "--piesen", song, "-n", str(int(n_raw))), False),
        ]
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
        return "Publishing Engine – Buffer", [("Kontrolujem bezpečnosť, obnovujem zlyhané posty a dopĺňam Buffer queue", py("publishing_engine.py", "run"), False)]
    if akcia == "buffer-sync":
        return "Publishing Engine – status sync", [("Obnovujem skutočné stavy príspevkov z Buffera", py("publishing_engine.py", "sync-status"), False)]
    if akcia == "buffer-preview":
        return "Publishing Engine – preview", [("Vypočítavam read-only náhľad publikačného plánu", py("publishing_engine.py", "preview"), False)]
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


JOB_TYP = {"library-import": "zabery", "import-own": "zabery", "zabery": "zabery", "model": "model", "tyzden": "davka", "vzorka": "davka", "dorenderuj": "davka", "zverejni": "zverejnenie", "metriky": "metriky", "tiktok": "nastavenie", "schranka": "zverejnenie", "buffer": "zverejnenie", "buffer-sync": "zverejnenie", "buffer-preview": "zverejnenie", "skuska": "nastavenie", "test-render": "davka", "nahrad": "davka", "cistenie": "projekt", "cistenie_ukaz": "projekt",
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
    # Každá akcia z GUI dostane vlastný trvalý run report. Worker procesy
    # (lavide.py, zabery.py, tools/...) zapisujú do toho istého event streamu.
    tracker = pipeline_runs.start_run(nazov, {"akcia": akcia, "spustenie": "GUI", "lane": lane})
    st["pipeline_run_id"] = tracker.run_id
    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": "1", "LAVIDE_GUI": "1",
           "LAVIDE_PIPELINE_RUN_ID": tracker.run_id}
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
        cmd_name = Path(str(cmd[1])).name if len(cmd) > 1 and str(cmd[1]).endswith((".py", ".bat", ".sh")) else Path(str(cmd[0])).name
        stage_id = tracker.stage_start("command", label, f"Program: {cmd_name}" + (" · nepovinný krok" if optional else ""))
        stage_started = time.monotonic()
        try:
            pr = subprocess.Popen(cmd, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env,
                                  text=True, encoding="utf-8", errors="replace", **popen_extra(st.get("skupina")))
        except OSError as e:
            st["riadky"].append(f"! {e}")
            tracker.log(e, "error", label)
            tracker.stage_finish(stage_id, "warning" if optional else "error", str(e), time.monotonic() - stage_started)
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
            tracker.log(line, "error" if line.lstrip().startswith(("!", "ERROR", "Traceback")) else "info", label)
            del st["riadky"][:-400]
            m = re.match(r"\s*(\d+)/(\d+) (.+)", line)
            if m and not line.lstrip().startswith("["):
                st["krok"] = f"{label}: {m.group(3)}"
            m = re.search(r"\[(\d+)/(\d+)\]", line)
            if m:
                st["pokrok"] = [int(m.group(1)), int(m.group(2))]
        pr.wait()
        if pr.stdout:
            pr.stdout.close()
        hlidac.cancel()
        _PROC[lane] = None
        if st.get("dovod_konca"):
            tracker.stage_finish(stage_id, "cancelled", st.get("dovod_konca", ""), time.monotonic() - stage_started)
            ok = False
            break
        if pr.returncode:
            tracker.stage_finish(stage_id, "warning" if optional else "error", f"Proces skončil s kódom {pr.returncode}",
                                 time.monotonic() - stage_started)
            if not optional:
                ok = False
                break
        else:
            tracker.stage_finish(stage_id, "ok", duration_s=time.monotonic() - stage_started)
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
    vysledok = "ok" if ok else ("cancelled" if dovod in ("prerusene", "pozastavene", "zrusene") else "error")
    st.update(bezi=False, vysledok="ok" if ok else ("prerusene" if vysledok == "cancelled" else "chyba"),
               pokrok=None, sprava=sprava)
    tracker.finish(vysledok, sprava)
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
    sl = songs(cfg)
    song_info = song_catalog(cfg)
    try:
        import zabery
        con = zabery.connect()
        c = zabery.counts(con)
        con.close()
    except Exception:  # noqa: BLE001
        c = {"spolu": 0, "ano": 0, "nie": 0, "zostava": 0, "vlastne": 0, "kniznica": 0}
    try:
        import zabery
        fresh = zabery.cerstve_na_ucet(cfg)
    except Exception:  # noqa: BLE001
        fresh = {}
    env = read_env()
    return {"model": stav_modelu(), "zabery": c, "cerstve": fresh, "piesne": sl, "piesne_info": song_info,
            "tyzdenna": cfg.get("weekly_song") or "",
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
                    self._html(zabery.page_html(embedded=q.get("embedded") == "1"))
                elif u.path == "/audio":
                    try:
                        audio = beat_editor.audio_path(ROOT, cfg, q.get("song", ""))
                        import mimetypes
                        ctype = mimetypes.guess_type(audio.name)[0] or "audio/mpeg"
                        zabery.send_file(self, audio, ctype=ctype)
                    except beat_editor.BeatEditorError as exc:
                        self.send_error(404, str(exc))
                elif u.path == "/api/beats":
                    try:
                        self._json(beat_editor.get_state(ROOT, cfg, q.get("song", ""), include_waveform=True))
                    except beat_editor.BeatEditorError as exc:
                        self._json({"ok": False, "chyba": str(exc)}, 400)
                elif zabery.handle_get(self, self.path):
                    pass
                elif u.path == "/api/vzorka":
                    self._json(vzorka_stav(cfg, q.get("piesen", "")))
                elif u.path == "/api/piesne":
                    self._json(song_catalog(cfg))
                elif u.path == "/api/captions/candidates":
                    import caption_review
                    song_id = q.get("song", "")
                    song_item = next((x for x in songs(cfg) if x["id"] == song_id), None) if song_id else None
                    if song_id and not song_item:
                        return self._json({"chyba": "Pieseň sa nenašla."}, 404)
                    try:
                        result = caption_review.list_candidates(
                            ROOT, song=song_item["nazov"] if song_item else "",
                            status=q.get("status", "pending"), query=q.get("q", ""),
                            niche=q.get("niche", ""), page=q.get("page", 1), per_page=q.get("per_page", 50))
                    except caption_review.CaptionReviewError as exc:
                        return self._json({"chyba": str(exc)}, 400)
                    self._json(result)
                elif u.path == "/api/captions/template.csv":
                    template = ("lyric_ref,on_screen_text,caption,hashtags,niche,format,slot\r\n").encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "text/csv; charset=utf-8")
                    self.send_header("Content-Disposition", 'attachment; filename="lavide-caption-import-template.csv"')
                    self.send_header("Content-Length", str(len(template)))
                    self.end_headers(); self.wfile.write(template)
                elif u.path == "/api/captions/candidates/selection":
                    import caption_review
                    song_id = q.get("song", "")
                    song_item = next((x for x in songs(cfg) if x["id"] == song_id), None) if song_id else None
                    if song_id and not song_item:
                        return self._json({"chyba": "Pieseň sa nenašla."}, 404)
                    try:
                        result = caption_review.select_filtered_candidates(
                            ROOT, song=song_item["nazov"] if song_item else "",
                            query=q.get("q", ""), niche=q.get("niche", ""), limit=1000)
                    except caption_review.CaptionReviewError as exc:
                        return self._json({"chyba": str(exc)}, 400)
                    self._json(result)
                elif u.path == "/api/prehlad":
                    self._json(overview(cfg))
                elif u.path == "/api/diagnostics":
                    env = read_env() | {k: v for k, v in os.environ.items() if v}
                    self._json(diagnostika.preflight(ROOT, cfg, env))
                elif u.path == "/api/pipeline/runs":
                    try:
                        limit = int(q.get("limit", "30"))
                    except ValueError:
                        limit = 30
                    self._json({"runs": pipeline_runs.list_runs(limit)})
                elif u.path == "/api/pipeline/run":
                    run = pipeline_runs.get_run(q.get("id", ""))
                    self._json(run if run else {"chyba": "Beh sa nenašiel."}, 200 if run else 404)
                elif u.path == "/api/publishing/snapshot":
                    self._json(publishing_engine.snapshot(cfg))
                elif u.path == "/api/content/state":
                    self._json(content_job_snapshot())
                elif u.path == "/api/content/drafts":
                    import content_engine
                    self._json({"drafts": content_engine.list_drafts(ROOT)})
                elif u.path == "/api/content/draft":
                    import content_engine
                    try:
                        draft = content_engine.get_draft(ROOT, q.get("id", ""))
                    except content_engine.ContentError as exc:
                        return self._json({"chyba": str(exc)}, 404)
                    self._json(draft)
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
            if path == "/api/beats/save":
                try:
                    result = beat_editor.save_state(ROOT, cfg, body)
                    dennik.zapis("nastavenie", f"Rytmus piesne uložený: {result['song']}",
                                 f"BPM {result.get('bpm') or 'automaticky'} · {len(result.get('manual_markers_s') or [])} ručných beatov", "info")
                    return self._json(result)
                except beat_editor.BeatEditorError as exc:
                    return self._json({"ok": False, "chyba": str(exc)}, 400)
            if path == "/api/beats/ukazka":
                try:
                    data = beat_editor.click_preview(ROOT, cfg, str(body.get("song") or ""), body.get("od") or 0.0,
                                                     body.get("bpm"), body.get("first_beat_s"), body.get("manual_markers_s"))
                except beat_editor.BeatEditorError as exc:
                    return self._json({"ok": False, "chyba": str(exc)}, 400)
                self.send_response(200)
                self.send_header("Content-Type", "audio/wav")
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(data)
                return None
            if path == "/api/beats/detect":
                song_id = str(body.get("song") or "")
                run = None
                try:
                    run = pipeline_runs.start_run("Automatická analýza BPM", {"song": song_id, "engine": "local_onset"})
                    with run.track("beat_analysis", "Analýza rytmu", "Lokálna FFmpeg + NumPy analýza; bez internetu a bez AI API."):
                        result = beat_editor.auto_detect(ROOT, cfg, song_id, body.get("bpm"))
                    run.log(f"Odhad BPM {result['bpm']:.2f}, istota {result['confidence']:.3f}, návrh prvej doby "
                            f"{result['suggested_first_beat_s']:.3f} s (začiatok hudby {result['music_start_s']:.2f} s).",
                            "info", "beats")
                    run.finish("ok", "BPM odhadnuté; skontroluj a nastav prvý beat po intre.")
                    return self._json({**result, "run_id": run.run_id})
                except beat_editor.BeatEditorError as exc:
                    try:
                        run.log(str(exc), "warning", "beats")
                        run.finish("warning", str(exc))
                    except Exception:
                        pass
                    return self._json({"ok": False, "chyba": str(exc)}, 400)
            if path == "/api/captions/import":
                import caption_review
                song_id = str(body.get("song") or "").strip()
                song_item = next((x for x in songs(cfg) if x["id"] == song_id), None)
                if not song_item:
                    return self._json({"ok": False, "chyba": "Vyber platnú pieseň."}, 400)
                try:
                    csv_text = body.get("csv_text", "")
                    run = pipeline_runs.start_run("Import caption návrhov",
                                                   {"song": song_item["nazov"], "source": "csv"})
                    with run.track("caption_import", "Import CSV do moderovacej fronty",
                                   "Import sa nedostane do renderovania, kým návrhy výslovne neschváliš."):
                        result = caption_review.import_candidates_csv(ROOT, song_item["nazov"], csv_text)
                    run.log(result["message"], "info", "caption_review")
                    run.artifact(ROOT / "strategy" / "caption-review.sqlite3", "database", "Moderovacia fronta captionov")
                    run.finish("ok", result["message"])
                    return self._json({"ok": True, **result, "run_id": run.run_id})
                except caption_review.CaptionReviewError as exc:
                    try:
                        run.log(str(exc), "warning", "caption_review")
                        run.finish("warning", str(exc))
                    except Exception:
                        pass
                    return self._json({"ok": False, "chyba": str(exc)}, 400)
            if path == "/api/captions/generate":
                import caption_review
                song_id = str(body.get("song") or "").strip()
                song_item = next((x for x in songs(cfg) if x["id"] == song_id), None)
                if not song_item:
                    return self._json({"ok": False, "chyba": "Vyber platnú pieseň."}, 400)
                try:
                    count = int(body.get("count", 25))
                    run = pipeline_runs.start_run("Lokálne generovanie caption návrhov",
                                                   {"song": song_item["nazov"], "count": count, "engine": "offline_templates"})
                    with run.track("caption_generate", "Generovanie caption kandidátov",
                                   "Lokálne šablóny + existujúce lyric hooky + hashtagové sady; bez externého AI API."):
                        result = caption_review.generate_candidates(ROOT, song_item["nazov"], count)
                    run.log(f"Vytvorených {result['created']} návrhov; čakajú na moderovanie.", "info", "caption_review")
                    run.artifact(ROOT / "strategy" / "caption-review.sqlite3", "database", "Fronta caption návrhov")
                    run.finish("ok", result["message"])
                    return self._json({"ok": True, **result, "run_id": run.run_id})
                except caption_review.CaptionReviewError as exc:
                    try:
                        run.log(str(exc), "warning", "caption_review")
                        run.finish("warning", str(exc))
                    except Exception:
                        pass
                    return self._json({"ok": False, "chyba": str(exc)}, 400)
            if path == "/api/captions/moderate-batch":
                import caption_review
                approve_ids = body.get("approve_ids", [])
                reject_ids = body.get("reject_ids", [])
                if not isinstance(approve_ids, list) or not isinstance(reject_ids, list):
                    return self._json({"ok": False, "chyba": "approve_ids a reject_ids musia byť zoznamy."}, 400)
                try:
                    run = pipeline_runs.start_run("Dávkové moderovanie captionov",
                                                   {"approved": len(approve_ids), "rejected": len(reject_ids)})
                    with run.track("caption_moderation", "Uloženie dávkových rozhodnutí",
                                   "Schválené riadky sa atomicky pridajú do aktívnej captions.csv; zamietnuté ostanú v histórii."):
                        result = caption_review.moderate_mixed(ROOT, approve_ids, reject_ids)
                    run.log(result["message"], "info", "caption_review")
                    if result["appended"]:
                        run.artifact(ROOT / "strategy" / "captions.csv", "csv", "Aktívne captions pre render")
                    run.artifact(ROOT / "strategy" / "caption-review.sqlite3", "database", "Moderovacia história")
                    run.finish("ok", result["message"])
                    return self._json({"ok": True, **result, "run_id": run.run_id})
                except caption_review.CaptionReviewError as exc:
                    try:
                        run.log(str(exc), "warning", "caption_review")
                        run.finish("warning", str(exc))
                    except Exception:
                        pass
                    return self._json({"ok": False, "chyba": str(exc)}, 400)
            if path == "/api/captions/moderate":
                import caption_review
                action = str(body.get("action") or "")
                candidate_ids = body.get("candidate_ids")
                if not isinstance(candidate_ids, list) or not all(isinstance(x, str) for x in candidate_ids):
                    return self._json({"ok": False, "chyba": "candidate_ids musí byť zoznam ID návrhov."}, 400)
                try:
                    run = pipeline_runs.start_run("Moderovanie caption návrhov",
                                                   {"action": action, "selected": len(candidate_ids)})
                    with run.track("caption_moderation", "Schválenie alebo zamietnutie captionov",
                                   "Iba schválené riadky sa zapisujú do strategy/captions.csv."):
                        result = caption_review.moderate_candidates(ROOT, candidate_ids, action)
                    run.log(result["message"], "info", "caption_review")
                    if action == "approve":
                        run.artifact(ROOT / "strategy" / "captions.csv", "csv", "Aktívne captions pre render")
                    run.finish("ok", result["message"])
                    return self._json({"ok": True, **result, "run_id": run.run_id})
                except caption_review.CaptionReviewError as exc:
                    try:
                        run.log(str(exc), "warning", "caption_review")
                        run.finish("warning", str(exc))
                    except Exception:
                        pass
                    return self._json({"ok": False, "chyba": str(exc)}, 400)
            if path == "/api/content/generate":
                song = str(body.get("song") or "").strip()
                idea = str(body.get("idea") or "").strip()
                try:
                    count = int(body.get("count", 3))
                except (TypeError, ValueError):
                    return self._json({"ok": False, "chyba": "Počet návrhov musí byť celé číslo."}, 400)
                if song not in {x["id"] for x in songs()}:
                    return self._json({"ok": False, "chyba": "Vyber platnú pieseň."}, 400)
                if len(idea) > 1000:
                    return self._json({"ok": False, "chyba": "Idea je príliš dlhá (limit 1000 znakov)."}, 400)
                if not 1 <= count <= 8:
                    return self._json({"ok": False, "chyba": "Počet návrhov musí byť 1 až 8."}, 400)
                ok, msg = start_content_generation(song, idea, count)
                return self._json({"ok": ok, "sprava": msg}, 200 if ok else 409)
            if path in ("/api/content/approve", "/api/content/reject"):
                import content_engine
                draft_id = str(body.get("draft_id") or "")
                item_ids = body.get("item_ids")
                if item_ids is not None and (not isinstance(item_ids, list) or not all(isinstance(x, str) for x in item_ids)):
                    return self._json({"ok": False, "chyba": "item_ids musí byť zoznam ID návrhov."}, 400)
                try:
                    if path.endswith("/approve"):
                        result = content_engine.approve_draft(ROOT, draft_id, item_ids)
                    else:
                        result = content_engine.reject_draft(ROOT, draft_id, item_ids)
                except content_engine.ContentError as exc:
                    return self._json({"ok": False, "chyba": str(exc)}, 400)
                return self._json({"ok": True, **result})
            if path == "/api/vypni-vm":
                if self.headers.get("X-LaVide") != "1":
                    return self._json({"chyba": "chýba hlavička"}, 403)
                ok, msg = vypni_vm(bool(body.get("sila")))
                return self._json({"ok": ok, "sprava": msg}, 200 if ok else 409)
            if path == "/api/fronta":
                if self.headers.get("X-LaVide") != "1":
                    return self._json({"chyba": "chýba hlavička"}, 403)
                return self._json(fronta_akcia(body))
            if path == "/api/diagnostics/run":
                env = read_env() | {k: v for k, v in os.environ.items() if v}
                report = diagnostika.preflight(ROOT, cfg, env)
                run = pipeline_runs.start_run("Lokálna kontrola pripravenosti", {"mode": "read_only_preflight", "network": False})
                stage = run.stage_start("local_preflight", "Kontrola lokálneho prostredia", "Bez sieťových volaní; výsledok sa uloží do histórie Pipeline.")
                for check in report.get("checks", []):
                    level = {"error": "error", "warning": "warning", "ok": "info", "skipped": "debug"}.get(check.get("status"), "info")
                    run.log(f"{check.get('title')}: {check.get('message')}", level, "preflight")
                failed = int(report.get("summary", {}).get("error", 0))
                warned = int(report.get("summary", {}).get("warning", 0))
                stage_status = "error" if failed else "warning" if warned else "ok"
                run.stage_finish(stage, stage_status, report.get("summary_text", ""))
                run.finish(stage_status, report.get("summary_text", ""))
                report["run_id"] = run.run_id
                return self._json({"ok": not failed, **report})
            if path == "/api/spusti":
                if body.get("akcia") == "test-render":
                    song = str(body.get("piesen") or "").strip()
                    try:
                        count = int(body.get("pocet", 1))
                    except (TypeError, ValueError):
                        return self._json({"ok": False, "sprava": "Počet testovacích videí musí byť celé číslo."}, 400)
                    if song not in {x["id"] for x in songs()}:
                        return self._json({"ok": False, "sprava": "Vyber platnú pieseň."}, 400)
                    if not 1 <= count <= 3:
                        return self._json({"ok": False, "sprava": "Testovací render podporuje 1 až 3 videá."}, 400)
                    ok, msg = start_job("test-render", f"{song}|{count}")
                    return self._json({"ok": ok, "sprava": msg}, 200 if ok else 409)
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
                            ROOT / "footage" / "library" if which == "library" else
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
            elif path in ("/api/publishing/sync", "/api/publishing/preview"):
                if not buffer_key():
                    return self._json({"ok": False, "sprava": "Najprv vlož kľúč Buffer API v nastaveniach."})
                action = "buffer-sync" if path.endswith("/sync") else "buffer-preview"
                ok, msg = start_job(action)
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
            # Staré získavanie assetov je teraz iba explicitná manuálna úloha; watchdog ho nesmie sám spúšťať.
            if ("stahovanie" in r.get("restart", []) and not JOB["bezi"] and _ziskavanie_zapnute()
                    and bool((load_cfg().get("zabery") or {}).get("auto_restart_acquisition", False))):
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
/* Compact workspace shell: primary work is visible, legacy/advanced tools are grouped. */
.app-shell{display:grid;grid-template-columns:238px minmax(0,1fr);min-height:100vh}
.sidebar{position:sticky;top:0;height:100vh;display:flex;flex-direction:column;min-width:0;background:#15171a;border-right:1px solid var(--line);padding:18px 12px 12px;z-index:10}
.brand{padding:4px 12px 20px;font-size:19px;font-weight:800;letter-spacing:-.03em}.brand small{display:block;margin-top:3px;color:var(--mut);font-size:9px;font-weight:600;letter-spacing:.13em}
.side-scroll{overflow:auto;min-height:0;flex:1;padding-right:2px}.side-group{margin:0 0 18px}.side-label{padding:0 12px 7px;color:#777f89;font-size:10px;font-weight:800;letter-spacing:.12em}
.side-link{display:flex;align-items:center;gap:10px;width:100%;border:0;background:transparent;color:#aeb4bd;text-align:left;padding:10px 12px;margin:2px 0;border-radius:8px;font:inherit;font-size:13px;cursor:pointer;transition:background .12s,color .12s}
.side-link:hover{background:#24282e;color:#fff}.side-link.on{background:#243a50;color:#fff;box-shadow:inset 3px 0 #48a5f2}
.side-icon{width:18px;text-align:center;color:#8da0b5;font-size:14px;flex:0 0 auto}.side-link.on .side-icon{color:#8dccff}.side-link .badge{margin-left:auto}
.side-more{margin:4px 0 14px;border-top:1px solid #282c31;padding-top:10px}.side-more summary{padding:7px 12px;color:#8e969f;font-size:11px;font-weight:700;letter-spacing:.08em;text-transform:uppercase;cursor:pointer;list-style:none}.side-more summary::-webkit-details-marker{display:none}.side-more summary:after{content:'＋';float:right}.side-more[open] summary:after{content:'−'}

.eyebrow{font-size:10px;font-weight:800;letter-spacing:.14em;color:#6fa9dc;margin-bottom:7px}
.page-heading{display:flex;align-items:flex-start;justify-content:space-between;gap:14px;margin:2px 0 18px}
.page-heading h1{font-size:27px;line-height:1.15;letter-spacing:-.035em;margin:0 0 6px}
.page-heading p{margin:0;max-width:720px}
.live-state{font-size:11px;color:#a7d7b5;border:1px solid #28513a;background:#16281e;padding:6px 10px;border-radius:20px;white-space:nowrap;margin-top:8px}
.home-live{padding:17px 19px;border:1px solid #2e4356;background:linear-gradient(110deg,#1d2b38,#1c1c1e 72%)}
.home-live p{margin:6px 0 0}
.home-quick-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px;margin:12px 0}
.home-action{display:grid;grid-template-columns:38px minmax(0,1fr) 18px;align-items:center;gap:11px;text-align:left;background:#1a1e23;border:1px solid #303740;border-radius:11px;color:var(--fg);padding:14px 15px;cursor:pointer;min-width:0}
.home-action:hover{border-color:#507495;background:#202730}
.home-action-icon{width:36px;height:36px;display:grid;place-items:center;border-radius:9px;background:#24394d;color:#a9d8ff;font-size:17px}
.home-action b{display:block;font-size:13px}.home-action small{display:block;color:var(--mut);font-size:11px;margin-top:3px;line-height:1.4}.home-arrow{color:#8aa7c2;font-size:18px;text-align:right}
.home-tools{display:flex;align-items:center;justify-content:space-between;gap:14px;border:1px solid #303740}
.home-tools p{margin:4px 0 0}.home-metrics{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:9px;margin:12px 0 18px}
.home-metric{background:#171a1e;border:1px solid #2b3037;border-radius:10px;padding:12px 14px;min-width:0}
.home-metric small{display:block;color:var(--mut);font-size:10px}.home-metric b{display:block;font-size:22px;margin-top:4px;font-variant-numeric:tabular-nums}
.home-system-details{padding:12px 16px}.home-system-details>summary,.create-advanced>summary,.create-experiment>summary{cursor:pointer;font-size:13px;font-weight:700;color:#c5cbd3;padding:3px 0}
.home-system-details>.card{margin-top:12px}.create-card{padding:22px;border:1px solid #35485b;background:linear-gradient(130deg,#1d2833,#1c1c1e 65%)}
.create-step{display:flex;align-items:flex-start;gap:12px;margin-bottom:18px}.step-number{width:29px;height:29px;display:grid;place-items:center;border-radius:50%;background:#22517a;color:#d9eeff;font-weight:800;font-size:13px;flex:0 0 auto}
.create-step h3{margin:1px 0 4px;font-size:16px}.create-step p{margin:0}.create-controls{display:flex;flex-direction:column;gap:6px;max-width:440px}.create-controls label{font-size:12px;color:#c2c9d2;font-weight:650}.create-controls select{width:100%;padding:11px 12px}
.create-actions{display:flex;gap:9px;align-items:center;flex-wrap:wrap;margin-top:17px}.create-actions .big{font-size:14px;padding:12px 17px}.create-warning{font-size:11px;line-height:1.5;margin:14px 0 0;max-width:850px}.create-advanced,.create-experiment{padding:13px 17px}.advanced-batch{padding-top:12px}.advanced-batch .big{font-size:13px;padding:9px 13px}.cg-experiment-body{padding-top:12px}.cg-experiment-body .grid{grid-template-columns:minmax(210px,280px) minmax(0,1fr)}
.beat-editor{margin:16px 0 0;padding:13px 16px;background:#171e26;border:1px solid #35485b;border-radius:12px}.beat-editor>summary{display:flex;align-items:center;justify-content:space-between;gap:14px;cursor:pointer;list-style:none}.beat-editor>summary::-webkit-details-marker{display:none}.beat-editor>summary:after{content:'＋';color:#9dbbd4}.beat-editor[open]>summary:after{content:'−'}.beat-editor>summary small{display:block;margin-top:3px}.beat-summary{color:#a8d7ff;font-size:12px;white-space:nowrap}.beat-editor-body{padding-top:16px}.beat-topline{display:flex;align-items:center;justify-content:space-between;gap:12px;margin-bottom:8px}.beat-actions,.beat-tools{display:flex;gap:8px;align-items:center;flex-wrap:wrap}.beat-editor audio{display:block;width:100%;margin:8px 0 12px}.beat-wave-wrap{background:#0d1319;border:1px solid #303d49;border-radius:10px;padding:10px}.beat-wave{width:100%;height:auto}.beat-wave-wrap canvas{display:block;width:100%;height:132px;cursor:crosshair;touch-action:pan-y}.beat-wave-help{font-size:11px;color:var(--mut);margin-top:6px}
.beat-audition{display:grid;grid-template-columns:minmax(0,1fr) auto;gap:12px;align-items:center;margin:12px 0;padding:12px 14px;background:#111820;border:1px solid #34495c;border-radius:10px}
.beat-audition-main{display:flex;align-items:center;gap:12px;flex-wrap:wrap}.beat-metro-toggle{display:flex;align-items:center;gap:8px;font-size:13px;font-weight:750;color:#e5edf5}.beat-metro-toggle input{width:17px;height:17px;accent-color:#58a6d8}
.beat-audition-note{font-size:11px;color:var(--mut);line-height:1.45}.beat-audition-side{display:flex;align-items:center;gap:10px;flex-wrap:wrap}.beat-volume{display:flex;align-items:center;gap:7px;color:var(--mut);font-size:11px}.beat-volume input{width:90px;accent-color:#69b5e7}
.beat-test-click{white-space:nowrap}.beat-live-readout{display:grid;grid-template-columns:150px minmax(0,1fr);gap:8px 14px;align-items:center;padding:11px 14px;margin:10px 0;background:#111820;border:1px solid #293d50;border-radius:10px;font-variant-numeric:tabular-nums}
.beat-live-time{font-size:22px;font-weight:800;letter-spacing:-.03em;color:#eaf4ff}.beat-live-beat{font-size:13px;font-weight:750;color:#b9ddf7}.beat-live-next{grid-column:2;color:#91a5b8;font-size:11px}.beat-live-source{grid-column:1/-1;color:var(--mut);font-size:11px;border-top:1px solid #283746;padding-top:7px}
.beat-wave-legend{display:flex;gap:12px;flex-wrap:wrap;margin-top:5px;font-size:10px;color:var(--mut)}.beat-legend-dot{display:inline-block;width:7px;height:7px;border-radius:50%;margin-right:4px}.beat-legend-grid{background:#4d9dd1}.beat-legend-down{background:#f0bd62}.beat-legend-manual{background:#f29b67}.beat-legend-playhead{background:#e8f3ff}
@media(max-width:720px){.beat-audition{grid-template-columns:1fr}.beat-audition-side{justify-content:space-between}.beat-live-readout{grid-template-columns:1fr}.beat-live-next{grid-column:1}.beat-live-time{font-size:20px}}.beat-fields{display:grid;grid-template-columns:150px 190px minmax(220px,1fr);gap:10px;align-items:end;margin:13px 0}.beat-fields label{display:flex;flex-direction:column;gap:5px;font-size:12px;color:#c2c9d2;font-weight:650}.beat-fields input{width:100%;background:#0b0e12;color:var(--fg);border:1px solid #394957;border-radius:8px;padding:10px}.beat-anchor-controls{display:flex;gap:6px;align-items:end;flex-wrap:wrap}.beat-anchor-controls .btn{flex:1 1 auto}.beat-tools{margin:10px 0}.beat-tools .big{font-size:13px;padding:9px 13px}.beat-marker-row{display:flex;gap:10px;align-items:flex-start;margin-top:12px}.beat-marker-row>b{white-space:nowrap;font-size:12px}.beat-marker-list{display:flex;gap:6px;flex-wrap:wrap}.beat-marker-chip{font-size:11px;padding:4px 7px;border-radius:6px;background:#283847;color:#c8e6ff;border:1px solid #405a70}.beat-marker-chip button{margin-left:5px;color:#f1a9a9;background:none;border:0;cursor:pointer}.beat-status-ok{color:#8fdbad}.beat-status-warn{color:#e0bb76}
@media(max-width:900px){.home-metrics{grid-template-columns:repeat(2,minmax(0,1fr))}.home-tools{align-items:flex-start;flex-direction:column}}
@media(max-width:720px){.page-heading{display:block}.page-heading h1{font-size:23px}.live-state{display:inline-block;margin-top:10px}.home-quick-grid{grid-template-columns:1fr}.home-metrics{grid-template-columns:repeat(2,minmax(0,1fr))}.create-card{padding:16px}.create-actions{align-items:stretch;flex-direction:column}.create-actions>*{width:100%}.cg-experiment-body .grid{grid-template-columns:1fr}.beat-topline{align-items:flex-start;flex-direction:column}.beat-fields{grid-template-columns:1fr 1fr}.beat-fields button{grid-column:1/-1;width:100%}.beat-fields .beat-anchor-controls{grid-column:1/-1}.beat-anchor-controls .btn{flex:1 1 auto}.beat-tools>*{flex:1 1 44%}.beat-tools #beat-save{flex:1 1 100%}.beat-marker-row{display:block}.beat-marker-list{margin-top:8px}}
.side-footer{border-top:1px solid #282c31;padding-top:10px;margin-top:8px}.side-footer .side-link{font-size:12px}.side-footer .side-meta{padding:9px 12px 2px;color:#707983;font-size:10px;line-height:1.5}.workspace{min-width:0;min-height:100vh}.topbar{min-height:58px;padding:10px 24px;border-bottom:1px solid var(--line);display:flex;align-items:center;justify-content:space-between;gap:14px;background:#131517;position:sticky;top:0;z-index:8}.topbar-kicker{font-size:9px;letter-spacing:.13em;font-weight:800;color:#7f8a96}.topbar-title{font-size:13px;font-weight:650;margin-top:2px}.topbar-actions{display:flex;align-items:center;gap:7px}.local-pill{color:#a7d7b5;font-size:11px;border:1px solid #28513a;background:#16281e;padding:5px 9px;border-radius:20px;white-space:nowrap}
.badge{background:var(--no);color:#fff;border-radius:10px;padding:1px 7px;font-size:11px;margin-left:4px}
main{max-width:1580px;width:100%;margin:0 auto;padding:24px 26px 56px}section{display:none}section.on{display:block}
.card{background:var(--card);border-radius:12px;padding:16px;margin-bottom:12px}.mut{color:var(--mut);font-size:13px}
.big{font-size:18px;padding:14px 26px;border:0;border-radius:10px;cursor:pointer;background:var(--ac);color:#fff}
.btn{padding:8px 14px;border:0;border-radius:8px;cursor:pointer;background:#333;color:var(--fg);font-size:14px}
.yes{background:var(--ok);color:#fff}.no{background:var(--no);color:#fff}button:disabled{opacity:.4;cursor:default}
input[type=text],textarea,select{background:#000;color:var(--fg);border:1px solid var(--line);border-radius:8px;padding:8px;font:inherit}
textarea{width:100%}.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(250px,1fr));gap:12px}
.vid{background:var(--card);border-radius:12px;padding:10px;border:2px solid transparent}.vid.y{border-color:var(--ok)}.vid.n{border-color:var(--no);opacity:.55}
.vid video{display:block;width:100%;height:auto;max-height:560px;aspect-ratio:auto;background:#000;border-radius:8px;object-fit:contain}

/* Stable review player: fit the complete source frame; never crop or stretch it. */
#rv{display:none;position:fixed;inset:0;z-index:50;box-sizing:border-box;overflow:hidden;padding:14px 18px 12px;background:#070809;color:#fff;flex-direction:column;align-items:stretch;justify-content:flex-start;gap:8px}
#rv .rv-top{display:flex;align-items:center;gap:12px;min-height:44px;flex:0 0 auto}
#rv .rv-top-left{display:flex;align-items:baseline;gap:12px;min-width:0;flex:1}
#rv .rv-top-left b{font-size:15px;white-space:nowrap}
#rv .rv-top-left span{font-size:12px;color:#aab2bd;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
#rv .rv-top-actions{display:flex;gap:7px;align-items:center;flex-wrap:wrap;justify-content:flex-end}
#rv .rv-stage{position:relative;display:grid;grid-template-rows:minmax(0,1fr);place-items:center;flex:1 1 auto;min-height:120px;min-width:0;width:100%;overflow:hidden;background:#0d0f12;border:1px solid #252a31;border-radius:12px}
#rvv{position:absolute;inset:0;display:block;width:100%;height:100%;max-width:100%;max-height:100%;aspect-ratio:auto;object-fit:contain;background:#000;border-radius:7px;flex:0 1 auto}
#rv .rv-details{width:min(100%,1120px);margin:0 auto;flex:0 0 auto;min-width:0}
#rvtema{font-size:13px;line-height:1.45;color:#d4dbe4;max-width:100%;margin:0;text-align:left}
#rvtxt{font-size:18px;line-height:1.35;font-weight:700;max-width:100%;margin:4px 0;text-align:left}
#rvpop{font-size:12px;line-height:1.4;color:#aeb6c1;max-width:100%;max-height:2.8em;overflow:auto;margin:2px 0;text-align:left}
#rv .rv-tags-head{display:flex;align-items:center;justify-content:space-between;gap:10px;margin:6px 0 4px;color:#b9c1cb;font-size:11px}
#rvchips{display:flex;flex-wrap:wrap;gap:6px;max-width:100%;font-size:12px;max-height:76px;overflow:auto;padding:2px}
#rvchips .rv-chip{display:inline-flex;align-items:center;gap:6px;padding:6px 10px;border:1px solid #343b45;border-radius:18px;background:#191e25;color:#dce3ec;font:inherit;cursor:pointer}
#rvchips .rv-chip:hover{border-color:#6a8aab}
#rvchips .rv-chip[aria-pressed="true"]{background:#173b5b;border-color:#65aeea;color:#fff}
#rvchips .rv-chip kbd{font-size:10px;color:#aab7c6;background:#0d1218;border-radius:4px;padding:1px 4px}
#rv .rv-actions{display:flex;align-items:center;justify-content:center;gap:9px;flex-wrap:wrap;margin-top:7px}
#rv .rv-actions .btn{min-width:104px;padding:10px 16px}
#rv .rv-keys{font-size:10px;line-height:1.4;text-align:center;color:#838d9a;padding-top:1px;flex:0 0 auto}
#rv:fullscreen{width:100vw;height:100dvh;padding:12px 18px;background:#050607}
#rv:fullscreen .rv-stage{background:#08090b}
#rv:fullscreen #rvv{max-width:min(100%,980px);max-height:100%;}
#rv .rv-divider,#rv .rv-end{position:absolute;inset:0;z-index:5;display:none;align-items:center;justify-content:center;flex-direction:column;gap:10px;padding:24px;text-align:center;background:#101b28}
#rv .rv-end{background:#0b0e12;font-size:23px}
body.rv-open{overflow:hidden}
@media(max-width:760px){#rv{padding:9px;gap:6px}#rv .rv-top{align-items:flex-start}#rv .rv-top-left{display:block}#rv .rv-top-actions{gap:4px}#rv .rv-top-actions .btn{font-size:11px;padding:7px 8px}#rv .rv-stage{min-height:90px}#rvtxt{font-size:15px}#rvchips{max-height:65px}#rv .rv-actions .btn{min-width:74px;padding:9px 10px;font-size:12px}#rv .rv-keys{font-size:9px}}

.pop{white-space:pre-wrap;font-size:13px;max-height:120px;overflow:auto;background:#000;padding:8px;border-radius:6px;margin:6px 0}
.row{display:flex;gap:8px;align-items:center;flex-wrap:wrap}.bar{height:10px;background:#333;border-radius:5px;overflow:hidden;margin:10px 0}
.bar i{display:block;height:100%;background:var(--ac);width:0;transition:width .4s}pre{white-space:pre-wrap;font-size:12px;max-height:300px;overflow:auto;background:#000;padding:10px;border-radius:8px}
iframe{width:100%;height:88vh;border:0;border-radius:12px;background:#111}table{width:100%;border-collapse:collapse;font-size:13px}
td,th{padding:6px;border-bottom:1px solid var(--line);text-align:left;vertical-align:top}td input{width:70px}
 .job-status-pill{border:1px solid #3b5268;background:#1a2936;color:#cce6ff;border-radius:20px;padding:6px 11px;font-size:11px;font-weight:650;cursor:pointer;max-width:min(48vw,420px);overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.job-status-pill[hidden]{display:none}.job-status-pill.running{border-color:#376c91;background:#172b3b}.job-status-pill.done{border-color:#2d6845;background:#182b20;color:#bce9c9}.job-status-pill.error{border-color:#8b4141;background:#351f20;color:#ffcaca}
.review-switcher{display:flex;align-items:center;gap:7px;flex-wrap:wrap;margin:0 0 14px;padding:5px;background:#171b20;border:1px solid var(--line);border-radius:12px;width:max-content;max-width:100%}
.review-switcher button{border:0;background:transparent;color:var(--mut);padding:9px 14px;border-radius:8px;font-weight:650;cursor:pointer}
.review-switcher button.active{background:#263b50;color:#e8f4ff}
.caption-toolbar{display:grid;grid-template-columns:minmax(180px,1.3fr) minmax(100px,.4fr) auto;gap:10px;align-items:end}
.caption-filters{display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin:12px 0}
.caption-summary{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:8px;margin:12px 0}
.caption-stat{border:1px solid var(--line);background:#171b20;border-radius:10px;padding:10px 12px}.caption-stat b{display:block;font-size:22px;font-variant-numeric:tabular-nums}.caption-stat span{font-size:11px;color:var(--mut)}
.caption-list{display:grid;grid-template-columns:repeat(auto-fill,minmax(min(100%,390px),1fr));gap:10px;margin-top:12px}
.caption-item{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:13px;min-width:0}.caption-item.pending{border-left:3px solid #d5a448}.caption-item.approved{border-left:3px solid var(--ok)}.caption-item.rejected{border-left:3px solid var(--no);opacity:.8}
.caption-item-head{display:flex;align-items:center;justify-content:space-between;gap:9px;margin-bottom:8px}.caption-item-meta{font-size:11px;color:var(--mut);line-height:1.55}.caption-item h3{font-size:14px;margin:7px 0 5px}.caption-copy{white-space:pre-wrap;overflow-wrap:anywhere;line-height:1.5;font-size:13px}.caption-screen{font-weight:700;color:#e8f2ff}.caption-hashtags{color:#8fbded;font-size:12px;overflow-wrap:anywhere;margin-top:8px}.caption-bulkbar{display:flex;align-items:center;gap:8px;flex-wrap:wrap;padding:10px;border:1px solid var(--line);border-radius:10px;background:#171b20;position:sticky;bottom:8px;z-index:3}
.caption-pagination{display:flex;align-items:center;justify-content:center;gap:8px;margin:14px 0}.caption-empty{border:1px dashed #46515e;border-radius:12px;padding:22px;text-align:center;color:var(--mut)}
.review-legacy-card{border:1px solid var(--line);border-radius:12px;background:var(--card);padding:14px}
.caption-import-card{background:linear-gradient(135deg,#1d2730,#1a1d21 70%);border:1px solid #354453}
.caption-import-head{display:flex;align-items:flex-start;justify-content:space-between;gap:14px}.caption-import-head p{margin:5px 0 0}.caption-import-controls{display:flex;gap:9px;align-items:center;flex-wrap:wrap;margin-top:12px}.caption-import-controls input{min-width:min(320px,100%);flex:1}.caption-import-help{font-size:11px;line-height:1.55;margin:9px 0 0}
.caption-quick-launch{display:flex;align-items:center;gap:12px;flex-wrap:wrap;margin:12px 0 18px}.caption-quick-overlay{position:fixed;inset:0;z-index:100;background:#07090cf2;display:flex;align-items:center;justify-content:center;padding:18px;overflow:auto}.caption-quick-shell{width:min(980px,100%);max-height:calc(100dvh - 36px);display:flex;flex-direction:column;gap:14px;background:#171b20;border:1px solid #343d48;border-radius:16px;padding:20px;box-shadow:0 24px 80px #000b;overflow:auto}.caption-quick-header{display:flex;align-items:flex-start;justify-content:space-between;gap:14px}.caption-quick-header h2{margin:0 0 4px;font-size:22px}.caption-quick-header p{margin:0}.caption-quick-card{display:flex;flex-direction:column;gap:12px;min-height:260px;padding:22px;border:1px solid #343d48;border-radius:13px;background:#101419}.caption-quick-card .caption-screen{font-size:clamp(22px,3vw,34px);line-height:1.22}.caption-quick-card .caption-copy{font-size:16px;line-height:1.6}.caption-quick-card .caption-hashtags{font-size:13px}.caption-quick-meta{color:#9ba9b8;font-size:12px}.caption-quick-actions{display:flex;align-items:center;justify-content:center;gap:8px;flex-wrap:wrap}.caption-quick-actions .btn,.caption-quick-actions .big{min-width:120px}.caption-quick-actions #caption-quick-save{margin-left:auto}.caption-quick-note{font-size:11px;margin:0;text-align:center}.caption-quick-overlay:fullscreen{width:100vw;height:100dvh}
/* Consistent legacy-page styling: older cards, controls and tables use the same workspace tokens. */
.card{border:1px solid #303740;box-shadow:0 5px 18px #00000012}
input[type=text],input[type=number],input[type=search],input[type=password],input[type=file],textarea,select{background:#12161b;color:var(--fg);border:1px solid #38414b;border-radius:9px;padding:9px 11px;max-width:100%;outline:none;transition:border-color .15s,box-shadow .15s}
input:focus,textarea:focus,select:focus{border-color:#5b9fd4;box-shadow:0 0 0 3px #3489c322}
button,.btn,.big{transition:filter .14s,transform .14s,border-color .14s}
button:hover:not(:disabled),.btn:hover:not(:disabled),.big:hover:not(:disabled){filter:brightness(1.09)}
button:focus-visible,.btn:focus-visible,.big:focus-visible,a:focus-visible{outline:2px solid #8cc9ff;outline-offset:2px}
button:active:not(:disabled),.btn:active:not(:disabled),.big:active:not(:disabled){transform:translateY(1px)}
section>details.card,section>.card{border-color:#303740}
section table{background:#171b20;border:1px solid #303740;border-radius:10px;overflow:hidden}
section th{color:#bdcad8;background:#20262e;font-weight:700}
section tr:hover td{background:#20252b}
@media(max-width:720px){.caption-toolbar{grid-template-columns:1fr 100px}.caption-toolbar button{grid-column:1/-1}.caption-summary{grid-template-columns:repeat(2,minmax(0,1fr))}.caption-bulkbar{position:static}.review-switcher{width:100%}.review-switcher button{flex:1}.job-status-pill{max-width:46vw}.caption-import-head{display:block}.caption-import-head .btn{display:inline-block;margin-top:10px}.caption-quick-overlay{padding:7px}.caption-quick-shell{padding:12px;max-height:calc(100dvh - 14px)}.caption-quick-card{padding:14px;min-height:190px}.caption-quick-actions #caption-quick-save{margin-left:0;width:100%}.caption-quick-header{align-items:flex-start}.caption-quick-header h2{font-size:18px}}

/* LaVide review workspaces: one visual system for caption, footage and video moderation. */
.page-heading{align-items:flex-start;gap:14px}.page-heading>.row{justify-content:flex-end}
.library-summary{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:9px;margin:12px 0}
.library-stat{background:#171b20;border:1px solid #303740;border-radius:11px;padding:12px 14px;min-width:0}
.library-stat span{display:block;color:var(--mut);font-size:11px}.library-stat b{display:block;font-size:23px;margin-top:3px;font-variant-numeric:tabular-nums}
.library-switcher{margin-bottom:12px}.library-panel{border:1px solid #303740;background:#15191e;border-radius:13px;padding:12px;min-width:0}
.library-panel-head{display:flex;align-items:flex-start;justify-content:space-between;gap:12px;margin-bottom:10px}.library-panel-head b{font-size:14px}.library-panel-head p{margin:3px 0 0;font-size:11px}
#zf{display:block;width:100%;height:min(76vh,900px);min-height:610px;border:0;border-radius:9px;background:#111417}
.library-filters{margin:12px 0;align-items:end}.library-filters label{font-size:11px;color:var(--mut)}.library-filters select{display:block;margin-top:4px;min-width:170px}
.approved-shot-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(230px,1fr));gap:10px;margin-top:12px}
.library-advanced{margin-top:12px;padding:13px 16px}.library-advanced>summary{cursor:pointer;font-weight:700;color:#c5cbd3}
.library-model-tables{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px;margin-top:12px}
.video-review-toolbar{display:grid;grid-template-columns:minmax(180px,1fr) minmax(150px,.65fr) minmax(210px,1.2fr) auto;gap:9px;align-items:end;padding:12px;border:1px solid #303740;background:#171b20;border-radius:11px;margin:12px 0}
.video-review-toolbar label{font-size:11px;color:var(--mut)}.video-review-toolbar select,.video-review-toolbar input{display:block;width:100%;margin-top:4px}
.video-review-summary{display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin:8px 0 12px}.video-review-summary .pill{padding:5px 9px}
.video-card{display:flex;flex-direction:column;gap:9px}.video-card .video-card-player{width:100%;height:clamp(250px,36vw,440px);object-fit:contain;background:#070809;border-radius:9px;display:block}.video-card .video-card-copy{flex:1;min-width:0}.video-card .video-card-actions{display:flex;gap:7px;flex-wrap:wrap}.video-card .video-card-meta{font-size:11px;color:var(--mut);line-height:1.55}.video-card .video-card-status{display:flex;align-items:center;justify-content:space-between;gap:8px}
.video-card .btn{min-height:36px}.video-card .btn.primary-review{background:#263c52;border:1px solid #42627f}
.caption-toolbar,.caption-filters,.caption-bulkbar,.caption-quick-launch{border-radius:11px}.caption-summary{margin:14px 0}.caption-stat{padding:13px 14px}.caption-stat b{font-size:24px}.caption-item{display:flex;flex-direction:column;gap:3px}.caption-item h3{margin:7px 0 3px;color:#aeb9c6;font-size:11px;text-transform:uppercase;letter-spacing:.04em}.caption-item .caption-copy{padding:8px 10px;background:#11151a;border-radius:8px}.caption-item .caption-screen{color:#f3f6fa;font-size:15px}.caption-item .caption-hashtags{padding:4px 2px}.caption-item-head{align-items:center}
.caption-quick-progress-track{height:6px;border-radius:99px;background:#0d1116;border:1px solid #2d3540;overflow:hidden;margin-top:8px}.caption-quick-progress-track i{display:block;height:100%;width:0;background:linear-gradient(90deg,#3988c6,#6dbb9a);transition:width .18s ease}
@media(max-width:900px){.video-review-toolbar{grid-template-columns:1fr 1fr}.library-summary{grid-template-columns:repeat(2,minmax(0,1fr))}.library-model-tables{grid-template-columns:1fr}}
@media(max-width:720px){.page-heading>.row{justify-content:flex-start}.library-panel{padding:9px}.library-panel-head{display:block}.library-panel-head>.btn{margin-top:8px}#zf{height:1000px;min-height:780px}.video-review-toolbar{grid-template-columns:1fr}.video-review-toolbar>*{width:100%}.video-card .video-card-player{height:min(70vh,560px)}.library-filters{align-items:stretch}.library-filters label{flex:1;min-width:130px}.library-filters select{width:100%;min-width:0}}

/* Pipeline workspace inspired by a run-inspector: run list, execution graph, metadata and console. */
.pipeline-toolbar{display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;margin-bottom:12px}
.pipeline-toolbar h2{margin:0}.pipeline-toolbar .mut{margin-top:4px}
.pipeline-toolbar-controls{display:flex;align-items:center;gap:8px;flex-wrap:wrap}
.pipeline-toolbar-controls input,.pipeline-toolbar-controls select{min-width:145px}
.pl-shell{display:grid;grid-template-columns:minmax(230px,280px) minmax(330px,1fr) minmax(220px,260px);grid-template-rows:minmax(390px,1fr) minmax(190px,230px);gap:9px;min-height:640px}
.pl-panel{background:#111317;border:1px solid #282d35;border-radius:10px;min-width:0;min-height:0;overflow:hidden}
.pl-runs-panel{grid-column:1;grid-row:1 / span 2;display:flex;flex-direction:column}
.pl-graph-panel{grid-column:2;grid-row:1;display:flex;flex-direction:column}
.pl-info-panel{grid-column:3;grid-row:1;overflow:auto}
.pl-console-panel{grid-column:2 / 4;grid-row:2;display:flex;flex-direction:column}
.pl-panel-head{padding:11px 13px;border-bottom:1px solid #282d35;display:flex;align-items:center;justify-content:space-between;gap:8px;font-size:12px;font-weight:700;letter-spacing:.04em;color:#dce6f4;text-transform:uppercase}
.pl-panel-head small{font-weight:400;color:var(--mut);text-transform:none;letter-spacing:0}
.pl-run-list{overflow:auto;padding:7px;flex:1}
.pl-run-card{display:block;width:100%;text-align:left;background:#181b21;color:var(--fg);border:1px solid transparent;border-radius:7px;padding:11px;margin:4px 0;cursor:pointer}
.pl-run-card:hover{border-color:#48576a}.pl-run-card.selected{background:#1b3049;border-color:#76aef7}
.pl-run-card .run-top{display:flex;justify-content:space-between;align-items:center;gap:7px}.pl-run-card strong{font-size:13px;overflow-wrap:anywhere}
.run-meta{font-size:11px;color:var(--mut);margin-top:6px;line-height:1.45}
.pill{display:inline-flex;align-items:center;white-space:nowrap;border-radius:20px;padding:3px 8px;font-size:10px;background:#343941;color:#e5e7eb}
.pill.ok{background:#164b2d;color:#b8f5ce}.pill.error{background:#5b2020;color:#ffd2d2}.pill.running{background:#173f5c;color:#c7e9ff}.pill.warning{background:#594719;color:#ffedbb}.pill.cancelled{background:#41434a;color:#ddd}
.pl-graph-scroll{flex:1;overflow:auto;padding:18px 12px;display:flex;justify-content:center;align-items:flex-start;background:radial-gradient(ellipse at center,#141a23 0%,#101318 70%)}
.pl-graph{width:min(100%,520px);display:flex;flex-direction:column;align-items:center;padding:4px 0 18px}
.pl-empty{color:var(--mut);text-align:center;padding:36px 15px;font-size:13px;max-width:420px;line-height:1.6}
.pl-node-wrap{width:min(100%,330px);display:flex;flex-direction:column;align-items:center}
.pl-connector{height:32px;width:2px;background:#687789;position:relative;flex:0 0 auto}.pl-connector::after{content:"";position:absolute;left:-4px;bottom:-1px;border-left:5px solid transparent;border-right:5px solid transparent;border-top:7px solid #9aa8b8;width:0;height:0}
.pl-node{display:block;width:100%;padding:0;text-align:left;border:1px solid #1689e8;border-radius:6px;overflow:hidden;color:#f5faff;background:#087fd2;cursor:pointer;box-shadow:0 4px 12px #0005}
.pl-node:hover{filter:brightness(1.12)}.pl-node.selected{outline:2px solid #b7d8ff;outline-offset:2px}
.pl-node-main{display:flex;align-items:center;gap:9px;padding:12px 13px 10px}.pl-node-icon{width:24px;height:24px;border-radius:50%;background:#ffffff24;display:grid;place-items:center;font-size:12px;flex:0 0 auto}
.pl-node-title{font-size:13px;font-weight:700;overflow-wrap:anywhere}.pl-node-sub{font-size:10px;opacity:.82;margin-top:3px}
.pl-node-foot{display:flex;justify-content:space-between;align-items:center;gap:8px;padding:5px 10px;background:#005fa9;font-size:10px;color:#e7f4ff}
.pl-node.ok{background:#087fcf;border-color:#178eea}.pl-node.error{background:#8c3030;border-color:#b54b4b}.pl-node.running{background:#17649a;border-color:#57b8ff}.pl-node.warning,.pl-node.skipped{background:#796021;border-color:#a88b3b}
.pl-info-block{padding:12px 13px;border-bottom:1px solid #282d35}.pl-info-block:last-child{border-bottom:0}.pl-info-block h4{font-size:10px;letter-spacing:.05em;color:#90bdf4;margin:0 0 9px;text-transform:uppercase}
.pl-kv{display:flex;justify-content:space-between;gap:10px;font-size:11px;padding:4px 0;color:#cbd1da}.pl-kv span:first-child{color:var(--mut)}.pl-kv span:last-child{text-align:right;overflow-wrap:anywhere}
.pl-artifact{font-size:11px;padding:5px 0;border-bottom:1px solid #242a32;overflow-wrap:anywhere}.pl-artifact:last-child{border:0}
.pl-stage-detail{font-size:11px;color:var(--mut);line-height:1.5;overflow-wrap:anywhere}
.pl-console-tabs{display:flex;align-items:center;gap:5px;padding:7px 10px;border-bottom:1px solid #303640;background:#20242b}
.pl-console-tabs button{border:0;border-radius:5px;padding:6px 10px;background:transparent;color:#bec8d5;font-size:11px;cursor:pointer}
.pl-console-tabs button.active{background:#125ea6;color:#fff}.pl-console-tabs .console-title{font-weight:700;color:#e6edf6;margin-right:auto;font-size:12px}
.pl-console-content{padding:9px 12px;overflow:auto;flex:1;background:#0d1014;font:11px ui-monospace,Consolas,monospace;color:#d2d7df;white-space:pre-wrap;overflow-wrap:anywhere}
.pl-log{display:grid;grid-template-columns:75px 58px 1fr;gap:8px;padding:3px 0;border-bottom:1px solid #20252c}.pl-log-time{color:#8794a5}.pl-log-source{color:#8ab9ed}.pl-log.error{color:#ff9c9c}.pl-log.warning{color:#f3d28a}
.pl-quiet{color:var(--mut);font-size:12px;padding:12px 2px}
@media(max-width:1050px){.pl-shell{grid-template-columns:minmax(210px,250px) minmax(0,1fr);grid-template-rows:minmax(360px,1fr) auto minmax(180px,220px)}.pl-runs-panel{grid-column:1;grid-row:1 / span 3}.pl-graph-panel{grid-column:2;grid-row:1}.pl-info-panel{grid-column:2;grid-row:2;max-height:240px}.pl-console-panel{grid-column:2;grid-row:3}}
@media(max-width:720px){.pl-shell{display:flex;flex-direction:column;min-height:0}.pl-runs-panel{min-height:230px;max-height:300px}.pl-graph-panel{min-height:380px}.pl-info-panel{max-height:none}.pl-console-panel{min-height:190px}.pipeline-toolbar-controls{width:100%}.pipeline-toolbar-controls input{flex:1}}
 .test-layout{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px;align-items:start}
.test-card{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:17px;min-width:0}
.test-card h3{margin:0 0 7px;font-size:15px}.test-card p{margin:6px 0 12px}.test-actions{display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin-top:12px}
.diag-summary{display:flex;gap:8px;flex-wrap:wrap;margin:12px 0}.diag-count{padding:6px 10px;border-radius:8px;background:#25292e;font-size:12px}.diag-checks{display:grid;grid-template-columns:repeat(auto-fill,minmax(245px,1fr));gap:8px;margin-top:12px}
.diag-check{background:#171a1e;border:1px solid #30353c;border-radius:9px;padding:11px}.diag-check h4{font-size:12px;margin:0 0 6px}.diag-check p{font-size:12px;line-height:1.45;margin:0;color:#bdc3cc}.diag-check .diag-fix{font-size:11px;color:#8e98a4;margin-top:7px}.diag-state{display:inline-flex;font-size:10px;font-weight:750;border-radius:20px;padding:3px 7px;margin-bottom:7px}.diag-state.ok{color:#b6f3c9;background:#16452a}.diag-state.warning{color:#ffe0a2;background:#59451c}.diag-state.error{color:#ffc4c4;background:#5a2525}.diag-state.skipped{color:#bdc4ce;background:#343941}
.test-note{border-left:3px solid #d5a448;background:#282315;padding:10px 12px;border-radius:7px;color:#ebd9b4;font-size:12px;line-height:1.5}
.ask{border-left:4px solid var(--ac)}.ask.opt{border-left-color:#555}h2{margin:4px 0 12px;font-size:20px}a{color:#5dade2}ul{margin:6px 0;padding-left:20px}
@media(max-width:900px){.app-shell{grid-template-columns:205px minmax(0,1fr)}.sidebar{padding-left:8px;padding-right:8px}.topbar{padding:10px 16px}main{padding:20px 16px 46px}}
@media(max-width:720px){.app-shell{display:block}.sidebar{position:relative;top:auto;width:100%;height:auto;max-height:none;padding:10px 10px 6px;border-right:0;border-bottom:1px solid var(--line)}.brand{padding:2px 8px 8px;font-size:17px}.brand small{display:inline;margin-left:8px}.side-scroll{display:flex;gap:8px;overflow-x:auto;overflow-y:hidden;padding-bottom:5px}.side-group{display:flex;align-items:center;gap:3px;margin:0;padding:0 7px 0 0;border-right:1px solid #30343a;flex:0 0 auto}.side-label{display:none}.side-link{width:auto;white-space:nowrap;margin:0;padding:8px 10px;font-size:12px}.side-icon{display:none}.side-more{margin:0;padding:0;border:0;flex:0 0 auto;align-self:center}.side-more summary{white-space:nowrap;padding:8px 10px}.side-more[open]{position:relative}.side-more[open] .side-group{display:flex;position:absolute;top:34px;right:0;z-index:20;background:#1a1d21;border:1px solid #343a42;border-radius:10px;padding:8px;box-shadow:0 10px 30px #0009;flex-direction:column;align-items:stretch;min-width:190px}.side-footer{display:flex;align-items:center;border:0;padding:0;margin:0 0 0 auto;gap:5px}.side-footer .side-link{font-size:11px;padding:7px 8px}.side-footer .side-meta{display:none}.topbar{position:static;min-height:46px;padding:7px 12px}.topbar-kicker{display:none}.topbar-title{margin:0}.topbar .local-pill{display:none}main{padding:15px 11px 40px}.test-layout{grid-template-columns:1fr}}

/* Unified review workbench: consistent surfaces, readable metadata and predictable controls. */
:root{--review-bg:#11161c;--review-panel:#181e25;--review-panel-raised:#202832;--review-stroke:#303b47;--review-text:#edf3f8;--review-muted:#9ba9b7;--review-blue:#6eb7ee;--review-green:#55c58a;--review-red:#e07070}
body{font-family:Inter,ui-sans-serif,system-ui,-apple-system,'Segoe UI',sans-serif;letter-spacing:0;line-height:1.48}
main{max-width:1640px;padding-top:22px}
.page-heading{align-items:center;margin-bottom:16px}
.page-heading h1,.page-heading h2{letter-spacing:-.03em}
.card,.library-panel,.pl-panel,.caption-item,.vid{border:1px solid var(--review-stroke);box-shadow:0 10px 28px #00000014}
.card{background:linear-gradient(180deg,#1d232b 0%,#191e25 100%);border-radius:13px}
.card>h2:first-child,.card>h3:first-child{margin-top:0}
.btn,.big,button{border-radius:9px;font-weight:650;letter-spacing:.005em}
.btn{background:#293440;border:1px solid #3b4856;color:#edf3f8}
.btn.yes,.yes{background:#164f38;border:1px solid #287b55;color:#d9ffea}
.btn.no,.no{background:#5b292d;border:1px solid #8a4148;color:#ffe4e4}
.big{background:#275d87;border:1px solid #387fb2;color:#fff;box-shadow:0 4px 12px #0002}
input[type=text],input[type=number],input[type=search],input[type=password],input[type=file],textarea,select{background:#10151b;border-color:#3a4653;color:#edf3f8;border-radius:9px;min-height:38px}
input::placeholder,textarea::placeholder{color:#788694}
label{line-height:1.45}
section>h2:first-child{font-size:25px;letter-spacing:-.035em;margin:2px 0 15px}
section>h3{font-size:16px;letter-spacing:-.01em}
section table{border-collapse:separate;border-spacing:0;border-radius:11px;overflow:hidden}
section table thead th{background:#202832;color:#cbd7e2;font-size:11px;text-transform:uppercase;letter-spacing:.06em}
section table td,section table th{padding:10px 11px;border-bottom:1px solid #2c3540}
section table tbody tr:hover{background:#20283266}
.review-switcher{background:#151b22;border-color:#303b47;gap:4px;padding:4px}
.review-switcher button{padding:9px 15px;border-radius:8px;color:#aab8c6}
.review-switcher button.active{background:#263e54;color:#f1f8ff;box-shadow:inset 0 0 0 1px #41698a}
.caption-toolbar{padding:14px;background:#151b22;border:1px solid #303b47;border-radius:12px}
.caption-toolbar label,.video-review-toolbar label,.library-filters label{font-size:11px;font-weight:700;color:#b8c5d2;letter-spacing:.02em}
.caption-toolbar .big{min-height:42px;font-size:13px;padding:10px 16px}
.caption-summary{gap:10px}
.caption-stat,.library-stat{background:#151b22;border-color:#303b47;border-radius:12px;padding:13px 15px}
.caption-stat b,.library-stat b{font-size:25px;letter-spacing:-.03em}
.caption-stat span,.library-stat span{font-size:11px;color:#9eacba}
.caption-filters{padding:10px;background:#151b22;border:1px solid #303b47;border-radius:12px}
.caption-item{background:#1b222a;border-radius:12px;padding:15px}
.caption-item.pending{border-left:3px solid #c69b52}
.caption-item.approved{border-left:3px solid #4fb987}
.caption-item.rejected{border-left:3px solid #c86a70;opacity:.82}
.caption-item .caption-copy{background:#11171e;border:1px solid #2d3742;border-radius:9px;padding:10px 12px}
.caption-item .caption-screen{font-size:16px}
.caption-item .caption-hashtags{color:#89bde7}
.caption-bulkbar{background:#131920;border-color:#354252;box-shadow:0 12px 30px #0005;backdrop-filter:blur(12px)}
.caption-quick-shell{background:#171e26;border-color:#394858}
.caption-quick-card{background:#10161d;border-color:#354251}
.library-panel{background:#171d24;border-radius:13px}
.library-panel-head{padding-bottom:10px;border-bottom:1px solid #303a45}
#zf{background:#10151b;border:1px solid #303a45;border-radius:11px}
.video-review-toolbar{background:#151b22;border-color:#303b47;border-radius:12px}
.video-card{background:#1a2028;border-color:#303b47;border-radius:13px;padding:12px}
.video-card .video-card-player{border:1px solid #252f39;background:#070a0e;border-radius:10px;height:clamp(280px,35vw,470px)}
.video-card .video-card-status b{font-size:14px;letter-spacing:-.01em}
.video-card .video-card-meta{color:#9eacba}
.video-card .video-card-actions{padding-top:8px;border-top:1px solid #303a45}
#vids{grid-template-columns:repeat(auto-fill,minmax(min(100%,360px),460px));justify-content:start;align-items:start}
#rv{background:#080b0f}
#rv .rv-stage{border-color:#303b47;background:#05080b}
#rvv{object-fit:contain;object-position:center center;max-width:100%;max-height:100%}
#rv .rv-details{background:#111820;border:1px solid #303b47;border-radius:13px;padding:10px 13px}
#rv .rv-actions .btn{min-height:40px}
#rv-mute-btn[aria-pressed="false"]{background:#164f38;border-color:#287b55;color:#d9ffea}#rv-mute-btn[aria-pressed="true"]{background:#202832;border-color:#384553;color:#cbd6e1}
#rv:fullscreen{padding:10px 14px;gap:7px}
#rv:fullscreen .rv-stage{min-height:0}
#rv:fullscreen #rvv{width:100%;height:100%;max-width:100%;max-height:100%;object-fit:contain;object-position:center}
#rv:fullscreen .rv-details{width:min(100%,1180px);max-height:32dvh;overflow:auto;flex-shrink:0}
#rv:fullscreen .rv-keys{font-size:10px}
@media(max-width:900px){main{padding:17px 14px 40px}.page-heading{align-items:flex-start}.caption-summary{grid-template-columns:repeat(2,minmax(0,1fr))}}
@media(max-width:720px){main{padding:14px 10px 34px}.caption-toolbar{grid-template-columns:1fr 100px}.caption-summary{grid-template-columns:repeat(2,minmax(0,1fr))}.caption-bulkbar{position:static}.video-card .video-card-player{height:min(68vh,520px)}#rv{padding:7px}#rv:fullscreen .rv-details{max-height:38dvh}#rv:fullscreen .rv-stage{flex:1 1 0}}
</style>
<div class="app-shell">
<aside class="sidebar">
 <div class="brand">LaVide<small>LOCAL CREATOR WORKSPACE</small></div>
 <div class="side-scroll">
  <div class="side-group"><div class="side-label">PRACOVNÝ TOK</div>
   <button class="side-link" data-t="stav"><span class="side-icon">⌂</span>Prehľad</button>
   <button class="side-link" data-t="tyzden"><span class="side-icon">✦</span>Vytvárať videá</button>
   <button class="side-link" data-t="videa"><span class="side-icon">✓</span>Kontrola videí</button>
   <button class="side-link" data-t="zabery"><span class="side-icon">▧</span>Knižnica záberov</button>
   <button class="side-link" data-t="buffer"><span class="side-icon">↗</span>Publikovanie</button>
  </div>
  <div class="side-group"><div class="side-label">PREHĽAD PRÁCE</div>
   <button class="side-link" data-t="pipeline"><span class="side-icon">⑂</span>Pipeline a história</button>
  </div>
  <details class="side-more" id="more-tools"><summary>Ďalšie nástroje</summary>
   <div class="side-group">
    <button class="side-link" data-t="testlab"><span class="side-icon">⌕</span>Kontrola a testovanie</button>
    <button class="side-link" data-t="metriky"><span class="side-icon">▥</span>Výkonnosť</button>
    <button class="side-link" data-t="mobil"><span class="side-icon">▣</span>Exporty do mobilu</button>
    <button class="side-link" data-t="automat"><span class="side-icon">⟳</span>Automatizácia<span id="nau" class="badge" hidden></span></button>
    <button class="side-link" data-t="model"><span class="side-icon">◉</span>Model a interné nastavenia</button>
    <button class="side-link" data-t="audit"><span class="side-icon">⌁</span>Audit projektu<span id="na" class="badge" hidden></span></button>
    <button class="side-link" data-t="zamietnute"><span class="side-icon">⊘</span>Zamietnuté zábery</button>
    <button class="side-link" data-t="bezpecnost"><span class="side-icon">◇</span>Bezpečnosť obsahu</button>
    <button class="side-link" data-t="dennik"><span class="side-icon">≡</span>Starší denník</button>
    <button class="side-link" data-t="dotazy"><span class="side-icon">?</span>Otvorené požiadavky<span id="nd" class="badge" hidden></span></button>
   </div>
  </details>
 </div>
 <div class="side-footer">
  <button class="side-link" data-t="nastavenie"><span class="side-icon">⚙</span>Nastavenia<span id="ns" class="badge" hidden></span></button>
  <button class="side-link" onclick="stlmVsetko()" title="Pozastaví a stlmí všetky prehrávače" aria-label="Stlmiť všetky prehrávače">♫ Stlmiť</button>
  <button class="side-link" id="off" title="Vypnúť panel">Vypnúť</button>
  <div class="side-meta" id="ver"></div>
 </div>
</aside>
<div class="workspace">
 <header class="topbar"><div><div class="topbar-kicker">LOCAL WORKSPACE</div><div class="topbar-title" id="page-context">Pracovný priestor</div></div><div class="topbar-actions"><button class="job-status-pill" id="job-status-pill" type="button" hidden onclick="tab('pipeline')" title="Otvoriť priebeh úlohy v Pipeline"></button><span class="local-pill">● Beží lokálne</span></div></header>
<main>
<section id="stav">
<div class="page-heading"><div><div class="eyebrow">LAVIDE WORKSPACE</div><h1>Prehľad</h1><p class="mut">Jedno miesto na spustenie, kontrolu a sledovanie práce. Najprv testuj lokálne; publikovanie je samostatný krok.</p></div><span class="live-state">● Beží lokálne</span></div>
<div class="home-live card" id="home-live"><b>Kontrola stavu</b><p class="mut">Načítavam stav projektu…</p></div>
<div class="home-quick-grid">
 <button class="home-action" onclick="tab('tyzden')"><span class="home-action-icon">✦</span><span><b>Vytvoriť video</b><small>Spustiť testovaciu vzorku alebo dávku</small></span><span class="home-arrow">→</span></button>
 <button class="home-action" onclick="tab('videa')"><span class="home-action-icon">✓</span><span><b>Skontrolovať videá</b><small>Prehrať a schváliť výsledky</small></span><span class="home-arrow">→</span></button>
 <button class="home-action" onclick="tab('zabery')"><span class="home-action-icon">▧</span><span><b>Spravovať knižnicu</b><small>Lokálne klipy a ich import</small></span><span class="home-arrow">→</span></button>
 <button class="home-action" onclick="tab('buffer')"><span class="home-action-icon">↗</span><span><b>Publikovanie</b><small>Náhľad plánu a Buffer fronta</small></span><span class="home-arrow">→</span></button>
</div>
<div class="home-tools card"><div><b>Skontrolovať, či všetko funguje</b><p class="mut">Lokálna kontrola nevolá API. Testovací render vytvorí jedno video, ale nič nepublikuje.</p></div><div class="row"><button class="btn yes" onclick="tab('testlab')">Otvoriť testovacie centrum</button><button class="btn" onclick="tab('pipeline')">Zobraziť Pipeline</button></div></div>
<div class="home-metrics"><div class="home-metric"><small>Footage klipy</small><b id="home-clips">—</b></div><div class="home-metric"><small>Čaká na kontrolu</small><b id="home-review">—</b></div><div class="home-metric"><small>V Buffer fronte</small><b id="home-queued">—</b></div><div class="home-metric"><small>Práve beží</small><b id="home-running">Nie</b></div></div>
<details class="card home-system-details"><summary>Technický stav a staršie nástroje</summary>
 <div class="card" id="st-ver"></div><div class="card" id="st-beh"></div>
 <div class="card" id="st-blok" hidden></div><div class="card" id="st-odh"></div>
 <div class="grid" style="margin-bottom:12px"><div class="card" id="st-kat"></div><div class="card" id="st-dav"></div></div>
 <div class="card" id="st-cis"></div><div class="card" id="st-err"></div>
</details>
<div class="mut" id="st-cas" style="margin-top:10px"></div></section>
<section id="pipeline">
<div class="pipeline-toolbar">
 <div><h2>Pipeline</h2><p class="mut">Prehľad behov, vykonaných krokov, výstupov a logov. Vyber beh vľavo a skontroluj jeho priebeh.</p></div>
 <div class="pipeline-toolbar-controls"><input id="pl-filter" type="text" placeholder="Hľadať beh…" aria-label="Hľadať beh"><select id="pl-status-filter" aria-label="Filtrovať podľa stavu"><option value="all">Všetky stavy</option><option value="running">Beží</option><option value="ok">Hotovo</option><option value="error">Chyba</option><option value="warning">Upozornenie</option></select><button class="btn" onclick="loadPipeline()">Obnoviť</button></div>
</div>
<div class="pl-shell">
 <aside class="pl-panel pl-runs-panel"><div class="pl-panel-head"><span>Zoznam behov</span><small id="pl-count">0 behov</small></div><div id="pl-runs" class="pl-run-list"><div class="pl-quiet">Načítavam behy…</div></div></aside>
 <div class="pl-panel pl-graph-panel"><div class="pl-panel-head"><span id="pl-graph-title">Priebeh krokov</span><span id="pl-graph-status"><small>Vyber beh</small></span></div><div class="pl-graph-scroll"><div id="pl-graph" class="pl-graph"><div class="pl-empty">Po spustení úlohy sa tu zobrazí graf jednotlivých krokov pipeline.</div></div></div></div>
 <aside class="pl-panel pl-info-panel"><div class="pl-panel-head"><span>Informácie o behu</span><small id="pl-info-status">—</small></div><div id="pl-info"><div class="pl-empty">Vyber beh v zozname.</div></div></aside>
 <div class="pl-panel pl-console-panel"><div class="pl-console-tabs"><span class="console-title" id="pl-console-title">Podrobnosti behu</span><button class="active" data-pl-console="logs" onclick="setPipelineConsole('logs')">Logy</button><button data-pl-console="artifacts" onclick="setPipelineConsole('artifacts')">Výstupy</button><button data-pl-console="context" onclick="setPipelineConsole('context')">Vstupy</button></div><div id="pl-console" class="pl-console-content">Zatiaľ bez logov.</div></div>
</div></section>
<section id="testlab"><div class="row" style="align-items:flex-start;justify-content:space-between;gap:12px"><div><h2>Testovacie centrum</h2><p class="mut">Najprv skontroluj lokálne predpoklady, potom vytvor jednu skúšobnú vzorku. Publikovanie je vždy samostatný krok.</p></div><span class="pill ok">Lokálne testy bez AI API</span></div>
<div class="test-layout">
 <div class="test-card"><h3>1. Kontrola pripravenosti</h3><p class="mut">Overí Python knižnice, FFmpeg, konfiguráciu, skladbu, footage katalóg a priečinky. Kontrola je lokálna: nevolá internetové API a nemení médiá ani konfiguráciu. Výsledok uloží do histórie Pipeline.</p><div class="test-actions"><button class="big" onclick="runPreflight()" id="preflight-btn">Spustiť kontrolu</button><span class="mut" id="preflight-time"></span></div><div id="diag-summary" aria-live="polite" class="mut" style="margin-top:10px">Kontrola ešte nebola spustená.</div><div id="diag-checks" class="diag-checks"></div></div>
 <div class="test-card"><h3>2. Vyrenderovať skúšobné video</h3><p class="mut">Vytvorí jednu lokálnu skúšobnú vzorku z vybranej piesne. Nevolá Buffer ani TikTok, nič nepublikuje a nespúšťa Git synchronizáciu. Vytvorí však lokálne výstupy a aktualizuje pracovné captions/hooky pre danú skladbu.</p><div class="test-actions"><label>Pieseň<br><select id="test-song" onchange="updateSongActionAvailability()" style="min-width:180px;margin-top:5px"></select></label><button class="big" onclick="testRender()" id="test-render-btn">Vyrenderovať 1 video</button></div><div class="mut" id="test-song-catalog-status" role="status" aria-live="polite" style="margin-top:7px"></div><div class="mut" id="test-render-state" style="margin-top:10px">Po dokončení nájdeš výsledok v Kontrole videí a priebeh v Pipeline.</div></div>
 <div class="test-card"><h3>3. Buffer – read-only kontrola</h3><p class="mut">Načíta dostupné kanály a vypočíta, čo by sa naplánovalo. Nevytvára príspevky, nenahráva videá a nemení Buffer frontu. Vyžaduje Buffer API key.</p><div class="test-actions"><button class="btn" onclick="bfPreview()" id="test-buffer-preview">Náhľad Buffer plánu</button><button class="btn" onclick="tab('buffer')">Otvoriť Publishing</button></div><p class="mut">Toto je jediné tlačidlo v Test Centre, ktoré kontaktuje externú službu. Je read-only.</p></div>
 <div class="test-card"><h3>4. Reálny publikačný krok</h3><p class="mut">Skutočné plánovanie príspevkov nie je test. Najprv skontroluj video, caption a plán. Až potom použi Doplniť frontu v Publishing.</p><div class="test-note">Bezpečné poradie: kontrola pripravenosti → jedna testovacia vzorka → ručná kontrola videa → Buffer náhľad → až potom skutočné plánovanie.</div><div class="test-actions"><button class="btn" onclick="tab('pipeline')">Otvoriť históriu behov</button><button class="btn" onclick="tab('videa')">Otvoriť Review</button></div></div>
</div></section>
<section id="nastavenie"><h2>Prvé nastavenie</h2>
<p class="mut">Nastav iba služby, ktoré chceš používať. Lokálna knižnica v <code>footage/library/</code>, autocut a render fungujú bez Pixabay/Pexels. Buffer nastav iba vtedy, keď chceš publikovať cez Buffer.</p>
<div class="card" id="k-pixabay"><h3>Voliteľné: Pixabay / Pexels (staré stock sťahovanie) <span class="st"></span></h3>
<p class="mut">Tento kľúč nepotrebuješ na import lokálnych klipov, autocut ani renderovanie. Zadaj ho iba vtedy, keď chceš samostatne spustiť voliteľné sťahovanie stock záberov.</p>
<ol><li>Na <a href="https://pixabay.com/accounts/register/" target="_blank">pixabay.com</a> si založ účet (zadarmo) a prihlás sa.</li><li>Otvor <a href="https://pixabay.com/api/docs/" target="_blank">pixabay.com/api/docs</a>, kľúč je v časti <b>Parameters → key</b>. Skopíruj ho sem.</li></ol>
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

<section id="zabery">
<div class="page-heading"><div><div class="eyebrow">KNIŽNICA / MODEROVANIE</div><h1>Knižnica záberov</h1><p class="mut">Najprv odhlasuj použiteľnosť, potom spravuj schválené klipy a ich signály pre výber.</p></div><div class="row"><button class="btn yes" onclick="run('library-import')">＋ Importovať klipy</button><button class="btn" onclick="post('/api/otvor',{co:'library'})">Otvoriť priečinok</button></div></div>
<div class="library-summary" id="library-summary">
 <div class="library-stat"><span>V katalógu</span><b id="lib-total">—</b></div><div class="library-stat"><span>Čaká na hlas</span><b id="lib-pending">—</b></div><div class="library-stat"><span>Schválené</span><b id="lib-approved">—</b></div><div class="library-stat"><span>Zamietnuté</span><b id="lib-rejected">—</b></div>
</div>
<div class="review-switcher library-switcher" role="tablist" aria-label="Pracovné plochy knižnice záberov">
 <button id="library-tab-vote" class="active" type="button" role="tab" aria-selected="true" onclick="libraryTab('vote')">Rýchle hlasovanie</button>
 <button id="library-tab-approved" type="button" role="tab" aria-selected="false" onclick="libraryTab('approved')">Schválené klipy</button>
 <button id="library-tab-model" type="button" role="tab" aria-selected="false" onclick="libraryTab('model')">Model a signály</button>
</div>
<div id="library-vote-panel" class="library-panel">
 <div class="library-panel-head"><div><b>Moderovanie záberov</b><p class="mut">Zvukové nastavenie sa zdieľa s kontrolou videí. D = ÁNO · A = NIE · S = preskočiť · W = späť.</p></div><button class="btn" type="button" onclick="libraryRefreshVote()">Obnoviť frontu</button></div>
 <iframe id="zf" src="about:blank" title="Rýchle hlasovanie a tematické štítky" allow="fullscreen" allowfullscreen></iframe>
</div>
<div id="library-approved-panel" class="library-panel" style="display:none">
 <div class="library-panel-head"><div><b>Schválené zábery</b><p class="mut">Klipy, ktoré môžu vstupovať do automatického výberu.</p></div><span class="mut" id="schsum"></span></div>
 <div class="row library-filters"><label>Zdroj<br><select id="schz" onchange="loadSchv()"><option value="">Všetky zdroje</option><option value="archive">Archív</option><option value="stock">Stock</option><option value="vlastne">Vlastné</option><option value="library">Lokálna knižnica</option></select></label><label>Nika<br><select id="schn" onchange="loadSchv()"><option value="">Všetky niky</option></select></label><button class="btn" type="button" onclick="loadSchv()">Obnoviť</button></div>
 <div class="mut" id="schpocty" style="font-size:12px"></div><div id="schlist" class="approved-shot-grid"></div>
</div>
<div id="library-model-panel" class="library-panel" style="display:none">
 <div class="library-panel-head"><div><b>Model výberu záberov</b><p class="mut">Prehľad zdrojov, hlasov a neskorších výkonnostných signálov.</p><span class="mut" id="zmsum"></span></div><button class="btn" type="button" onclick="loadZm()">Obnoviť model</button></div>
 <div id="zmstah" class="mut"></div><div class="library-model-tables"><table><tbody id="zmzdr"></tbody></table><table><tbody id="zmdot"></tbody></table></div>
</div>
<details class="card library-advanced"><summary>Pokročilé nástroje na získavanie záberov</summary>
 <p class="mut">Downloader a staré získavanie záberov sú oddelené od lokálnej knižnice. Nespustia sa automaticky pri renderovaní.</p>
 <div class="row"><button class="btn" onclick="run('zabery')">Spustiť staré získavanie (voliteľné)</button><button class="btn" onclick="post('/api/otvor',{co:'kapelove'})">Kapelové zábery</button><button class="btn" onclick="post('/api/otvor',{co:'ambientne'})">Ambientné zábery</button></div>
</details>
</section>
<section id="tyzden">
<div class="page-heading"><div><div class="eyebrow">01 / TVORBA</div><h1>Vytvárať videá</h1><p class="mut">Začni jedným testovacím videom. Keď výsledok vyzerá dobre, spusti celú dávku.</p></div></div>
<div class="create-card card">
 <div class="create-step"><span class="step-number">1</span><div><h3>Vyber pieseň</h3><p class="mut">Použije sa jej text, audio, hooky a tvoja lokálna footage knižnica.</p></div></div>
 <div class="create-controls"><label for="song">Pieseň</label><select id="song" onchange="vzStav();updateSongActionAvailability();if($('beat-editor')?.open)loadBeatEditor(true)"></select></div>
 <div class="mut" id="song-catalog-status" role="status" aria-live="polite" style="margin-top:7px"></div>
 <details class="card beat-editor" id="beat-editor" ontoggle="if(this.open)loadBeatEditor();else $('beat-audio')?.pause()">
  <summary><span><b>♪ Audio & beat alignment</b><small class="mut">Nastav BPM, prvý skutočný beat po intre alebo označ presné beaty ručne.</small></span><span class="beat-summary" id="beat-summary">Načítať rytmus</span></summary>
  <div class="beat-editor-body">
   <div class="beat-topline"><div><label for="beat-audio"><b>Audio piesne</b></label><div class="mut" id="beat-audio-name">Vyber pieseň s audio súborom.</div></div><div class="beat-actions"><button class="btn" type="button" id="beat-detect" onclick="beatAutoDetect()">✦ Odhadnúť BPM</button><button class="btn" type="button" onclick="loadBeatEditor(true)">Obnoviť</button></div></div>
   <audio id="beat-audio" controls preload="metadata"></audio>
   <div class="beat-audition">
    <div><div class="beat-audition-main"><label class="beat-metro-toggle"><input id="beat-metro-toggle" type="checkbox" onchange="beatMetroToggle()"> Počuť metronóm počas prehrávania</label><span class="beat-audition-note">Prvá doba v takte má vyšší klik. Zvuk sa mieša s piesňou a neukladá sa do exportu.</span></div></div>
    <div class="beat-audition-side"><label class="beat-volume">Hlasitosť <input id="beat-metro-volume" type="range" min="0" max="1" step="0.05" value="0.8" oninput="beatMetroVolumeChanged()"></label><button class="btn beat-test-click" type="button" onclick="beatMetroTestClick()">▶ Test klik</button></div>
   </div>
   <div class="beat-live-readout" aria-live="polite"><div class="beat-live-time" id="beat-live-time">0:00.000</div><div class="beat-live-beat" id="beat-live-beat">Čaká na nastavenie rytmu</div><div class="beat-live-next" id="beat-live-next">Nastav BPM a prvý skutočný beat po intre.</div><div class="beat-live-source" id="beat-live-source">Metronóm je vypnutý. Zapni ho po nastavení rytmu.</div></div>
   <div class="beat-wave-wrap"><canvas id="beat-wave" aria-label="Zvuková vlna s časovou osou a mriežkou dôb. Kliknutím presunieš prehrávanie." role="slider" tabindex="0"></canvas><div class="beat-wave-help">Klikni na waveform a presuň prehrávanie. Časová os pod waveformom ukazuje skutočný čas piesne. Kláves <kbd>B</kbd> pridá ručný beat marker počas prehrávania.</div><div class="beat-wave-legend"><span><i class="beat-legend-dot beat-legend-grid"></i>Pravidelná BPM mriežka</span><span><i class="beat-legend-dot beat-legend-down"></i>Prvý beat / downbeat</span><span><i class="beat-legend-dot beat-legend-manual"></i>Ručné beaty</span><span><i class="beat-legend-dot beat-legend-playhead"></i>Aktuálna pozícia</span><span><i class="beat-legend-dot" style="background:#b48cff"></i>Cutoff (začiatok / koniec)</span><span><i class="beat-legend-dot" style="background:#3fbf7f"></i>Úryvky pre videá</span><span><i class="beat-legend-dot" style="background:#d9534f"></i>Úryvky vyradené cutoffom</span></div></div>
   <div class="beat-fields">
    <label>BPM<input id="beat-bpm" type="number" min="30" max="240" step="0.01" placeholder="napr. 118.5"></label>
    <label>Prvý skutočný beat (s)<input id="beat-first" type="number" min="0" step="0.001" placeholder="napr. 7.325"></label>
    <div class="beat-anchor-controls"><button class="btn" type="button" onclick="beatNudgeFirst(-0.01)" title="Posunúť prvý beat o 10 ms skôr">−10 ms</button><button class="btn" type="button" onclick="beatNudgeFirst(0.01)" title="Posunúť prvý beat o 10 ms neskôr">+10 ms</button><button class="btn" type="button" onclick="beatShiftBeat(-1)" title="Posunúť prvý beat o celú dobu skôr (keď klik nepadá na 1. dobu taktu)">−1 doba</button><button class="btn" type="button" onclick="beatShiftBeat(1)" title="Posunúť prvý beat o celú dobu neskôr">+1 doba</button><button class="btn" type="button" onclick="beatSetFirstAtPlayhead()">Nastaviť na pozícii prehrávania</button><button class="btn yes" type="button" id="beat-ukazka-btn" onclick="beatUkazka()" title="Server pripraví 12 s piesne od aktuálnej pozície s klikmi na dobách">▶ 12 s s klikmi</button></div><audio id="beat-ukazka" preload="none" style="display:none"></audio>
   </div>
   <div class="beat-fields">
    <label>Cutoff začiatok (s)<input id="beat-cut-od" type="number" min="0" step="0.01" placeholder="celá pieseň" oninput="beatDraw()"></label>
    <label>Cutoff koniec (s)<input id="beat-cut-do" type="number" min="0" step="0.01" placeholder="celá pieseň" oninput="beatDraw()"></label>
    <div class="beat-anchor-controls"><button class="btn" type="button" onclick="beatCutAtPlayhead('od')">Začiatok na pozícii prehrávania</button><button class="btn" type="button" onclick="beatCutAtPlayhead('do')">Koniec na pozícii prehrávania</button><button class="btn" type="button" onclick="beatCutNudge(-0.01)">−10 ms</button><button class="btn" type="button" onclick="beatCutNudge(0.01)">+10 ms</button><button class="btn" type="button" onclick="beatCutClear()">Zmazať cutoff</button></div>
    <div class="mut" id="beat-cut-info" style="grid-column:1/-1">Cutoff je voliteľný: videá sa robia len z úryvkov medzi začiatkom a koncom. Zelené pásy sú úryvky, ktoré sa teraz použijú.</div>
   </div>
   <div class="beat-tools">
    <button class="btn" type="button" onclick="beatTap()">Ťuknúť beat / kalibrovať BPM</button>
    <button class="btn" type="button" onclick="beatAddMarker()">＋ Pridať presný beat marker</button>
    <button class="btn" type="button" onclick="beatUndoMarker()">Späť marker</button>
    <button class="btn" type="button" onclick="beatClearMarkers()">Vymazať ručné markery</button>
    <button class="big" id="beat-save" type="button" onclick="beatSave()">Uložiť rytmus</button>
   </div>
   <div class="beat-marker-row"><b id="beat-marker-count">0 ručných beatov</b><div id="beat-markers" class="beat-marker-list"></div></div>
   <div id="beat-status" class="mut" role="status" aria-live="polite">Automatické BPM je iba návrh. Ak má skladba intro, nastav prvý skutočný beat na waveform-e; BPM samotné nestačí.</div>
  </div>
 </details>
 <div class="create-actions">
  <button class="big" id="create-test-btn" onclick="testRender($('song').value)">Vyrenderovať 1 testovacie video</button>
  <button class="btn" id="go" onclick="run('tyzden',{piesen:$('song').value})">Vyrobiť celú dávku</button>
 </div>
 <p class="mut create-warning">Testovací render vytvára lokálny výstup a môže aktualizovať captions/hooky pre vybranú pieseň. Nevolá Buffer ani TikTok, nič nepublikuje a nespúšťa Git synchronizáciu.</p>
 <div id="create-last-state" class="mut" aria-live="polite">Výsledok a logy nájdeš v Pipeline.</div>
</div>
<details class="card create-advanced"><summary>Pokročilé dávkové ovládanie</summary>
<div class="advanced-batch">
<p>Pokročilý dávkový režim. Vyrobí celú dávku podľa konfigurácie; nič nepublikuje. Pre prvé overenie použi jedno testovacie video vyššie.</p>
<div class="row"><button class="big" id="go-advanced" onclick="run('tyzden',{piesen:$('song').value})">Vyrobiť celú dávku</button></div>
<div class="row" style="margin-top:10px">Skúška: <input id="nvz" type="number" min="1" max="20" value="4" style="width:60px">
<button class="big" id="vz" onclick="run('vzorka',{piesen:$('song').value,pocet:+$('nvz').value||4})">Vyrobiť skúšobné videá</button>
<button class="big" id="vza" onclick="run('vzorka',{piesen:$('song').value,pocet:+$('nvz').value||4,len_archiv:1})" title="Len zábery z Internet Archive, bez Pixabay/Pexels a vlastných; 16:9 s čiernymi pásmi, rýchly strih">Skúšobné videá len z archívu</button>
<button class="big" id="dr" disabled onclick="run('dorenderuj',{piesen:$('song').value})">Dorenderovať zvyšok dávky</button></div>
<p class="mut" id="vzinfo">Skúšobné videá: vyrenderuje sa len zvolený počet z aktuálneho výberu, s rôznymi témami a účtami, rovno na schválenie v karte Videá (bez plánovania a Buffera). Po tvojom ÁNO sa odomkne dorenderovanie zvyšku. „Len z archívu“ = iba zábery z Internet Archive (z jedného filmu podľa témy), 16:9 s čiernymi pásmi hore a dole, rýchly strih na dobe, rovnaký filter; zvyšok dávky sa potom dorenderuje v tom istom režime.</p>
<p class="mut">Trvá to 10–40 minút podľa počítača. Panel môžeš nechať tak; stav úlohy je v hornej lište a detail v Pipeline.</p></div>
</details>

</section>

<div id="rv" role="dialog" aria-modal="true" aria-label="Rýchla kontrola videí">
 <div id="rvtop" class="rv-top">
  <div class="rv-top-left"><b id="rvcnt">Kontrola videa</b><span id="rvmsg" aria-live="polite"></span></div>
  <div class="rv-top-actions">
   <button class="btn" id="rv-mute-btn" type="button" onclick="rvToggleMute()" aria-pressed="true">Zvuk vypnutý</button>
   <button class="btn" id="rv-fs-btn" type="button" onclick="rvToggleFullscreen()">⛶ Celá obrazovka</button>
   <button class="btn" type="button" onclick="rvClose()">Zavrieť (Esc)</button>
  </div>
 </div>
 <div id="rv-stage" class="rv-stage">
  <video id="rvv" loop playsinline controls preload="metadata" muted></video>
  <div id="rvdiv" class="rv-divider"></div>
  <div id="rvend" class="rv-end">Hotovo. Žiadne ďalšie videá na schválenie.</div>
 </div>
 <div class="rv-details">
  <div id="rvtema"></div>
  <div id="rvtxt"></div>
  <div id="rvpop"></div>
  <div class="rv-tags-head"><span>Tematické štítky — vyber tie, ktoré sa naozaj hodia</span><button class="btn" type="button" onclick="rvClearTags()">Vymazať štítky</button></div>
  <div id="rvchips" aria-label="Tematické štítky"></div>
  <div class="rv-actions">
   <button class="btn no" type="button" onclick="rvVote(0)">A · NIE</button>
   <button class="btn" type="button" onclick="rvUndo()">W · Späť</button>
   <button class="btn" type="button" onclick="rvSkip()">S · Preskočiť</button>
   <button class="btn yes" type="button" onclick="rvVote(1)">D · ÁNO</button>
  </div>
 </div>
 <div class="rv-keys"><b>D</b> ÁNO · <b>A</b> NIE · <b>S</b> preskočiť · <b>W</b> späť · <b>Q</b> od začiatku · <b>E/medzerník</b> pauza · <b>1–9, 0</b> štítky · <b>Z/X/C</b> rýchlosť · <b>M</b> zvuk · <b>F</b> fullscreen · <b>Esc</b> zavrieť</div>
</div>
<section id="videa">
<div class="review-switcher" role="tablist" aria-label="Moderovanie obsahu">
 <button id="review-tab-videos" class="active" type="button" role="tab" aria-selected="true" onclick="reviewPanel('videos')">Videá <span class="badge" id="video-review-badge" hidden></span></button>
 <button id="review-tab-captions" type="button" role="tab" aria-selected="false" onclick="reviewPanel('captions')">Captiony <span class="badge" id="caption-review-badge" hidden></span></button>
</div>
<div id="review-videos-panel">
 <div class="page-heading"><div><div class="eyebrow">KONTROLA / VÝSTUPY</div><h2 style="margin:0 0 4px">Video Review</h2><p class="mut">Pozri si výsledné videá, filtruj ich podľa piesne a stavu a schvaľuj až po kontrole prehrávania.</p></div><div class="row"><button class="btn" id="rvbtn" onclick="rvOpen()" title="Rýchle hlasovanie: D ÁNO, A NIE, S preskočiť, W späť">⚡ Rýchle hlasovanie</button><button class="btn" onclick="run('nahrad',{piesen:VS})" title="Za každé video s NIE vyrobí nové.">Doplniť náhrady</button><button class="big" id="pub" onclick="run('zverejni',{piesen:VS})">Pripraviť schválené na mobil</button></div></div>
 <div class="video-review-toolbar">
  <label>Pieseň<select id="video-review-song" onchange="loadVids()"><option value="">Aktívna pieseň</option></select></label>
  <label>Stav<select id="video-review-filter" onchange="renderVideoReviewCards()"><option value="all">Všetky stavy</option><option value="pending" selected>Čaká na kontrolu</option><option value="approved">Schválené</option><option value="rejected">Zamietnuté</option><option value="scheduled">Už naplánované</option></select></label>
  <label>Hľadať<input id="video-review-search" type="search" placeholder="Téma, hook, text…" oninput="renderVideoReviewCards()"></label>
  <button class="btn" type="button" onclick="loadVids()">Obnoviť</button>
 </div>
 <div class="video-review-summary"><span class="mut" id="vsum"></span><span class="pill warning" id="video-pending-count">Čakajúce: —</span><span class="pill ok" id="video-approved-count">Schválené: —</span><span class="pill error" id="video-rejected-count">Zamietnuté: —</span></div>
 <p class="mut" id="vrez"></p><div class="grid" id="vids"></div>
</div>
<div id="review-captions-panel" style="display:none">
 <div class="page-heading"><div><div class="eyebrow">MODEROVANIE / TEXT</div><h2 style="margin:0 0 5px">Caption queue</h2><p class="mut">Generuj lokálne návrhy zo schválených lyric hookov a šablón. Iba schválené návrhy sa dostanú do aktívnej captions.csv a môžu sa použiť pri renderovaní.</p></div></div>
 <div class="card">
  <div class="caption-toolbar">
   <label>Pieseň<br><select id="caption-song" style="width:100%;margin-top:5px"><option value="">Načítavam piesne…</option></select></label>
   <label>Počet návrhov<br><input id="caption-count" type="number" min="1" max="500" value="25" style="width:100%;margin-top:5px"></label>
   <button class="big" id="caption-generate" type="button" onclick="generateCaptionCandidates()">＋ Vygenerovať lokálne návrhy</button>
  </div>
  <p class="mut" style="margin:10px 0 0">Bez ChatGPT API a bez internetu. Používa existujúce caption šablóny, hooky a hashtagové sady. Počet nových kombinácií je obmedzený tým, koľko máš pripravených šablón a hookov.</p>
  <p class="mut" style="margin:7px 0 0"><b>Poznámka:</b> označenie „neúplná“ pri piesni znamená, že jej pre render chýba audio alebo text v priečinku skladby. Captiony sa však generujú z aktívnych hookov v <code>strategy/hooky.csv</code>, takže audio na tento krok nepotrebuješ.</p>
  <div class="mut" id="caption-generate-status" role="status" aria-live="polite" style="margin-top:8px"></div>
 </div>
 <details class="card caption-import-card">
  <summary style="cursor:pointer;font-weight:700">Importovať väčší balík captionov <span class="mut" style="font-weight:400">· CSV do moderovacej fronty</span></summary>
  <div class="caption-import-head" style="margin-top:12px"><div><b>Importovať väčší balík captionov</b><p class="mut">CSV sa najprv uloží iba do moderovacej fronty. Nič sa nepoužije v renderovaní, kým to neschváliš.</p></div><a class="btn" href="/api/captions/template.csv" download>Stiahnuť vzor CSV</a></div>
  <div class="caption-import-controls"><input id="caption-import-file" type="file" accept=".csv,text/csv"><button class="btn" id="caption-import-btn" type="button" onclick="importCaptionCSV()">Importovať do fronty</button></div>
  <p class="mut caption-import-help">Povinné stĺpce: <code>lyric_ref</code>, <code>on_screen_text</code>, <code>caption</code>. Voliteľné: <code>hashtags</code>, <code>niche</code>, <code>format</code>, <code>slot</code>. Vybraná pieseň určuje, ktoré lyric_ref sú platné. Limit: 5 000 riadkov na import.</p>
 </details>
 <div class="caption-summary">
  <div class="caption-stat"><b id="caption-count-pending">0</b><span>Čaká na moderovanie</span></div>
  <div class="caption-stat"><b id="caption-count-approved">0</b><span>Schválené návrhy</span></div>
  <div class="caption-stat"><b id="caption-count-rejected">0</b><span>Zamietnuté návrhy</span></div>
  <div class="caption-stat"><b id="caption-count-active">0</b><span>Aktívne v renderovaní</span></div>
 </div>
 <div class="caption-filters">
  <select id="caption-status" onchange="captionQueueLoad(1)"><option value="pending">Čakajúce</option><option value="approved">Schválené</option><option value="rejected">Zamietnuté</option><option value="all">Všetky</option></select>
  <select id="caption-niche" onchange="captionQueueLoad(1)"><option value="">Všetky niky</option></select>
  <input id="caption-search" type="search" placeholder="Hľadať caption, hook alebo niku…" onkeydown="if(event.key==='Enter')captionQueueLoad(1)" style="min-width:min(280px,100%);flex:1">
  <select id="caption-per-page" onchange="captionQueueLoad(1)" aria-label="Počet na strane"><option value="25">25 / strana</option><option value="50" selected>50 / strana</option><option value="100">100 / strana</option></select>
  <button class="btn" type="button" onclick="captionQueueLoad(CAPTION_PAGE)">Obnoviť</button>
 </div>
 <div class="caption-bulkbar">
  <label><input id="caption-select-page" type="checkbox" onchange="captionSelectPage(this.checked)"> Vybrať túto stranu</label>
  <button class="btn" type="button" onclick="captionSelectFiltered()">Vybrať až 1 000 vo filtri</button>
  <span class="mut" id="caption-selected-count" style="flex:1">0 vybraných</span>
  <button class="btn yes" type="button" onclick="captionModerateSelected('approve')">Schváliť vybrané</button>
  <button class="btn no" type="button" onclick="captionModerateSelected('reject')">Zamietnuť vybrané</button>
  <button class="btn" type="button" onclick="captionClearSelection()">Zrušiť výber</button>
 </div>
 <div class="caption-quick-launch"><button class="big" type="button" onclick="captionQuickOpen()">⚡ Rýchle moderovanie</button><span class="mut">Klávesy: D schváliť · A zamietnuť · S preskočiť · W späť. Rozhodnutia sa uložia až na konci.</span></div>
 <div id="caption-list" class="caption-list"><div class="caption-empty">Načítavam captiony…</div></div>
 <div class="caption-pagination"><button class="btn" id="caption-prev" type="button" onclick="captionQueueLoad(CAPTION_PAGE-1)">← Predošlá</button><span class="mut" id="caption-page-info">Strana 1</span><button class="btn" id="caption-next" type="button" onclick="captionQueueLoad(CAPTION_PAGE+1)">Ďalšia →</button></div>
</div>
<div id="caption-quick" class="caption-quick-overlay" role="dialog" aria-modal="true" aria-label="Rýchle moderovanie captionov" style="display:none">
 <div class="caption-quick-shell">
  <header class="caption-quick-header"><div><div class="eyebrow">MODEROVANIE / RÝCHLA FRONTA</div><h2>Caption review</h2><p id="caption-quick-progress" class="mut">Pripravujem frontu…</p><div class="caption-quick-progress-track" aria-hidden="true"><i id="caption-quick-progress-bar"></i></div></div><button class="btn" type="button" onclick="captionQuickClose()">Zavrieť (Esc)</button></header>
  <div id="caption-quick-card" class="caption-quick-card"><div class="caption-empty">Načítavam návrhy…</div></div>
  <div class="caption-quick-actions"><button class="btn" type="button" onclick="captionQuickUndo()">W · Späť</button><button class="btn" type="button" onclick="captionQuickSkip()">S · Preskočiť</button><button class="btn no" type="button" onclick="captionQuickDecide('reject')">A · Zamietnuť</button><button class="btn yes" type="button" onclick="captionQuickDecide('approve')">D · Schváliť</button><button class="big" id="caption-quick-save" type="button" onclick="captionQuickSave()" disabled>Uložiť rozhodnutia (0)</button></div>
  <p class="mut caption-quick-note">Rozhodnutia sa zatiaľ iba držia v tejto relácii. Klikni „Uložiť rozhodnutia“, aby sa zapísali do moderovacej histórie a schválené captiony sa pridali do aktívnej knižnice.</p>
 </div>
</div>
</section>

<section id="mobil"><div class="row" style="margin-bottom:10px"><h2 style="margin:0">Na mobil</h2><span style="flex:1"></span>
<button class="btn" onclick="post('/api/otvor',{co:'mobil'})">Otvoriť zložku</button></div>
<p class="mut" id="mfold"></p><div id="mitems"></div></section>

<section id="buffer"><div class="row" style="margin-bottom:10px"><h2 style="margin:0">Buffer / Publishing</h2><span style="flex:1"></span>
<button class="btn" id="bfpreview" onclick="bfPreview()">Náhľad plánu</button>
<button class="btn" id="bfsync" onclick="bfSync()">Obnoviť stavy</button>
<button class="big" id="bfgo" onclick="bfRun()">Doplniť frontu teraz</button></div>
<div class="card" id="bfstav"></div>
<div class="card"><div class="row"><b>Prehľad príspevkov</b><span class="mut" id="bfsummary" style="flex:1"></span><button class="btn" onclick="loadBuf()">Obnoviť</button></div><div id="bfstatuslist"></div></div>
<p class="mut">Náhľad plánu je read-only: nič nenahráva ani nevytvára. Obnoviť stavy číta aktuálny stav príspevkov z Buffera. Doplniť frontu vykoná bezpečnostnú kontrolu, jeden limitovaný retry zlyhaní a naplánuje nové príspevky. Každý beh má detail v karte Pipeline. TikTok cez Buffer má zvuk „original sound“.</p>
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
</div></div>
<script>
const $=id=>document.getElementById(id);let VS='',lastJob=0,curTab='stav',MROWS=[];
async function get(u){const r=await fetch(u);return r.json()}
async function post(u,b){const r=await fetch(u,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(b||{})});return r.json()}
function esc(s){return (s??'').toString().replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]))}
document.querySelectorAll('[data-t]').forEach(b=>b.addEventListener('click',()=>tab(b.dataset.t)));
const PAGE_CONTEXT={stav:'Prehľad',tyzden:'Vytváranie videí',videa:'Kontrola a schvaľovanie',zabery:'Knižnica záberov',buffer:'Publikovanie',pipeline:'História behov a diagnostika',testlab:'Bezpečné testovanie',metriky:'Výsledky a metriky',mobil:'Exporty do mobilu',automat:'Automatizácia',model:'Model a interné nastavenia',audit:'Audit projektu',zamietnute:'Zamietnuté zábery',bezpecnost:'Bezpečnosť obsahu',dennik:'Aktivita a denník',dotazy:'Nevybavené požiadavky',nastavenie:'Nastavenie služieb'};
function tab(t){if(!document.getElementById(t)?.matches('section'))return;const changed=curTab!==t;if(changed){document.querySelectorAll('video,audio').forEach(v=>v.pause());try{const w=$('zf')?.contentWindow;if(w&&w.pauseForParentReview)w.pauseForParentReview()}catch(e){}if(t!=='videa'&&typeof RV!=='undefined'&&RV.open)rvClose()}curTab=t;document.querySelectorAll('section:not(#'+t+') video').forEach(v=>v.pause());document.querySelectorAll('[data-t]').forEach(b=>b.classList.toggle('on',b.dataset.t===t));
 document.querySelectorAll('section').forEach(s=>s.classList.toggle('on',s.id===t));
 $('page-context').textContent=PAGE_CONTEXT[t]||t;
 const moreTabs=new Set(['testlab','metriky','mobil','automat','model','audit','zamietnute','bezpecnost','dennik','dotazy']);$('more-tools').open=moreTabs.has(t);
 if(t==='tyzden'||t==='testlab')loadSongOptions();
 if(t==='zabery'){libraryTab('vote');loadLibraryDashboard()}
 ({stav:loadStav,pipeline:loadPipeline,testlab:loadTestLab,nastavenie:loadSet,dotazy:loadAsks,mobil:loadMob,buffer:loadBuf,metriky:loadMet,model:loadOv,tyzden:loadTy,dennik:loadDen,audit:loadAud,automat:loadAuto,bezpecnost:loadBz,zamietnute:loadZam})[t]?.();if(t==='videa'){loadVideoReviewSongs().then(()=>loadVids());loadCaptionCatalog().then(()=>captionQueueLoad(1))}}
$('off').onclick=async()=>{if(!confirm('Vypnúť panel?'))return;await post('/api/vypni');document.body.innerHTML='<p style="padding:40px">Panel je vypnutý. Znova ho spustíš dvojklikom na gui.bat.</p>'};
let PORADIE=[];async function fr(b){const r=await fetch('/api/fronta',{method:'POST',headers:{'Content-Type':'application/json','X-LaVide':'1'},body:JSON.stringify(b)});let j=await r.json();if(j.sila&&confirm(j.sprava))j=await (await fetch('/api/fronta',{method:'POST',headers:{'Content-Type':'application/json','X-LaVide':'1'},body:JSON.stringify(Object.assign({sila:true},b))})).json();else if(j.sprava&&!j.ok&&!j.sila)alert(j.sprava);loadStav();poll()}
async function frPor(i,d){const j=await get('/api/stav');const p=j.priority.poradie.map(x=>x.id);const k=i+d;if(k<0||k>=p.length)return;[p[i],p[k]]=[p[k],p[i]];await fr({akcia:'poradie',poradie:p})}
async function run(a,extra){const j=await post('/api/spusti',Object.assign({akcia:a},extra||{}));if(!j.ok||(j.sprava||'').startsWith('Zaradené'))alert(j.sprava);poll()}
async function poll(){const j=await get('/api/uloha');const pill=$('job-status-pill');if(!j.id){pill.hidden=true;return;}pill.hidden=false;
 pill.classList.remove('running','done','error');pill.classList.add(j.bezi?'running':j.vysledok==='chyba'?'error':'done');
 const progress=j.bezi&&j.pokrok?` · ${Math.round(100*j.pokrok[0]/j.pokrok[1])}%`:'';
 pill.textContent=(j.bezi?'● Beží: ':'✓ Posledná úloha: ')+(j.nazov||'LaVide úloha')+progress+' · Pipeline →';
 document.querySelectorAll('.big').forEach(b=>{b.disabled=false;b.title=j.bezi?`Teraz beží: ${j.nazov}. Ďalšia úloha sa zaradí do fronty.`:'';
  let h=b.nextElementSibling&&b.nextElementSibling.classList.contains('beh')?b.nextElementSibling:null;
  if(j.bezi){if(!h){h=document.createElement('div');h.className='mut beh';b.after(h)}h.textContent=`Teraz beží „${j.nazov}“. Stav nájdeš v hornej lište a detail v Pipeline.`}else if(h)h.remove()});
 if(typeof updateSongActionAvailability==='function')updateSongActionAvailability();
 if(j.bezi)setTimeout(poll,1500);else if(lastJob!==j.id){lastJob=j.id;tab(curTab);refreshBadge()}}
let PREFLIGHT_LAST=null;
function diagLabel(status){return ({ok:'OK',warning:'Upozornenie',error:'Chýba',skipped:'Nepoužíva sa'})[status]||status}
function renderPreflight(report){PREFLIGHT_LAST=report;const sum=report.summary||{};$('preflight-time').textContent=report.tested_at?new Date(report.tested_at).toLocaleString():'';
 $('diag-summary').innerHTML=`<b>${report.ready?'Lokálne generovanie je pripravené':'Niektoré základné veci treba opraviť'}</b><div class="diag-summary"><span class="diag-count">✓ ${sum.ok||0} OK</span><span class="diag-count">⚠ ${sum.warning||0} upozornení</span><span class="diag-count">✕ ${sum.error||0} problémov</span><span class="diag-count">— ${sum.skipped||0} nepoužíva sa</span></div><span class="mut">${esc(report.note||'')}</span>${report.run_id?`<div style="margin-top:8px"><button class="btn" onclick="PL_SELECTED='${esc(report.run_id)}';tab('pipeline');showPipelineRun('${esc(report.run_id)}')">Otvoriť kontrolu v Pipeline</button></div>`:''}`;
 $('diag-checks').innerHTML=(report.checks||[]).map(c=>`<div class="diag-check"><span class="diag-state ${esc(c.status)}">${diagLabel(c.status)}</span><h4>${esc(c.title)}</h4><p>${esc(c.message)}</p>${c.fix?`<p class="diag-fix">Ďalší krok: ${esc(c.fix)}</p>`:''}</div>`).join('')||'<p class="mut">Kontrola nevrátila žiadne výsledky.</p>'}
async function runPreflight(){const b=$('preflight-btn');b.disabled=true;b.textContent='Kontrolujem…';try{const r=await post('/api/diagnostics/run',{});renderPreflight(r)}catch(e){$('diag-summary').textContent='Kontrola zlyhala: '+e.message}finally{b.disabled=false;b.textContent='Spustiť kontrolu'}}
async function loadTestLab(){if(!$('test-song').options.length&&$('song').options.length){$('test-song').innerHTML=$('song').innerHTML;$('test-song').value=$('song').value}if(PREFLIGHT_LAST)renderPreflight(PREFLIGHT_LAST)}
async function testRender(songOverride){const fromCreate=!!songOverride;const song=songOverride||$('test-song').value;const selected=SONG_CATALOG.find(s=>s.id===song);if(!song){alert('Najprv vyber pieseň.');return}if(selected&&!selected.ready){alert('Táto pieseň ešte nie je pripravená: '+selected.missing.join(', ')+'. Doplň chýbajúce súbory v priečinku songs/'+selected.id+'/ .');return}if(!confirm('Vytvorí sa jedno lokálne testovacie video. Môže sa aktualizovať captions/hooky a pribudne nový súbor v output/. Nič sa nepublikuje. Pokračovať?'))return;const b=fromCreate?$('create-test-btn'):$('test-render-btn');const target=fromCreate?$('create-last-state'):$('test-render-state');if(b){b.disabled=true;b.textContent='Zaraďujem…'}try{const r=await post('/api/spusti',{akcia:'test-render',piesen:song,pocet:1});if(target)target.textContent=r.sprava||'Testovací render sa spustil.';if(!r.ok)alert(r.sprava||'Test sa nepodarilo spustiť.');else{poll();if(target)target.innerHTML=`${esc(r.sprava||'Testovací render sa spustil.')} <button class="btn" onclick="tab('pipeline')">Sledovať v Pipeline</button>`}}catch(e){alert('Testovací render sa nepodarilo spustiť: '+e.message)}finally{if(b){b.disabled=false;b.textContent='Vyrenderovať 1 testovacie video'}}}
let PL_RUNS=[],PL_SELECTED='',PL_SELECTED_STAGE='',PL_CURRENT_DETAIL=null,PL_CONSOLE_TAB='logs';
function plTime(s){if(!s)return '—';try{return new Date(s).toLocaleString()}catch(e){return s}}
function plDuration(s){if(s==null)return '—';if(s<60)return Number(s).toFixed(1)+' s';return Math.floor(s/60)+' min '+Math.round(s%60)+' s'}
function plStatus(s){return ({ok:'Hotovo',error:'Chyba',running:'Beží',warning:'Upozornenie',skipped:'Preskočené',cancelled:'Zrušené'})[s]||s||'Neznámy stav'}
function plPill(s){return `<span class="pill ${esc(s)}">${esc(plStatus(s))}</span>`}
function renderPipelineRuns(){
 const q=($('pl-filter')?.value||'').trim().toLowerCase(),status=$('pl-status-filter')?.value||'all';
 const rows=PL_RUNS.filter(r=>(status==='all'||r.status===status)&&(!q||`${r.name||''} ${r.id||''} ${r.current_stage||''}`.toLowerCase().includes(q)));
 $('pl-count').textContent=`${rows.length} / ${PL_RUNS.length} behov`;
 $('pl-runs').innerHTML=rows.length?rows.map(r=>`<button class="pl-run-card ${r.id===PL_SELECTED?'selected':''}" data-run-id="${esc(r.id)}" onclick="showPipelineRun('${esc(r.id)}')"><div class="run-top"><strong>${esc(r.name||r.id)}</strong>${plPill(r.status)}</div><div class="run-meta">${esc(plTime(r.started_at))}<br>${esc(plDuration(r.duration_s))} · ${r.stage_count||0} krokov${r.error_count?` · ${r.error_count} chýb`:''}${r.warning_count?` · ${r.warning_count} upozornení`:''}</div>${r.current_stage?`<div class="run-meta">Aktuálne: ${esc(r.current_stage)}</div>`:''}</button>`).join(''):'<div class="pl-quiet">Nenašli sa žiadne behy pre zvolený filter.</div>';
}
function setPipelineConsole(tab){PL_CONSOLE_TAB=tab;document.querySelectorAll('[data-pl-console]').forEach(b=>b.classList.toggle('active',b.dataset.plConsole===tab));renderPipelineConsole()}
function renderPipelineConsole(){
 const j=PL_CURRENT_DETAIL;if(!j){$('pl-console').textContent='Vyber beh v zozname.';return}
 const logs=j.logs||[],arts=j.artifacts||[];
 if(PL_CONSOLE_TAB==='logs'){
  $('pl-console-title').textContent=`${j.name||j.id} · Console`;
  $('pl-console').innerHTML=logs.length?logs.map(l=>`<div class="pl-log ${esc(l.level)}"><span class="pl-log-time">${esc((l.ts||'').slice(11,19)||'—')}</span><span class="pl-log-source">${esc(l.source||'app')}</span><span>${esc(l.text||'')}</span></div>`).join(''):'<div class="pl-quiet">Pre tento beh zatiaľ neboli zaznamenané žiadne logy.</div>';
 }else if(PL_CONSOLE_TAB==='artifacts'){
  $('pl-console-title').textContent=`${j.name||j.id} · Artifacts`;
  $('pl-console').innerHTML=arts.length?arts.map(a=>`<div class="pl-log"><span class="pl-log-time">${a.exists?'FOUND':'MISSING'}</span><span class="pl-log-source">${esc(a.kind||'file')}</span><span>${esc(a.label||a.path)} · ${a.size!=null?Math.round(a.size/1024)+' KB':'—'}${a.exists&&/\.mp4$/i.test(a.path||'')?` · <a href="/subor?p=${encodeURIComponent(a.path)}" target="_blank">Otvoriť video</a>`:''}</span></div>`).join(''):'<div class="pl-quiet">Tento beh zatiaľ nemá zaznamenané výstupy.</div>';
 }else{
  $('pl-console-title').textContent=`${j.name||j.id} · Context`;
  $('pl-console').textContent=JSON.stringify({id:j.id,name:j.name,status:j.status,context:j.context||{},operations:j.operations||[]},null,2);
 }
}
function renderPipelineGraph(j){
 const stages=j.stages||[];PL_SELECTED_STAGE=stages.some(s=>s.stage_id===PL_SELECTED_STAGE)?PL_SELECTED_STAGE:(stages[0]?.stage_id||'');
 $('pl-graph-title').textContent=j.name||'Priebeh krokov';$('pl-graph-status').innerHTML=plPill(j.status);
 $('pl-graph').innerHTML=stages.length?stages.map((s,i)=>`<div class="pl-node-wrap"><button class="pl-node ${esc(s.status)} ${s.stage_id===PL_SELECTED_STAGE?'selected':''}" onclick="selectPipelineStage('${esc(s.stage_id)}')"><div class="pl-node-main"><span class="pl-node-icon">${s.status==='ok'?'✓':s.status==='error'?'!':s.status==='running'?'…':i+1}</span><span><div class="pl-node-title">${esc(s.label||s.stage||'Krok')}</div><div class="pl-node-sub">${esc(s.stage||'')}</div></span></div><div class="pl-node-foot"><span>${esc(plStatus(s.status))}</span><span>${esc(plDuration(s.duration_s))}</span></div></button></div>${i<stages.length-1?'<div class="pl-connector"></div>':''}`).join(''):`<div class="pl-empty">Tento beh zatiaľ nemá zaznamenané žiadne kroky. Ak práve beží, obnov stránku o chvíľu.</div>`;
}
function plContextHtml(ctx){
 const entries=Object.entries(ctx||{});if(!entries.length)return '<div class="pl-quiet">Pre tento beh neboli uložené žiadne parametre.</div>';
 return entries.map(([k,v])=>`<div class="pl-kv"><span>${esc(k)}</span><span>${esc(typeof v==='object'?JSON.stringify(v):String(v??'—'))}</span></div>`).join('');
}
function renderPipelineInfo(j){
 const stages=j.stages||[],arts=j.artifacts||[],selected=stages.find(s=>s.stage_id===PL_SELECTED_STAGE);
 $('pl-info-status').innerHTML=plPill(j.status);
 $('pl-info').innerHTML=`<div class="pl-info-block"><h4>Informácie o behu</h4><div class="pl-kv"><span>ID</span><span title="${esc(j.id)}">${esc((j.id||'').slice(0,18)||'—')}</span></div><div class="pl-kv"><span>Začiatok</span><span>${esc(plTime(j.started_at))}</span></div><div class="pl-kv"><span>Trvanie</span><span>${esc(plDuration(j.duration_s))}</span></div><div class="pl-kv"><span>Kroky</span><span>${stages.length}</span></div></div>
 <div class="pl-info-block"><h4>Parametre</h4>${plContextHtml(j.context)}</div>
 <div class="pl-info-block"><h4>Metriky</h4><div class="pl-quiet">Zatiaľ sa pre tento beh nezaznamenávajú samostatné metriky.</div></div>
 <div class="pl-info-block"><h4>Artifacts / Výstupy (${arts.length})</h4>${arts.length?arts.map(a=>`<div class="pl-artifact">${esc(a.label||a.path)}<br><span class="mut">${a.exists?'Dostupný':'Nenájdený'}${a.size!=null?' · '+Math.round(a.size/1024)+' KB':''}</span>${a.exists&&/\.mp4$/i.test(a.path||'')?` · <a href="/subor?p=${encodeURIComponent(a.path)}" target="_blank">Otvoriť</a>`:''}</div>`).join(''):'<div class="pl-quiet">Žiadne výstupy.</div>'}</div>
 <div class="pl-info-block"><h4>Vybraný krok</h4>${selected?`<b>${esc(selected.label||selected.stage)}</b><div class="pl-stage-detail">${esc(selected.stage||'')} · ${esc(plStatus(selected.status))} · ${esc(plDuration(selected.duration_s))}</div>${selected.detail?`<div class="pl-stage-detail" style="margin-top:6px">${esc(selected.detail)}</div>`:''}`:'<div class="pl-quiet">Klikni na uzol v grafe pre detail kroku.</div>'}</div>
 ${j.summary?`<div class="pl-info-block"><h4>Zhrnutie</h4><div class="pl-stage-detail">${esc(j.summary)}</div></div>`:''}`;
}
function selectPipelineStage(id){PL_SELECTED_STAGE=id;if(!PL_CURRENT_DETAIL)return;renderPipelineGraph(PL_CURRENT_DETAIL);renderPipelineInfo(PL_CURRENT_DETAIL)}
async function loadPipeline(){
 try{
  const j=await get('/api/pipeline/runs?limit=40');PL_RUNS=j.runs||[];
  renderPipelineRuns();
  if(!PL_SELECTED||!PL_RUNS.some(r=>r.id===PL_SELECTED))PL_SELECTED=PL_RUNS[0]?.id||'';
  if(PL_SELECTED)await showPipelineRun(PL_SELECTED,false);
  else{$('pl-graph-title').textContent='Priebeh krokov';$('pl-graph-status').innerHTML='<small>Bez behov</small>';$('pl-graph').innerHTML='<div class="pl-empty">Zatiaľ tu nie sú žiadne behy. Spusť render alebo inú úlohu v LaVide. Jej priebeh sa automaticky zobrazí tu.</div>';$('pl-info').innerHTML='<div class="pl-empty">Po prvom spustení sa tu zobrazia parametre, metriky a súbory.</div>';$('pl-info-status').textContent='—';PL_CURRENT_DETAIL=null;renderPipelineConsole()}
 }catch(e){$('pl-runs').textContent='Nepodarilo sa načítať históriu behov: '+e}
}
async function showPipelineRun(id,rerender=true){
 PL_SELECTED=id;const j=await get('/api/pipeline/run?id='+encodeURIComponent(id));if(j.chyba){$('pl-info').innerHTML=`<b>Beh sa nenašiel</b><p class="mut">${esc(j.chyba)}</p>`;return}
 PL_CURRENT_DETAIL=j;renderPipelineRuns();renderPipelineGraph(j);renderPipelineInfo(j);renderPipelineConsole();
}
$('pl-filter')?.addEventListener('input',renderPipelineRuns);$('pl-status-filter')?.addEventListener('change',renderPipelineRuns);
let SONG_CATALOG=[];
function updateSongActionAvailability(){
 const selected=SONG_CATALOG.find(s=>s.id===$('song')?.value);
 const canRender=!!selected?.ready;
 for(const id of ['create-test-btn','go','go-advanced']){const el=$(id);if(el)el.disabled=!canRender;}
 const testSelected=SONG_CATALOG.find(s=>s.id===$('test-song')?.value);
 const testBtn=$('test-render-btn');if(testBtn)testBtn.disabled=!testSelected?.ready;
}
function renderSongOptions(info){
 const items=Array.isArray(info?.piesne)?info.piesne:[];
 SONG_CATALOG=items;
 const oldSong=$('song')?.value||'', oldWeek=$('wsong')?.value||'', oldTest=$('test-song')?.value||'';
 const ready=items.filter(s=>s.ready);
 const describe=s=>{const missing=(s.missing||[]);return missing.length?` (${missing.map(x=>x==='audio'?'chýba nahrávka':x==='lyrics.txt'?'chýba text':x).join(', ')})`:''};
 const emptyLabel=items.length?'Vyber pieseň…':'Nenašli sa žiadne piesne';
 const opts=`<option value="">${emptyLabel}</option>`+items.map(s=>`<option value="${esc(s.id)}">${esc(s.nazov)}${esc(describe(s))}</option>`).join('');
 for(const id of ['song','wsong','test-song']){const el=$(id);if(!el)continue;const previous=id==='wsong'?oldWeek:id==='test-song'?oldTest:oldSong;el.innerHTML=opts;const preferred=items.some(s=>s.id===previous)?previous:(items.some(s=>s.id===info?.tyzdenna)?info.tyzdenna:(ready[0]?.id||items[0]?.id||''));el.value=preferred;}
 const selected=items.find(s=>s.id===$('song')?.value);
 const message=info?.sprava||'Zoznam piesní nie je dostupný.';
 const detail=items.length?`${message} Priečinok: ${info.priecinok||'songs/'}.`:`${message} Hľadané umiestnenie: ${info?.priecinok||'songs/'}. Očakávaná štruktúra: songs/nazov-piesne/lyrics.txt + audio.mp3 (alebo audio.wav).`;
 for(const id of ['song-catalog-status','test-song-catalog-status']){const el=$(id);if(el){el.textContent=detail;el.style.color=items.length&&ready.length?'var(--mut)':'#e0ad67';}}
 updateSongActionAvailability();
 const ws=$('wsong');if(ws)ws.disabled=!items.length;
 const submit=$('wsong')?.nextElementSibling;if(submit&&submit.tagName==='BUTTON')submit.disabled=!items.length;
}
async function loadSongOptions(){
 try{const info=await get('/api/piesne');renderSongOptions(info);}
 catch(e){renderSongOptions({piesne:[],priecinok:'songs/',sprava:'Zoznam piesní sa nepodarilo načítať: '+e.message});}
}
let BEAT_EDITOR={song:'',duration:0,waveform:[],markers:[],markerHistory:[],taps:[],tapAnchor:null,loaded:false};
let BEAT_METRO={enabled:false,ctx:null,timer:null,nextIndex:null,lastAudioTime:null,lastWallTime:null,nodes:[],volume:.8,starting:false};
function beatFmt(t){t=Math.max(0,Number(t)||0);const m=Math.floor(t/60),s=(t%60).toFixed(2).padStart(5,'0');return `${m}:${s}`}
function beatFmtPrecise(t){t=Math.max(0,Number(t)||0);const m=Math.floor(t/60),s=(t%60).toFixed(3).padStart(6,'0');return `${m}:${s}`}
function beatSource(){const markers=(BEAT_EDITOR.markers||[]).filter(Number.isFinite).slice().sort((a,b)=>a-b);if(markers.length>=3)return {type:'manual',markers};const bpm=Number(($('beat-bpm')?.value||'').trim()),firstRaw=($('beat-first')?.value||'').trim(),first=firstRaw===''?(markers.length?markers[0]:NaN):Number(firstRaw);if(Number.isFinite(bpm)&&bpm>=30&&bpm<=240&&Number.isFinite(first)&&first>=0)return {type:'bpm',bpm,first,period:60/bpm};return {type:'none',bpm:Number.isFinite(bpm)?bpm:null,first};}
function beatDraw(){const c=$('beat-wave');if(!c||!BEAT_EDITOR.loaded)return;const w=Math.max(320,c.clientWidth||900),h=132,dpr=window.devicePixelRatio||1;c.width=Math.round(w*dpr);c.height=Math.round(h*dpr);const x=c.getContext('2d');x.setTransform(dpr,0,0,dpr,0,0);x.fillStyle='#0b1117';x.fillRect(0,0,w,h);const vals=BEAT_EDITOR.waveform||[],waveTop=8,waveBottom=84,center=(waveTop+waveBottom)/2;x.fillStyle='#4b91bf';if(vals.length){const step=w/vals.length;vals.forEach((v,i)=>{const hh=Math.max(2,v*34);x.fillRect(i*step,center-hh/2,Math.max(1,step*.72),hh)})}const dur=BEAT_EDITOR.duration||1,src=beatSource(),audio=$('beat-audio');if(src.type==='bpm'){x.strokeStyle='#4d9dd1';x.lineWidth=1;let idx=0;for(let t=src.first;t<dur&&idx<2000;t+=src.period,idx++){const xx=t/dur*w;x.globalAlpha=idx%4===0?.85:.30;x.lineWidth=idx%4===0?1.6:1;x.beginPath();x.moveTo(xx,4);x.lineTo(xx,waveBottom+5);x.stroke()}x.globalAlpha=1;if(src.first>=0&&src.first<=dur){const xx=src.first/dur*w;x.strokeStyle='#f0bd62';x.lineWidth=2.5;x.beginPath();x.moveTo(xx,1);x.lineTo(xx,waveBottom+7);x.stroke()}}beatDrawCutoff(x,w,dur,waveBottom);x.strokeStyle='#f29b67';x.lineWidth=2;(BEAT_EDITOR.markers||[]).forEach(t=>{const xx=t/dur*w;x.beginPath();x.moveTo(xx,3);x.lineTo(xx,waveBottom+7);x.stroke()});
 // A real time ruler: the old waveform had no readable time scale.
 const choices=[2,5,10,15,20,30,60,120,300],step=choices.find(v=>dur/v<=12)||300;x.strokeStyle='#536477';x.lineWidth=1;x.beginPath();x.moveTo(0,99);x.lineTo(w,99);x.stroke();x.font='10px sans-serif';x.fillStyle='#91a5b8';x.textAlign='center';for(let t=0;t<=dur;t+=step){const xx=t/dur*w;x.beginPath();x.moveTo(xx,96);x.lineTo(xx,103);x.stroke();const label=`${Math.floor(t/60)}:${String(Math.floor(t%60)).padStart(2,'0')}`;x.fillText(label,Math.max(18,Math.min(w-18,xx)),119)}
 if(audio&&Number.isFinite(audio.currentTime)){const xx=Math.max(0,Math.min(w,audio.currentTime/dur*w));x.strokeStyle='#e8f3ff';x.lineWidth=1.5;x.beginPath();x.moveTo(xx,0);x.lineTo(xx,h);x.stroke()}beatUpdateReadout()}
function beatUpdateReadout(){const time=$('beat-live-time'),label=$('beat-live-beat'),next=$('beat-live-next'),sourceEl=$('beat-live-source');if(!time||!BEAT_EDITOR.loaded)return;const audio=$('beat-audio'),t=audio&&Number.isFinite(audio.currentTime)?audio.currentTime:0,src=beatSource();time.textContent=beatFmtPrecise(t);let msg='',nextMsg='',sourceMsg='';if(src.type==='manual'){let i=src.markers.findIndex(v=>v>=t-.025);if(i<0){msg='Po poslednom ručnom beate';nextMsg=`Označených ${src.markers.length} presných beatov.`}else{const dt=Math.max(0,src.markers[i]-t);msg=`Ručný beat ${i+1} / ${src.markers.length}`;nextMsg=`Ďalší klik: ${beatFmtPrecise(src.markers[i])} · o ${dt.toFixed(2)} s`}sourceMsg=`Zdroj: ručné markery (${src.markers.length}) · kliky budú len na označených pozíciách.`}else if(src.type==='bpm'){const elapsed=(t-src.first)/src.period;if(elapsed<0){const wait=-elapsed*src.period;msg='INTRO · čaká sa na prvý beat';nextMsg=`Prvá doba: ${beatFmtPrecise(src.first)} · o ${wait.toFixed(2)} s`}else{const current=Math.max(0,Math.floor(elapsed+1e-6)),bar=Math.floor(current/4)+1,beat=(current%4)+1,nextTime=src.first+(current+1)*src.period,dt=Math.max(0,nextTime-t);msg=`Takt ${bar} · doba ${beat} / 4`;nextMsg=`Ďalší beat: ${beatFmtPrecise(nextTime)} · o ${dt.toFixed(2)} s`}sourceMsg=`Zdroj: BPM ${src.bpm.toFixed(2)} · jedna doba každých ${src.period.toFixed(3)} s · prvý beat ${beatFmtPrecise(src.first)}.`}else if(src.bpm){msg='BPM je zadané, ale chýba prvý beat';nextMsg='Stačí jedna doba: klikni na waveform na 1. dobu taktu a daj „Nastaviť na pozícii prehrávania“ (alebo „Odhadnúť BPM“ navrhne prvú dobu sám).';sourceMsg=`Interval pri ${src.bpm.toFixed(2)} BPM je ${(60/src.bpm).toFixed(3)} s. Metronóm potrebuje časové ukotvenie.`}else{msg='Čaká na nastavenie rytmu';nextMsg='Zadaj BPM + prvý skutočný beat alebo pridaj aspoň 3 ručné markery.';sourceMsg='Bez časového ukotvenia sa nedá metronóm zosúladiť.'}if(BEAT_METRO.enabled)sourceMsg+=' Metronóm zapnutý.';else sourceMsg+=' Metronóm vypnutý.';label.textContent=msg;next.textContent=nextMsg;sourceEl.textContent=sourceMsg}
function beatRenderMarkers(){const list=$('beat-markers');if(!list)return;const all=BEAT_EDITOR.markers||[];$('beat-marker-count').textContent=`${all.length} ručných beatov` ;list.innerHTML=all.map((t,i)=>`<span class="beat-marker-chip">${beatFmt(t)}<button type="button" title="Odstrániť marker" onclick="beatRemoveMarker(${i})">×</button></span>`).join('')||'<span class="mut">Zatiaľ bez ručných markerov.</span>';beatDraw();beatMetroReset()}
async function loadBeatEditor(force=false){const song=$('song')?.value||'';if(!song){$('beat-status').textContent='Najprv vyber pieseň.';return}if(!force&&BEAT_EDITOR.loaded&&BEAT_EDITOR.song===song)return;beatMetroCancelPending();BEAT_METRO.nextIndex=null;const status=$('beat-status');status.textContent='Načítavam audio a waveform…';try{const j=await get('/api/beats?song='+encodeURIComponent(song));if(!j.ok)throw new Error(j.chyba||'Rytmus sa nepodarilo načítať.');BEAT_EDITOR={song,duration:j.duration_s,waveform:j.waveform||[],markers:j.manual_markers_s||[],markerHistory:[],taps:[],tapAnchor:null,loaded:true};$('beat-audio-name').textContent=`${j.audio_name} · ${beatFmt(j.duration_s)}`;const audio=$('beat-audio');audio.src=j.audio_url;audio.load();$('beat-bpm').value=j.bpm??'';$('beat-first').value=j.first_beat_s??'';$('beat-cut-od').value=j.cutoff_od_s??'';$('beat-cut-do').value=j.cutoff_do_s??'';BEAT_EDITOR.hooks=j.hooks||[];BEAT_EDITOR.hooksOut=j.hooks_vyradene||[];$('beat-cut-info').textContent=(BEAT_EDITOR.hooks.length?`Úryvky pre videá: ${BEAT_EDITOR.hooks.length}`:'Úryvky ešte nie sú vypočítané (vzniknú pri prvom renderi).')+(BEAT_EDITOR.hooksOut.length?` · vyradené cutoffom: ${BEAT_EDITOR.hooksOut.map(h=>(h.hook_id||'')+' ('+h.dovod+')').join(', ')}`:'')+(j.hooks_stale?' · Cutoff sa zmenil, úryvky sa prepočítajú pri ďalšom renderi.':'');$('beat-summary').textContent=j.bpm?`${j.bpm} BPM · prvý beat ${j.first_beat_s==null?'nenastavený':beatFmt(j.first_beat_s)}`:'Automatický / nezadaný rytmus';audio.onloadedmetadata=()=>{beatDraw();beatUpdateReadout()};audio.ontimeupdate=()=>{beatDraw()};audio.onplay=beatMetroStart;audio.onpause=beatMetroStop;audio.onended=beatMetroStop;audio.onseeking=()=>{beatMetroReset();beatMetroCancelPending()};audio.onseeked=()=>{beatMetroReset();beatUpdateReadout()};audio.onratechange=beatMetroReset;$('beat-wave').onclick=beatWaveClick;status.textContent=(j.bpm&&j.first_beat_s==null?'Audio načítané. BPM je uložené, ale prvý beat po intre nie je ukotvený; nastav ho a zapni metronóm na počuteľnú kontrolu. ':'Audio načítané. Časová os ukazuje sekundy; zapni metronóm a porovnaj kliky s hudbou.');beatRenderMarkers()}catch(e){BEAT_EDITOR.loaded=false;status.textContent='Rytmus sa nepodarilo načítať: '+e.message;$('beat-summary').textContent='Audio nedostupné'}}
function beatWaveClick(ev){const c=$('beat-wave'),r=c.getBoundingClientRect(),ratio=Math.max(0,Math.min(1,(ev.clientX-r.left)/r.width));const t=ratio*BEAT_EDITOR.duration;const a=$('beat-audio');if(a&&Number.isFinite(a.duration)){a.currentTime=Math.min(t,a.duration);beatDraw();beatMetroReset()}}
function beatSetFirstAtPlayhead(){const a=$('beat-audio');if(!a||!Number.isFinite(a.currentTime)||!BEAT_EDITOR.duration)return;const t=Math.min(a.currentTime,Math.max(0,BEAT_EDITOR.duration-.001));$('beat-first').value=t.toFixed(3);$('beat-status').textContent=`Prvý skutočný beat nastavený na ${beatFmtPrecise(t)}. Zapni metronóm, prehraj úsek a dolaď polohu podľa počuteľného kliku.`;beatDraw();beatMetroReset()}
function beatNudgeFirst(delta){const input=$('beat-first');if(!input)return;const raw=input.value.trim();if(raw===''){ $('beat-status').textContent='Najprv nastav prvý beat na pozícii prehrávania alebo zadaj čas.';return}const current=Number(raw);if(!Number.isFinite(current)){ $('beat-status').textContent='Čas prvého beatu nie je platné číslo.';return}const max=Math.max(0,BEAT_EDITOR.duration-.001),value=Math.max(0,Math.min(max,current+delta));input.value=value.toFixed(3);$('beat-status').textContent=`Prvý beat posunutý na ${beatFmtPrecise(value)}.`;beatDraw();beatMetroReset()}
function beatAddMarker(){const a=$('beat-audio');if(!a||!Number.isFinite(a.currentTime)||!BEAT_EDITOR.duration||a.currentTime>=BEAT_EDITOR.duration)return;const t=Number(a.currentTime.toFixed(3));if(BEAT_EDITOR.markers.some(x=>Math.abs(x-t)<.04))return;BEAT_EDITOR.markers.push(t);BEAT_EDITOR.markerHistory.push(t);BEAT_EDITOR.markers.sort((x,y)=>x-y);beatRenderMarkers();$('beat-status').textContent=`Pridaný ručný beat marker na ${beatFmtPrecise(t)}.`}
function beatRemoveMarker(i){const removed=BEAT_EDITOR.markers.splice(i,1)[0];BEAT_EDITOR.markerHistory=BEAT_EDITOR.markerHistory.filter(x=>Math.abs(x-removed)>.001);beatRenderMarkers()}
function beatUndoMarker(){let removed=false;while(BEAT_EDITOR.markerHistory.length){const t=BEAT_EDITOR.markerHistory.pop(),i=BEAT_EDITOR.markers.findIndex(x=>Math.abs(x-t)<.001);if(i>=0){BEAT_EDITOR.markers.splice(i,1);removed=true;break}}if(!removed&&BEAT_EDITOR.markers.length)BEAT_EDITOR.markers.pop();beatRenderMarkers()}
function beatClearMarkers(){if(!BEAT_EDITOR.markers.length)return;if(!confirm('Vymazať všetky ručné beat markery?'))return;BEAT_EDITOR.markers=[];BEAT_EDITOR.markerHistory=[];beatRenderMarkers()}
function beatTap(){const a=$('beat-audio');if(!a||a.paused){$('beat-status').textContent='Najprv spusti prehrávanie piesne, potom ťukaj na každú dobu tlačidlom alebo klávesom B.';return}const t=Number(a.currentTime.toFixed(3)),taps=BEAT_EDITOR.taps;if(taps.length&&((t-taps[taps.length-1])<.25||(t-taps[taps.length-1])>2)){BEAT_EDITOR.taps=[t];BEAT_EDITOR.tapAnchor=t}else{if(!taps.length)BEAT_EDITOR.tapAnchor=t;taps.push(t)}if(BEAT_EDITOR.taps.length>9)BEAT_EDITOR.taps.shift();if(BEAT_EDITOR.taps.length>=4){const diffs=BEAT_EDITOR.taps.slice(1).map((v,i)=>v-BEAT_EDITOR.taps[i]).filter(x=>x>=.25&&x<=2).sort((a,b)=>a-b);const period=diffs[Math.floor(diffs.length/2)];if(period){const anchor=BEAT_EDITOR.tapAnchor??BEAT_EDITOR.taps[0];$('beat-bpm').value=(60/period).toFixed(2);$('beat-first').value=anchor.toFixed(3);$('beat-status').textContent=`Ťukanie: BPM ${(60/period).toFixed(2)}. Prvý beat ostáva ukotvený na prvom ťuknutí (${beatFmtPrecise(anchor)}). Teraz si skontroluj mriežku cez metronóm.`;beatMetroReset()}}else $('beat-status').textContent=`Zaznamenané ťuknutie ${BEAT_EDITOR.taps.length}/4. Pokračuj po ďalších dobách.`;beatDraw()}
function beatCutVals(){const g=id=>{const r=($(id)?.value||'').trim();const v=r===''?null:Number(r);return Number.isFinite(v)?v:null};return {od:g('beat-cut-od'),do:g('beat-cut-do')}}
function beatDrawCutoff(x,w,dur,wb){const c=beatCutVals();const X=t=>Math.max(0,Math.min(w,t/dur*w));x.save();x.fillStyle='rgba(0,0,0,.55)';if(c.od!=null)x.fillRect(0,0,X(c.od),wb+8);if(c.do!=null)x.fillRect(X(c.do),0,w-X(c.do),wb+8);(BEAT_EDITOR.hooks||[]).forEach(h=>{if(h.start==null||h.end==null)return;x.fillStyle='rgba(63,191,127,.22)';x.fillRect(X(h.start),wb+1,Math.max(2,X(h.end)-X(h.start)),7);x.fillStyle='#3fbf7f';x.font='9px sans-serif';x.fillText(h.hook_id||'',X(h.start)+2,wb+15)});(BEAT_EDITOR.hooksOut||[]).forEach(h=>{if(h.start==null||h.end==null)return;x.fillStyle='rgba(217,83,79,.35)';x.fillRect(X(h.start),wb+1,Math.max(2,X(h.end)-X(h.start)),7)});x.strokeStyle='#b48cff';x.lineWidth=2.5;[c.od,c.do].forEach(t=>{if(t==null)return;x.beginPath();x.moveTo(X(t),0);x.lineTo(X(t),wb+8);x.stroke()});x.restore()}
let BEAT_CUT_LAST='od';
function beatCutAtPlayhead(k){const a=$('beat-audio');if(!a||!Number.isFinite(a.currentTime))return;$('beat-cut-'+k).value=a.currentTime.toFixed(2);BEAT_CUT_LAST=k;$('beat-cut-info').textContent=(k==='od'?'Začiatok':'Koniec')+` cutoffu nastavený na ${beatFmtPrecise(a.currentTime)}. Nezabudni uložiť rytmus; úryvky sa prepočítajú pri ďalšom renderi.`;beatDraw()}
function beatCutNudge(d){const el=$('beat-cut-'+BEAT_CUT_LAST);if(!el||el.value.trim()==='')return;el.value=Math.max(0,Number(el.value)+d).toFixed(2);beatDraw()}
function beatCutClear(){$('beat-cut-od').value='';$('beat-cut-do').value='';$('beat-cut-info').textContent='Cutoff zmazaný (použije sa celá pieseň). Ulož rytmus.';beatDraw()}
function beatShiftBeat(n){const bpm=Number(($('beat-bpm')?.value||'').trim());if(!(bpm>=30&&bpm<=240)){$('beat-status').textContent='Najprv zadaj BPM.';return}beatNudgeFirst(n*60/bpm)}
async function beatUkazka(){const song=BEAT_EDITOR.song||$('song')?.value||'';const a=$('beat-audio'),b=$('beat-ukazka-btn'),pl=$('beat-ukazka');if(!song||!pl)return;const od=a&&Number.isFinite(a.currentTime)?a.currentTime:0;const bpm=$('beat-bpm').value.trim(),first=$('beat-first').value.trim();if(a&&!a.paused)a.pause();b.disabled=true;b.textContent='Pripravujem…';try{const r=await fetch('/api/beats/ukazka',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({song,od,bpm:bpm===''?null:Number(bpm),first_beat_s:first===''?null:Number(first),manual_markers_s:BEAT_EDITOR.markers})});if(!r.ok){let m='HTTP '+r.status;try{m=(await r.json()).chyba||m}catch(e){}throw new Error(m)}const blob=await r.blob();if(pl.dataset.url)URL.revokeObjectURL(pl.dataset.url);pl.dataset.url=URL.createObjectURL(blob);pl.src=pl.dataset.url;await pl.play();$('beat-status').textContent=`Hrá 12 s od ${beatFmtPrecise(od)} s klikmi (vyšší klik = 1. doba taktu). Ak klik nesedí, uprav ±10 ms alebo ±1 doba a pusti ukážku znova.`}catch(e){$('beat-status').textContent='Ukážka s klikmi zlyhala: '+e.message}finally{b.disabled=false;b.textContent='▶ 12 s s klikmi'}}
function beatMetroContext(){const C=window.AudioContext||window.webkitAudioContext;if(!C)throw new Error('Tento prehliadač nepodporuje Web Audio API.');if(!BEAT_METRO.ctx)BEAT_METRO.ctx=new C();return BEAT_METRO.ctx}
async function beatMetroEnsureContext(){const ctx=beatMetroContext();if(ctx.state==='suspended')await ctx.resume();if(ctx.state!=='running')throw new Error('Audio výstup je pozastavený. Klikni znova na ovládanie metronómu.');return ctx}
function beatMetroPlayClick(when,accent=false){const ctx=BEAT_METRO.ctx;if(!ctx||ctx.state!=='running')return;const osc=ctx.createOscillator(),gain=ctx.createGain(),vol=Math.max(0,Math.min(1,Number(BEAT_METRO.volume)||0));if(vol<=0.001)return;const peak=(accent ? 0.9 : 0.6)*vol;osc.type='square';osc.frequency.setValueAtTime(accent?2000:1300,when);gain.gain.setValueAtTime(.0001,when);gain.gain.exponentialRampToValueAtTime(Math.max(.0002,peak),when+.002);gain.gain.exponentialRampToValueAtTime(.0001,when+.045);osc.connect(gain);gain.connect(ctx.destination);const node={osc,gain};BEAT_METRO.nodes.push(node);osc.onended=()=>{BEAT_METRO.nodes=BEAT_METRO.nodes.filter(x=>x!==node);try{osc.disconnect();gain.disconnect()}catch(e){}};osc.start(when);osc.stop(when+.05)}
function beatMetroCancelPending(){for(const node of BEAT_METRO.nodes.splice(0)){try{node.osc.stop();node.osc.disconnect();node.gain.disconnect()}catch(e){}}}
function beatMetroReset(){BEAT_METRO.nextIndex=null;BEAT_METRO.lastAudioTime=null;BEAT_METRO.lastWallTime=null;beatMetroCancelPending();beatUpdateReadout()}
function beatMetroStop(){if(BEAT_METRO.timer){clearInterval(BEAT_METRO.timer);BEAT_METRO.timer=null}BEAT_METRO.nextIndex=null;BEAT_METRO.lastAudioTime=null;BEAT_METRO.lastWallTime=null;beatMetroCancelPending();beatUpdateReadout()}
function beatMetroFindStart(src,t){if(src.type==='manual'){let i=src.markers.findIndex(v=>v>=t-.025);return i<0?src.markers.length:i}const elapsed=(t-src.first)/src.period;let i=Math.max(0,Math.floor(elapsed));let beat=src.first+i*src.period;if(beat<t-.025)i++;return i}
function beatMetroTick(){const audio=$('beat-audio'),ctx=BEAT_METRO.ctx;if(!BEAT_METRO.enabled||!audio||audio.paused||!ctx||ctx.state!=='running'){beatUpdateReadout();return}const src=beatSource();if(src.type==='none'){beatUpdateReadout();return}const t=audio.currentTime,rate=Math.max(.1,Number(audio.playbackRate)||1),wall=performance.now();if(BEAT_METRO.lastAudioTime!==null){const expected=BEAT_METRO.lastAudioTime+((wall-BEAT_METRO.lastWallTime)/1000)*rate;if(Math.abs(t-expected)>.28){BEAT_METRO.nextIndex=null;beatMetroCancelPending()}}BEAT_METRO.lastAudioTime=t;BEAT_METRO.lastWallTime=wall;if(BEAT_METRO.nextIndex===null)BEAT_METRO.nextIndex=beatMetroFindStart(src,t);const horizon=t+.16*rate;let count=0;if(src.type==='manual'){while(BEAT_METRO.nextIndex<src.markers.length&&count<16){const idx=BEAT_METRO.nextIndex,bt=src.markers[idx];if(bt>horizon)break;const when=ctx.currentTime+Math.max(0,(bt-t)/rate);beatMetroPlayClick(when,idx%4===0);BEAT_METRO.nextIndex++;count++}}else{while(count<16){const idx=BEAT_METRO.nextIndex,bt=src.first+idx*src.period;if(bt>horizon)break;const when=ctx.currentTime+Math.max(0,(bt-t)/rate);beatMetroPlayClick(when,idx%4===0);BEAT_METRO.nextIndex++;count++}}beatUpdateReadout()}
function beatMetroStart(){if(!BEAT_METRO.enabled)return;if(BEAT_METRO.starting)return;BEAT_METRO.starting=true;beatMetroEnsureContext().then(()=>{if(!$('beat-audio')?.paused&&BEAT_METRO.enabled){beatMetroReset();if(!BEAT_METRO.timer)BEAT_METRO.timer=setInterval(beatMetroTick,25);beatMetroTick()}}).catch(e=>{const box=$('beat-metro-toggle');if(box)box.checked=false;BEAT_METRO.enabled=false;$('beat-status').textContent='Metronóm sa nedá spustiť: '+e.message}).finally(()=>{BEAT_METRO.starting=false})}
async function beatMetroToggle(){const box=$('beat-metro-toggle');BEAT_METRO.enabled=!!box?.checked;if(!BEAT_METRO.enabled){beatMetroStop();$('beat-status').textContent='Metronóm je vypnutý. Pieseň môže pokračovať bez klikov.';return}try{await beatMetroEnsureContext();const src=beatSource();if(src.type==='none')$('beat-status').textContent='Metronóm je zapnutý, ale ešte nemá rytmické ukotvenie. Nastav BPM + prvý beat alebo aspoň 3 ručné markery.';else $('beat-status').textContent='Metronóm zapnutý. Spusti alebo pokračuj v prehrávaní a počúvaj kliky; prvá doba každého taktu má vyšší tón.';if(!$('beat-audio')?.paused)beatMetroStart();beatUpdateReadout()}catch(e){BEAT_METRO.enabled=false;if(box)box.checked=false;$('beat-status').textContent='Metronóm sa nepodarilo zapnúť: '+e.message}}
async function beatMetroTestClick(){try{await beatMetroEnsureContext();beatMetroPlayClick(BEAT_METRO.ctx.currentTime+.03,true);$('beat-status').textContent='Test klik prehratý. Ak si ho nepočul, skontroluj hlasitosť systému a výstupné zariadenie.'}catch(e){$('beat-status').textContent='Test kliku zlyhal: '+e.message}}
function beatMetroVolumeChanged(){BEAT_METRO.volume=Math.max(0,Math.min(1,Number($('beat-metro-volume')?.value)||0));}
async function beatAutoDetect(){const song=$('song')?.value||'';if(!song)return;const b=$('beat-detect');b.disabled=true;b.textContent='Analyzujem…';$('beat-status').textContent='Lokálna analýza audia môže chvíľu trvať…';try{const bpmHint=($('beat-bpm')?.value||'').trim();const j=await post('/api/beats/detect',{song,bpm:bpmHint===''?null:Number(bpmHint)});if(!j.ok)throw new Error(j.chyba||'Detekcia zlyhala');$('beat-bpm').value=j.bpm;if(j.suggested_first_beat_s!=null&&$('beat-first').value.trim()==='')$('beat-first').value=Number(j.suggested_first_beat_s).toFixed(3);$('beat-status').textContent=`Automatický odhad: ${j.bpm} BPM${j.bpm_from_user?' (tvoje BPM)':''}, návrh prvej doby ${beatFmtPrecise(j.suggested_first_beat_s)} (istota ${Math.round((j.confidence||0)*100)} %). ${j.note||'Skontroluj výsledok.'}`;beatMetroReset();beatDraw();await loadPipeline()}catch(e){$('beat-status').textContent='Detekcia zlyhala: '+e.message}finally{b.disabled=false;b.textContent='✦ Odhadnúť BPM'}}
async function beatSave(){const song=BEAT_EDITOR.song||$('song')?.value||'';if(!song)return;const bpm=$('beat-bpm').value.trim(),first=$('beat-first').value.trim();const b=$('beat-save');b.disabled=true;b.textContent='Ukladám…';try{let firstSave=first===''?null:Number(first),markersSave=BEAT_EDITOR.markers;if(firstSave===null&&bpm!==''&&markersSave.length>0&&markersSave.length<3){firstSave=Math.min(...markersSave);markersSave=[];BEAT_EDITOR.markers=[];$('beat-first').value=firstSave.toFixed(3)}const cut=beatCutVals();const j=await post('/api/beats/save',{song,bpm:bpm===''?null:Number(bpm),first_beat_s:firstSave,manual_markers_s:markersSave,cutoff_od_s:cut.od,cutoff_do_s:cut.do});if(j.ok&&(cut.od!=null||cut.do!=null))$('beat-cut-info').textContent=`Cutoff uložený: ${cut.od!=null?beatFmtPrecise(cut.od):'začiatok piesne'} až ${cut.do!=null?beatFmtPrecise(cut.do):'koniec piesne'}. Úryvky sa prepočítajú pri ďalšom renderi.`;if(!j.ok)throw new Error(j.chyba||'Uloženie zlyhalo');const count=BEAT_EDITOR.markers.length;let usage;if(bpm!==''&&firstSave!==null)usage='Render použije BPM + prvý beat po intre; ručné markery majú prednosť, ak sú aspoň 3 v konkrétnom úryvku.';else if(count>=3)usage=`Uložených ${count} ručných markerov. V úryvku sa použijú, ak v ňom budú aspoň 3; inak sa skúsi automatická detekcia.`;else if(bpm!=='')usage='BPM je uložené, ale bez prvého beatu po intre sa mriežka nepoužije. Nastav anchor alebo pridaj aspoň 3 ručné beaty do úryvku.';else usage='Nie je nastavený BPM anchor ani aspoň 3 ručné beaty. Render použije automatickú detekciu.';$('beat-status').textContent=j.message+' '+usage;$('beat-summary').textContent=bpm?`${Number(bpm).toFixed(2)} BPM · prvý beat ${firstSave===null?'nenastavený':beatFmt(firstSave)}`:`${count} ručných beatov`;BEAT_EDITOR.taps=[];BEAT_EDITOR.tapAnchor=null;beatMetroReset();await loadPipeline()}catch(e){$('beat-status').textContent='Uloženie zlyhalo: '+e.message}finally{b.disabled=false;b.textContent='Uložiť rytmus'}}
$('beat-bpm')?.addEventListener('input',()=>{beatDraw();beatMetroReset()});$('beat-first')?.addEventListener('input',()=>{beatDraw();beatMetroReset()});window.addEventListener('resize',()=>{if(BEAT_EDITOR.loaded)beatDraw()});window.addEventListener('keydown',e=>{if(e.key.toLowerCase()!=='b'||!$('beat-editor')?.open)return;const t=e.target;if(t&&(/INPUT|TEXTAREA|SELECT|BUTTON/.test(t.tagName)||t.isContentEditable))return;e.preventDefault();if(!$('beat-audio')?.paused)beatAddMarker()});
async function loadOv(){const o=await get('/api/prehlad');
 $('mvety').innerHTML=o.model.vety.map(v=>'<p>'+esc(v)+'</p>').join('');
 const z=o.zabery;$('zstat').textContent=`${z.spolu} záberov v katalógu: ${z.kniznica||0} v lokálnej knižnici, ${z.ano} schválených, ${z.nie} zamietnutých, ${z.zostava} čaká na hlas, ${z.vlastne} vlastných.`+(o.cerstve&&Object.keys(o.cerstve).length?' Čerstvé zábery na účet (ešte nepoužité): '+Object.entries(o.cerstve).map(([k,v])=>k+' '+v).join(', ')+'.':'');
 renderSongOptions({...o.piesne_info,piesne:o.piesne||[],tyzdenna:o.tyzdenna||''});
 $('nast').innerHTML=`Stock download: ${o.nastavenia.pixabay?'pripojený':'bez kľúča (lokálna knižnica OK)'} · Pexels: ${o.nastavenia.pexels?'pripojený':'nie'} · TikTok metriky: ${o.nastavenia.tiktok?'✓ automaticky':'ručne'}<br>Zložka na mobil: ${esc(o.nastavenia.zlozka)}<br>Synchronizácia s projektom: ${o.git?'zapnutá':'vypnutá (nevadí)'}`;
 badge(o.dotazy);vzStav()}
async function vzStav(){const j=await get('/api/vzorka?piesen='+encodeURIComponent($('song').value||''));$('dr').disabled=!j.moze;
 $('dr').title=j.moze?'':(j.zostava?'Najprv schváli aspoň jednu skúšobnú vzorku (ÁNO) v karte Videá.':'Nie je čo dorenderovať.');
 $('vzinfo').textContent=j.batch&&j.zostava?`Dávka ${j.batch}: ${j.vzoriek} skúšobných videí, ${j.schvalene} schválených (ÁNO), zvyšok ${j.zostava} videí čaká. `+(j.moze?'Zvyšok môžeš dorenderovať.':'Zvyšok sa odomkne po prvom ÁNO v karte Videá.'):'Skúšobné videá: vyrenderuje sa len zvolený počet z aktuálneho výberu, s rôznymi témami a účtami, rovno na schválenie v karte Videá (bez plánovania a Buffera). Po tvojom ÁNO sa odomkne dorenderovanie zvyšku.'}
let CG_SELECTED='',CG_POLL_TIMER=null;
async function loadTy(){await loadOv()}
function cgPill(status){const labels={draft:'Draft',partially_approved:'Čiastočne schválený',approved:'Schválený',rejected:'Zamietnutý',completed:'Uzavretý'};return `<span class="pill ${status==='approved'?'ok':status==='draft'?'running':'warning'}">${esc(labels[status]||status)}</span>`}
async function loadContentStudio(){
 try{
  const [st,ds]=await Promise.all([get('/api/content/state'),get('/api/content/drafts')]);
  $('cg-state').innerHTML=st.running?`<b>Generovanie beží…</b> ${esc(st.message||'')} <button class="btn" onclick="tab('pipeline')">Otvoriť Pipeline</button>`:st.status==='error'?`<b style="color:#ff9999">${esc(st.message||'Zlyhanie')}</b><br>${esc(st.error||'')} <button class="btn" onclick="tab('pipeline')">Pozrieť logy v Pipeline</button>`:st.status==='ok'?`${esc(st.message||'Hotovo')} ${st.draft_id?`<button class="btn" onclick="cgOpen('${esc(st.draft_id)}')">Otvoriť draft</button>`:''}`:'Content Studio pripravené.';
  const drafts=ds.drafts||[];
  $('cg-drafts').innerHTML=drafts.length?drafts.map(d=>`<button class="card" style="display:block;width:100%;text-align:left;margin:0 0 7px;cursor:pointer;border:1px solid ${d.draft_id===CG_SELECTED?'var(--ac)':'var(--border)'}" onclick="cgOpen('${esc(d.draft_id)}')"><b>${esc(d.song_title||'Bez názvu')}</b><br><span class="mut">${esc(d.created_at||'')} · ${d.items} návrhov</span><br>${cgPill(d.status)}</button>`).join(''):'<p class="mut">Zatiaľ nemáš žiadne drafty.</p>';
  if(st.running&&!CG_POLL_TIMER)CG_POLL_TIMER=setTimeout(()=>{CG_POLL_TIMER=null;loadContentStudio()},2000);
  if(CG_SELECTED&&drafts.some(d=>d.draft_id===CG_SELECTED))await cgOpen(CG_SELECTED,false);
  else if(st.draft_id&&drafts.some(d=>d.draft_id===st.draft_id))await cgOpen(st.draft_id,false);
 }catch(e){$('cg-state').textContent='Content Studio sa nepodarilo načítať: '+e.message}
}
async function cgGenerate(){
 const song=$('song').value,idea=$('cg-idea').value.trim(),count=+$('cg-count').value||3;
 if(!song){alert('Najprv vyber pieseň.');return}if(count<1||count>8){alert('Počet musí byť 1 až 8.');return}
 $('cg-generate').disabled=true;
 try{const j=await post('/api/content/generate',{song,idea,count});if(!j.ok)alert(j.chyba||j.sprava||'Generovanie sa nepodarilo spustiť.');else{CG_SELECTED='';$('cg-state').textContent=j.sprava;tab('pipeline')} }
 finally{$('cg-generate').disabled=false;loadContentStudio()}
}
async function cgOpen(id,rerender=true){
 CG_SELECTED=id;
 try{
  const d=await get('/api/content/draft?id='+encodeURIComponent(id));if(d.chyba){$('cg-detail').textContent=d.chyba;return}
  $('cg-detail').innerHTML=`<div class="card" style="margin:0 0 10px"><div class="row"><b>${esc(d.song_title)}</b>${cgPill(d.status)}<span class="mut" style="flex:1;text-align:right">${esc(d.draft_id)}</span></div><p class="mut">Idea: ${esc(d.idea||'—')}</p><p class="mut">Model: ${esc(d.provider)} · ${esc(d.model)}</p></div>`+(d.items||[]).map(item=>`<div class="card" style="margin:0 0 9px"><div class="row"><b>${esc(item.concept)}</b><span style="flex:1"></span>${cgPill(item.status)}</div><p><b>Hook:</b> ${esc(item.hook_ref)} · <b>Nika:</b> ${esc(item.niche)} · <b>CTA:</b> ${esc(item.cta_type)}</p><p><b>Text na videu:</b> ${esc(item.screen_text)}</p><p><b>Caption:</b> ${esc(item.caption)}</p><p><b>Hashtags:</b> ${esc((item.hashtags||[]).join(' '))}</p><p><b>Visual brief:</b> ${esc(item.visual_brief)}</p><p class="mut"><b>Style:</b> ${esc(item.style_notes||'—')}</p>${item.status==='draft'?`<div class="row"><button class="btn yes" onclick="cgAction('approve','${esc(d.draft_id)}','${esc(item.item_id)}')">Schváliť do captions</button><button class="btn no" onclick="cgAction('reject','${esc(d.draft_id)}','${esc(item.item_id)}')">Zamietnuť</button></div>`:item.caption_id?`<p class="mut">Exportované ako ${esc(item.caption_id)} do strategy/captions.csv.</p>`:''}</div>`).join('');
  if(rerender)loadContentStudioListOnly();
 }catch(e){$('cg-detail').textContent='Draft sa nepodarilo načítať: '+e.message}
}
async function loadContentStudioListOnly(){const j=await get('/api/content/drafts');$('cg-drafts').innerHTML=(j.drafts||[]).map(d=>`<button class="card" style="display:block;width:100%;text-align:left;margin:0 0 7px;cursor:pointer;border:1px solid ${d.draft_id===CG_SELECTED?'var(--ac)':'var(--border)'}" onclick="cgOpen('${esc(d.draft_id)}')"><b>${esc(d.song_title||'Bez názvu')}</b><br><span class="mut">${esc(d.created_at||'')} · ${d.items} návrhov</span><br>${cgPill(d.status)}</button>`).join('')||'<p class="mut">Zatiaľ nemáš žiadne drafty.</p>'}
async function cgAction(action,draftId,itemId){
 if(action==='approve'&&!confirm('Schváliť tento návrh? Pridá caption do strategy/captions.csv a vizuálny brief do strategy/content-briefs.csv.'))return;
 try{const j=await post('/api/content/'+action,{draft_id:draftId,item_ids:[itemId]});if(!j.ok)alert(j.chyba||'Operácia sa nepodarila.');await cgOpen(draftId);await loadContentStudioListOnly();await loadPipeline()}
 catch(e){alert('Operácia sa nepodarila: '+e.message)}
}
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
 $('u'+i).textContent='hotovo';if(d.ciel==='vlastne'&&confirm('Nahraté. Spracovať tieto lokálne videá na klipy?'))run('import-own');setTimeout(loadAsks,800)}
let CAPTION_PAGE=1,CAPTION_SELECTED=new Set(),CAPTION_LAST=null;
let CAPTION_SONGS_READY=false;
function reviewPanel(name){const videos=name==='videos';if(!videos){document.querySelectorAll('.video-card-player').forEach(v=>v.pause());if(typeof RV!=='undefined'&&RV.open)rvClose()}$('review-videos-panel').style.display=videos?'block':'none';$('review-captions-panel').style.display=videos?'none':'block';$('review-tab-videos').classList.toggle('active',videos);$('review-tab-captions').classList.toggle('active',!videos);$('review-tab-videos').setAttribute('aria-selected',String(videos));$('review-tab-captions').setAttribute('aria-selected',String(!videos));if(!videos)loadCaptionCatalog().then(()=>captionQueueLoad(CAPTION_PAGE))}
async function loadCaptionCatalog(){if(CAPTION_SONGS_READY)return true;try{const j=await get('/api/piesne');const songs=j.piesne||[];$('caption-song').innerHTML=songs.map(x=>`<option value="${esc(x.id)}">${esc(x.nazov)}${x.ready?'':' · neúplná'}</option>`).join('')||'<option value="">Nenašli sa piesne</option>';const preferred=VS||j.tyzdenna||'';if(preferred&&songs.some(x=>x.id===preferred))$('caption-song').value=preferred;CAPTION_SONGS_READY=true;return true}catch(e){$('caption-song').innerHTML='<option value="">Nepodarilo sa načítať piesne</option>';return false}}
function captionPill(status){const labels={pending:'Čaká na kontrolu',approved:'Schválené',rejected:'Zamietnuté'};return `<span class="pill ${status==='approved'?'ok':status==='pending'?'warning':'error'}">${labels[status]||status}</span>`}
function captionUpdateSelected(){const n=CAPTION_SELECTED.size;$('caption-selected-count').textContent=`${n} vybraných`;const pageIds=(CAPTION_LAST?.items||[]).filter(x=>x.status==='pending').map(x=>x.candidate_id);$('caption-select-page').checked=!!pageIds.length&&pageIds.every(x=>CAPTION_SELECTED.has(x));}
function captionSelectPage(checked){for(const x of (CAPTION_LAST?.items||[])){if(x.status!=='pending')continue;if(checked)CAPTION_SELECTED.add(x.candidate_id);else CAPTION_SELECTED.delete(x.candidate_id)}captionUpdateSelected()}
function captionClearSelection(){CAPTION_SELECTED.clear();captionUpdateSelected()}
async function captionQueueLoad(page=1){CAPTION_PAGE=Math.max(1,page);const song=$('caption-song')?.value||'';const status=$('caption-status')?.value||'pending';const niche=$('caption-niche')?.value||'';const q=$('caption-search')?.value||'';const per=$('caption-per-page')?.value||'50';
 const params=new URLSearchParams({song,status,niche,q,page:String(CAPTION_PAGE),per_page:per});
 try{const j=await get('/api/captions/candidates?'+params.toString());CAPTION_LAST=j;
 $('caption-count-pending').textContent=j.summary?.pending||0;$('caption-count-approved').textContent=j.summary?.approved||0;$('caption-count-rejected').textContent=j.summary?.rejected||0;$('caption-count-active').textContent=j.active_captions||0;
 const oldNiche=niche;$('caption-niche').innerHTML='<option value="">Všetky niky</option>'+(j.niches||[]).map(n=>`<option value="${esc(n)}">${esc(n)}</option>`).join('');$('caption-niche').value=oldNiche;
 const pendingIds=(j.items||[]).filter(x=>x.status==='pending').map(x=>x.candidate_id);CAPTION_SELECTED=new Set([...CAPTION_SELECTED].filter(id=>pendingIds.includes(id)||!(j.items||[]).some(x=>x.candidate_id===id)));
 $('caption-list').innerHTML=(j.items||[]).map(x=>{const r=x.row||{};const selected=CAPTION_SELECTED.has(x.candidate_id);const pending=x.status==='pending';return `<article class="caption-item ${esc(x.status)}">
  <div class="caption-item-head">${pending?`<label><input type="checkbox" ${selected?'checked':''} onchange="captionToggleOne('${esc(x.candidate_id)}',this.checked)"> Vybrať</label>`:'<span></span>'}${captionPill(x.status)}</div>
  <div class="caption-item-meta">${esc(x.song)} · ${esc(x.niche||'bez niky')} · hook ${esc(x.hook_id||'—')} · štýl ${esc(r.caption_styl||'—')} · slot ${esc(r.slot||'—')}</div>
  <h3>Text na obrazovke</h3><div class="caption-copy caption-screen">${esc(r.on_screen_text||'—')}</div>
  <h3>Caption</h3><div class="caption-copy">${esc(r.caption||'—')}</div>
  <div class="caption-hashtags">${esc(r.hashtags||'')}</div>
  <div class="caption-item-meta" style="margin-top:9px">${esc(x.created_at||'')}</div>
  ${pending?`<div class="row" style="margin-top:10px"><button class="btn yes" onclick="captionModerateOne('${esc(x.candidate_id)}','approve')">✓ Schváliť</button><button class="btn no" onclick="captionModerateOne('${esc(x.candidate_id)}','reject')">✕ Zamietnuť</button></div>`:''}
 </article>`}).join('')||'<div class="caption-empty">Žiadne návrhy v tomto filtri. Zmeň filter alebo vygeneruj nové lokálne captiony.</div>';
 $('caption-page-info').textContent=`Strana ${j.page} / ${j.pages} · ${j.total} návrhov`;$('caption-prev').disabled=j.page<=1;$('caption-next').disabled=j.page>=j.pages;captionUpdateSelected();
 const badge=$('caption-review-badge');badge.hidden=!(j.summary?.pending);badge.textContent=j.summary?.pending||'';
 }catch(e){$('caption-list').innerHTML=`<div class="caption-empty">Caption queue sa nepodarilo načítať: ${esc(e.message)}</div>`}}
function captionToggleOne(id,checked){checked?CAPTION_SELECTED.add(id):CAPTION_SELECTED.delete(id);captionUpdateSelected()}
async function captionSelectFiltered(){
 const song=$('caption-song')?.value||'',niche=$('caption-niche')?.value||'',q=$('caption-search')?.value||'';
 if(($('caption-status')?.value||'pending')!=='pending'){$('caption-generate-status').textContent='Hromadný výber je dostupný iba pre čakajúce návrhy.';return}
 const params=new URLSearchParams({song,niche,q});const b=await get('/api/captions/candidates/selection?'+params.toString());
 if(b.chyba){$('caption-generate-status').textContent=b.chyba;return}
 CAPTION_SELECTED=new Set(b.ids||[]);captionUpdateSelected();
 $('caption-generate-status').textContent=b.message+(b.truncated?' Zvyšok môžeš vybrať po uložení tejto dávky.':'');
}
function downloadCaptionTemplate(){window.location.href='/api/captions/template.csv'}
async function importCaptionCSV(){
 const song=$('caption-song').value,file=$('caption-import-file').files?.[0],button=$('caption-import-btn');
 if(!song){alert('Najprv vyber pieseň.');return}if(!file){alert('Vyber CSV súbor.');return}
 if(file.size>4500000){alert('CSV je väčšie než limit 4,5 MB. Rozdeľ ho na menšie balíky.');return}
 button.disabled=true;button.textContent='Importujem…';
 try{const csv_text=await file.text();const j=await post('/api/captions/import',{song,csv_text});if(!j.ok){$('caption-generate-status').textContent=j.chyba||'Import zlyhal.';return}
  $('caption-generate-status').textContent=j.message;CAPTION_SELECTED.clear();$('caption-status').value='pending';$('caption-niche').value='';$('caption-search').value='';$('caption-import-file').value='';await captionQueueLoad(1);await loadPipeline();
 }catch(e){$('caption-generate-status').textContent='Import zlyhal: '+e.message}
 finally{button.disabled=false;button.textContent='Importovať do fronty'}
}
async function generateCaptionCandidates(){const song=$('caption-song').value;const count=+$('caption-count').value||25;if(!song){alert('Najprv vyber pieseň.');return}if(count<1||count>500){alert('Počet musí byť 1 až 500.');return}const b=$('caption-generate');b.disabled=true;b.textContent='Generujem lokálne…';$('caption-generate-status').textContent='Používam lokálne šablóny a hooky. Toto nevolá ChatGPT ani externé API.';try{const j=await post('/api/captions/generate',{song,count});if(!j.ok){$('caption-generate-status').textContent=j.chyba||'Generovanie sa nepodarilo.';return}$('caption-generate-status').innerHTML=`${esc(j.message||'Hotovo.')} <button class="btn" onclick="tab('pipeline')">Otvoriť Pipeline</button>`;CAPTION_SELECTED.clear();$('caption-status').value='pending';$('caption-niche').value='';$('caption-search').value='';await captionQueueLoad(1)}catch(e){$('caption-generate-status').textContent='Generovanie zlyhalo: '+e.message}finally{b.disabled=false;b.textContent='＋ Vygenerovať lokálne návrhy'}}
let CAPTION_Q={items:[],index:0,decisions:new Map(),skipped:new Set(),open:false,total:0,truncated:false},CAPTION_Q_TOKEN=0;
async function captionQuickOpen(){
 const token=++CAPTION_Q_TOKEN;const song=$('caption-song')?.value||'',niche=$('caption-niche')?.value||'',q=$('caption-search')?.value||'';
 if(!song){alert('Najprv vyber pieseň.');return}
 CAPTION_Q={items:[],index:0,decisions:new Map(),skipped:new Set(),open:true,total:0,truncated:false};
 const params=new URLSearchParams({song,status:'pending',niche,q,page:'1',per_page:'100'});
 $('caption-quick-card').innerHTML='<div class="caption-empty">Načítavam čakajúce captiony…</div>';$('caption-quick-progress').textContent='Pripravujem moderovaciu frontu…';$('caption-quick').style.display='flex';
 try{const first=await get('/api/captions/candidates?'+params.toString());if(token!==CAPTION_Q_TOKEN||!CAPTION_Q.open)return;if(!first.items?.length){$('caption-quick-progress').textContent='V tomto filtri nič nečaká na moderovanie.';captionQuickRender();return}
  const pageCount=Math.min(10,first.pages||1);const pages=[first];
  if(pageCount>1){const rest=await Promise.all(Array.from({length:pageCount-1},(_,i)=>{const p=new URLSearchParams({song,status:'pending',niche,q,page:String(i+2),per_page:'100'});return get('/api/captions/candidates?'+p.toString())}));if(token!==CAPTION_Q_TOKEN||!CAPTION_Q.open)return;pages.push(...rest)}
  const items=pages.flatMap(x=>x.items||[]);CAPTION_Q={items,index:0,decisions:new Map(),skipped:new Set(),open:true,total:first.total||items.length,truncated:(first.pages||1)>10};captionQuickRender();
 }catch(e){if(token!==CAPTION_Q_TOKEN||!CAPTION_Q.open)return;$('caption-quick-card').innerHTML=`<div class="caption-empty">Frontu sa nepodarilo načítať: ${esc(e.message)}</div>`;$('caption-quick-progress').textContent='Chyba pri načítaní'}
}
function captionQuickRender(){
 const q=CAPTION_Q,box=$('caption-quick-card'),save=$('caption-quick-save');
 const approvals=[...q.decisions.values()].filter(x=>x==='approve').length,rejections=[...q.decisions.values()].filter(x=>x==='reject').length;
 save.textContent=`Uložiť rozhodnutia (${q.decisions.size})`;save.disabled=!q.decisions.size;
 const progress=q.items.length?Math.min(100,Math.round(q.index/q.items.length*100)):0;const progressBar=$('caption-quick-progress-bar');if(progressBar)progressBar.style.width=progress+'%';
 if(!q.items.length){box.innerHTML='<div class="caption-empty">Nemáš žiadne čakajúce captiony v tomto filtri.</div>';return}
 if(q.index>=q.items.length){if(progressBar)progressBar.style.width='100%';$('caption-quick-progress').textContent=`Skontrolované ${q.items.length} / ${q.total}${q.truncated?' · zvyšok čaká v ďalšej dávke':''}`;
  box.innerHTML=`<div style="font-size:22px;font-weight:750">Táto dávka je skontrolovaná.</div><div class="caption-quick-meta">Schváliť: ${approvals} · zamietnuť: ${rejections} · preskočiť: ${q.skipped.size}</div><p class="mut">Rozhodnutia ešte nie sú uložené. Môžeš ich uložiť teraz alebo sa vrátiť a upraviť posledné rozhodnutia.</p>`;return}
 const item=q.items[q.index],r=item.row||{};
 $('caption-quick-progress').textContent=`Návrh ${q.index+1} / ${q.items.length} · z celkových ${q.total}${q.truncated?' (načítaná prvá dávka do 1 000)':''} · schváliť ${approvals} · zamietnuť ${rejections} · preskočiť ${q.skipped.size}`;
 box.innerHTML=`<div class="caption-quick-meta">${esc(item.song)} · ${esc(item.niche||'bez niky')} · hook ${esc(item.hook_id||'—')} · ${esc(r.caption_styl||'')}</div><div><div class="eyebrow">TEXT NA OBRAZOVKE</div><div class="caption-screen">${esc(r.on_screen_text||'—')}</div></div><div><div class="eyebrow">CAPTION</div><div class="caption-copy">${esc(r.caption||'—')}</div></div><div class="caption-hashtags">${esc(r.hashtags||'')}</div><div class="caption-quick-meta">Vytvorené ${esc(item.created_at||'')} · ID ${esc(item.candidate_id.slice(0,12))}</div>`;
}
function captionQuickDecide(action){if(!CAPTION_Q.open||CAPTION_Q.index>=CAPTION_Q.items.length)return;const item=CAPTION_Q.items[CAPTION_Q.index];CAPTION_Q.decisions.set(item.candidate_id,action);CAPTION_Q.skipped.delete(item.candidate_id);CAPTION_Q.index++;captionQuickRender()}
function captionQuickSkip(){if(!CAPTION_Q.open||CAPTION_Q.index>=CAPTION_Q.items.length)return;const item=CAPTION_Q.items[CAPTION_Q.index];CAPTION_Q.skipped.add(item.candidate_id);CAPTION_Q.decisions.delete(item.candidate_id);CAPTION_Q.index++;captionQuickRender()}
function captionQuickUndo(){if(!CAPTION_Q.open||CAPTION_Q.index<=0)return;CAPTION_Q.index--;const item=CAPTION_Q.items[CAPTION_Q.index];CAPTION_Q.decisions.delete(item.candidate_id);CAPTION_Q.skipped.delete(item.candidate_id);captionQuickRender()}
async function captionQuickSave(){const approve_ids=[],reject_ids=[];for(const [id,a] of CAPTION_Q.decisions.entries())(a==='approve'?approve_ids:reject_ids).push(id);if(!approve_ids.length&&!reject_ids.length)return;const b=$('caption-quick-save');b.disabled=true;b.textContent='Ukladám…';try{const j=await post('/api/captions/moderate-batch',{approve_ids,reject_ids});if(!j.ok){alert(j.chyba||'Uloženie rozhodnutí zlyhalo.');return}$('caption-generate-status').textContent=j.message;CAPTION_Q.open=false;CAPTION_Q_TOKEN++;$('caption-quick').style.display='none';CAPTION_SELECTED.clear();await captionQueueLoad(1);await loadPipeline()}catch(e){alert('Uloženie zlyhalo: '+e.message)}finally{b.disabled=false;captionQuickRender()}}
function captionQuickClose(){CAPTION_Q_TOKEN++;if(CAPTION_Q.decisions.size){if(confirm(`Máš ${CAPTION_Q.decisions.size} neuložených rozhodnutí. Uložiť ich pred zatvorením?`)){captionQuickSave();return}if(!confirm('Naozaj zahodiť neuložené rozhodnutia?'))return}CAPTION_Q.open=false;$('caption-quick').style.display='none'}
document.addEventListener('keydown',e=>{if(!CAPTION_Q.open||$('caption-quick').style.display==='none')return;if(e.repeat)return;const tag=e.target?.tagName;if(/INPUT|TEXTAREA|SELECT/.test(tag))return;const k=e.key.toLowerCase();if(k==='d'||e.key==='ArrowRight'){e.preventDefault();captionQuickDecide('approve')}else if(k==='a'||e.key==='ArrowLeft'){e.preventDefault();captionQuickDecide('reject')}else if(k==='s'){e.preventDefault();captionQuickSkip()}else if(k==='w'){e.preventDefault();captionQuickUndo()}else if(e.key==='Escape'){e.preventDefault();captionQuickClose()}});
async function captionModerateOne(id,action){await captionModerate([id],action)}
async function captionModerateSelected(action){const ids=[...CAPTION_SELECTED];if(!ids.length){alert('Najprv vyber návrhy.');return}await captionModerate(ids,action)}
async function captionModerate(ids,action){const label=action==='approve'?'schváliť':'zamietnuť';if(!confirm(`Naozaj chceš ${label} ${ids.length} caption návrhov? ${action==='approve'?'Schválené sa pridajú do strategy/captions.csv a budú dostupné rendereru.':'Zamietnuté návrhy zostanú v histórii a renderer ich nepoužije.'}`))return;try{const j=await post('/api/captions/moderate',{candidate_ids:ids,action});if(!j.ok){alert(j.chyba||'Moderovanie zlyhalo.');return}$('caption-generate-status').textContent=j.message||'Hotovo.';for(const id of ids)CAPTION_SELECTED.delete(id);await captionQueueLoad(CAPTION_PAGE);await loadPipeline()}catch(e){alert('Moderovanie sa nepodarilo: '+e.message)}}

let VIDEO_REVIEW_ITEMS=[];let VIDEO_REVIEW_SONGS_READY=false;
async function loadVideoReviewSongs(){if(VIDEO_REVIEW_SONGS_READY)return;try{const j=await get('/api/piesne');const songs=j.piesne||[];const select=$('video-review-song');const current=select.value;select.innerHTML='<option value="">Aktívna pieseň</option>'+songs.map(x=>`<option value="${esc(x.id)}">${esc(x.nazov)}</option>`).join('');if(current)select.value=current;VIDEO_REVIEW_SONGS_READY=true}catch(e){$('video-review-song').innerHTML='<option value="">Aktívna pieseň</option>'}}
async function loadVids(){try{const selected=$('video-review-song')?.value||'';const url='/api/videa'+(selected?'?piesen='+encodeURIComponent(selected):'');const j=await get(url);VS=j.piesen;VIDEO_REVIEW_ITEMS=j.videa||[];const songSelect=$('video-review-song');if(songSelect&&!songSelect.value&&VS&&[...songSelect.options].some(o=>o.value===VS))songSelect.value=VS;renderVideoReviewCards(j)}catch(e){$('vids').innerHTML=`<div class="caption-empty">Videá sa nepodarilo načítať: ${esc(e.message)}</div>`}}
function renderVideoReviewCards(meta){const v=VIDEO_REVIEW_ITEMS;const filter=$('video-review-filter')?.value||'pending';const q=($('video-review-search')?.value||'').trim().toLocaleLowerCase('sk');const status=x=>x.naplanovane?'scheduled':x.hlas===1?'approved':x.hlas===0?'rejected':'pending';const matches=x=>(filter==='all'||status(x)===filter)&&(!q||[x.tema,x.hook,x.styl,x.text,x.popis,x.pesnicka].some(y=>(y||'').toLocaleLowerCase('sk').includes(q)));const items=v.filter(matches);const pending=v.filter(x=>status(x)==='pending').length,approved=v.filter(x=>status(x)==='approved').length,rejected=v.filter(x=>status(x)==='rejected').length;
 $('vsum').textContent=`${v.length} videí v tejto piesni · zobrazených ${items.length}`;$('video-pending-count').textContent='Čakajúce: '+pending;$('video-approved-count').textContent='Schválené: '+approved;$('video-rejected-count').textContent='Zamietnuté: '+rejected;$('pub').disabled=!approved;$('pub').textContent=`Pripraviť schválené na mobil (${approved})`;
 $('vrez').textContent=meta?.rezim==='auto'?`Automatický režim: video bez hlasu môže byť naplánované po ${meta.okno_h} h. NIE ho pred zverejnením stiahne.`:'Manuálny režim: von ide len to, čo schváliš. NIE sa nezverejní a môže sa nahradiť.';
 if(!items.length){$('vids').innerHTML=`<div class="caption-empty">${v.length?'Žiadne videá nezodpovedajú tomuto filtru.':'Zatiaľ tu nie sú žiadne videá. Vyrob ich v sekcii Vytvárať videá.'}</div>`;return}
 $('vids').innerHTML=items.map(x=>{const st=status(x),label={pending:'Čaká na kontrolu',approved:'Schválené',rejected:'Zamietnuté',scheduled:'Naplánované'}[st],video=x.subor?`<video class="video-card-player" src="${esc(x.subor)}" controls preload="metadata" playsinline muted></video>`:'<div class="caption-empty">Video chýba</div>';return `<article class="vid video-card ${st==='approved'?'y':st==='rejected'?'n':''}">${video}<div class="video-card-status"><b>${esc(x.tema||'Bez témy')}</b><span class="pill ${st==='approved'?'ok':st==='rejected'?'error':st==='pending'?'warning':''}">${label}</span></div><div class="video-card-copy"><div class="video-card-meta">${esc(x.pesnicka||VS)} · ${esc(x.hook||'bez hooku')} · ${esc(x.styl||'')}</div><div style="font-weight:700;margin:7px 0">${esc(x.text||'')}</div><div class="pop">${esc(x.popis||'')}</div></div><div class="video-card-actions"><button class="btn primary-review" onclick="rvOpen('${esc(x.video_id)}')">▶ Otvoriť review</button>${st==='pending'?`<button class="btn no" onclick="sch('${esc(x.video_id)}',0)">✕ NIE</button><button class="btn yes" onclick="sch('${esc(x.video_id)}',1)">✓ ÁNO</button>`:st==='approved'||st==='rejected'?`<button class="btn" onclick="sch('${esc(x.video_id)}',null)">↶ Vrátiť</button>`:''}</div></article>`}).join('');
 document.querySelectorAll('.video-card-player').forEach(player=>{player.muted=!reviewAudioEnabled();player.defaultMuted=player.muted;player.addEventListener('play',()=>{document.querySelectorAll('.video-card-player').forEach(other=>{if(other!==player)other.pause()})});player.addEventListener('volumechange',()=>{saveReviewAudioEnabled(!player.muted)})})}
async function sch(id,h){const j=await post('/api/schval',{piesen:VS,video_id:id,hlas:h});loadVids();refreshBadge();if(j.nahrada)poll()}
let RV={q:[],i:0,done:[],pend:null,lock:0,open:false,muted:true};
const RV_AUDIO_KEY='lavide.review.audio-enabled.v1';
const RV_LEGACY_MUTE_KEY='lavide.review.muted.v1';
function reviewAudioEnabled(){try{const shared=localStorage.getItem(RV_AUDIO_KEY);return shared!==null?shared==='true':localStorage.getItem(RV_LEGACY_MUTE_KEY)==='false'}catch(e){return false}}
function applySharedReviewAudio(enabled){const muted=!enabled;document.querySelectorAll('.video-card-player').forEach(v=>{v.muted=muted;v.defaultMuted=muted});if(RV&&RV.open){RV.muted=muted;const v=$('rvv');if(v){v.muted=muted;v.defaultMuted=muted}rvUpdateMuteButton()}try{const w=$('zf').contentWindow;if(w&&w.setAudioMuted)w.setAudioMuted(muted,false)}catch(e){}}
function saveReviewAudioEnabled(enabled){try{localStorage.setItem(RV_AUDIO_KEY,String(!!enabled));localStorage.setItem(RV_LEGACY_MUTE_KEY,String(!enabled));localStorage.setItem('lavide.footage-review.muted.v1',String(!enabled))}catch(e){}applySharedReviewAudio(!!enabled)}
window.addEventListener('storage',e=>{if(e.key===RV_AUDIO_KEY)applySharedReviewAudio(e.newValue==='true')});
function rvReadMute(){return !reviewAudioEnabled()}
function rvSaveMute(){saveReviewAudioEnabled(!RV.muted)}
const NIKY_LABELS={introvert:'Samota / introvert',rano_po:'Ráno po',piatok_vecer:'Piatkový večer',situationship:'Vzťahy',red_flags:'Správy / red flags',zly_den:'Daždivý alebo zlý deň',skuskove:'Škola / skúškové',silvester:'Silvester',muzikanti:'Hudobníci a nástroje',sk_cz_hudba:'SK/CZ hudobná scéna'};
async function rvOpen(videoId=''){document.querySelectorAll('video,audio').forEach(el=>{if(el.id!=='rvv')el.pause()});try{const w=$('zf').contentWindow;if(w&&w.pauseForParentReview)w.pauseForParentReview()}catch(e){}const selected=$('video-review-song')?.value||'';const url='/api/videa'+(selected?'?piesen='+encodeURIComponent(selected):'');const j=await get(url);VS=j.piesen;
 const all=(j.videa||[]).filter(x=>x.subor);const queue=videoId?all.filter(x=>x.video_id===videoId):all.filter(x=>x.hlas==null&&!x.naplanovane);const initial=0;
 RV={q:queue,i:Math.max(0,initial),done:[],pend:null,lock:0,open:true,sel:new Set(),muted:rvReadMute(),sp:0};
 $('rv').style.display='flex';document.body.classList.add('rv-open');const v=$('rvv');v.pause();v.muted=RV.muted;v.defaultMuted=RV.muted;rvUpdateMuteButton();rvShow();window.focus();}
function rvChips(){const x=RV.q[RV.i];RV.sel=new Set(x&&x.niky_hlas||[]);rvPaintChips()}
function rvPaintChips(){$('rvchips').innerHTML=NIKY.map((n,i)=>`<button type="button" class="rv-chip" aria-pressed="${RV.sel.has(n)}" onclick="rvTag(${i})"><kbd>${i===9?'0':i+1}</kbd>${esc(NIKY_LABELS[n]||n)}</button>`).join('')}
function rvTag(i){const x=RV.q[RV.i];if(!x||i>=NIKY.length)return;const n=NIKY[i];RV.sel.has(n)?RV.sel.delete(n):RV.sel.add(n);x.niky_hlas=[...RV.sel];rvPaintChips()}
function rvClearTags(){const x=RV.q[RV.i];if(!x)return;RV.sel.clear();x.niky_hlas=[];rvPaintChips();rvMsg('Štítky vymazané')}
function rvUpdateMuteButton(){const b=$('rv-mute-btn');if(!b)return;b.textContent=RV.muted?'Zvuk vypnutý':'Zvuk zapnutý';b.setAttribute('aria-pressed',String(RV.muted))}
function rvToggleMute(){const v=$('rvv');RV.muted=!RV.muted;rvSaveMute();v.muted=RV.muted;v.defaultMuted=RV.muted;rvUpdateMuteButton();rvMsg(RV.muted?'Zvuk vypnutý':'Zvuk zapnutý')}
$('rvv').addEventListener('volumechange',()=>{if(RV.open){RV.muted=$('rvv').muted;rvSaveMute();rvUpdateMuteButton()}});
async function rvToggleFullscreen(){const el=$('rv');try{if(document.fullscreenElement){await document.exitFullscreen()}else if(el.requestFullscreen){await el.requestFullscreen()}else{rvMsg('Fullscreen tento prehliadač nepodporuje')}}catch(e){rvMsg('Fullscreen sa nepodarilo zapnúť: '+e.message)}}
document.addEventListener('fullscreenchange',()=>{const b=$('rv-fs-btn');if(b)b.textContent=document.fullscreenElement?'⛶ Ukončiť fullscreen':'⛶ Celá obrazovka'});
function rvDiv(x){const d=$('rvdiv'),same=RV.q.filter(y=>y.tema===x.tema);const hs=[...new Set(same.map(y=>y.hook+(y.hook_text?' – '+y.hook_text.split('/')[0].trim():'')))].slice(0,6);
 d.innerHTML=`<div style="opacity:.7;font-size:18px">Nová téma ${x.tema_poradie} z ${x.tem_spolu}</div><div style="font-size:44px;font-weight:700">${esc(x.tema)}</div><div style="font-size:22px">${same.length} videí na schválenie (v téme celkom ${x.tema_n})</div><div style="font-size:15px;opacity:.8;max-width:80vw">Hooky: ${hs.map(esc).join(' · ')}</div><div style="margin-top:14px;opacity:.7">Skontroluj, či skript, tón a estetika sedia téme.</div><button class="btn" type="button" style="margin-top:12px;padding:12px 22px" onclick="rvContinue()">Pozrieť video →</button><div style="opacity:.6;font-size:12px">Enter alebo ľubovoľná klávesa pokračuje · W = späť</div>`;d.style.display='flex'}
function rvContinue(){if(!RV.open||!RV.div)return;RV.div=false;$('rvdiv').style.display='none';$('rvv').play().catch(()=>rvMsg('Prehrávanie sa nepodarilo spustiť. Stlač Prehrať.'))}
function rvShow(){const x=RV.q[RV.i],v=$('rvv');$('rvcnt').textContent=`Zostáva ${RV.q.length-RV.i}`;rvChips();
 const pr=RV.q[RV.i-1];RV.div=!!(x&&(!pr||pr.tema!==x.tema)&&RV.dv!==RV.i);if(RV.div){RV.dv=RV.i;rvDiv(x);v.pause()}else $('rvdiv').style.display='none';
 $('rvtema').innerHTML=x?`<b>Téma: ${esc(x.tema)}</b> (${x.tema_i}/${x.tema_n}) · ${esc(x.hook)} · ${esc(x.pesnicka)}${x.format?' · '+esc(x.format):''}${x.styl?' · '+esc(x.styl):''}<br><span style="opacity:.75">${esc((x.hook_text||'').replace(/\n/g,' / '))}</span>`:'';$('rvpop').textContent=x?x.popis:'';
 $('rvend').style.display=x?'none':'flex';v.style.display=x?'block':'none';$('rvtxt').textContent=x?x.text:'';
 v.pause();v.muted=RV.muted;v.defaultMuted=RV.muted;rvUpdateMuteButton();
 if(x){v.playbackRate=RVSP[RV.sp||0];v.removeAttribute('src');v.load();v.src=x.subor;v.load();if(!RV.div)v.play().catch(()=>rvMsg('Prehrávanie sa nepodarilo spustiť. Stlač Prehrať.'))}else{v.removeAttribute('src');v.load()}}
const RVSP=[1,1.5,2,3,4];
function rvSpeed(d){RV.sp=d===0?0:Math.max(0,Math.min(RVSP.length-1,(RV.sp||0)+d));$('rvv').playbackRate=RVSP[RV.sp];rvMsg('Rýchlosť '+RVSP[RV.sp]+'×')}
function rvMsg(t){$('rvmsg').textContent=t}
async function rvSend(id,h,niky){const j=await post('/api/schval',{piesen:VS,video_id:id,hlas:h,niky});if(j.nahrada)poll();refreshBadge()}
function rvFlush(){if(RV.pend){clearTimeout(RV.pend.t);const p=RV.pend;RV.pend=null;rvSend(p.id,p.h,p.niky)}}
function rvVote(h){const x=RV.q[RV.i];if(!x||Date.now()<RV.lock)return;RV.lock=Date.now()+300;rvFlush();
 RV.done.push({id:x.video_id,h,sent:h===1});RV.i++;
 if(h===1){rvSend(x.video_id,1,x.niky_hlas);rvMsg('ÁNO ✓ (Z = späť)')}
 else{const p={id:x.video_id,h:0,niky:x.niky_hlas};p.t=setTimeout(()=>{if(RV.pend===p){RV.pend=null;RV.done.forEach(d=>{if(d.id===p.id)d.sent=true});rvSend(p.id,0,p.niky)}},2500);RV.pend=p;rvMsg('NIE ✗ (Z do 2,5 s = späť)')}
 rvShow()}
function rvSkip(){if(!RV.q[RV.i]||Date.now()<RV.lock)return;RV.lock=Date.now()+300;RV.done.push({id:RV.q[RV.i].video_id,h:undefined});RV.i++;rvMsg('Preskočené');rvShow()}
function rvUndo(){const d=RV.done.pop();if(!d)return;RV.i--;
 if(d.h===undefined){}
 else if(RV.pend&&RV.pend.id===d.id){clearTimeout(RV.pend.t);RV.pend=null}
 else rvSend(d.id,null);
 rvMsg('Vrátené');rvShow()}
function rvClose(){rvFlush();RV.open=false;const el=$('rv');if(document.fullscreenElement===el)document.exitFullscreen().catch(()=>{});el.style.display='none';document.body.classList.remove('rv-open');const rv=$('rvv');rv.pause();rv.muted=RV.muted;rv.defaultMuted=RV.muted;rv.removeAttribute('src');rv.load();loadVids()}
addEventListener('keydown',e=>{if(!RV.open)return;const t=e.target&&e.target.tagName;
 if(/INPUT|TEXTAREA|SELECT/.test(t)||e.ctrlKey||e.metaKey||e.altKey)return;
 if(RV.div&&e.key!=='Escape'&&(e.key.length===1||/^(Arrow|Enter)/.test(e.key))){e.preventDefault();if(e.repeat)return;if(e.key.toLowerCase()==='w'){rvUndo();return}rvContinue();return}
 const k=e.key,pa=()=>{const v=$('rvv');v.paused?v.play():v.pause()},m={ArrowRight:()=>rvVote(1),d:()=>rvVote(1),y:()=>rvVote(1),ArrowLeft:()=>rvVote(0),a:()=>rvVote(0),n:()=>rvVote(0),w:rvUndo,z:()=>rvSpeed(-1),x:()=>rvSpeed(1),c:()=>rvSpeed(0),s:rvSkip,q:()=>{const v=$('rvv');v.currentTime=0;v.play()},e:pa,' ':pa,m:rvToggleMute,f:rvToggleFullscreen,Escape:rvClose}[k.length===1?k.toLowerCase():k]||(/^[1-9]$/.test(k)?()=>rvTag(+k-1):k==='0'?()=>rvTag(9):null);
 if(!m)return;e.preventDefault();if(!e.repeat)m()});
async function loadMob(){const j=await get('/api/mobil');
 $('mfold').innerHTML=`Zložka: ${esc(j.zlozka)}`+(j.predvolena?' · <b>Tip:</b> nastav zložku Google Drive/OneDrive v okne „Čo potrebujem od teba“, potom máš videá rovno v mobile.':'');
 if(!j.polozky.length){$('mitems').innerHTML='<div class="card">Nič na zverejnenie. Schváľ videá v karte Videá a klikni „Pripraviť na mobil“.</div>';return}
 let last='';$('mitems').innerHTML=j.polozky.map((x,i)=>{const h=x.den!==last?`<h3>${new Date(x.den).toLocaleDateString('sk',{weekday:'long',day:'numeric',month:'numeric'})}</h3>`:'';last=x.den;
  const t=Object.entries(x.texty).map(([k,v],m)=>`<div class="mut">${esc(k)} <button class="btn" onclick="cp(this,${i},${m})">Kopírovať</button></div><div class="pop">${esc(v)}</div>`).join('');
  return h+`<div class="card row" style="align-items:flex-start;${x.hotovo?'opacity:.5':''}"><video src="${esc(x.subor)}" controls preload="metadata" playsinline muted style="width:150px;height:auto;max-height:260px;object-fit:contain;background:#000;border-radius:8px"></video>
  <div style="flex:1"><b>${esc(x.cas)}</b> <label><input type="checkbox" ${x.hotovo?'checked':''} onchange="post('/api/mobil/hotovo',{kluc:'${esc(x.kluc)}',hotovo:this.checked}).then(loadMob)"> zverejnené</label>${x.v_bufferi.length?` <span class="mut">v Bufferi: ${x.v_bufferi.map(p=>PLN[p]).join(', ')} ✓ (zverejní sa samo)</span>`:''}${j.schranka?(x.v_schranke?' <span class="mut">v TikTok schránke ✓</span>':` <button class="btn" onclick="inbox(${i})">Do TikTok schránky</button>`):''}${t}</div></div>`}).join('');window.MOB=j.polozky}
const PLN={tiktok:'TikTok',instagram:'Instagram',youtube:'YouTube'};
async function loadBuf(){
 const [j,p]=await Promise.all([get('/api/mobil'),get('/api/publishing/snapshot')]);const b=j.buffer;const c=p.counts||{};
 $('bfstav').innerHTML=!b.zapnuty?'Buffer je vypnutý (config.yaml → publish.buffer.enabled).':!b.kluc?'Chýba kľúč Buffer API: vlož ho v okne „Čo potrebujem od teba“.':
  'Vo fronte podľa účtov: '+b.ucty.map(u=>`${esc(u.nazov===u.siet?PLN[u.siet]:u.nazov+' ('+PLN[u.siet]+')')} <b>${b.fronta[u.nazov]||0}</b>/${b.limit}`).join(' · ')+(b.posledne?` · naposledy doplnené ${esc(b.posledne)}`:'');
 $('bfgo').disabled=!(b.zapnuty&&b.kluc);$('bfpreview').disabled=!b.kluc;$('bfsync').disabled=!b.kluc;
 $('bfsummary').textContent=`${p.total||0} príspevkov · naplánované ${c.scheduled||0} · publikovanie ${c.publishing||0} · zverejnené ${c.published||0} · chyby ${c.error||0} · čaká na potvrdenie ${c.awaiting_status||0}`;
 const stateLabel={scheduled:'Naplánované',publishing:'Publikuje sa',published:'Zverejnené',error:'Chyba',awaiting_status:'Čaká na potvrdenie',draft:'Bez postu'};
 const stateColor={published:'var(--ok)',error:'var(--no)',scheduled:'var(--ac)',publishing:'#d69e2e',awaiting_status:'#d69e2e',draft:'var(--mut)'};
 $('bfstatuslist').innerHTML=(p.posts||[]).length?`<div style="overflow-x:auto"><table><thead><tr><th>Termín</th><th>Video</th><th>Účet / sieť</th><th>Stav</th><th>Pokusy</th><th>Kontrola</th></tr></thead><tbody>${p.posts.map(x=>`<tr><td>${esc((x.due||'').replace('T',' ').slice(0,16)||'–')}</td><td>${esc(x.video_id||'')}</td><td>${esc(x.ucet)} <span class="mut">${esc(PLN[x.platforma]||x.platforma)}</span></td><td><b style="color:${stateColor[x.stav]||'var(--mut)'}">${stateLabel[x.stav]||esc(x.stav)}</b>${x.buffer_status?` <span class="mut">(${esc(x.buffer_status)})</span>`:''}${x.status_error?`<div class="mut" title="${esc(x.status_error)}">Kontrola zlyhala: ${esc(x.status_error.slice(0,120))}</div>`:''}</td><td>${x.pokusy||0}</td><td>${esc((x.status_checked_at||'').replace('T',' ').slice(0,16)||'ešte neoverené')}</td></tr>`).join('')}</tbody></table></div>`:'<p class="mut">Zatiaľ nemáme žiadne Buffer posty v lokálnom manifeste.</p>';
 const it=j.polozky.filter(x=>!x.hotovo);
 if(!it.length){$('bfitems').innerHTML='<div class="card">Nič nečaká na naplánovanie. Schváľ videá v karte Videá a priprav ich na publikovanie.</div>';return}
 $('bfitems').innerHTML=it.map(x=>{const i=j.polozky.indexOf(x);
  const st=b.platformy.map(p=>x.v_bufferi.includes(p)?`<span style="color:var(--ok)">${PLN[p]} ✓</span>`:`<span class="mut">${PLN[p]} čaká</span>`).join(' · ');
  const t=Object.entries(x.texty).map(([k,v],m)=>`<div class="mut">${esc(k)} <button class="btn" onclick="cp(this,${i},${m})">Kopírovať</button></div><div class="pop">${esc(v)}</div>`).join('');
  return `<div class="card row" style="align-items:flex-start"><video src="${esc(x.subor)}" controls preload="metadata" playsinline muted style="width:150px;height:auto;max-height:260px;object-fit:contain;background:#000;border-radius:8px"></video>
  <div style="flex:1"><b>${esc(x.den)} ${esc(x.cas)}</b> · ${st}${t}</div></div>`}).join('');window.MOB=j.polozky}
async function bfPreview(){const j=await post('/api/publishing/preview',{});if(!j.ok)alert(j.sprava);else poll()}
async function bfSync(){const j=await post('/api/publishing/sync',{});if(!j.ok)alert(j.sprava);else poll()}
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
 const j=await post('/api/metriky',{riadky:rows,spracuj:true});$('msaved').textContent=j.spustene?'Uložené, model sa učí (stav v hornej lište a v Pipeline).':'Uložené. Model sa naučí, keď dobehne aktuálna úloha.';poll()}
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
 <div style="display:flex;flex-wrap:wrap;gap:8px;margin-top:8px">${g.vzorka.map(v=>`<div style="width:320px" id="zv-${gi}-${esc(v.id)}">${v.video?`<video src="${esc(v.video)}" poster="${esc(v.nahlad)}" muted loop playsinline controls preload="none" style="width:320px;height:180px;object-fit:contain;background:#000;border-radius:6px"></video>`:`<img loading="lazy" src="${esc(v.nahlad)}" style="width:320px;height:180px;object-fit:contain;background:#222;border-radius:6px" onerror="this.alt='bez náhľadu'">`}
 <div style="font-size:12px"><span class="mut">${v.odkaz?`<a href="${esc(v.odkaz)}" target="_blank">${esc(v.id.slice(0,40))}</a>`:esc(v.id.slice(0,40))}</span><br><b>Dôvod:</b> ${esc((v.veta||v.dovod).slice(0,220))}</div>
 <button class="btn yes" onclick="zamPosud(this,'${v.typ}','${esc(v.id)}',true,'${esc(v.dovod.replace(/'/g,''))}')">Toto bolo dobré</button> <button class="btn" onclick="zamPosud(this,'${v.typ}','${esc(v.id)}',false,'${esc(v.dovod.replace(/'/g,''))}')">Správne zamietnuté</button></div>`).join('')}</div></div>`).join('')}
async function loadSchv(){const z=$('schz').value,n=$('schn').value;const j=await get('/api/schvalene?zdroj='+encodeURIComponent(z)+'&nika='+encodeURIComponent(n));
 $('schsum').textContent='· '+j.spolu+' klipov';const sel=$('schn'),cur=sel.value;sel.innerHTML='<option value="">všetky niky</option>'+j.niky.map(x=>`<option${x===cur?' selected':''}>${esc(x)}</option>`).join('');
 $('schpocty').innerHTML='Podľa zdroja (ÁNO / NIE / čaká): '+Object.entries(j.pocty).map(([k,v])=>esc(k)+' '+v.ano+'/'+v.nie+'/'+v.caka).join(' · ');
 const farba={vlastne:'#2e7d32',library:'#6c5ce7',archive:'#1565c0',stock:'#c62828'},meno={vlastne:'vlastný',library:'lokálna knižnica',archive:'archív',stock:'stock'};
 $('schlist').innerHTML=j.klipy.map(x=>`<div style="width:300px"><video src="/video/${encodeURIComponent(x.id)}" poster="/api/zamietnute/nahlad?id=${encodeURIComponent(x.id)}" muted loop playsinline controls preload="none" style="width:300px;height:170px;object-fit:contain;background:#000;border-radius:6px"></video>
 <div style="font-size:12px"><span style="background:${farba[x.druh]};padding:1px 8px;border-radius:8px;font-weight:700">${meno[x.druh]}${x.druh==='stock'?': '+esc(x.poskytovatel||x.zdroj):''}</span> <span class="mut">${esc(x.id.slice(0,36))} · ${esc(x.rozmer)}</span><br><span class="mut">${esc(x.niky.join(', '))}</span></div>
 <button class="btn" onclick="schHlas(this,'${esc(x.id)}',null)">Vrátiť do hlasovania</button> <button class="btn no" onclick="schHlas(this,'${esc(x.id)}',0)">Zamietnuť</button></div>`).join('')||'<p class="mut">Nič.</p>'}
async function schHlas(b,id,h){b.parentElement.style.opacity=.3;await post('/api/hlas',{id,hlas:h});b.parentElement.remove()}
let LIBRARY_TAB='vote';
$('zf').addEventListener('load',()=>{if(curTab!=='zabery'||LIBRARY_TAB!=='vote'){try{const w=$('zf').contentWindow;if(w&&w.pauseForParentReview)w.pauseForParentReview()}catch(e){}}});
async function loadLibraryDashboard(){try{const o=await get('/api/prehlad');const z=o.zabery||{};$('lib-total').textContent=z.spolu??'0';$('lib-pending').textContent=z.zostava??'0';$('lib-approved').textContent=z.ano??'0';$('lib-rejected').textContent=z.nie??'0'}catch(e){$('library-summary').setAttribute('title','Štatistiky knižnice sa nepodarilo načítať: '+e.message)}}
function libraryTab(name){LIBRARY_TAB=name;const map={vote:'library-vote-panel',approved:'library-approved-panel',model:'library-model-panel'};Object.entries(map).forEach(([k,id])=>{$(id).style.display=k===name?'block':'none';const b=$('library-tab-'+k);b.classList.toggle('active',k===name);b.setAttribute('aria-selected',String(k===name))});if(name==='vote'){const f=$('zf');if(f.src.endsWith('blank'))f.src='/zabery?embedded=1';else try{const w=f.contentWindow;if(w&&w.document.getElementById('done')?.style.display==='block'&&w.resumeQueueFromParent)w.resumeQueueFromParent();else if(w&&w.resumeForParentReview)w.resumeForParentReview()}catch(e){} }else{try{const w=$('zf').contentWindow;if(w&&w.pauseForParentReview)w.pauseForParentReview()}catch(e){}if(name==='approved')loadSchv();else if(name==='model')loadZm()}}
function libraryRefreshVote(){try{const w=$('zf').contentWindow;if(w&&w.load){w.seen?.clear?.();w.load()}else $('zf').src='/zabery?embedded=1'}catch(e){$('zf').src='/zabery?embedded=1'}}
function stlmVsetko(persist=true){document.querySelectorAll('video,audio').forEach(v=>{v.pause();v.muted=true;v.defaultMuted=true});RV.muted=true;if(persist)rvSaveMute();rvUpdateMuteButton();try{const w=$('zf').contentWindow;w.document.querySelectorAll('video,audio').forEach(v=>{v.pause();v.muted=true;v.defaultMuted=true});if(w.setAudioMuted)w.setAudioMuted(true,persist)}catch(e){}}
// Naraz hrá najviac jedno médium. Pri strate fokusu sa prehrávanie zastaví, preferencia zvuku sa však nemení.
document.addEventListener('play',e=>{document.querySelectorAll('video,audio').forEach(v=>{if(v!==e.target)v.pause()});if(e.target.id==='rvv'&&!RV.open){e.target.pause();e.target.muted=true}},true);
document.addEventListener('visibilitychange',()=>{if(document.hidden)stlmVsetko(false)});window.addEventListener('blur',()=>stlmVsetko(false));window.addEventListener('focus',()=>{applySharedReviewAudio(reviewAudioEnabled())});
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
 $('st-cas').textContent='Posledná aktualizácia '+j.teraz.slice(11);const v=j.verzia,b=j.beh;
 const live=$('home-live');if(live)live.innerHTML=`<div class="row" style="justify-content:space-between"><b>${b.bezi?'Práve prebieha: '+esc(b.nazov):'Systém je pripravený na prácu'}</b><span class="pill ${b.bezi?'running':'ok'}">${b.bezi?'Beží':'Nečinný'}</span></div><p class="mut">${b.bezi?esc(b.krok||'Úloha prebieha'):'Môžeš vytvoriť testovacie video, skontrolovať knižnicu alebo otvoriť posledné behy.'}</p>`;
 const hk=$('home-clips'),hr=$('home-review'),hq=$('home-queued'),hb=$('home-running');if(hk)hk.textContent=String(j.katalog?.spolu??0);if(hr)hr.textContent=String(j.davky?.caka_na_schvalenie??0);if(hq)hq.textContent=String(j.davky?.v_rade??0);if(hb)hb.textContent=b.bezi?'Áno':'Nie';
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
setInterval(()=>{if(curTab==='stav'&&!document.hidden)loadStav();if(curTab==='pipeline'&&!document.hidden)loadPipeline()},4000);loadVer();setInterval(loadVer,15000);
tab('stav');loadSongOptions();loadOv();poll();audBadge();setInterval(audBadge,600000);auBadge();setInterval(()=>auBadge(),300000);
const zije=()=>fetch('/api/zije').catch(()=>{});zije();setInterval(zije,4000);
addEventListener('pagehide',()=>navigator.sendBeacon('/api/zatvorene'));addEventListener('pageshow',zije);
</script></html>"""


if __name__ == "__main__":
    main()
