"""Jednorazové pripojenie TikTok účtu kapely k metrikám (oficiálne TikTok Display API, scope video.list).

Postup (raz, ~15 min, návod v README v časti Metriky -> TikTok automaticky):
  1. developers.tiktok.com -> Manage apps -> Connect an app, typ Desktop, prepni na Sandbox.
  2. Products: Login Kit (Desktop, redirect URI http://127.0.0.1:3455/callback/). Scopes → Add scopes: video.list
     (user.info.basic je v Login Kite; samostatný produkt Display API už portál nemá).
  3. Sandbox -> Target users: pridaj účet kapely.
  4. Client key a Client secret vlož do .env ako TIKTOK_CLIENT_KEY a TIKTOK_CLIENT_SECRET (alebo ich zadaj tu).
  5. python tools/tiktok_login.py -> otvorí prehliadač, prihlásiš sa účtom kapely a povolíš prístup.
Voliteľne --nahravanie: aj posielanie hotových videí ako konceptov do TikTok schránky (tools/tiktok_schranka.py);
aplikácia musí mať navyše produkt Content Posting API (scope video.upload prichádza s ním).
Viac účtov (napr. 3 TikToky v Bufferi): --ucet tt-noc uloží token ako TIKTOK_REFRESH_TOKEN_TT_NOC; každý účet
musí byť v Sandboxe medzi Target users (max. 10). Metriky sa potom stiahnu zo všetkých pripojených účtov.
Skript uloží TIKTOK_REFRESH_TOKEN (a TIKTOK_SCOPES) do .env (platí 365 dní, týždenný beh ho sám obnovuje).
Nič nesťahuje mimo oficiálneho API, heslo nevidí (prihlásenie prebieha na stránke TikToku).
"""
from __future__ import annotations

import argparse
import os
import secrets
import sys
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import publikovanie as pub  # noqa: E402

ENV = ROOT / ".env"


def read_env(f: Path) -> dict[str, str]:
    out = {}
    if f.exists():
        for line in f.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                out[k.strip()] = v.strip().strip('"').strip("'")
    return out


