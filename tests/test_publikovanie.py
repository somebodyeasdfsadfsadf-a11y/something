import csv
import datetime as dt
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import lavide  # noqa: E402
import publikovanie as pub  # noqa: E402

TZ = dt.timezone(dt.timedelta(hours=1))


class MatchTest(unittest.TestCase):
    def test_match_by_caption_and_time(self):
        planned = [{"video_id": "a", "datum": "2027-01-10T21:30:00+01:00", "popis": "keď ti dym povie viac než ľudia #lavide"},
                   {"video_id": "b", "datum": "2027-01-11T21:30:00+01:00", "popis": "nočný vlak domov a v hlave špaky #lavide"}]
        posts = [{"id": "p2", "time": dt.datetime(2027, 1, 11, 21, 40, tzinfo=TZ), "text": "nočný vlak domov a v hlave špaky #lavide", "url": "u2"},
                 {"id": "p1", "time": dt.datetime(2027, 1, 10, 23, 5, tzinfo=TZ), "text": "Keď ti dym povie viac než ľudia #LaVide", "url": "u1"},
                 {"id": "x", "time": dt.datetime(2027, 1, 10, 21, 30, tzinfo=TZ), "text": "úplne iný príspevok o koncerte", "url": "ux"}]
        m = pub.match_posts(planned, posts)
        self.assertEqual(m["a"]["id"], "p1")
        self.assertEqual(m["b"]["id"], "p2")

    def test_no_match_outside_window(self):
        planned = [{"video_id": "a", "datum": "2027-01-10T21:30:00+01:00", "popis": "rovnaký text"}]
        posts = [{"id": "p", "time": dt.datetime(2027, 1, 20, tzinfo=TZ), "text": "rovnaký text", "url": ""}]
        self.assertEqual(pub.match_posts(planned, posts), {})

    def test_youtube_title(self):
        t = pub.youtube_title("prvý riadok popisu\n\n#lavide #slovensko", "Špaky")
        self.assertEqual(t, "prvý riadok popisu #shorts")
        self.assertLessEqual(len(pub.youtube_title("x" * 300, "Š")), 100)


class ManualTest(unittest.TestCase):
    def test_sync_and_read(self):
        with tempfile.TemporaryDirectory() as t:
            f = Path(t) / "metriky-rucne.csv"
            log = [{"platforma": "tiktok", "video_id": "v1", "datum": "2027-01-10T21:30:00+01:00", "text_na_obrazovke": "ahoj"},
                   {"platforma": "instagram", "video_id": "v1", "datum": "2027-01-10T21:30:00+01:00"},
                   {"platforma": "tiktok", "video_id": "v2", "datum": "2099-01-01T21:30:00+01:00"}]
            now = dt.datetime(2027, 1, 12, tzinfo=dt.timezone.utc)
            rows = pub.sync_manual(f, log, ["tiktok"], now)
            self.assertEqual([(r["platforma"], r["video_id"]) for r in rows], [("tiktok", "v1")])
            rows[0].update({"views": "1,2k", "shares": "7", "url": "https://www.tiktok.com/@lavide/video/123"})
            with open(f, "w", newline="", encoding="utf-8") as fh:
                w = csv.DictWriter(fh, fieldnames=pub.MANUAL_FIELDS)
                w.writeheader()
                w.writerows(rows)
            rows = pub.sync_manual(f, log, ["tiktok"], now)  # vyplnené čísla ostanú
            m = pub.manual_metrics(rows)
            self.assertEqual(m[0]["metrics"], {"views": 1200.0, "shares": 7.0})
            self.assertEqual(m[0]["post_id"], "123")


