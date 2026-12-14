"""Skúšobný beh celého reťazca bez zverejnenia: overí všetko, čo týždenná dávka a Buffer potrebujú.

    python tools/skuska.py

Skontroluje knižnice, FFmpeg, pieseň a nahrávku, zábery, kľúč Pixabay (Pexels voliteľne), Buffer (kľúč, kanály, čo by sa
naplánovalo – nič nenahrá), metriky (Buffer, TikTok voliteľne) a zložku na zverejnenie. Nič nezverejní ani nezapíše.
Na konci vypíše, čo ešte chýba. Návratový kód 1, ak niečo chýba.
"""
from __future__ import annotations

import importlib.util
import os
import shutil
import sys
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

AUDIO_EXT = (".mp3", ".wav", ".m4a", ".flac")


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    bad: list[str] = []

    def ok(t: str) -> None:
        print(f"  ✓ {t}")

    def nie(t: str) -> None:
        print(f"  ! {t}")
        bad.append(t)

    print("1/7 knižnice a FFmpeg")
    missing = [m for m in ("yaml", "requests", "faster_whisper") if importlib.util.find_spec(m) is None]
    (nie(f"chýbajú knižnice: {', '.join(missing)} (panel: Doinštalovať knižnice)") if missing else ok("knižnice"))
    (ok("FFmpeg") if shutil.which("ffmpeg") else nie("chýba FFmpeg"))
    if "yaml" in missing or "requests" in missing:
        print("\nBez knižníc ďalšie kontroly nejdú.")
        return 1
    import requests

    import lavide
    import overenie
    import publikovanie as pub
    from tiktok_login import ENV, read_env

    cfg = lavide.load_config(ROOT / "config.yaml")
    env = read_env(ENV) | {k: v for k, v in os.environ.items() if v}

    print("2/7 pieseň týždňa")
    ws = cfg.get("weekly_song") or ""
    d = ROOT / "songs" / ws
    if not ws or not (d / "lyrics.txt").exists():
        nie("nie je nastavená pieseň týždňa (weekly_song) alebo chýba jej text")
    elif not any((d / f"audio{e}").exists() for e in AUDIO_EXT):
        nie(f"pieseň {ws}: chýba nahrávka (panel: Čo potrebujem od teba)")
    else:
        ok(f"pieseň {ws} má text aj nahrávku")

    print("3/7 zábery (Pixabay, archívy, Pexels voliteľne)")
    n_own = sum(1 for f in (ROOT / "footage" / "vlastne").rglob("*") if f.suffix.lower() in (".mp4", ".mov"))
    lic = ROOT / "footage" / "archive" / "LICENSES.csv"
    n_arch = max(0, len(lic.read_text(encoding="utf-8").splitlines()) - 1) if lic.exists() else 0
    print(f"  i vlastných záberov: {n_own}, z archívov (Wikimedia Commons, bez kľúča): {n_arch}")
    o, t = overenie.pixabay(requests, env.get("PIXABAY_API_KEY", ""))
    if o:
        ok(t)
    elif env.get("PEXELS_API_KEY") and overenie.pexels(requests, env["PEXELS_API_KEY"])[0]:
        ok("Pixabay chýba, ale Pexels funguje")
    else:
        nie(t + " (zábery pôjdu len z archívov a tvojich videí)")
    if env.get("PEXELS_API_KEY"):
        o, t = overenie.pexels(requests, env["PEXELS_API_KEY"])
        print(f"  {'✓' if o else 'i'} {t} (voliteľné)")

    print("4/7 zložka na zverejnenie")
    folder = lavide.publish_folder(cfg)
    try:
        folder.mkdir(parents=True, exist_ok=True)
        probe = folder / ".skuska"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        ok(f"zložka {folder} je zapisovateľná")
    except OSError as e:
        nie(f"do zložky {folder} sa nedá zapisovať: {e}")

    print("5/7 Buffer (nič sa nenahrá)")
    import buffer_fronta
    bc = buffer_fronta.buffer_cfg(cfg)
    if not bc["enabled"]:
        print("  i Buffer je vypnutý, zverejňuješ z mobilu")
    else:
        o, t, _ = overenie.buffer(requests, env.get("BUFFER_API_KEY", ""), bc["ucty"])
        (ok(t) if o else nie(t))
        if o:
            rows = lavide.read_log(cfg)
            meta = {r["video_id"]: {"nika": r.get("nika", ""), "styl": r.get("styl", "")} for r in rows if r.get("video_id")}
            tz = ZoneInfo((cfg.get("schedule") or {}).get("timezone", "Europe/Bratislava"))
            res = pub.bf_fill(requests, env["BUFFER_API_KEY"], folder, bc["platforms"], tz, bc["limit"],
                              accounts=bc["ucty"], meta=meta, dry=True, krizovy=bc["krizovy"])
            print(f"  i naplánovalo by sa: {sum(res['odoslane'].values())} príspevkov "
                  f"({', '.join(f'{k} {v}' for k, v in res['odoslane'].items())})")

    print("6/7 metriky")
    if bc["enabled"] and env.get("BUFFER_API_KEY"):
        print("  i TikTok čísla idú z Buffera (pre zverejnené príspevky, 30 dní)")
    names = [str(u.get("nazov")) for u in bc["ucty"] if u.get("siet") == "tiktok"] or [""]
    if env.get("TIKTOK_CLIENT_KEY"):
        for n, o, t in overenie.tiktok(requests, env, names):
            print(f"  {'✓' if o else 'i'} TikTok {n or 'účet'} priamo: {t} (nepovinné)")
    elif not (bc["enabled"] and env.get("BUFFER_API_KEY")):
        nie("metriky nepôjdu samé: chýba Buffer kľúč (alebo TikTok aplikácia)")

    print("7/7 týždenná dávka (bez výroby)")
    fz = ROOT / "strategy" / "fazy.csv"
    print(f"  i model: {'fázy nastavené' if fz.exists() else 'fázy sa vytvoria pri prvej dávke'}")

    print()
    if bad:
        print(f"Chýba {len(bad)} vecí:")
        for b in bad:
            print(f"  - {b}")
        return 1
    print("Všetko pripravené. Týždenná dávka a Buffer pôjdu samé.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