def wait_for_code(port: int, state: str, timeout: float = 300) -> str:
    """Lokálny server na 127.0.0.1:port/callback/ počká na presmerovanie z TikToku a vráti code."""
    got: dict[str, str] = {}

    class H(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            u = urlparse(self.path)
            q = {k: v[0] for k, v in parse_qs(u.query).items()}
            if not u.path.startswith("/callback"):
                self.send_response(404)
                self.end_headers()
                return
            ok = q.get("state") == state and q.get("code")
            got.update(q if ok else {"error": q.get("error") or "nesedí state", "error_description": q.get("error_description", "")})
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            msg = "Hotovo, TikTok je pripojený. Toto okno môžeš zavrieť." if ok else "Pripojenie zlyhalo, pozri okno skriptu."
            self.wfile.write(f"<p style='font:18px sans-serif'>{msg}</p>".encode())

        def log_message(self, *a):
            pass

    srv = HTTPServer(("127.0.0.1", port), H)
    srv.timeout = 1
    stop = threading.Timer(timeout, lambda: got.setdefault("error", "čas vypršal"))
    stop.start()
    try:
        while not got:
            srv.handle_request()
    finally:
        stop.cancel()
        srv.server_close()
    if "code" not in got:
        raise RuntimeError(f"{got.get('error')} {got.get('error_description', '')}".strip())
    return got["code"]


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", type=int, default=3455)
    ap.add_argument("--test", action="store_true", help="len overí uložené pripojenie (vypíše posledné videá)")
    ap.add_argument("--ucet", default="", help="názov účtu z publish.buffer.ucty (viac TikTok účtov)")
    ap.add_argument("--nahravanie", action="store_true", help="povoliť aj posielanie konceptov do TikTok schránky (video.upload)")
    a = ap.parse_args()
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    import requests

    env = read_env(ENV) | {k: v for k, v in os.environ.items() if k.startswith("TIKTOK_")}
    key, secret = env.get("TIKTOK_CLIENT_KEY", ""), env.get("TIKTOK_CLIENT_SECRET", "")
    if not key and sys.stdin.isatty():
        key = input("Client key: ").strip()
        pub.set_env_line(ENV, "TIKTOK_CLIENT_KEY", key)
    if not secret and sys.stdin.isatty():
        secret = input("Client secret: ").strip()
        pub.set_env_line(ENV, "TIKTOK_CLIENT_SECRET", secret)
    if not (key and secret):
        sys.exit("Chýba TIKTOK_CLIENT_KEY alebo TIKTOK_CLIENT_SECRET v .env (návod v hlavičke tohto súboru).")

    if not a.test:
        redirect = f"http://127.0.0.1:{a.port}/callback/"
        verifier, challenge = pub.tiktok_pkce()
        state = secrets.token_urlsafe(16)
        url = pub.tiktok_auth_url(key, challenge, state, redirect, upload=a.nahravanie)
        kto = f"účtom {a.ucet}" if a.ucet else "účtom kapely"
        print(f"Otváram prehliadač. Prihlás sa {kto} (ak si prihlásený iným, najprv sa na tiktok.com odhlás) a povoľ prístup. "
              "Ak sa neotvoril, skopíruj odkaz:\n" + url)
        webbrowser.open(url)
        try:
            code = wait_for_code(a.port, state)
            tok = pub.tiktok_exchange_code(requests, key, secret, code, verifier, redirect)
        except (RuntimeError, requests.RequestException) as e:
            sys.exit(f"! TikTok pripojenie zlyhalo: {e}")
        if "video.list" not in (tok.get("scope") or ""):
            print("! TikTok nepovolil video.list. V portáli pri Login Kite: Scopes → Add scopes → video.list, potom Save a pripoj znova.")
        if a.nahravanie and "video.upload" not in (tok.get("scope") or ""):
            print("! TikTok nepovolil video.upload. Pridaj aplikácii produkt Content Posting API a scope video.upload.")
        env_key = pub.tiktok_env_key(a.ucet)
        oid_key = env_key.replace("REFRESH_TOKEN", "OPEN_ID")
        oid = tok.get("open_id") or ""
        dup = [k for k, v in read_env(ENV).items() if k.startswith("TIKTOK_OPEN_ID") and k != oid_key and oid and v == oid]
        if dup:
            sys.exit(f"! Tento TikTok účet už je pripojený ({dup[0]}). Odhlás sa na tiktok.com, prihlás sa správnym účtom a skús znova.")
        pub.set_env_line(ENV, env_key, tok["refresh_token"])
        os.environ[env_key] = tok["refresh_token"]
        if oid:
            pub.set_env_line(ENV, oid_key, oid)
        pub.set_env_line(ENV, "TIKTOK_SCOPES", tok.get("scope") or "")
        print(f"-> {env_key} uložený do .env (platí 365 dní)")

    env_key = pub.tiktok_env_key(a.ucet)
    refresh = os.environ.get(env_key) or read_env(ENV).get(env_key, "")
    if not refresh:
        sys.exit("Chýba TIKTOK_REFRESH_TOKEN, spusti bez --test.")
    try:
        posts = pub.tiktok_posts(requests, pub.tiktok_access_token(requests, key, secret, refresh, ENV, env_key), limit=5)
    except (RuntimeError, requests.RequestException) as e:
        sys.exit(f"! TikTok test zlyhal: {e}")
    print(f"-> TikTok pripojený, posledné videá: {len(posts)}")
    for po in posts:
        m = po["metrics"]
        print(f"   {po['time']:%Y-%m-%d}  zhliadnutia {m['views']}  lajky {m['likes']}  koment. {m['comments']}  zdieľ. {m['shares']}")


if __name__ == "__main__":
    main()