class PublishManualTest(unittest.TestCase):
    def test_folder_log_and_metrics(self):
        with tempfile.TemporaryDirectory() as t:
            t = Path(t)
            mp4 = t / "R01_v1.mp4"
            mp4.write_bytes(b"x")
            cfg = {"_dir": t, "paths": {"log_csv": "strategy/videa-log.csv", "metrics_csv": "strategy/metriky.csv"},
                   "publish": {"mode": "manual", "folder": "zverejnit", "platforms": ["tiktok", "youtube"]}}
            v = {"video_id": "v1", "file": str(mp4), "title": "Špaky", "uryvok_text": "u", "format": "f", "hook_id": "H1",
                 "style": {"name": "karaoke"}, "overlay": "text na obrazovke", "clip": "c.mp4", "start": 1, "end": 14,
                 "caption_row": {"caption": "popis videa", "hashtags": "#lavide"}}
            when = dt.datetime(2026, 1, 10, 21, 30, tzinfo=TZ)
            log = []
            lavide.publish_manual(cfg, [v], [when], ["tiktok", "youtube"], set(), log)
            day = t / "zverejnit" / "2026-01-10"
            self.assertTrue((day / "2130_v1.mp4").exists())
            txt = (day / "2130_v1.txt").read_text(encoding="utf-8")
            self.assertIn("popis videa #shorts", txt)
            self.assertNotIn("INSTAGRAM", txt)
            self.assertEqual({r["platforma"] for r in lavide.read_log(cfg)}, {"tiktok", "youtube"})
            self.assertTrue(all(lavide.is_planned(r) for r in lavide.read_log(cfg)))
            # metriky bez kľúčov: všetko ide cez metriky-rucne.csv
            old = {k: os.environ.pop(k, None) for k in ("YOUTUBE_API_KEY", "IG_ACCESS_TOKEN", "YOUTUBE_CHANNEL_ID", "TIKTOK_REFRESH_TOKEN")}
            try:
                lavide.cmd_metrics_free(cfg)
            finally:
                for k, val in old.items():
                    if val is not None:
                        os.environ[k] = val
            man = pub.read_manual(t / "strategy" / "metriky-rucne.csv")
            self.assertEqual({r["platforma"] for r in man}, {"tiktok", "youtube"})


class FakeResp:
    def __init__(self, data, status=200):
        self.data, self.status_code, self.content = data, status, b"x"

    def json(self):
        return self.data


class FakeTikTok:
    """Napodobní open.tiktokapis.com: /oauth/token/ a /video/list/ (2 strany)."""

    def __init__(self, new_refresh="r2", error=None):
        self.calls, self.new_refresh, self.error = [], new_refresh, error

    def post(self, url, params=None, json=None, data=None, headers=None, timeout=None):
        self.calls.append((url, params, json, data, headers))
        if url.endswith("/oauth/token/"):
            if data.get("refresh_token") == "zly":
                return FakeResp({"error": "invalid_grant", "error_description": "Refresh token is invalid"}, 400)
            return FakeResp({"access_token": "acc", "refresh_token": self.new_refresh, "expires_in": 86400,
                             "scope": "user.info.basic,video.list"})
        if url.endswith("/inbox/video/init/"):
            if self.error:
                return FakeResp({"error": {"code": self.error, "message": "x"}}, 403)
            return FakeResp({"data": {"publish_id": "v_inbox_1", "upload_url": "https://upload.example/u?x=1"},
                             "error": {"code": "ok"}})
        if self.error:
            return FakeResp({"data": {}, "error": {"code": self.error, "message": "zle", "log_id": "1"}}, 401)
        if not (json or {}).get("cursor"):
            vids = [{"id": "7300000000000000002", "create_time": 1768080600, "video_description": "nočný vlak domov #lavide",
                     "share_url": "https://www.tiktok.com/@lavide/video/7300000000000000002",
                     "view_count": 1234, "like_count": 85, "comment_count": 4, "share_count": 12}]
            return FakeResp({"data": {"videos": vids, "cursor": 1768000000000, "has_more": True}, "error": {"code": "ok"}})
        vids = [{"id": "7300000000000000001", "create_time": 1767990000, "title": "dym",
                 "view_count": 300, "like_count": 10, "comment_count": 0, "share_count": 1}]
        return FakeResp({"data": {"videos": vids, "cursor": 1767000000000, "has_more": False}, "error": {"code": "ok"}})


class FakeUpload(FakeTikTok):
    def __init__(self, **kw):
        super().__init__(**kw)
        self.puts = []

    def put(self, url, data=None, headers=None, timeout=None):
        self.puts.append((url, len(data), headers))
        return FakeResp({}, 201)


