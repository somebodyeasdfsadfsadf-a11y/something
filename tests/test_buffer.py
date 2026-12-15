import datetime as dt
import json
import sys
import tempfile
import unittest
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))
import publikovanie as pub  # noqa: E402

TZ = ZoneInfo("Europe/Bratislava")


class Resp:
    def __init__(self, code, data):
        self.status_code, self._d = code, data
        self.text = json.dumps(data)

    def json(self):
        return self._d


class FakeBuffer:
    """Napodobní Buffer API: organizácia, 3 kanály, nahrávanie, createPost (voliteľne odmietne)."""

    def __init__(self, reject=()):
        self.posts, self.uploads, self.reject = [], 0, set(reject)

    def post(self, url, json=None, data=None, headers=None, timeout=None):
        if url == pub.BF_UPLOAD:
            assert headers["Tus-Resumable"] == "1.0.0" and "organizationId" in headers["Upload-Metadata"]
            data.read()
            self.uploads += 1
            return Resp(201, {"id": f"a{self.uploads}", "status": "ready", "type": "video"})
        q = json["query"]
        if "organizations" in q:
            return Resp(200, {"data": {"account": {"organizations": [{"id": "org1", "name": "LaVide"}]}}})
        if "channels" in q:
            return Resp(200, {"data": {"channels": [
                {"id": "c-tt", "name": "lavide", "service": "tiktok", "isDisconnected": False},
                {"id": "c-ig", "name": "lavide", "service": "instagram", "isDisconnected": False},
                {"id": "c-yt", "name": "LaVide", "service": "youtube", "isDisconnected": False},
                {"id": "c-x", "name": "x", "service": "twitter", "isDisconnected": False}]}})
        if "createPost" in q:
            i = json["variables"]["i"]
            if i["channelId"] in self.reject:
                return Resp(200, {"data": {"createPost": {"message": "limit reached"}}})
            self.posts.append(i)
            return Resp(200, {"data": {"createPost": {"post": {"id": f"p{len(self.posts)}", "dueAt": i["dueAt"]}}}})
        raise AssertionError(q)


def make_folder(root: Path, n: int, start: dt.datetime) -> Path:
    for k in range(n):
        t = start + dt.timedelta(hours=8 * k)
        d = root / f"{t:%Y-%m-%d}"
        d.mkdir(exist_ok=True)
        (d / f"{t:%H%M}_v{k}.mp4").write_bytes(b"x" * 10)
        (d / f"{t:%H%M}_v{k}.txt").write_text(
            f"x\n=== TIKTOK (popis) ===\npopis {k} #lavide\n\n=== INSTAGRAM REELS (popis) ===\nig {k}\n\n"
            f"=== YOUTUBE SHORTS (nadpis) ===\nnadpis {k} #shorts\n\n=== YOUTUBE SHORTS (popis) ===\nyt {k}\n", encoding="utf-8")
    return root


