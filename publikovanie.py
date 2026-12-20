"""Bezplatné publikovanie a metriky bez Postizu (publish.mode: manual v config.yaml).

Publikovanie: skript pripraví zložku na zverejnenie (MP4 + popisy pre každú platformu + PLAN.md).
Ty zverejníš z mobilu v appkách TikTok, Instagram a YouTube (na TikToku s oficiálnym zvukom LaVide).
Žiadne neoficiálne API, žiadne prihlasovanie za teba, žiadna automatizácia appiek.

Metriky (oficiálne a bezplatné):
  YouTube   YouTube Data API v3, len API kľúč (verejné štatistiky: zhliadnutia, lajky, komentáre)
  Instagram Instagram API s Instagram prihlásením, vlastný token (views, likes, comments, shares, saved)
  TikTok    TikTok Display API (vlastná aplikácia v režime Sandbox, bez auditu): views, likes, comments, shares;
            uloženia (saves) API nedáva, tie a všetko bez pripojenia ručne: strategy/metriky-rucne.csv
Príspevky sa k video_id priradia podľa plánovaného času a podobnosti popisu, alebo podľa odkazu,
ktorý vpíšeš do metriky-rucne.csv (stĺpec url).
"""
from __future__ import annotations

import csv
import datetime as dt
import difflib
import json
import os
import re
import shutil
import unicodedata
import os
from pathlib import Path

PLATFORMS = ("tiktok", "instagram", "youtube")
MANUAL_FIELDS = ["platforma", "video_id", "planovane", "text_na_obrazovke", "url",
                 "views", "likes", "comments", "shares", "saves", "poznamka"]
IG_METRICS = "views,likes,comments,shares,saved"  # reach nie: analýza ho berie ako alias views
IG_BASE = "https://graph.instagram.com"
TT_BASE = "https://open.tiktokapis.com/v2"
TT_AUTH = "https://www.tiktok.com/v2/auth/authorize/"
TT_REDIRECT = "http://127.0.0.1:3455/callback/"
TT_FIELDS = "id,create_time,title,video_description,share_url,view_count,like_count,comment_count,share_count"
YT_BASE = "https://www.googleapis.com/youtube/v3"


# ------------------------------------------------------------------ texty pre platformy


def _norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", (s or "").lower())
    s = "".join(c for c in s if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9# ]+", " ", s)).strip()


def youtube_title(cap: str, title: str) -> str:
    """Prvý riadok popisu ako nadpis Shorts (max. 100 znakov, s #shorts). Unikátny pre video, preto sa podľa neho dá párovať."""
    first = next((ln.strip() for ln in cap.splitlines() if ln.strip() and not ln.strip().startswith("#")), "") or f"{title} – LaVide"
    tag = " #shorts"
    return (first[: 100 - len(tag)].rstrip() + tag).strip()


def texts_for(cap: str, title: str) -> dict:
    return {"tiktok": cap[:2200], "instagram": cap[:2200],
            "youtube_title": youtube_title(cap, title), "youtube_desc": cap[:5000]}


# ------------------------------------------------------------------ príprava zložky


def prepare_folder(folder: Path, items: list[dict], platforms: list[str]) -> Path:
    """items: {when: datetime, video_id, file, caption, title, overlay}. Skopíruje MP4 a popisy do folder/<deň>/,
    prepíše folder/PLAN.md so všetkými ešte nezverejnenými položkami. Vráti cestu k PLAN.md."""
    folder.mkdir(parents=True, exist_ok=True)
    for it in items:
        day = folder / f"{it['when']:%Y-%m-%d}"
        day.mkdir(exist_ok=True)
        stem = f"{it['when']:%H%M}_{it['video_id']}"
        src = Path(it["file"])
        dst = day / f"{stem}.mp4"
        if src.exists() and not dst.exists():
            shutil.copy2(src, dst)
        t = texts_for(it["caption"], it["title"])
        L = [f"{it['when']:%a %d.%m.%Y %H:%M}  ·  {it['video_id']}", f"Text vo videu: {it.get('overlay', '')}", ""]
        if "tiktok" in platforms:
            L += ["=== TIKTOK (popis) ===", t["tiktok"], ""]
        if "instagram" in platforms:
            L += ["=== INSTAGRAM REELS (popis) ===", t["instagram"], ""]
        if "youtube" in platforms:
            L += ["=== YOUTUBE SHORTS (nadpis) ===", t["youtube_title"], "", "=== YOUTUBE SHORTS (popis) ===", t["youtube_desc"], ""]
        (day / f"{stem}.txt").write_text("\n".join(L), encoding="utf-8")
    return folder / "PLAN.md"


def write_plan(path: Path, rows: list[dict], now: dt.datetime | None = None,
               skip: set[tuple[str, str]] | None = None) -> int:
    """PLAN.md z logu: čo treba zverejniť (stav rucne), od včera ďalej. Vráti počet videí.
    skip = {(deň/ČČMM_video.mp4, platforma)} už naplánované v Bufferi (tie sa ručne nezverejňujú)."""
    now = now or dt.datetime.now(dt.timezone.utc)
    skip = skip or set()
    by: dict[tuple, dict] = {}
    for r in rows:
        if r.get("stav") != "rucne" or not r.get("datum"):
            continue
        try:
            t = dt.datetime.fromisoformat(r["datum"])
        except ValueError:
            continue
        if t.tzinfo is None:
            t = t.replace(tzinfo=dt.timezone.utc)
        if t < now - dt.timedelta(days=1):
            continue
        if (f"{t:%Y-%m-%d}/{t:%H%M}_{r['video_id']}.mp4", r["platforma"]) in skip:
            continue
        e = by.setdefault((t, r["video_id"]), {"t": t, "r": r, "pl": []})
        e["pl"].append(r["platforma"])
    L = ["# Na zverejnenie", "",
         "Video aj popisy sú v podzložke dňa (`ČČMM_video.mp4` a `.txt`). Zverejni z mobilu v čase uvedenom nižšie.",
         "TikTok: nahraj video, pôvodný zvuk stíš na 0, pridaj oficiálny zvuk LaVide (ten istý úsek), vlož popis.",
         "Instagram: Reel, vlož popis, ak chceš, pridaj zvuk LaVide z knižnice. YouTube: Shorts, vlož nadpis a popis.",
         "Po zverejnení netreba nič zapisovať, metriky si príspevok nájdu samé podľa času a popisu.",
         *(["Čo už je naplánované v Bufferi (zverejní sa samo), tu nie je."] if skip else []), ""]
    for e in sorted(by.values(), key=lambda x: x["t"]):
        r = e["r"]
        L += [f"- [ ] **{e['t']:%a %d.%m. %H:%M}** · `{e['t']:%Y-%m-%d}/{e['t']:%H%M}_{r['video_id']}` · "
              f"{', '.join(sorted(e['pl']))} · {r.get('text_na_obrazovke', '')[:50]}"]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(L) + "\n", encoding="utf-8")
    return len(by)


