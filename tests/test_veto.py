import datetime as dt
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))
import buffer_fronta  # noqa: E402
import lavide  # noqa: E402
import publikovanie as pub  # noqa: E402

TZ = ZoneInfo("Europe/Bratislava")


class FakeRq:
    def __init__(self, fail=False):
        self.deleted, self.fail = [], fail

    def post(self, url, json=None, headers=None, timeout=None):
        pid = json["variables"]["i"]["id"]
        self.deleted.append(pid)
        body = {"data": {"deletePost": {"message": "nie"} if self.fail else {"id": pid}}}

        class R:
            status_code = 200
            text = ""

            def json(self_inner):
                return body

            def raise_for_status(self_inner):
                pass
        return R()


class VetoTest(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp())

    def video(self, vid, hours_old):
        f = self.d / f"{vid}.mp4"
        f.write_bytes(b"x")
        t = time.time() - hours_old * 3600
        os.utime(f, (t, t))
        return {"video_id": vid, "file": str(f)}

    def test_auto_mode_window(self):
        cfg = {"publish": {"schvalovanie": "auto", "veto_okno_h": 20}}
        vs = [self.video("stare", 21), self.video("nove", 2), self.video("ano", 1), self.video("nie", 30)]
        out, waiting = lavide.publishable(cfg, vs, {"ano": 1, "nie": 0}, True)
        self.assertEqual({v["video_id"] for v in out}, {"stare", "ano"})
        self.assertEqual(waiting, 1)

    def test_default_is_ano_and_auto_mode(self):
        vs = [self.video("stare", 21), self.video("ano", 1)]
        self.assertEqual(lavide.approval_mode({})[0], "ano")  # bez hlasu ÁNO nikdy von
        out, _ = lavide.publishable({"publish": {"schvalovanie": "ano"}}, vs, {"ano": 1}, True)
        self.assertEqual([v["video_id"] for v in out], ["ano"])

    def folder_with(self, vid, when, post_id="p1"):
        day = self.d / "pub" / f"{when:%Y-%m-%d}"
        day.mkdir(parents=True, exist_ok=True)
        kluc = f"{when:%Y-%m-%d}/{when:%H%M}_{vid}.mp4"
        (day / f"{when:%H%M}_{vid}.mp4").write_bytes(b"x")
        (day / f"{when:%H%M}_{vid}.txt").write_text("popis", encoding="utf-8")
        rec = pub.bf_record(self.d / "pub")
        rec[kluc] = {"asset_id": "a", "kanaly": {"tt-noc": {"siet": "tiktok", "post_id": post_id, "due": when.isoformat()}}}
        pub.bf_save(self.d / "pub", rec)
        return kluc

    def test_cancel_removes_from_buffer_and_folder(self):
        when = dt.datetime.now(TZ).replace(second=0, microsecond=0) + dt.timedelta(days=1)
        k = self.folder_with("zle", when)
        self.folder_with("dobre", when + dt.timedelta(hours=1), "p2")
        rq = FakeRq()
        gone, errs = pub.zrus_videa(self.d / "pub", {"zle"}, TZ, rq, "kluc")
        self.assertEqual((gone, errs, rq.deleted), ({"zle"}, [], ["p1"]))
        self.assertNotIn(k, pub.bf_record(self.d / "pub"))
        self.assertEqual(len(list((self.d / "pub").rglob("*.mp4"))), 1)

    def test_cancel_keeps_video_when_buffer_fails(self):
        when = dt.datetime.now(TZ).replace(second=0, microsecond=0) + dt.timedelta(days=1)
        self.folder_with("zle", when)
        gone, errs = pub.zrus_videa(self.d / "pub", {"zle"}, TZ, FakeRq(fail=True), "kluc")
        self.assertEqual(gone, set())
        self.assertEqual(len(errs), 1)
        self.assertEqual(len(list((self.d / "pub").rglob("*.mp4"))), 1)  # skúsi sa znova pri ďalšom behu

    def test_unsafe_caption_fixed_in_queue(self):
        when = dt.datetime.now(TZ).replace(second=0, microsecond=0) + dt.timedelta(days=1)
        k = self.folder_with("spaky-X-1", when)
        txt = (self.d / "pub" / k).with_suffix(".txt")
        txt.write_text("=== TIKTOK (popis) ===\ntento refrén sme písali v noci\n", encoding="utf-8")
        rq = FakeRq()
        import bezpecnost
        orig = bezpecnost.LOG
        bezpecnost.LOG = self.d / "b.csv"
        try:
            n = buffer_fronta.fix_unsafe_captions(self.d / "pub", TZ, rq, "kluc", log=lambda *_: None)
        finally:
            bezpecnost.LOG = orig
        self.assertEqual((n, rq.deleted), (1, ["p1"]))
        self.assertTrue(bezpecnost.ok(txt.read_text(encoding="utf-8")))
        self.assertTrue((self.d / "pub" / k).exists())  # video ostáva, bf_fill ho naplánuje znova
        self.assertEqual(pub.bf_record(self.d / "pub")[k]["kanaly"], {})

    def test_suppressed_account_paused(self):
        ucty = [{"nazov": "tt-noc"}, {"nazov": "tt-hudba"}]
        keep, stop = buffer_fronta.paused_accounts(ucty, log=lambda *_: None,
                                                   stavy={"tt-noc": {"stav": "potlacenie"}, "tt-hudba": {"stav": "podozrenie"}})
        self.assertEqual(([u["nazov"] for u in keep], stop), (["tt-hudba"], ["tt-noc"]))

    def test_video_without_matching_niche_goes_nowhere(self):
        acc = [{"nazov": "noc", "siet": "tiktok", "niky": ["piatok_vecer"], "styly": []},
               {"nazov": "hudba", "siet": "tiktok", "niky": ["muzikanti"], "styly": []}]
        self.assertIsNone(pub.pick_account(acc, "tiktok", {"nika": ""}, {"noc": 5, "hudba": 0}))
        self.assertIsNone(pub.pick_account(acc, "tiktok", {"nika": "neznama"}, {}))
        self.assertEqual(pub.pick_account(acc, "tiktok", {"nika": "muzikanti"}, {"noc": 0, "hudba": 9})["nazov"], "hudba")

    def test_misplaced_queue_item_removed(self):
        when = dt.datetime.now(TZ).replace(second=0, microsecond=0) + dt.timedelta(days=1)
        k = self.folder_with("v-wrong", when, "p9")  # záznam je na tt-noc
        ucty = [{"nazov": "tt-noc", "niky": ["piatok_vecer"]}, {"nazov": "tt-vnutro", "niky": ["introvert"]}]
        rq = FakeRq()
        n = buffer_fronta.vrat_na_spravny_ucet(self.d / "pub", TZ, rq, "k", ucty, {"v-wrong": {"nika": "introvert"}}, log=lambda *_: None)
        self.assertEqual((n, rq.deleted), (1, ["p9"]))
        self.assertEqual(pub.bf_record(self.d / "pub")[k]["kanaly"], {})

    def test_rejected_history(self):
        out = self.d / "output" / "s"
        out.mkdir(parents=True)
        (out / "variants.json").write_text(json.dumps([{"video_id": "v1", "clip": "a.mp4", "hook_id": "H", "overlay": "zlý text"},
                                                       {"video_id": "v2", "clip": "b.mp4", "hook_id": "H", "overlay": "ok"}]), encoding="utf-8")
        (out / "schvalenie.json").write_text(json.dumps({"hlasy": {"v1": 0, "v2": 1}}), encoding="utf-8")
        cfg = {"paths": {"output": str(self.d / "output")}, "_dir": self.d}
        orig = lavide.p
        lavide.p = lambda c, k: Path(c["paths"][k])
        try:
            self.assertEqual(lavide.rejected_history(cfg, "s"), ({"a.mp4"}, {("H", "zlý text")}))
        finally:
            lavide.p = orig