class BufferTest(unittest.TestCase):
    def setUp(self):
        self.now = dt.datetime(2027, 1, 10, 8, 0, tzinfo=TZ)

    def test_fill_respects_limit_and_uploads_once(self):
        with tempfile.TemporaryDirectory() as t:
            f = make_folder(Path(t), 12, self.now + dt.timedelta(hours=4))
            fb = FakeBuffer()
            res = pub.bf_fill(fb, "k", f, ["tiktok", "instagram", "youtube"], TZ, limit=10, now=self.now, log=lambda *_: None)
            self.assertEqual(res["vo_fronte"], {"tiktok": 10, "instagram": 10, "youtube": 10})
            self.assertEqual(fb.uploads, 10)  # jedno nahratie na video, pre všetky siete
            self.assertEqual(len(fb.posts), 30)
            # druhý beh: fronta plná, nič nové
            fb2 = FakeBuffer()
            pub.bf_fill(fb2, "k", f, ["tiktok", "instagram", "youtube"], TZ, limit=10, now=self.now, log=lambda *_: None)
            self.assertEqual(fb2.posts, [])
            # o 2 dni neskôr sa časť zverejnila, doplnia sa zvyšné 2 videá
            fb3 = FakeBuffer()
            later = self.now + dt.timedelta(days=2)
            res3 = pub.bf_fill(fb3, "k", f, ["tiktok", "instagram", "youtube"], TZ, limit=10, now=later, log=lambda *_: None)
            self.assertEqual(sum(res3["odoslane"].values()), 6)
            self.assertEqual(len(pub.bf_done_keys(f)), 36)

    def test_post_inputs_per_platform(self):
        with tempfile.TemporaryDirectory() as t:
            f = make_folder(Path(t), 1, self.now + dt.timedelta(hours=4))
            fb = FakeBuffer()
            pub.bf_fill(fb, "k", f, ["tiktok", "instagram", "youtube"], TZ, now=self.now, log=lambda *_: None)
            by = {p["channelId"]: p for p in fb.posts}
            self.assertEqual(by["c-tt"]["text"], "popis 0 #lavide")
            self.assertEqual(by["c-ig"]["metadata"]["instagram"], {"type": "reel", "shouldShareToFeed": True})
            yt = by["c-yt"]["metadata"]["youtube"]
            self.assertEqual((yt["title"], yt["categoryId"], yt["type"]), ("nadpis 0 #shorts", "10", "short"))
            self.assertEqual(by["c-yt"]["text"], "yt 0")
            self.assertEqual(by["c-tt"]["dueAt"], "2027-01-10T11:00:00Z")
            self.assertTrue(all(p["schedulingType"] == "automatic" and p["mode"] == "customScheduled" for p in fb.posts))

    def test_rejected_channel_does_not_block_others(self):
        with tempfile.TemporaryDirectory() as t:
            f = make_folder(Path(t), 3, self.now + dt.timedelta(hours=4))
            fb = FakeBuffer(reject={"c-tt"})
            res = pub.bf_fill(fb, "k", f, ["tiktok", "instagram", "youtube"], TZ, now=self.now, log=lambda *_: None)
            self.assertEqual(res["odoslane"], {"tiktok": 0, "instagram": 3, "youtube": 3})
            self.assertNotIn("tiktok", {pl for _, pl in pub.bf_done_keys(f)})

    def test_skips_past_and_too_soon(self):
        with tempfile.TemporaryDirectory() as t:
            f = make_folder(Path(t), 1, self.now + dt.timedelta(minutes=5))
            fb = FakeBuffer()
            pub.bf_fill(fb, "k", f, ["instagram"], TZ, now=self.now, log=lambda *_: None)
            self.assertEqual(fb.posts, [])

    def test_plan_skips_buffered(self):
        with tempfile.TemporaryDirectory() as t:
            when = dt.datetime(2027, 1, 10, 21, 30, tzinfo=TZ)
            rows = [{"datum": when.isoformat(), "platforma": pl, "video_id": "v1", "stav": "rucne", "text_na_obrazovke": "x"}
                    for pl in ("tiktok", "instagram")]
            plan = Path(t) / "PLAN.md"
            n = pub.write_plan(plan, rows, now=self.now, skip={("2027-01-10/2130_v1.mp4", "tiktok")})
            self.assertEqual(n, 1)
            self.assertIn("instagram", plan.read_text(encoding="utf-8"))
            self.assertEqual(pub.write_plan(plan, rows, now=self.now, skip={("2027-01-10/2130_v1.mp4", "tiktok"),
                                                                            ("2027-01-10/2130_v1.mp4", "instagram")}), 0)

    def test_missing_channel_reported(self):
        with tempfile.TemporaryDirectory() as t:
            f = make_folder(Path(t), 1, self.now + dt.timedelta(hours=4))
            fb = FakeBuffer()
            fb_channels = pub.bf_channels
            try:
                pub.bf_channels = lambda rq, k, o: [{"id": "c-ig", "name": "lavide", "service": "instagram"}]
                res = pub.bf_fill(fb, "k", f, ["tiktok", "instagram"], TZ, now=self.now, log=lambda *_: None)
            finally:
                pub.bf_channels = fb_channels
            self.assertEqual(res["chyba_kanal"], ["tiktok"])
            self.assertEqual(len(fb.posts), 1)


