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
import os
import re
import shutil
import unicodedata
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


def write_plan(path: Path, rows: list[dict], now: dt.datetime | None = None) -> int:
    """PLAN.md z logu: čo treba zverejniť (stav rucne), od včera ďalej. Vráti počet videí."""
    now = now or dt.datetime.now(dt.timezone.utc)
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
        e = by.setdefault((t, r["video_id"]), {"t": t, "r": r, "pl": []})
        e["pl"].append(r["platforma"])
    L = ["# Na zverejnenie", "",
         "Video aj popisy sú v podzložke dňa (`ČČMM_video.mp4` a `.txt`). Zverejni z mobilu v čase uvedenom nižšie.",
         "TikTok: nahraj video, pôvodný zvuk stíš na 0, pridaj oficiálny zvuk LaVide (ten istý úsek), vlož popis.",
         "Instagram: Reel, vlož popis, ak chceš, pridaj zvuk LaVide z knižnice. YouTube: Shorts, vlož nadpis a popis.",
         "Po zverejnení netreba nič zapisovať, metriky si príspevok nájdu samé podľa času a popisu.", ""]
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


def tiktok_access_token(rq, client_key: str, secret: str, refresh: str, env_file: Path) -> str:
    """Prístupový token platí 24 h, obnovovací 365 dní. Ak TikTok vráti nový obnovovací token, zapíše sa do .env."""
    d = _tt_token(rq, {"client_key": client_key, "client_secret": secret, "grant_type": "refresh_token", "refresh_token": refresh})
    new = d.get("refresh_token")
    if new and new != refresh:
        set_env_line(env_file, "TIKTOK_REFRESH_TOKEN", new)
    return d["access_token"]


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
