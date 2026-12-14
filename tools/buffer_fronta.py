"""Doplní frontu Buffera (bezplatný plán) zo zložky na zverejnenie: TikTok, Instagram Reels, YouTube Shorts.

    python tools/buffer_fronta.py            # doplní frontu (najviac 10 čakajúcich na kanál)
    python tools/buffer_fronta.py --kanaly   # len vypíše pripojené kanály v Bufferi

Buffer má oficiálny prístup k API sietí, takže videá sa v naplánovanom čase zverejnia samé, verejne.
Free plán drží najviac 10 naplánovaných príspevkov na kanál, preto sa fronta dopĺňa priebežne:
po príprave videí, pri spustení panela, tlačidlom v karte Buffer alebo denne cez buffer.bat / buffer.sh.
Predpoklad: BUFFER_API_KEY v .env (publish.buffer.com/settings/api) a kanály pripojené v Bufferi.
Viac účtov (publish.buffer.ucty): každé video ide na každej sieti len na jeden účet, podľa niky.
Pozor: TikTok cez API = zvuk „original sound“, zhliadnutia sa nepripočítajú k oficiálnej skladbe LaVide.
"""
from __future__ import annotations

import datetime as dt
import os
import sys
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))
import publikovanie as pub  # noqa: E402
from tiktok_login import ENV, read_env  # noqa: E402


def buffer_cfg(cfg: dict) -> dict:
    """publish.buffer z config.yaml s predvolenými hodnotami."""
    b = (cfg.get("publish") or {}).get("buffer") or {}
    return {"enabled": bool(b.get("enabled", False)),
            "platforms": [pl for pl in (b.get("platforms") or list(pub.PLATFORMS)) if pl in pub.PLATFORMS],
            "limit": int(b.get("limit_na_kanal", pub.BF_LIMIT)),
            "ucty": list(b.get("ucty") or []),
            "krizovy": float(b.get("krizovy_podiel") or 0.0)}


def api_key() -> str:
    return os.environ.get("BUFFER_API_KEY") or read_env(ENV).get("BUFFER_API_KEY", "")


def run(cfg: dict, rq, log=print) -> dict:
    import lavide

    bc = buffer_cfg(cfg)
    key = api_key()
    if not key:
        raise RuntimeError("Chýba BUFFER_API_KEY: vytvor kľúč na publish.buffer.com/settings/api a vlož ho v paneli.")
    folder = lavide.publish_folder(cfg)
    tz = ZoneInfo((cfg.get("schedule") or {}).get("timezone", "Europe/Bratislava"))
    rows = lavide.read_log(cfg)
    meta = {r["video_id"]: {"nika": r.get("nika", ""), "styl": r.get("styl", "")} for r in rows if r.get("video_id")}
    res = pub.bf_fill(rq, key, folder, bc["platforms"], tz, bc["limit"], log=log, accounts=bc["ucty"], meta=meta,
                       krizovy=bc["krizovy"])
    skip = pub.bf_done_keys(folder)
    pub.write_plan(folder / "PLAN.md", rows, skip=skip)
    pub.write_plan(lavide.p(cfg, "log_csv").with_name("na-zverejnenie.md"), rows, skip=skip)
    return res


def main() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    import requests
    import lavide

    cfg = lavide.load_config(ROOT / "config.yaml")
    try:
        if "--kanaly" in sys.argv:
            key = api_key()
            for c in pub.bf_channels(requests, key, pub.bf_org(requests, key)):
                print(f"  {c['service']:10} {c['name']}  ({c['id']})")
            return
        res = run(cfg, requests)
    except (RuntimeError, KeyError, requests.RequestException) as e:
        sys.exit(f"! Buffer: {e}")
    sent = sum(res["odoslane"].values())
    q = ", ".join(f"{pl} {n}" for pl, n in res["vo_fronte"].items())
    print(f"-> Buffer: {sent} nových príspevkov naplánovaných. Vo fronte: {q}.")


if __name__ == "__main__":
    main()