class AccountsTest(unittest.TestCase):
    UCTY = [{"nazov": "tt-noc", "siet": "tiktok", "kanal": "lavide.noc", "niky": ["noc", "mesto"]},
            {"nazov": "tt-laska", "siet": "tiktok", "kanal": "lavide.laska", "niky": ["laska"]},
            {"nazov": "tt-zvysok", "siet": "tiktok", "kanal": "lavide"},
            {"nazov": "ig", "siet": "instagram"}]

    def test_pick_by_niche_else_catch_all(self):
        acc = pub.bf_accounts(self.UCTY, [])
        self.assertEqual(pub.pick_account(acc, "tiktok", {"nika": "noc"}, {})["nazov"], "tt-noc")
        self.assertEqual(pub.pick_account(acc, "tiktok", {"nika": "laska"}, {})["nazov"], "tt-laska")
        self.assertEqual(pub.pick_account(acc, "tiktok", {"nika": "skola"}, {})["nazov"], "tt-zvysok")
        self.assertIsNone(pub.pick_account(acc, "youtube", {"nika": "noc"}, {}))

    def test_balance_when_several_fit(self):
        acc = pub.bf_accounts([{"nazov": "a", "siet": "tiktok"}, {"nazov": "b", "siet": "tiktok"}], [])
        self.assertEqual(pub.pick_account(acc, "tiktok", {}, {"a": 3, "b": 1})["nazov"], "b")

    def test_bad_config(self):
        with self.assertRaises(RuntimeError):
            pub.bf_accounts([{"siet": "facebook"}], [])
        with self.assertRaises(RuntimeError):
            pub.bf_accounts([{"nazov": "x", "siet": "tiktok"}, {"nazov": "x", "siet": "instagram"}], [])

    def test_each_video_once_per_network(self):
        chans = [{"id": "t1", "name": "lavide.noc", "service": "tiktok"}, {"id": "t2", "name": "lavide.laska", "service": "tiktok"},
                 {"id": "t3", "name": "lavide", "service": "tiktok"}, {"id": "i1", "name": "lavide", "service": "instagram"}]
        now = dt.datetime(2027, 1, 10, 8, 0, tzinfo=TZ)
        with tempfile.TemporaryDirectory() as t:
            f = make_folder(Path(t), 6, now + dt.timedelta(hours=4))
            meta = {f"v{k}": {"nika": ["noc", "laska", "skola"][k % 3]} for k in range(6)}
            fb = FakeBuffer()
            orig = pub.bf_channels
            try:
                pub.bf_channels = lambda rq, k, o: chans
                res = pub.bf_fill(fb, "k", f, [], TZ, now=now, log=lambda *_: None, accounts=self.UCTY, meta=meta)
            finally:
                pub.bf_channels = orig
            self.assertEqual(res["odoslane"], {"tt-noc": 2, "tt-laska": 2, "tt-zvysok": 2, "ig": 6})
            tt = [p for p in fb.posts if p["channelId"].startswith("t")]
            self.assertEqual(len(tt), 6)  # každé video na TikTok len raz
            self.assertEqual(fb.uploads, 6)
            rec = pub.bf_record(f)
            for e in rec.values():
                nets = [x["siet"] for x in e["kanaly"].values()]
                self.assertEqual(sorted(nets), ["instagram", "tiktok"])

    def test_match_channels(self):
        acc = pub.bf_accounts(self.UCTY, [])
        m, miss = pub.bf_match_channels(acc, [{"id": "t1", "name": "LaVide.Noc", "service": "tiktok"},
                                               {"id": "i1", "name": "x", "service": "instagram"}])
        self.assertEqual(m, {"tt-noc": "t1", "ig": "i1"})
        self.assertEqual(miss, ["tt-laska", "tt-zvysok"])


