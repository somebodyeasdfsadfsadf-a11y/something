"""Kontroly kľúčov a pripojení (len čítanie, nič nezverejní). Používa ich sprievodca nastavením v paneli a skúška.

Každá funkcia vráti (ok: bool, text: str). Žiadna nič nezapisuje okrem obnovy tokenov, ktorú robia samotné API.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import publikovanie as pub  # noqa: E402

ENV = ROOT / ".env"


def pexels(rq, key: str) -> tuple[bool, str]:
    if not key:
        return False, "chýba kľúč Pexels"
    try:
        r = rq.get("https://api.pexels.com/videos/search", headers={"Authorization": key},
                   params={"query": "night city", "per_page": 1}, timeout=30)
    except rq.RequestException as e:
        return False, f"Pexels nedostupný: {e}"
    if r.status_code in (401, 403):
        return False, "Pexels kľúč nefunguje (skontroluj, či si skopíroval celý)"
    if r.status_code >= 400:
        return False, f"Pexels: chyba {r.status_code}"
    return True, "Pexels kľúč funguje"


def pixabay(rq, key: str) -> tuple[bool, str]:
    if not key:
        return False, "chýba kľúč Pixabay"
    try:
        r = rq.get("https://pixabay.com/api/videos/", params={"key": key, "q": "night city", "per_page": 3}, timeout=30)
    except rq.RequestException as e:
        return False, f"Pixabay nedostupný: {e}"
    if r.status_code in (400, 401, 403):
        return False, "Pixabay kľúč nefunguje (skopíruj ho celý z pixabay.com/api/docs po prihlásení)"
    if r.status_code >= 400:
        return False, f"Pixabay: chyba {r.status_code}"
    return True, "Pixabay kľúč funguje"


def buffer(rq, key: str, ucty: list[dict]) -> tuple[bool, str, list[dict]]:
    """Overí kľúč a priradenie účtov ku kanálom. Vráti aj zoznam TikTok/IG/YT kanálov v Bufferi."""
    if not key:
        return False, "chýba kľúč Buffer API", []
    try:
        chans = pub.bf_channels(rq, key, pub.bf_org(rq, key))
    except (RuntimeError, KeyError, rq.RequestException) as e:
        return False, f"Buffer kľúč nefunguje: {e}", []
    acc = pub.bf_accounts(ucty, ["tiktok", "instagram", "youtube"])
    m, missing = pub.bf_match_channels(acc, chans)
    if not chans:
        return False, "kľúč funguje, ale v Bufferi nie je pripojený žiadny TikTok/Instagram/YouTube kanál", chans
    if missing:
        return False, f"kľúč funguje, v Bufferi chýba kanál pre: {', '.join(missing)} (pripoj ho na publish.buffer.com)", chans
    return True, f"Buffer funguje, {len(m)} účtov má kanál", chans


def apify(rq, token: str) -> tuple[bool, str]:
    if not token:
        return False, "chýba Apify token"
    try:
        r = rq.get("https://api.apify.com/v2/users/me", headers={"Authorization": f"Bearer {token}"}, timeout=30)
    except rq.RequestException:
        return False, "Apify nedostupný"
    if r.status_code in (401, 403):
        return False, "Apify token nefunguje (skopíruj ho celý z console.apify.com → Settings → API & Integrations)"
    if r.status_code >= 400:
        return False, f"Apify: chyba {r.status_code}"
    return True, "Apify token funguje"


def tiktok(rq, env: dict, names: list[str]) -> list[tuple[str, bool, str]]:
    """Pre každý účet: (účet, ok, text). Účet bez tokenu = nepripojený."""
    ck, cs = env.get("TIKTOK_CLIENT_KEY", ""), env.get("TIKTOK_CLIENT_SECRET", "")
    out = []
    for n in names:
        k = pub.tiktok_env_key(n)
        if not (ck and cs):
            out.append((n, False, "chýba Client key / secret TikTok aplikácie"))
            continue
        if not env.get(k):
            out.append((n, False, "nepripojený"))
            continue
        try:
            tok = pub.tiktok_access_token(rq, ck, cs, env[k], ENV, k)
            vids = pub.tiktok_posts(rq, tok, limit=5)
            out.append((n, True, f"pripojený, vidno {len(vids)} posledných videí"))
        except (RuntimeError, KeyError, rq.RequestException) as e:
            out.append((n, False, f"pripojenie nefunguje: {e}"))
    return out