# ------------------------------------------------------------------ párovanie príspevkov s video_id


def match_posts(planned: list[dict], posts: list[dict], window_h: float = 72) -> dict[str, dict]:
    """planned: [{video_id, datum (ISO), popis}], posts: [{id, time (datetime), text, url}].
    Vráti {video_id: post}. Skóre = podobnosť textu − penalizácia za časový rozdiel; každý príspevok len raz."""
    cands = []
    for pl in planned:
        try:
            t0 = dt.datetime.fromisoformat(pl["datum"])
        except (KeyError, ValueError):
            continue
        if t0.tzinfo is None:
            t0 = t0.replace(tzinfo=dt.timezone.utc)
        a = _norm(pl.get("popis", ""))[:120]
        for po in posts:
            hours = abs((po["time"] - t0).total_seconds()) / 3600
            if hours > window_h:
                continue
            b = _norm(po.get("text", ""))[:120]
            sim = difflib.SequenceMatcher(None, a, b).ratio() if a and b else 0.0
            score = sim - hours / (window_h * 4)
            if sim >= 0.6 or (hours <= 3 and sim >= 0.3):
                cands.append((score, pl["video_id"], po["id"], po))
    out, used = {}, set()
    for score, vid, pid, po in sorted(cands, key=lambda x: -x[0]):
        if vid in out or pid in used:
            continue
        out[vid] = po
        used.add(pid)
    return out


# ------------------------------------------------------------------ API klienti (len čítanie)


def _get(rq, url: str, params: dict) -> dict:
    r = rq.get(url, params=params, timeout=60)
    if r.status_code >= 400:
        raise RuntimeError(f"{url.split('?')[0]}: {r.status_code} {r.text[:300]}")
    return r.json()


def youtube_posts(rq, key: str, channel_id: str, limit: int = 100) -> list[dict]:
    """Posledné videá kanála s verejnými štatistikami. Spotreba kvóty ~1 jednotka na 50 videí."""
    ch = _get(rq, f"{YT_BASE}/channels", {"part": "contentDetails", "id": channel_id, "key": key})
    if not ch.get("items"):
        raise RuntimeError(f"YouTube kanál {channel_id} sa nenašiel (skontroluj youtube_channel_id).")
    uploads = ch["items"][0]["contentDetails"]["relatedPlaylists"]["uploads"]
    ids, token = [], None
    while len(ids) < limit:
        q = {"part": "contentDetails", "playlistId": uploads, "maxResults": 50, "key": key}
        if token:
            q["pageToken"] = token
        pl = _get(rq, f"{YT_BASE}/playlistItems", q)
        ids += [i["contentDetails"]["videoId"] for i in pl.get("items", [])]
        token = pl.get("nextPageToken")
        if not token:
            break
    out = []
    for i in range(0, len(ids), 50):
        v = _get(rq, f"{YT_BASE}/videos", {"part": "snippet,statistics", "id": ",".join(ids[i:i + 50]), "key": key})
        for it in v.get("items", []):
            sn, st = it["snippet"], it.get("statistics", {})
            out.append({"id": it["id"], "url": f"https://youtube.com/shorts/{it['id']}",
                        "time": dt.datetime.fromisoformat(sn["publishedAt"].replace("Z", "+00:00")),
                        "text": sn.get("title", "") + " " + sn.get("description", ""),
                        "metrics": {"views": st.get("viewCount"), "likes": st.get("likeCount"),
                                    "comments": st.get("commentCount")}})
    return out


def instagram_posts(rq, token: str, version: str = "v23.0", limit: int = 100) -> list[dict]:
    """Reels vlastného profesionálneho účtu + insights (Instagram API s Instagram prihlásením)."""
    base = f"{IG_BASE}/{version}"
    url, params, out = f"{base}/me/media", {"fields": "id,caption,timestamp,permalink,media_product_type",
                                            "limit": 50, "access_token": token}, []
    while url and len(out) < limit:
        d = _get(rq, url, params)
        for m in d.get("data", []):
            if m.get("media_product_type") not in (None, "REELS"):
                continue
            met = {}
            try:
                ins = _get(rq, f"{base}/{m['id']}/insights", {"metric": IG_METRICS, "access_token": token})
                for x in ins.get("data", []):
                    vals = x.get("values") or [{}]
                    met[x["name"]] = (x.get("total_value") or {}).get("value", vals[-1].get("value"))
            except RuntimeError as e:
                print(f"  ! IG insights {m['id']}: {e}")
            out.append({"id": m["id"], "url": m.get("permalink", ""), "text": m.get("caption", ""),
                        "time": dt.datetime.fromisoformat(m["timestamp"].replace("+0000", "+00:00")),
                        "metrics": {"views": met.get("views"), "likes": met.get("likes"),
                                    "comments": met.get("comments"), "shares": met.get("shares"), "saves": met.get("saved")}})
        url, params = (d.get("paging") or {}).get("next"), {}
    return out


def refresh_instagram_token(rq, token: str, env_file: Path) -> str:
    """Dlhodobý IG token platí 60 dní; obnoví sa pri každom týždennom behu a zapíše späť do .env."""
    try:
        d = _get(rq, f"{IG_BASE}/refresh_access_token", {"grant_type": "ig_refresh_token", "access_token": token})
    except RuntimeError as e:
        print(f"  ! obnova IG tokenu zlyhala ({e}); ak token vypršal, vygeneruj nový (README)")
        return token
    new = d.get("access_token") or token
    if new != token and env_file.exists():
        txt = env_file.read_text(encoding="utf-8")
        txt = re.sub(r"(?m)^IG_ACCESS_TOKEN=.*$", f"IG_ACCESS_TOKEN={new}", txt)
        env_file.write_text(txt, encoding="utf-8")
    os.environ["IG_ACCESS_TOKEN"] = new
    return new