class GuiBufferTest(unittest.TestCase):
    def test_status_counts_future(self):
        import gui
        now = dt.datetime(2027, 1, 10, 8, 0, tzinfo=TZ)
        rec = {"a": {"kanaly": {"tiktok": {"due": "2027-01-11T21:30:00+01:00", "odoslane": "2027-01-10T07:00"},
                                "youtube": {"due": "2027-01-09T21:30:00+01:00", "odoslane": "2027-01-08T07:00"}}}}
        cfg = {"publish": {"buffer": {"enabled": True, "platforms": ["tiktok", "youtube"]}}, "_dir": ROOT}
        st = gui.buffer_status(cfg, rec, now)
        self.assertEqual(st["fronta"], {"tiktok": 1, "youtube": 0})
        self.assertEqual(st["posledne"], "2027-01-10 07:00")


class SetupTest(unittest.TestCase):
    def test_pexels_optional_not_pending(self):
        import gui
        import os
        cfg = {"publish": {"buffer": {"enabled": False}}, "_dir": ROOT}
        old = {k: os.environ.pop(k, None) for k in ("PEXELS_API_KEY", "PIXABAY_API_KEY")}
        try:
            os.environ["PIXABAY_API_KEY"] = "x"
            st = gui.setup_status(cfg)
            self.assertNotIn("pexels", st["zostava"])
            self.assertNotIn("pixabay", st["zostava"])
        finally:
            os.environ.pop("PIXABAY_API_KEY", None)
            for k, v in old.items():
                if v is not None:
                    os.environ[k] = v

    def test_archives_step_runs_without_keys(self):
        import zabery
        seen = []
        self.assertEqual(zabery.cmd_archivy(5, run=lambda cmd, cwd: seen.append(cmd) or 0), 0)
        self.assertIn("archive_fetch.py", seen[0][1])
        self.assertEqual(seen[0][2:4], ["run", "--target"])

    def test_tiktok_env_keys(self):
        self.assertEqual(pub.tiktok_env_key(""), "TIKTOK_REFRESH_TOKEN")
        self.assertEqual(pub.tiktok_env_key("tt-noc"), "TIKTOK_REFRESH_TOKEN_TT_NOC")
        env = {"TIKTOK_REFRESH_TOKEN_TT_NOC": "a", "TIKTOK_REFRESH_TOKEN_TT_HUDBA": "b", "TIKTOK_REFRESH_TOKEN": "a"}
        self.assertEqual(pub.tiktok_accounts(env, ["tt-noc", "tt-vnutro", "tt-hudba"]),
                         [("tt-noc", "TIKTOK_REFRESH_TOKEN_TT_NOC", "a"), ("tt-hudba", "TIKTOK_REFRESH_TOKEN_TT_HUDBA", "b")])
        self.assertEqual(pub.tiktok_accounts({"TIKTOK_REFRESH_TOKEN": "x"}, []), [("tiktok", "TIKTOK_REFRESH_TOKEN", "x")])

    def test_fill_channels_in_config(self):
        import gui
        txt = ('publish:\n  buffer:\n    ucty:\n      - nazov: tt-noc\n        siet: tiktok\n        kanal: ""   # x\n'
               '      - nazov: tt-vnutro\n        siet: tiktok\n        kanal: "lavide.vnutro"\n'
               '      - nazov: tt-hudba\n        siet: tiktok\n        kanal: ""\n      - nazov: ig\n        siet: instagram\n        kanal: ""\n')
        chans = [{"id": "1", "name": "lavide.vnutro", "service": "tiktok"}, {"id": "2", "name": "lavide.noc", "service": "tiktok"},
                 {"id": "3", "name": "lavide.hudba", "service": "tiktok"}]
        out, n = gui.fill_buffer_channels(txt, chans)
        self.assertEqual(n, 2)
        self.assertIn('kanal: "lavide.noc"   # x', out)
        self.assertIn('nazov: tt-hudba\n        siet: tiktok\n        kanal: "lavide.hudba"', out)
        self.assertIn('nazov: ig\n        siet: instagram\n        kanal: ""', out)

    def test_dry_run_writes_nothing(self):
        now = dt.datetime(2027, 1, 10, 8, 0, tzinfo=TZ)
        with tempfile.TemporaryDirectory() as t:
            f = make_folder(Path(t), 3, now + dt.timedelta(hours=4))
            fb = FakeBuffer()
            res = pub.bf_fill(fb, "k", f, ["tiktok"], TZ, now=now, log=lambda *_: None, dry=True)
            self.assertEqual(res["odoslane"], {"tiktok": 3})
            self.assertEqual((fb.uploads, fb.posts), (0, []))
            self.assertFalse((f / pub.BF_ZAZNAM).exists())

    def test_setup_status_lists_accounts(self):
        import gui
        cfg = {"publish": {"buffer": {"enabled": True, "ucty": [{"nazov": "tt-noc", "siet": "tiktok"}, {"nazov": "ig", "siet": "instagram"}]}},
               "_dir": ROOT}
        self.assertEqual(gui.tiktok_account_names(cfg), ["tt-noc"])
        st = gui.setup_status(cfg)
        self.assertEqual([k["id"] for k in st["kroky"]], ["pixabay", "pexels", "buffer", "apify", "tiktok_app", "tiktok_ucty", "zlozka", "skuska"])
        self.assertEqual(st["kroky"][5]["ucty"][0]["ucet"], "tt-noc")


