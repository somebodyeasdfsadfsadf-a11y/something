"""Fáza 1 vzhľadu: letterbox (zdroj celý, bez orezu) + ľahký filter kamery z 2000s + kontrola kvality klipu.

Pravidlá (2026-12-15): žiadny orez na výšku, zväčšenie max ~2x, filter v plnom rozlíšení (žiadne 540 px),
zrno max ~10, pečiatka dátumu mimo spodných 300 px. Prahy kvality sú odhady (TikTok oficiálny prah nezverejňuje),
preto sú v config.yaml -> render.letterbox a dajú sa upraviť podľa vzorky klipov.
"""
from __future__ import annotations

import hashlib
import json
import random
import subprocess
from pathlib import Path

DEFAULTS = {
    "enabled": False,
    "max_zoom": 2.0,       # zdroj sa zväčší najviac 2x, inak sa klip preskočí
    "min_height": 480,     # výška zdroja v px (vodorovný zdroj: kratšia strana)
    "min_bright": 8.0,     # priemerný jas 0-255; tma a noc sú povolené, vyradí sa len takmer čierny klip
    "max_flat": 0.5,       # podiel snímok, kde 2 jasové úrovne tvoria > 80 % obrazu (titulná karta, logo, text, čierna)
    "peciatka": ["handycam"],  # filtre kamery, ktoré dostanú dátumovú pečiatku (predvolene len účet s handycam = tt-vnutro); [] = nikde
    "min_sat": 0.08,       # priemerná sýtosť farieb 0-1; pod tým je klip čiernobiely alebo sépiový a vyradí sa
    "max_holes": 0.14,     # okraj obrazu (7 % šírky vľavo alebo vpravo) výrazne svetlejší ako stred = dierky filmovej pásky
    "max_strips": 0.5,     # podiel snímok s >= 3 ostrými vodorovnými skokmi jasu (pásik filmovej pásky, mriežka)
    "min_sharp": 1.2,      # priemer |Laplace| (testovací ostrý obraz 4.0, rozmazaný 0.9)
    "y_center": 0.46,      # stred obrazu ako podiel výšky (mierne nad stredom)
    "bottom_safe": 300,    # spodných 300 px nechať bez textu a pečiatky
    "default": "handycam",
    "ucty": {"tt-vnutro": "handycam", "tt-noc": "vhs", "tt-hudba": "kompakt"},
}

# Ľahké filtre počítané v plnom rozlíšení obrazu (pred pridaním čiernych pruhov). Zrno <= 10.
FILTRE = {
    "handycam": ("eq=saturation=0.82:contrast=1.04:gamma=1.04,colorbalance=rs=0.04:bs=-0.04,"
                 "noise=alls=8:allf=t,vignette=PI/5"),
    "vhs": ("eq=saturation=0.78:contrast=1.08,rgbashift=rh=-2:bh=2,gblur=sigma=0.6,"
            "noise=alls=9:allf=t,drawgrid=y=0:h=4:t=1:c=black@0.08"),
    "kompakt": "eq=saturation=1.15:contrast=1.08:brightness=0.02,unsharp=5:5:0.8,vignette=PI/4,noise=alls=4:allf=t",
}
FARBA_PECIATKY = {"handycam": "0xffb347", "vhs": "0xf2f2f2", "kompakt": "0xff8c1a"}
MESIACE = ["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"]


def nastavenie(cfg: dict) -> dict:
    """render.letterbox spojené s predvolenými hodnotami."""
    n = dict(DEFAULTS)
    n["ucty"] = dict(DEFAULTS["ucty"])
    z = (cfg.get("render", {}) or {}).get("letterbox", {}) or {}
    for k, v in z.items():
        if k == "ucty" and isinstance(v, dict):
            n["ucty"].update(v)
        else:
            n[k] = v
    return n


def aktivne(cfg: dict) -> bool:
    return bool(nastavenie(cfg).get("enabled"))


def filter_pre(nast: dict, ucet: str | None) -> str:
    f = nast["ucty"].get(ucet or "", nast["default"])
    return f if f in FILTRE else nast["default"]


def rozmer(f: Path) -> tuple[int, int]:
    r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height",
                        "-of", "csv=p=0:s=x", str(f)], capture_output=True, text=True)
    try:
        w, h = r.stdout.strip().split("x")[:2]
        return int(w), int(h)
    except ValueError:
        return 0, 0


