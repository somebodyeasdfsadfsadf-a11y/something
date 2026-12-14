"""Pošle hotové video zo zložky na zverejnenie ako koncept do TikTok schránky (oficiálne Content Posting API, Upload).

    python tools/tiktok_schranka.py <zložka>/2027-01-10/2130_v1.mp4

Video sa NEzverejní. V appke ti príde upozornenie: otvor koncept, pridaj oficiálny zvuk LaVide (pôvodný stíš),
vlož popis (je v .txt vedľa videa a v ovládacom paneli) a zverejni. Ušetrí to prenos videa do mobilu.
Spúšťa sa len tvojím klikom v paneli (alebo ručne), nikdy samo. TikTok: najviac 5 konceptov za 24 h.
Predpoklad: python tools/tiktok_login.py --nahravanie (scope video.upload).
"""
from __future__ import annotations

import datetime as dt
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))
import publikovanie as pub  # noqa: E402
from tiktok_login import ENV, read_env  # noqa: E402

ZAZNAM = ".tiktok-schranka.json"


def zaznam(folder: Path) -> dict:
    f = folder / ZAZNAM
    try:
        return json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}
    except ValueError:
        return {}


def zapis(folder: Path, key: str, publish_id: str) -> None:
    d = zaznam(folder)
    d[key] = {"publish_id": publish_id, "odoslane": dt.datetime.now().isoformat(timespec="minutes")}
    (folder / ZAZNAM).write_text(json.dumps(d, indent=1), encoding="utf-8")


def posli(rq, mp4: Path, env: dict) -> str:
    if "video.upload" not in env.get("TIKTOK_SCOPES", ""):
        raise RuntimeError("TikTok nemá povolené posielanie do schránky: pripoj ho znova so zaškrtnutým „aj do schránky“.")
    folder, key = mp4.parent.parent, f"{mp4.parent.name}/{mp4.name}"
    if key in zaznam(folder):
        raise RuntimeError(f"{key} už v schránke je (odoslané {zaznam(folder)[key]['odoslane']}).")
    tok = pub.tiktok_access_token(rq, env["TIKTOK_CLIENT_KEY"], env["TIKTOK_CLIENT_SECRET"], env["TIKTOK_REFRESH_TOKEN"], ENV)
    pid = pub.tiktok_inbox_upload(rq, tok, mp4)
    zapis(folder, key, pid)
    return pid


def main() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    if len(sys.argv) != 2 or not sys.argv[1].lower().endswith(".mp4"):
        sys.exit(__doc__)
    mp4 = Path(sys.argv[1]).resolve()
    if not mp4.exists():
        sys.exit(f"! súbor neexistuje: {mp4}")
    import requests

    env = read_env(ENV) | {k: v for k, v in os.environ.items() if k.startswith("TIKTOK_")}
    try:
        pid = posli(requests, mp4, env)
    except (RuntimeError, KeyError, requests.RequestException) as e:
        sys.exit(f"! TikTok schránka: {e}")
    print(f"-> TikTok schránka: {mp4.name} odoslané (publish_id {pid}). V appke otvor upozornenie, pridaj zvuk LaVide a popis, zverejni.")


if __name__ == "__main__":
    main()