if __name__ == "__main__":
    unittest.main()


class BufferMetricsTest(unittest.TestCase):
    def test_metrics_from_record(self):
        class Fake:
            def post(self, url, json=None, **kw):
                pid = json["variables"]["i"]
                return Resp(200, {"data": {"post": {"id": pid, "metrics": [
                    {"type": "views", "name": "Views", "value": 1200 if pid == "p1" else 50, "unit": "count"},
                    {"type": "reactions", "name": "Likes", "value": 80, "unit": "count"},
                    {"type": "engagementRate", "name": "ER", "value": 4.2, "unit": "percentage"}]}}})
        now = dt.datetime(2027, 1, 20, 8, 0, tzinfo=TZ)
        with tempfile.TemporaryDirectory() as t:
            f = Path(t)
            pub.bf_save(f, {"2027-01-10/2130_v1.mp4": {"kanaly": {"tt-noc": {"siet": "tiktok", "post_id": "p1", "due": "2027-01-10T21:30:00+01:00"}}},
                            "2027-01-25/2130_v2.mp4": {"kanaly": {"tt-hudba": {"siet": "tiktok", "post_id": "p2", "due": "2027-01-25T21:30:00+01:00"}}}})
            got = pub.bf_metrics(Fake(), "k", f, now)
        self.assertEqual(got, [{"video_id": "v1", "platforma": "tiktok", "ucet": "tt-noc", "post_id": "p1",
                                "metrics": {"views": 1200.0, "likes": 80.0}}])

    def test_metrics_free_uses_buffer(self):
        import csv
        import os
        import lavide
        with tempfile.TemporaryDirectory() as t:
            t = Path(t)
            cfg = {"_dir": t, "paths": {"log_csv": "strategy/videa-log.csv", "metrics_csv": "strategy/metriky.csv"},
                   "publish": {"mode": "manual", "platforms": ["tiktok"], "folder": str(t / "out"), "buffer": {"enabled": True}}}
            (t / "strategy").mkdir()
            (t / "out").mkdir()
            lavide.write_log(cfg, [{"video_id": "v1", "platforma": "tiktok", "datum": "2026-01-10T21:30:00+01:00", "popis": "x", "stav": "rucne"}])
            orig = pub.bf_metrics
            old = {k: os.environ.get(k) for k in ("BUFFER_API_KEY", "TIKTOK_CLIENT_KEY", "TIKTOK_CLIENT_SECRET")}
            os.environ["BUFFER_API_KEY"] = "k"
            os.environ.pop("TIKTOK_CLIENT_KEY", None)
            os.environ.pop("TIKTOK_CLIENT_SECRET", None)
            import historia  # bez siete a bez zápisu do skutočného strategy/historia-tiktok.csv
            orig_hist = historia.fetch
            historia.fetch = lambda *a, **k: []
            pub.bf_metrics = lambda rq, key, folder, now: [{"video_id": "v1", "platforma": "tiktok", "ucet": "tt-noc", "post_id": "p1",
                                                          "metrics": {"views": 900.0, "shares": 7.0}}]
            try:
                lavide.cmd_metrics_free(cfg)
            finally:
                pub.bf_metrics = orig
                historia.fetch = orig_hist
                for k, v in old.items():
                    if v is None:
                        os.environ.pop(k, None)
                    else:
                        os.environ[k] = v
            with open(t / "strategy" / "metriky.csv", encoding="utf-8") as fh:
                got = {r["metrika"]: r["hodnota"] for r in csv.DictReader(fh)}
            self.assertEqual(got, {"views": "900.0", "shares": "7.0"})
            self.assertEqual(lavide.read_log(cfg)[0]["stav"], "publikovane")