def zoom(sw: int, sh: int, W: int, H: int) -> float:
    """Koľkokrát sa zdroj zväčší, aby sa celý zmestil do WxH (bez orezu)."""
    return min(W / sw, H / sh) if sw and sh else 99.0


def sytost(f: Path) -> float:
    """Priemerná sýtosť farieb 0-1 zo snímok za prvých 8 s (max-min kanálov / 255). Čiernobiele ~0, sépia ~0,05-0,10, farebný film 0,15+."""
    import numpy as np
    w, h = 270, 152
    r = subprocess.run(["ffmpeg", "-v", "error", "-t", "8", "-i", str(f), "-vf", f"fps=1,scale={w}:{h},format=rgb24",
                        "-f", "rawvideo", "-"], capture_output=True)
    n = len(r.stdout) // (w * h * 3)
    if n == 0:
        return 0.0
    a = np.frombuffer(r.stdout[:n * w * h * 3], dtype=np.uint8).reshape(n, h, w, 3).astype(np.float32)
    return float(((a.max(axis=3) - a.min(axis=3)) / 255.0).mean())


def merania(f: Path) -> tuple[float, float, float, float, float]:
    """(priemerný jas, ostrosť) z ~3 snímok za prvé 3 s, počítané v numpy (nezávisle od verzie ffmpeg).
    Ostrosť = priemer |Laplace| na šedej snímke 540x304."""
    import numpy as np
    w, h = 540, 304
    r = subprocess.run(["ffmpeg", "-v", "error", "-t", "8", "-i", str(f), "-vf", f"fps=1,scale={w}:{h},format=gray",
                        "-f", "rawvideo", "-"], capture_output=True)
    n = len(r.stdout) // (w * h)
    if n == 0:
        return 0.0, 0.0, 0.0, 0.0, 0.0
    raw = np.frombuffer(r.stdout[:n * w * h], dtype=np.uint8).reshape(n, h, w)
    fr = raw[:3].astype(np.float32)  # jas a ostrosť z prvých ~3 s, ako doteraz
    lap = (fr[:, :-2, 1:-1] + fr[:, 2:, 1:-1] + fr[:, 1:-1, :-2] + fr[:, 1:-1, 2:] - 4 * fr[:, 1:-1, 1:-1])
    # plochosť: podiel snímok, kde 2 z 16 jasových úrovní tvoria > 80 % obrazu (titulná karta, logo, text, čierna)
    plochost = sum(1 for x in raw if np.sort(np.bincount((x >> 4).ravel(), minlength=16) / x.size)[-2:].sum() > 0.8) / n
    # pásiky: snímky s >= 3 ostrými vodorovnými skokmi jasu (zložené zábery zo starej filmovej pásky)
    riadky = raw.astype(np.float32).mean(axis=2)
    pasiky = float(((np.abs(np.diff(riadky, axis=1)) > 30).sum(axis=1) >= 3).mean())
    # dierky filmovej pásky: svetlé obdĺžniky na okraji (7 % šírky) viac ako v strede obrazu
    pas = max(1, int(w * 0.07))
    sv = lambda x: (x > 180).mean(axis=(1, 2))  # noqa: E731
    dierky = float(np.max(np.maximum(sv(raw[:, :, :pas]), sv(raw[:, :, -pas:])) - sv(raw[:, :, int(w * 0.3):int(w * 0.7)])))
    return float(fr.mean()), float(np.abs(lap).mean()), float(plochost), pasiky, max(0.0, dierky)


def kvalita_ok(f: Path, nast: dict, W: int = 1080, H: int = 1920, cache: dict | None = None) -> tuple[bool, str]:
    """Klip vyhovuje, ak má dosť výšky, zväčšenie <= max_zoom, nie je príliš tmavý a je dosť ostrý."""
    key = None
    if cache is not None:
        st = f.stat()
        key = f"{f}|{st.st_size}|{int(st.st_mtime)}"
        if key in cache and "dierky" in cache[key] and "sytost" in cache[key]:  # staršie záznamy sa premerajú
            m = cache[key]
            return _posudok(m["w"], m["h"], m["jas"], m["ostrost"], nast, W, H, m.get("plochost", 0.0), m.get("pasiky", 0.0), m.get("dierky", 0.0), m["sytost"])
    sw, sh = rozmer(f)
    if min(sw, sh) < nast["min_height"] or zoom(sw, sh, W, H) > nast["max_zoom"]:
        return _posudok(sw, sh, 255.0, 99.0, nast, W, H)
    jas, ostr, plochost, pasiky, dierky = merania(f)
    sat = sytost(f)
    if cache is not None:
        cache[key] = {"w": sw, "h": sh, "jas": jas, "ostrost": ostr, "plochost": plochost, "pasiky": pasiky,
                      "dierky": dierky, "sytost": sat}
    return _posudok(sw, sh, jas, ostr, nast, W, H, plochost, pasiky, dierky, sat)