class TikTokInboxTest(unittest.TestCase):
    def test_chunks_follow_rules(self):
        MB = pub.MB
        self.assertEqual(pub.tiktok_chunks(3 * MB), (3 * MB, [(0, 3 * MB - 1)]))
        self.assertEqual(pub.tiktok_chunks(40 * MB)[1], [(0, 40 * MB - 1)])
        size = 50_000_123 + 64 * MB
        chunk, parts = pub.tiktok_chunks(size)
        self.assertEqual(len(parts), size // chunk)
        self.assertEqual(parts[0], (0, chunk - 1))
        self.assertEqual(parts[-1][1], size - 1)
        self.assertTrue(all(b - a + 1 == chunk for a, b in parts[:-1]))
        self.assertTrue(chunk <= parts[-1][1] - parts[-1][0] + 1 <= 128 * MB)
        self.assertTrue(all(parts[i][1] + 1 == parts[i + 1][0] for i in range(len(parts) - 1)))

    def test_upload_single_file(self):
        with tempfile.TemporaryDirectory() as t:
            mp4 = Path(t) / "2130_v1.mp4"
            mp4.write_bytes(b"x" * 1000)
            rq = FakeUpload()
            self.assertEqual(pub.tiktok_inbox_upload(rq, "acc", mp4), "v_inbox_1")
            body = rq.calls[0][2]["source_info"]
            self.assertEqual(body, {"source": "FILE_UPLOAD", "video_size": 1000, "chunk_size": 1000, "total_chunk_count": 1})
            url, n, h = rq.puts[0]
            self.assertEqual((url, n, h["Content-Range"], h["Content-Type"]),
                             ("https://upload.example/u?x=1", 1000, "bytes 0-999/1000", "video/mp4"))
            with self.assertRaisesRegex(RuntimeError, "5 konceptov"):
                pub.tiktok_inbox_upload(FakeUpload(error="spam_risk_too_many_pending_share"), "acc", mp4)

    def test_auth_url_upload_scope(self):
        from urllib.parse import parse_qs, urlparse

        q = parse_qs(urlparse(pub.tiktok_auth_url("ck", "c", "s", upload=True)).query)
        self.assertEqual(q["scope"], ["user.info.basic,video.list,video.upload"])

    def test_schranka_script(self):
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
        import tiktok_schranka as ts

        with tempfile.TemporaryDirectory() as t:
            day = Path(t) / "2027-01-10"
            day.mkdir()
            mp4 = day / "2130_v1.mp4"
            mp4.write_bytes(b"x" * 10)
            env = {"TIKTOK_CLIENT_KEY": "ck", "TIKTOK_CLIENT_SECRET": "cs", "TIKTOK_REFRESH_TOKEN": "r1",
                   "TIKTOK_SCOPES": "user.info.basic,video.list"}
            with self.assertRaisesRegex(RuntimeError, "schránky"):
                ts.posli(FakeUpload(), mp4, env)
            env["TIKTOK_SCOPES"] += ",video.upload"
            orig = pub.tiktok_access_token
            pub.tiktok_access_token = lambda rq, k, s, r, e, *a: "acc"
            try:
                self.assertEqual(ts.posli(FakeUpload(), mp4, env), "v_inbox_1")
                with self.assertRaisesRegex(RuntimeError, "už v schránke"):
                    ts.posli(FakeUpload(), mp4, env)
            finally:
                pub.tiktok_access_token = orig
            self.assertIn("2027-01-10/2130_v1.mp4", ts.zaznam(Path(t)))


class TikTokTest(unittest.TestCase):
    def test_pkce_hex_and_auth_url(self):
        import hashlib
        from urllib.parse import parse_qs, urlparse

        ver, ch = pub.tiktok_pkce()
        self.assertTrue(43 <= len(ver) <= 128)
        self.assertRegex(ver, r"^[A-Za-z0-9_-]+$")
        self.assertEqual(ch, hashlib.sha256(ver.encode()).hexdigest())
        q = parse_qs(urlparse(pub.tiktok_auth_url("ck", ch, "st")).query)
        self.assertEqual(q["scope"], ["user.info.basic,video.list"])
        self.assertEqual(q["redirect_uri"], ["http://127.0.0.1:3455/callback/"])
        self.assertEqual(q["code_challenge_method"], ["S256"])
        self.assertEqual(q["code_challenge"], [ch])

    def test_posts_pagination_and_mapping(self):
        rq = FakeTikTok()
        posts = pub.tiktok_posts(rq, "acc")
        self.assertEqual([p["id"] for p in posts], ["7300000000000000002", "7300000000000000001"])
        self.assertEqual(posts[0]["metrics"], {"views": 1234, "likes": 85, "comments": 4, "shares": 12})
        self.assertEqual(posts[0]["text"], "nočný vlak domov #lavide")
        self.assertEqual(posts[1]["text"], "dym")
        self.assertEqual(posts[0]["time"].tzinfo, dt.timezone.utc)
        url, params, body, _, headers = rq.calls[1]
        self.assertTrue(url.endswith("/v2/video/list/"))
        self.assertIn("view_count", params["fields"])
        self.assertEqual(body, {"max_count": 20, "cursor": 1768000000000})
        self.assertEqual(headers["Authorization"], "Bearer acc")
        self.assertEqual(len(pub.tiktok_posts(FakeTikTok(), "acc", limit=1)), 1)

    def test_api_error(self):
        with self.assertRaises(RuntimeError):
            pub.tiktok_posts(FakeTikTok(error="access_token_invalid"), "acc")
        with self.assertRaises(RuntimeError):
            pub.tiktok_access_token(FakeTikTok(), "ck", "cs", "zly", Path(tempfile.gettempdir()) / "neexistuje.env")

    def test_refresh_saves_new_token(self):
        with tempfile.TemporaryDirectory() as t:
            env = Path(t) / ".env"
            env.write_text("PEXELS_API_KEY=x\nTIKTOK_REFRESH_TOKEN=r1\n", encoding="utf-8")
            old = os.environ.get("TIKTOK_REFRESH_TOKEN")
            try:
                self.assertEqual(pub.tiktok_access_token(FakeTikTok(), "ck", "cs", "r1", env), "acc")
                self.assertEqual(env.read_text(encoding="utf-8"), "PEXELS_API_KEY=x\nTIKTOK_REFRESH_TOKEN=r2\n")
            finally:
                if old is None:
                    os.environ.pop("TIKTOK_REFRESH_TOKEN", None)
                else:
                    os.environ["TIKTOK_REFRESH_TOKEN"] = old
            rq = FakeTikTok()
            pub.tiktok_exchange_code(rq, "ck", "cs", "kod", "ver")
            d = rq.calls[0][3]
            self.assertEqual((d["grant_type"], d["code_verifier"], d["redirect_uri"]),
                             ("authorization_code", "ver", "http://127.0.0.1:3455/callback/"))

    def test_login_callback(self):
        import socket
        import threading
        import urllib.request

        sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
        import tiktok_login

        with socket.socket() as so:
            so.bind(("127.0.0.1", 0))
            port = so.getsockname()[1]

        def hit(q):
            for _ in range(50):
                try:
                    return urllib.request.urlopen(f"http://127.0.0.1:{port}/callback/?{q}", timeout=2).read().decode()
                except OSError:
                    threading.Event().wait(0.05)

        th = threading.Thread(target=hit, args=("code=abc&state=s1&scopes=video.list",))
        th.start()
        self.assertEqual(tiktok_login.wait_for_code(port, "s1", timeout=10), "abc")
        th.join()
        th = threading.Thread(target=hit, args=("code=abc&state=cudzi",))
        th.start()
        with self.assertRaises(RuntimeError):
            tiktok_login.wait_for_code(port, "s1", timeout=10)
        th.join()

    def test_metrics_free_uses_api_and_manual_saves(self):
        with tempfile.TemporaryDirectory() as t:
            t = Path(t)
            cfg = {"_dir": t, "paths": {"log_csv": "strategy/videa-log.csv", "metrics_csv": "strategy/metriky.csv"},
                   "publish": {"mode": "manual", "platforms": ["tiktok"]}}
            (t / "strategy").mkdir()
            lavide.write_log(cfg, [{"video_id": "v1", "platforma": "tiktok", "datum": "2026-01-10T22:30:00+01:00",
                                    "popis": "nočný vlak domov #lavide", "stav": "rucne", "batch": "b1"}])
            with open(t / "strategy" / "metriky-rucne.csv", "w", newline="", encoding="utf-8") as fh:
                w = csv.DictWriter(fh, fieldnames=pub.MANUAL_FIELDS)
                w.writeheader()
                w.writerow({"platforma": "tiktok", "video_id": "v1", "views": "999", "saves": "30"})
            keys = {"TIKTOK_CLIENT_KEY": "ck", "TIKTOK_CLIENT_SECRET": "cs", "TIKTOK_REFRESH_TOKEN": "r1"}
            old = {k: os.environ.get(k) for k in keys}
            orig = (pub.tiktok_access_token, pub.tiktok_posts)
            os.environ.update(keys)
            pub.tiktok_access_token = lambda rq, k, s, r, env, *a: "acc"
            pub.tiktok_posts = lambda rq, tok, real=orig[1]: real(FakeTikTok(), tok)
            try:
                lavide.cmd_metrics_free(cfg)
            finally:
                pub.tiktok_access_token, pub.tiktok_posts = orig
                for k, v in old.items():
                    if v is None:
                        os.environ.pop(k, None)
                    else:
                        os.environ[k] = v
            with open(t / "strategy" / "metriky.csv", encoding="utf-8") as fh:
                got = {r["metrika"]: r["hodnota"] for r in csv.DictReader(fh)}
            # views z API (1234) prebije ručné 999, saves ostanú z ručného súboru
            self.assertEqual(got, {"views": "1234", "likes": "85", "comments": "4", "shares": "12", "saves": "30.0"})
            r = lavide.read_log(cfg)[0]
            self.assertEqual((r["stav"], r["postiz_post_id"]), ("publikovane", "7300000000000000002"))


    def test_metrics_from_all_tiktok_accounts(self):
        with tempfile.TemporaryDirectory() as t:
            t = Path(t)
            cfg = {"_dir": t, "paths": {"log_csv": "strategy/videa-log.csv", "metrics_csv": "strategy/metriky.csv"},
                   "publish": {"mode": "manual", "platforms": ["tiktok"],
                               "buffer": {"ucty": [{"nazov": "tt-noc", "siet": "tiktok"}, {"nazov": "tt-hudba", "siet": "tiktok"}]}}}
            (t / "strategy").mkdir()
            lavide.write_log(cfg, [
                {"video_id": "v1", "platforma": "tiktok", "datum": "2026-01-10T22:30:00+01:00", "popis": "nočný vlak domov #lavide", "stav": "rucne"},
                {"video_id": "v2", "platforma": "tiktok", "datum": "2026-01-11T12:30:00+01:00", "popis": "skúška v pivnici, bicie #lavide", "stav": "rucne"}])
            T = dt.timezone(dt.timedelta(hours=1))
            per = {"r-noc": [{"id": "a1", "time": dt.datetime(2026, 1, 10, 22, 31, tzinfo=T), "text": "nočný vlak domov #lavide",
                              "url": "u1", "metrics": {"views": 100}}],
                   "r-hudba": [{"id": "b1", "time": dt.datetime(2026, 1, 11, 12, 31, tzinfo=T), "text": "skúška v pivnici, bicie #lavide",
                                "url": "u2", "metrics": {"views": 200}}]}
            keys = {"TIKTOK_CLIENT_KEY": "ck", "TIKTOK_CLIENT_SECRET": "cs",
                    "TIKTOK_REFRESH_TOKEN_TT_NOC": "r-noc", "TIKTOK_REFRESH_TOKEN_TT_HUDBA": "r-hudba"}
            old = {k: os.environ.get(k) for k in [*keys, "TIKTOK_REFRESH_TOKEN"]}
            orig = (pub.tiktok_access_token, pub.tiktok_posts)
            os.environ.pop("TIKTOK_REFRESH_TOKEN", None)
            os.environ.update(keys)
            pub.tiktok_access_token = lambda rq, k, s, r, env, *a: r
            pub.tiktok_posts = lambda rq, tok, *a, **kw: per[tok]
            try:
                lavide.cmd_metrics_free(cfg)
            finally:
                pub.tiktok_access_token, pub.tiktok_posts = orig
                for k, v in old.items():
                    if v is None:
                        os.environ.pop(k, None)
                    else:
                        os.environ[k] = v
            with open(t / "strategy" / "metriky.csv", encoding="utf-8") as fh:
                got = {(r["video_id"], r["metrika"]): r["hodnota"] for r in csv.DictReader(fh)}
            self.assertEqual(got, {("v1", "views"): "100", ("v2", "views"): "200"})

if __name__ == "__main__":
    unittest.main()