if __name__ == "__main__":
    unittest.main()


class BalanceTest(unittest.TestCase):
    ACC = [{"nazov": "noc", "siet": "tiktok", "niky": ["piatok_vecer"], "styly": []},
           {"nazov": "vnutro", "siet": "tiktok", "niky": ["introvert"], "styly": []},
           {"nazov": "hudba", "siet": "tiktok", "niky": ["muzikanti"], "styly": []}]

    def test_overloaded_home_account_overflows_to_least_loaded(self):
        meta = {"nika": "introvert"}
        self.assertEqual(pub.pick_account(self.ACC, "tiktok", meta, {"vnutro": 5, "noc": 3, "hudba": 2}, "v", 0.0, 2)["nazov"], "hudba")
        self.assertEqual(pub.pick_account(self.ACC, "tiktok", meta, {"vnutro": 3, "noc": 3, "hudba": 2}, "v", 0.0, 2)["nazov"], "vnutro")
        self.assertEqual(pub.pick_account(self.ACC, "tiktok", meta, {"vnutro": 9, "hudba": 0}, "v", 0.0, 0)["nazov"], "vnutro")

    def test_free_overloaded_account(self):
        d = Path(tempfile.mkdtemp())
        when = dt.datetime.now(TZ).replace(second=0, microsecond=0) + dt.timedelta(days=1)
        rec, day = {}, d / f"{when:%Y-%m-%d}"
        day.mkdir()
        for i in range(6):
            t = when + dt.timedelta(minutes=i)
            (day / f"{t:%H%M}_v{i}.mp4").write_bytes(b"x")
            rec[f"{t:%Y-%m-%d}/{t:%H%M}_v{i}.mp4"] = {"kanaly": {"vnutro": {"siet": "tiktok", "post_id": f"p{i}", "due": t.isoformat()}}}
        pub.bf_save(d, rec)
        rq = FakeRq()
        n = buffer_fronta.uvolni_preplnene(d, TZ, rq, "k", 2, 3, log=lambda *_: None)
        self.assertEqual(n, 4)  # férový podiel 2, ostanú 2
        self.assertEqual(sorted(rq.deleted), ["p2", "p3", "p4", "p5"])