class FakeErr(FakeBuffer):
    """Príspevky z `chybne` majú stav error; deletePost sa zaznamená."""

    def __init__(self, chybne=()):
        super().__init__()
        self.chybne, self.deleted = set(chybne), []
        self.posts = [{}] * 100  # nové id sa nezhodujú s id z prvého behu

    def post(self, url, json=None, data=None, headers=None, timeout=None):
        if url != pub.BF_UPLOAD:
            q = json["query"]
            if "post(input" in q:
                pid = json["variables"]["i"]
                return Resp(200, {"data": {"post": {"id": pid, "status": "error" if pid in self.chybne else "sent"}}})
            if "deletePost" in q:
                self.deleted.append(json["variables"]["i"]["id"])
                return Resp(200, {"data": {"deletePost": {"id": json["variables"]["i"]["id"]}}})
        return super().post(url, json=json, data=data, headers=headers, timeout=timeout)


class RetryTest(unittest.TestCase):
    def test_failed_post_replanned_once(self):
        now = dt.datetime(2027, 1, 10, 8, 0, tzinfo=TZ)
        with tempfile.TemporaryDirectory() as t:
            f = make_folder(Path(t), 2, now + dt.timedelta(hours=4))
            fb = FakeBuffer()
            pub.bf_fill(fb, "k", f, ["tiktok"], TZ, now=now, log=lambda *_: None)
            first = sorted(pub.bf_record(f))[0]
            bad = pub.bf_record(f)[first]["kanaly"]["tiktok"]["post_id"]
            later = now + dt.timedelta(hours=10)  # po termíne oboch videí
            fe = FakeErr(chybne=[bad])
            r = pub.bf_retry_failed(fe, "k", f, TZ, now=later, log=lambda *_: None)
            self.assertEqual((r["chyba"], r["znova"]), (1, 1))
            self.assertEqual(fe.deleted, [bad])
            x = pub.bf_record(f)[first]["kanaly"]["tiktok"]
            self.assertEqual(x["pokus"], 1)
            self.assertNotEqual(x["post_id"], bad)
            # druhá chyba toho istého príspevku sa už neopakuje
            fe2 = FakeErr(chybne=[x["post_id"]])
            r2 = pub.bf_retry_failed(fe2, "k", f, TZ, now=later + dt.timedelta(hours=2), log=lambda *_: None)
            self.assertEqual((r2["znova"], r2["vzdane"]), (0, 1))
            self.assertEqual(pub.bf_record(f)[first]["kanaly"]["tiktok"]["stav"], "zlyhalo")