def set_env_line(env_file: Path, key: str, value: str) -> None:
    """KĽÚČ=hodnota do .env (riadok prepíše alebo pridá); hodnotu dá aj do os.environ."""
    value = str(value).strip().replace("\n", "")
    lines = env_file.read_text(encoding="utf-8").splitlines() if env_file.exists() else []
    for i, line in enumerate(lines):
        if re.match(rf"\s*{re.escape(key)}\s*=", line):
            lines[i] = f"{key}={value}"
            break
    else:
        lines.append(f"{key}={value}")
    env_file.write_text("\n".join(lines) + "\n", encoding="utf-8")
    os.environ[key] = value


def tiktok_pkce() -> tuple[str, str]:
    """(code_verifier, code_challenge). TikTok desktop chce SHA256 v hex (nie base64url)."""
    import hashlib
    import secrets

    verifier = secrets.token_urlsafe(48)[:64]
    return verifier, hashlib.sha256(verifier.encode()).hexdigest()


def tiktok_auth_url(client_key: str, challenge: str, state: str, redirect: str = TT_REDIRECT, upload: bool = False) -> str:
    """upload=True pridá video.upload (posielanie konceptov do TikTok schránky, produkt Content Posting API)."""
    from urllib.parse import urlencode

    scope = "user.info.basic,video.list" + (",video.upload" if upload else "")
    return TT_AUTH + "?" + urlencode({"client_key": client_key, "response_type": "code", "scope": scope,
                                      "redirect_uri": redirect, "state": state, "code_challenge": challenge,
                                      "code_challenge_method": "S256"})


def _tt_token(rq, data: dict) -> dict:
    r = rq.post(f"{TT_BASE}/oauth/token/", data=data, timeout=60,
                headers={"Content-Type": "application/x-www-form-urlencoded"})
    d = r.json() if r.content else {}
    if r.status_code >= 400 or not d.get("access_token"):
        raise RuntimeError(f"TikTok token: {r.status_code} {d.get('error', '')} {d.get('error_description', '')}".strip())
    return d


def tiktok_exchange_code(rq, client_key: str, secret: str, code: str, verifier: str, redirect: str = TT_REDIRECT) -> dict:
    return _tt_token(rq, {"client_key": client_key, "client_secret": secret, "code": code, "grant_type": "authorization_code",
                          "redirect_uri": redirect, "code_verifier": verifier})


def tiktok_access_token(rq, client_key: str, secret: str, refresh: str, env_file: Path,
                        env_key: str = "TIKTOK_REFRESH_TOKEN") -> str:
    """Prístupový token platí 24 h, obnovovací 365 dní. Ak TikTok vráti nový obnovovací token, zapíše sa do .env."""
    d = _tt_token(rq, {"client_key": client_key, "client_secret": secret, "grant_type": "refresh_token", "refresh_token": refresh})
    new = d.get("refresh_token")
    if new and new != refresh:
        set_env_line(env_file, env_key, new)
    return d["access_token"]


def tiktok_env_key(ucet: str = "") -> str:
    """Kde je v .env obnovovací token účtu: TIKTOK_REFRESH_TOKEN (jeden účet) alebo TIKTOK_REFRESH_TOKEN_TT_NOC."""
    suf = re.sub(r"[^A-Z0-9]+", "_", (ucet or "").upper()).strip("_")
    return f"TIKTOK_REFRESH_TOKEN_{suf}" if suf else "TIKTOK_REFRESH_TOKEN"


def tiktok_accounts(env: dict, names: list[str]) -> list[tuple[str, str, str]]:
    """[(účet, kľúč v .env, obnovovací token)] pre všetky pripojené TikTok účty: menované + pôvodný jeden token."""
    out, seen = [], set()
    for n in list(names) + [""]:
        k = tiktok_env_key(n)
        tok = (env.get(k) or "").strip()
        if tok and tok not in seen:
            seen.add(tok)
            out.append((n or "tiktok", k, tok))
    return out