def _posudok(sw, sh, jas, ostr, nast, W, H, plochost=0.0, pasiky=0.0, dierky=0.0, sat=1.0) -> tuple[bool, str]:
    if min(sw, sh) < nast["min_height"]:
        return False, f"malé rozlíšenie {sw}x{sh}"
    z = zoom(sw, sh, W, H)
    if z > nast["max_zoom"]:
        return False, f"zväčšenie {z:.1f}x > {nast['max_zoom']}x"
    if jas < nast["min_bright"]:
        return False, f"tmavé (jas {jas:.0f})"
    if ostr < nast["min_sharp"]:
        return False, f"nízka ostrosť ({ostr:.2f})"
    if plochost >= nast["max_flat"]:
        return False, f"titulná karta, logo alebo text v zábere ({plochost:.0%} plochých snímok)"
    if sat < nast["min_sat"]:
        return False, f"čiernobiely alebo sépiový záber (sýtosť {sat:.2f})"
    if dierky >= nast["max_holes"]:
        return False, f"dierky filmovej pásky na okraji ({dierky:.2f})"
    if pasiky >= nast["max_strips"]:
        return False, f"artefakty filmovej pásky ({pasiky:.0%} snímok s pásikmi)"
    return True, "ok"


def nacitaj_cache(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def uloz_cache(path: Path, cache: dict) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(cache), encoding="utf-8")
    except OSError:
        pass


def retazec(sw: int, sh: int, W: int, H: int, nast: dict, kamera: str, video_id: str = "") -> tuple[str, int]:
    """ffmpeg filtre pre jeden klip: zmestiť celý -> filter kamery -> čierne pruhy na WxH.
    Vráti (reťazec bez koncovej čiarky, y okraja obrazu pre pečiatku)."""
    z = min(W / sw, H / sh)
    w = int(sw * z) // 2 * 2
    h = int(sh * z) // 2 * 2
    y = int(H * nast["y_center"] - h / 2)
    y = max(0, min(y, H - h))
    vf = (f"scale={w}:{h}:flags=lanczos,{FILTRE[kamera]},"
          f"pad={W}:{H}:{(W - w) // 2}:{y}:black,setsar=1")
    return vf, y + h


def peciatka(kamera: str, video_id: str, W: int, H: int, nast: dict, obraz_dole: int, font: str) -> str:
    """drawtext s vymysleným dátumom (nie reálnym), mimo spodných bottom_safe px.
    Pečiatku dostane len filter z nast["peciatka"] (predvolene handycam, teda len účet tt-vnutro); inak prázdny reťazec."""
    if kamera not in (nast.get("peciatka") or []):
        return ""
    r = random.Random(hashlib.sha1(video_id.encode()).hexdigest())
    rok, mes, den = r.randint(2003, 2007), r.randint(0, 11), r.randint(1, 28)
    cas = f"{r.randint(8, 23):02d}\\:{r.randint(0, 59):02d}"
    if kamera == "vhs":
        txt, x = f"PLAY  {den:02d}.{mes + 1:02d}.{rok}", "60"
    elif kamera == "kompakt":
        txt, x = f"{rok} {mes + 1:02d} {den:02d}".replace(" ", "  "), "w-tw-60"
    else:
        txt, x = f"{MESIACE[mes]} {den} {rok}  {cas}", "60"
    y = min(obraz_dole - 90, H - nast["bottom_safe"] - 60)
    return (f"drawtext=text='{txt}':fontfile='{font}':fontcolor={FARBA_PECIATKY[kamera]}:fontsize=40:"
            f"x={x}:y={y}:shadowcolor=black@0.6:shadowx=2:shadowy=2")