def tiktok_posts(rq, token: str, limit: int = 100) -> list[dict]:
    """Vlastné verejné videá (Display API, scope video.list), najnovšie prvé, po 20."""
    out, cursor = [], None
    while len(out) < limit:
        body = {"max_count": 20} | ({"cursor": cursor} if cursor else {})
        r = rq.post(f"{TT_BASE}/video/list/", params={"fields": TT_FIELDS}, json=body, timeout=60,
                    headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"})
        d = r.json() if r.content else {}
        err = d.get("error") or {}
        if r.status_code >= 400 or err.get("code") not in (None, "", "ok"):
            raise RuntimeError(f"TikTok video/list: {r.status_code} {err.get('code', '')} {err.get('message', '')}".strip())
        data = d.get("data") or {}
        for v in data.get("videos") or []:
            out.append({"id": str(v["id"]), "url": v.get("share_url", ""),
                        "text": v.get("video_description") or v.get("title") or "",
                        "time": dt.datetime.fromtimestamp(int(v.get("create_time") or 0), dt.timezone.utc),
                        "metrics": {"views": v.get("view_count"), "likes": v.get("like_count"),
                                    "comments": v.get("comment_count"), "shares": v.get("share_count")}})
        cursor = data.get("cursor")
        if not data.get("has_more") or not cursor:
            break
    return out[:limit]


MB = 1024 * 1024


def tiktok_chunks(size: int, chunk: int = 10 * MB) -> tuple[int, list[tuple[int, int]]]:
    """(chunk_size, [(prvý, posledný bajt)]) podľa pravidiel TikToku: pod 5 MB (a do 64 MB) vcelku, inak kúsky
    po chunk_size, počet = size // chunk_size, zvyšok ide do posledného kúska (ten môže mať až 128 MB)."""
    if size <= 0:
        raise ValueError("prázdny súbor")
    if size <= 64 * MB:
        return size, [(0, size - 1)]
    n = size // chunk
    parts = [(i * chunk, (i + 1) * chunk - 1) for i in range(n - 1)] + [((n - 1) * chunk, size - 1)]
    return chunk, parts


def tiktok_inbox_upload(rq, token: str, path: Path) -> str:
    """Pošle video ako koncept do TikTok schránky (Content Posting API, Upload, scope video.upload). Vráti publish_id.
    Zverejníš ho ty v appke: otvoríš upozornenie, pridáš oficiálny zvuk a popis. TikTok: najviac 5 konceptov za 24 h."""
    size = path.stat().st_size
    chunk, parts = tiktok_chunks(size)
    r = rq.post(f"{TT_BASE}/post/publish/inbox/video/init/", timeout=60,
                headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json; charset=UTF-8"},
                json={"source_info": {"source": "FILE_UPLOAD", "video_size": size, "chunk_size": chunk,
                                      "total_chunk_count": len(parts)}})
    d = r.json() if r.content else {}
    err = d.get("error") or {}
    if r.status_code >= 400 or err.get("code") not in (None, "", "ok"):
        hint = {"spam_risk_too_many_pending_share": " (v schránke je už 5 konceptov za 24 h, najprv ich zverejni alebo počkaj)",
                "scope_not_authorized": " (pripoj TikTok znova so zaškrtnutým posielaním do schránky)"}.get(err.get("code"), "")
        raise RuntimeError(f"TikTok schránka: {r.status_code} {err.get('code', '')} {err.get('message', '')}".strip() + hint)
    data = d.get("data") or {}
    url, pid = data["upload_url"], data["publish_id"]
    ctype = {".mov": "video/quicktime", ".webm": "video/webm"}.get(path.suffix.lower(), "video/mp4")
    with open(path, "rb") as fh:
        for a, b in parts:
            fh.seek(a)
            up = rq.put(url, data=fh.read(b - a + 1), timeout=600,
                        headers={"Content-Type": ctype, "Content-Length": str(b - a + 1), "Content-Range": f"bytes {a}-{b}/{size}"})
            if up.status_code not in (200, 201, 206):
                raise RuntimeError(f"TikTok nahrávanie: {up.status_code} {getattr(up, 'text', '')[:200]}")
    return pid


def tiktok_publish_status(rq, token: str, publish_id: str) -> str:
    r = rq.post(f"{TT_BASE}/post/publish/status/fetch/", json={"publish_id": publish_id}, timeout=60,
                headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json; charset=UTF-8"})
    d = r.json() if r.content else {}
    return (d.get("data") or {}).get("status") or (d.get("error") or {}).get("code") or str(r.status_code)


# ------------------------------------------------------------------ ručné metriky (TikTok, alebo bez kľúčov)


def read_manual(f: Path) -> list[dict]:
    if not f.exists():
        return []
    with open(f, encoding="utf-8-sig", newline="") as fh:
        return list(csv.DictReader(fh))


def sync_manual(f: Path, log: list[dict], platforms: list[str], now: dt.datetime | None = None) -> list[dict]:
    """Doplní riadky pre zverejnené (naplánované do dnešnej noci) videá zvolených platforiem, ktoré v súbore ešte nie sú.
    Vyplnené čísla nechá tak. Vráti všetky riadky."""
    now = now or dt.datetime.now(dt.timezone.utc)
    rows = read_manual(f)
    have = {(r["platforma"], r["video_id"]) for r in rows}
    for r in log:
        pl = r.get("platforma")
        if pl not in platforms or (pl, r.get("video_id")) in have or not r.get("datum"):
            continue
        try:
            t = dt.datetime.fromisoformat(r["datum"])
        except ValueError:
            continue
        if t.tzinfo is None:
            t = t.replace(tzinfo=dt.timezone.utc)
        if t > now:
            continue
        rows.append({"platforma": pl, "video_id": r["video_id"], "planovane": r["datum"][:16].replace("T", " "),
                     "text_na_obrazovke": (r.get("text_na_obrazovke") or "")[:60]})
        have.add((pl, r["video_id"]))
    rows.sort(key=lambda r: (r.get("planovane", ""), r["platforma"]))
    f.parent.mkdir(parents=True, exist_ok=True)
    with open(f, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=MANUAL_FIELDS, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
    return rows


def manual_metrics(rows: list[dict]) -> list[dict]:
    """Riadky s aspoň jedným číslom -> [{platforma, video_id, post_id, url, metrics}]."""
    out = []
    for r in rows:
        met = {}
        for k in ("views", "likes", "comments", "shares", "saves"):
            v = (r.get(k) or "").strip().replace(" ", "").replace(",", ".")
            if v:
                try:
                    met[k] = float(v[:-1]) * 1000 if v.lower().endswith("k") else float(v)
                except ValueError:
                    pass
        if met:
            url = (r.get("url") or "").strip()
            out.append({"platforma": r["platforma"], "video_id": r["video_id"], "url": url,
                        "post_id": url.rstrip("/").rsplit("/", 1)[-1] if url else "", "metrics": met})
    return out


# ------------------------------------------------------------------ Buffer (bezplatný plán, oficiálne API)
# Buffer má schválený prístup k TikToku, Instagramu aj YouTube, takže videá idú verejne bez mobilu.
# Free plán: 3 kanály, najviac 10 naplánovaných príspevkov na kanál naraz, API 1 kľúč / 600 požiadaviek denne.
# Preto sa fronta dopĺňa priebežne (tools/buffer_fronta.py, karta Buffer v paneli).
# Pozor TikTok: príspevok cez API má zvuk „original sound“ účtu, nepripočíta sa k oficiálnej skladbe LaVide.

BF_API = "https://api.buffer.com"
BF_UPLOAD = "https://uploads.buffer.com/uploads"
BF_ZAZNAM = ".buffer.json"
BF_LIMIT = 10
YT_HUDBA = "10"  # YouTube kategória Music


def bf_gql(rq, key: str, query: str, variables: dict | None = None) -> dict:
    r = rq.post(BF_API, json={"query": query, "variables": variables or {}},
                headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"}, timeout=60)
    if r.status_code >= 400:
        raise RuntimeError(f"Buffer API: {r.status_code} {r.text[:300]}")
    j = r.json()
    if j.get("errors"):
        raise RuntimeError("Buffer API: " + "; ".join(e.get("message", "") for e in j["errors"])[:300])
    return j.get("data") or {}


def bf_org(rq, key: str) -> str:
    orgs = bf_gql(rq, key, "query { account { organizations { id name } } }")["account"]["organizations"]
    if not orgs:
        raise RuntimeError("Buffer: účet nemá žiadnu organizáciu.")
    return orgs[0]["id"]


def bf_channels(rq, key: str, org: str) -> list[dict]:
    """Pripojené kanály TikTok/Instagram/YouTube v Bufferi: [{id, name, service}]."""
    q = "query($o: OrganizationId!) { channels(input: {organizationId: $o}) { id name service isDisconnected } }"
    return [c for c in bf_gql(rq, key, q, {"o": org})["channels"]
            if c.get("service") in PLATFORMS and not c.get("isDisconnected")]


def _b64(s: str) -> str:
    import base64
    return base64.b64encode(s.encode("utf-8")).decode("ascii")


def bf_upload(rq, key: str, org: str, mp4: Path, wait=None) -> str:
    """Nahrá MP4 do Buffera (tus, jedna požiadavka do 100 MB) a počká, kým je pripravené. Vráti asset id."""
    import time
    size = mp4.stat().st_size
    if size > 100 << 20:
        raise RuntimeError(f"{mp4.name}: viac ako 100 MB, Buffer ho jednou požiadavkou neprijme.")
    with open(mp4, "rb") as fh:
        r = rq.post(BF_UPLOAD, data=fh, timeout=600, headers={
            "Authorization": f"Bearer {key}", "Tus-Resumable": "1.0.0",
            "Content-Type": "application/offset+octet-stream", "Upload-Length": str(size),
            "Upload-Metadata": f"filename {_b64(mp4.name)},organizationId {_b64(org)}"})
    if r.status_code >= 400:
        raise RuntimeError(f"Buffer nahrávanie: {r.status_code} {r.text[:300]}")
    a = r.json()
    aid, status = a["id"], a.get("status", "ready")
    q = "query($o: OrganizationId!, $i: [AssetId!]!) { assets(input: {organizationId: $o, ids: $i}) { edges { node { id status } } } }"
    pause = 5
    for _ in range(12):
        if status == "ready":
            return aid
        if status == "failed":
            raise RuntimeError(f"Buffer: spracovanie {mp4.name} zlyhalo.")
        (wait or time.sleep)(pause)
        pause = min(pause * 2, 60)
        edges = bf_gql(rq, key, q, {"o": org, "i": [aid]})["assets"]["edges"]
        status = edges[0]["node"]["status"] if edges else "processing"
    raise RuntimeError(f"Buffer: {mp4.name} sa nespracovalo ani po pár minútach, skús neskôr.")


def bf_post_input(platform: str, channel_id: str, asset_id: str, due: dt.datetime, texts: dict) -> dict:
    """CreatePostInput pre jeden kanál. Text: TikTok/IG popis, YouTube popis + nadpis v metadata."""
    inp = {"channelId": channel_id, "schedulingType": "automatic", "mode": "customScheduled",
           "dueAt": due.astimezone(dt.timezone.utc).isoformat().replace("+00:00", "Z"),
           "assets": [{"video": {"id": asset_id}}], "needsApproval": False}
    if platform == "youtube":
        inp["text"] = texts.get("youtube_desc", "")
        inp["metadata"] = {"youtube": {"title": texts.get("youtube_title", "")[:100], "categoryId": YT_HUDBA,
                                       "privacy": "public", "type": "short", "madeForKids": False}}
    elif platform == "instagram":
        inp["text"] = texts.get("instagram", "")
        inp["metadata"] = {"instagram": {"type": "reel", "shouldShareToFeed": True}}
    else:
        inp["text"] = texts.get("tiktok", "")
    return inp


def bf_create_post(rq, key: str, inp: dict) -> str:
    q = ("mutation($i: CreatePostInput!) { createPost(input: $i) { "
         "... on PostActionSuccess { post { id dueAt } } ... on MutationError { message } } }")
    res = bf_gql(rq, key, q, {"i": inp})["createPost"]
    if not (res.get("post") or {}).get("id"):
        raise RuntimeError(f"Buffer odmietol príspevok: {res.get('message', res)}")
    return res["post"]["id"]


def bf_delete_post(rq, key: str, post_id: str) -> None:
    q = ("mutation($i: DeletePostInput!) { deletePost(input: $i) { "
         "... on DeletePostSuccess { id } ... on VoidMutationError { message } } }")
    res = bf_gql(rq, key, q, {"i": {"id": post_id}})["deletePost"] or {}
    if res.get("message"):
        raise RuntimeError(f"Buffer nezmazal príspevok: {res['message']}")


def zrus_videa(folder: Path, video_ids: set[str], tz, rq=None, key: str = "",
               now: dt.datetime | None = None) -> tuple[set[str], list[str]]:
    """Zruší naplánované (ešte nezverejnené) videá: príspevky v Bufferi, záznam a súbory v zložke.
    Vráti (zrušené video_id, chyby). Pri chybe Buffera video ostane, skúsi sa pri ďalšom behu."""
    now = now or dt.datetime.now(dt.timezone.utc)
    rec = bf_record(folder)
    gone, errs = set(), []
    for it in folder_items(folder, tz, now):
        vid = it["mp4"].stem.split("_", 1)[-1]
        if vid not in video_ids:
            continue
        e = rec.get(it["kluc"]) or {}
        ok = True
        for ucet, x in list((e.get("kanaly") or {}).items()):
            if not x.get("post_id"):
                continue
            if not key:
                errs.append(f"{it['kluc']}: je v Bufferi, ale chýba kľúč Buffer API")
                ok = False
                continue
            try:
                bf_delete_post(rq, key, x["post_id"])
                del e["kanaly"][ucet]
            except Exception as ex:  # noqa: BLE001
                errs.append(f"{it['kluc']} ({ucet}): {ex}")
                ok = False
        if not ok:
            bf_save(folder, rec)
            continue
        rec.pop(it["kluc"], None)
        for f in (it["mp4"], it["txt"]):
            try:
                f.unlink()
            except OSError:
                pass
        gone.add(vid)
    if gone:
        bf_save(folder, rec)
    return gone, errs


def bf_record(folder: Path) -> dict:
    f = folder / BF_ZAZNAM
    try:
        return json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}
    except ValueError:
        return {}


def bf_save(folder: Path, rec: dict) -> None:
    """Atomicky uloží lokálny Buffer manifest, aby výpadok počas zápisu nepoškodil celý queue state."""
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / BF_ZAZNAM
    tmp = target.with_name(target.name + ".tmp")
    payload = json.dumps(rec, indent=1, ensure_ascii=False)
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(payload)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, target)


def bf_in_queue(rec: dict, now: dt.datetime) -> dict[str, int]:
    """Koľko našich príspevkov ešte čaká vo fronte Buffera (čas v budúcnosti), podľa účtu."""
    out: dict[str, int] = {}
    for e in rec.values():
        for ucet, x in (e.get("kanaly") or {}).items():
            try:
                if dt.datetime.fromisoformat(x["due"]) > now:
                    out[ucet] = out.get(ucet, 0) + 1
            except (KeyError, ValueError):
                pass
    return out


def bf_accounts(spec: list[dict] | None, platforms: list[str]) -> list[dict]:
    """Účty z publish.buffer.ucty (nazov, siet, kanal, niky, styly). Bez nich jeden účet na sieť z `platforms`."""
    if not spec:
        return [{"nazov": pl, "siet": pl, "kanal": "", "niky": [], "styly": []} for pl in platforms]
    out, seen = [], set()
    for i, u in enumerate(spec):
        siet = str(u.get("siet", "")).lower()
        if siet not in PLATFORMS:
            raise RuntimeError(f"publish.buffer.ucty[{i}]: siet musí byť tiktok, instagram alebo youtube.")
        nazov = str(u.get("nazov") or f"{siet}-{i + 1}")
        if nazov in seen:
            raise RuntimeError(f"publish.buffer.ucty: názov {nazov} je dvakrát.")
        seen.add(nazov)
        out.append({"nazov": nazov, "siet": siet, "kanal": str(u.get("kanal") or ""),
                    "niky": [str(x) for x in u.get("niky") or []], "styly": [str(x) for x in u.get("styly") or []]})
    return out


def cross_pick(vid: str, podiel: float) -> bool:
    """Deterministicky (podľa video_id) vyberie ~podiel videí, ktoré pôjdu na iný účet než domovský účet niky."""
    if podiel <= 0 or not vid:
        return False
    import hashlib
    return int(hashlib.sha1(f"krizovy|{vid}".encode()).hexdigest()[:8], 16) / 0xFFFFFFFF < podiel


def pick_account(accounts: list[dict], siet: str, meta: dict, load: dict[str, int],
                 vid: str = "", krizovy: float = 0.0, vyrovnaj: int = 0) -> dict | None:
    """Jedno video ide na sieti len na jeden účet: ten, ktorého nika (a štýl, ak je zadaný) sedí;
    inak účet bez obmedzenia niky. Pri viacerých kandidátoch ten s najmenej videami (rozloženie).
    krizovy = podiel videí niky, ktoré idú na iný účet tej siete (aby sa dal oddeliť efekt niky od efektu účtu)."""
    nika, styl = meta.get("nika", ""), meta.get("styl", "")
    acc = [a for a in accounts if a["siet"] == siet and (not a["styly"] or styl in a["styly"])]
    home = [a for a in acc if nika and nika in a["niky"]]
    if home and cross_pick(vid, krizovy):
        other = [a for a in acc if a not in home]
        if other:
            return min(other, key=lambda a: (load.get(a["nazov"], 0), a["nazov"]))
    if home and vyrovnaj:  # domovský účet je predbehnutý o `vyrovnaj` a viac videí: video ide na najmenej vyťažený účet
        least = min(acc, key=lambda a: (load.get(a["nazov"], 0), a["nazov"]))
        if min(load.get(a["nazov"], 0) for a in home) - load.get(least["nazov"], 0) >= vyrovnaj:
            return least
    cand = home or [a for a in acc if not a["niky"]]  # účty sú samostatné niky: video cudzej alebo žiadnej niky nejde nikam
    return min(cand, key=lambda a: (load.get(a["nazov"], 0), a["nazov"])) if cand else None


def bf_match_channels(accounts: list[dict], chans: list[dict]) -> tuple[dict[str, str], list[str]]:
    """{názov účtu: id kanála v Bufferi}, [účty bez kanála]. kanal = id alebo názov kanála; prázdne = prvý voľný danej siete."""
    out, missing, used = {}, [], set()
    for a in accounts:
        k = a["kanal"].lower()
        hit = next((c for c in chans if c["service"] == a["siet"] and c["id"] not in used
                    and (not k or k in (c["id"].lower(), (c.get("name") or "").lower()))), None)
        if hit:
            out[a["nazov"]] = hit["id"]
            used.add(hit["id"])
        else:
            missing.append(a["nazov"])
    return out, missing


def read_item_texts(txt: Path, cap_fallback: str = "", title: str = "") -> dict:
    """Texty z .txt vedľa videa (sekcie === … ===) -> texts_for formát."""
    parts, cur = {}, None
    if txt.exists():
        for line in txt.read_text(encoding="utf-8").splitlines():
            m = re.match(r"=== (.+?) ===", line)
            if m:
                cur = m.group(1)
                parts[cur] = []
            elif cur:
                parts[cur].append(line)
    g = {k: "\n".join(v).strip() for k, v in parts.items()}
    base = texts_for(g.get("TIKTOK (popis)") or g.get("INSTAGRAM REELS (popis)") or cap_fallback, title)
    return {"tiktok": g.get("TIKTOK (popis)") or base["tiktok"],
            "instagram": g.get("INSTAGRAM REELS (popis)") or base["instagram"],
            "youtube_title": g.get("YOUTUBE SHORTS (nadpis)") or base["youtube_title"],
            "youtube_desc": g.get("YOUTUBE SHORTS (popis)") or base["youtube_desc"]}


def folder_items(folder: Path, tz, now: dt.datetime) -> list[dict]:
    """Videá v zložke na zverejnenie s časom v budúcnosti: [{kluc, cas, mp4, txt}] zoradené podľa času."""
    out = []
    if not folder.exists():
        return out
    for day in sorted(folder.iterdir()):
        try:
            d = dt.date.fromisoformat(day.name)
        except ValueError:
            continue
        if not day.is_dir():
            continue
        for mp4 in sorted(day.glob("*.mp4")):
            hhmm = mp4.name[:4]
            if not hhmm.isdigit():
                continue
            t = dt.datetime(d.year, d.month, d.day, int(hhmm[:2]), int(hhmm[2:]), tzinfo=tz)
            if t > now:
                out.append({"kluc": f"{day.name}/{mp4.name}", "cas": t, "mp4": mp4, "txt": mp4.with_suffix(".txt")})
    return sorted(out, key=lambda x: x["cas"])


def bf_fill(rq, key: str, folder: Path, platforms: list[str], tz, limit: int = BF_LIMIT,
            now: dt.datetime | None = None, min_lead_min: int = 15, log=print, wait=None,
            accounts: list[dict] | None = None, meta: dict[str, dict] | None = None, dry: bool = False,
            krizovy: float = 0.0, vyrovnaj: int = 0, tracker=None) -> dict:
    """Doplní frontu Buffera zo zložky na zverejnenie: na každý účet najviac `limit` čakajúcich príspevkov.
    Každé video ide na každej sieti najviac na jeden účet (pick_account podľa niky), nahrá sa raz.
    meta = {video_id: {nika, styl}} z logu. Záznam v <zložka>/.buffer.json. Vráti súhrn.
    dry = skúška: overí kľúč a kanály, vypíše, čo by sa naplánovalo, nič nenahrá ani nezapíše."""
    now = now or dt.datetime.now(dt.timezone.utc)
    meta = meta or {}
    accounts = bf_accounts(accounts, platforms)
    rec = bf_record(folder)
    queue = bf_in_queue(rec, now)
    load: dict[str, int] = {}
    for e in rec.values():
        for u in (e.get("kanaly") or {}):
            load[u] = load.get(u, 0) + 1
    org = bf_org(rq, key)
    chan_of, missing = bf_match_channels(accounts, bf_channels(rq, key, org))
    if missing:
        log(f"  ! v Bufferi chýba kanál pre účet: {', '.join(missing)} (pripoj ho na publish.buffer.com)")
    if len(accounts) > 3:
        log(f"  i {len(accounts)} účtov: Buffer Free má 3 kanály, každý ďalší stojí ~$6/mes (Essentials).")
    live = [a for a in accounts if a["nazov"] in chan_of]
    nets = sorted({a["siet"] for a in live})
    full: set[str] = set()
    skipped: set[tuple[str, str]] = set()
    sent = {a["nazov"]: 0 for a in live}
    for it in folder_items(folder, tz, now + dt.timedelta(minutes=min_lead_min)):
        if all(a["nazov"] in full or queue.get(a["nazov"], 0) >= limit for a in live):
            break
        e = rec.setdefault(it["kluc"], {"kanaly": {}})
        vid = it["mp4"].stem.split("_", 1)[-1]
        done_nets = {x.get("siet") for x in e["kanaly"].values()}
        todo = []
        for siet in nets:
            if siet in done_nets:
                continue
            a = pick_account([x for x in live if x["siet"] == siet], siet, meta.get(vid, {}), load, vid, krizovy, vyrovnaj)
            if a is None and (it["kluc"], siet) not in skipped:
                skipped.add((it["kluc"], siet))
                log(f"  - {it['kluc']}: nika „{meta.get(vid, {}).get('nika', '?')}“ nemá účet na {siet}, nezverejní sa tam")
            if a and a["nazov"] not in full and queue.get(a["nazov"], 0) < limit:
                todo.append(a)
        if not todo:
            continue
        if dry:
            for a in todo:
                queue[a["nazov"]] = queue.get(a["nazov"], 0) + 1
                load[a["nazov"]] = load.get(a["nazov"], 0) + 1
                sent[a["nazov"]] += 1
                log(f"  (skúška) {it['cas']:%a %d.%m. %H:%M} {it['kluc']} -> {a['nazov']}")
            continue
        if not e.get("asset_id"):
            if tracker is not None:
                import pipeline_runs
                with pipeline_runs.track(tracker, "buffer_asset_upload", f"Nahrávam {it['mp4'].name}",
                                         f"Video: {vid}; účet/siete: {', '.join(a['nazov'] for a in todo)}"):
                    e["asset_id"] = bf_upload(rq, key, org, it["mp4"], wait=wait)
            else:
                e["asset_id"] = bf_upload(rq, key, org, it["mp4"], wait=wait)
            bf_save(folder, rec)
        texts = read_item_texts(it["txt"])
        for a in todo:
            try:
                if tracker is not None:
                    import pipeline_runs
                    with pipeline_runs.track(tracker, "buffer_schedule_post", f"Plánujem {a['nazov']}",
                                             f"Video: {vid}; sieť: {a['siet']}; termín: {it['cas'].isoformat()}"):
                        pid = bf_create_post(rq, key, bf_post_input(a["siet"], chan_of[a["nazov"]], e["asset_id"], it["cas"], texts))
                else:
                    pid = bf_create_post(rq, key, bf_post_input(a["siet"], chan_of[a["nazov"]], e["asset_id"], it["cas"], texts))
            except RuntimeError as ex:
                log(f"  ! {a['nazov']}: {ex}")
                if tracker is not None:
                    tracker.log(f"Plánovanie pre účet {a['nazov']} zlyhalo: {ex}", "warning", "Buffer")
                full.add(a["nazov"])  # limit plánu alebo chyba kanála: zvyšok tohto účtu nechaj na ďalší beh
                continue
            scheduled_at = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
            e["kanaly"][a["nazov"]] = {"siet": a["siet"], "kanal": chan_of[a["nazov"]], "post_id": pid,
                                       "due": it["cas"].isoformat(), "stav": "scheduled", "buffer_status": "scheduled",
                                       "status_checked_at": "", "pokus": 0,
                                       "odoslane": scheduled_at}
            queue[a["nazov"]] = queue.get(a["nazov"], 0) + 1
            load[a["nazov"]] = load.get(a["nazov"], 0) + 1
            sent[a["nazov"]] += 1
            bf_save(folder, rec)
            log(f"  ✓ {it['cas']:%a %d.%m. %H:%M} {it['kluc']} -> {a['nazov']}")
    if not dry:
        rec = {k: v for k, v in rec.items() if v.get("kanaly") or v.get("asset_id")}
        bf_save(folder, rec)
    return {"odoslane": sent, "vo_fronte": {a["nazov"]: queue.get(a["nazov"], 0) for a in live}, "chyba_kanal": missing}


def bf_post_status(rq, key: str, post_id: str) -> str:
    """Stav príspevku v Bufferi (napr. scheduled, sending, sent, error), malými písmenami; prázdne = neznámy."""
    q = "query($i: PostId!) { post(input: {id: $i}) { id status } }"
    return str((bf_gql(rq, key, q, {"i": post_id}).get("post") or {}).get("status") or "").lower()


def bf_retry_failed(rq, key: str, folder: Path, tz, now: dt.datetime | None = None, log=print,
                    spat_h: int = 72, odklad_min: int = 30, wait=None) -> dict:
    """Príspevky s chybou v Bufferi (napr. „media hit some delays“): zruší ich a raz ich naplánuje znova s novým nahratím
    videa o `odklad_min` minút. Druhá chyba toho istého príspevku sa už neopakuje (stav zlyhalo, vidno v logu).
    Kontroluje príspevky s termínom za posledných `spat_h` hodín až po teraz. Chyba API nič nezastaví."""
    now = now or dt.datetime.now(dt.timezone.utc)
    rec = bf_record(folder)
    res = {"chyba": 0, "znova": 0, "vzdane": 0}
    org = None
    for k, e in rec.items():
        for ucet, x in list((e.get("kanaly") or {}).items()):
            try:
                due = dt.datetime.fromisoformat(x["due"])
            except (KeyError, ValueError):
                continue
            if not x.get("post_id") or x.get("stav") in ("zlyhalo", "ok") or not (now - dt.timedelta(hours=spat_h) <= due <= now):
                continue
            try:
                st = bf_post_status(rq, key, x["post_id"])
            except Exception as ex:  # noqa: BLE001
                log(f"  ! Buffer stav {ucet} {k}: {ex}")
                return res  # API/schéma nedostupné: nepokračuj po jednom
            x["buffer_status"] = st or "unknown"
            x["status_checked_at"] = now.isoformat(timespec="seconds")
            if st == "sent":
                x["stav"] = "ok"
                continue
            if st not in ("error", "failed"):
                continue
            res["chyba"] += 1
            try:
                bf_delete_post(rq, key, x["post_id"])
            except Exception as ex:  # noqa: BLE001
                log(f"  i Buffer: zlyhaný príspevok {ucet} {k} sa nepodarilo zmazať ({ex}), pokračujem")
            mp4 = folder / k
            if x.get("pokus", 0) >= 1 or not mp4.exists():
                x["stav"] = "zlyhalo"
                res["vzdane"] += 1
                log(f"  ! Buffer: {ucet} {k} zlyhal aj po novom pokuse" if mp4.exists() else
                    f"  ! Buffer: {ucet} {k} zlyhal a súbor už nie je, treba nové video")
                continue
            try:
                org = org or bf_org(rq, key)
                e["asset_id"] = bf_upload(rq, key, org, mp4, wait=wait)
                due2 = now + dt.timedelta(minutes=odklad_min)
                pid = bf_create_post(rq, key, bf_post_input(x.get("siet", ""), x["kanal"], e["asset_id"], due2,
                                                           read_item_texts(mp4.with_suffix(".txt"))))
            except Exception as ex:  # noqa: BLE001
                x["pokus"] = x.get("pokus", 0) + 1
                log(f"  ! Buffer: nový pokus {ucet} {k} zlyhal: {ex}")
                continue
            x.update(post_id=pid, due=due2.isoformat(), pokus=x.get("pokus", 0) + 1,
                     odoslane=now.isoformat(timespec="minutes"), stav="scheduled", buffer_status="scheduled",
                     status_checked_at="")
            res["znova"] += 1
            log(f"  ↻ Buffer: {ucet} {k} mal chybu, naplánované znova o {odklad_min} min")
    bf_save(folder, rec)
    return res


def bf_done_keys(folder: Path) -> set[tuple[str, str]]:
    """{(kľúč videa, platforma)} naplánované v Bufferi, aby ich PLAN.md a panel neponúkali na ručné zverejnenie."""
    return {(k, x.get("siet", u)) for k, e in bf_record(folder).items() for u, x in (e.get("kanaly") or {}).items()}


# ------------------------------------------------------------------ metriky z Buffera (bez TikTok aplikácie)

BF_METRIC_MAP = {"views": "views", "reactions": "likes", "likes": "likes", "comments": "comments",
                 "shares": "shares", "saves": "saves", "reach": "reach"}


def bf_post_metrics(rq, key: str, post_id: str) -> dict[str, float]:
    """Čísla jedného príspevku z Buffera (osobný kľúč, scope insights). Buffer ich obnovuje 30 dní po zverejnení."""
    q = "query($i: PostId!) { post(input: {id: $i}) { id metrics { type name value unit } metricsUpdatedAt } }"
    post = bf_gql(rq, key, q, {"i": post_id}).get("post") or {}
    out: dict[str, float] = {}
    for m in post.get("metrics") or []:
        k = BF_METRIC_MAP.get(str(m.get("type", "")).lower())
        if k and m.get("unit", "count") == "count" and m.get("value") is not None:
            out[k] = float(m["value"])
    return out


def bf_metrics(rq, key: str, folder: Path, now: dt.datetime | None = None, max_age_days: int = 45) -> list[dict]:
    """Metriky všetkých našich príspevkov v Bufferi, ktoré sú už zverejnené (do max_age_days):
    [{video_id, platforma, ucet, post_id, metrics}]. Chyba jedného príspevku sa preskočí."""
    now = now or dt.datetime.now(dt.timezone.utc)
    out = []
    for k, e in bf_record(folder).items():
        vid = Path(k).stem.split("_", 1)[-1]
        for ucet, x in (e.get("kanaly") or {}).items():
            try:
                due = dt.datetime.fromisoformat(x["due"])
            except (KeyError, ValueError):
                continue
            if due > now or now - due > dt.timedelta(days=max_age_days) or not x.get("post_id"):
                continue
            try:
                met = bf_post_metrics(rq, key, x["post_id"])
            except Exception as ex:  # noqa: BLE001
                print(f"  ! Buffer metriky {ucet} {k}: {ex}")
                continue
            if met:
                out.append({"video_id": vid, "platforma": x.get("siet", ucet), "ucet": ucet, "post_id": x["post_id"], "metrics": met})
    return out
