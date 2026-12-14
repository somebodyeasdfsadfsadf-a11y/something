import random
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import zabery  # noqa: E402


def clip(con, cid, q, hlas, tagy="", zdroj="internet"):
    con.execute("INSERT INTO klipy(id, subor, zdroj, hladanie, tagy, hlas, poskytovatel) VALUES(?,?,?,?,?,?,?)",
                (cid, f"{cid}.mp4", zdroj, q, tagy, hlas, "pixabay"))


def metrics(vid, views, shares):
    return [{"stiahnute": "2026-12-14", "video_id": vid, "platforma": "tiktok", "metrika": "views", "hodnota": str(views)},
            {"stiahnute": "2026-12-14", "video_id": vid, "platforma": "tiktok", "metrika": "shares", "hodnota": str(shares)}]


class ClipModelTest(unittest.TestCase):
    def setUp(self):
        self.con = zabery.connect(Path(tempfile.mkdtemp()) / "k.sqlite")

    def test_vote_log_keeps_tags(self):
        clip(self.con, "c1", "rainy window night", None, "rain,window")
        zabery.vote(self.con, "c1", 1)
        r = self.con.execute("SELECT hlas, hladanie, tagy FROM hlasy_log").fetchone()
        self.assertEqual((r["hlas"], r["hladanie"], r["tagy"]), (1, "rainy window night", "rain,window"))

    def test_perf_labels_from_tiktok(self):
        for i, (v, s) in enumerate([(1000, 20), (1000, 1), (1000, 0), (1000, 15)]):
            self.con.execute("INSERT INTO pouzitia VALUES(?,?,?,?)", (f"k{i}", f"v{i}", "", ""))
        m = sum((metrics(f"v{i}", v, s) for i, (v, s) in enumerate([(1000, 20), (1000, 1), (1000, 0), (1000, 15)])), [])
        perf = zabery.perf_labels(self.con, m)
        self.assertEqual(perf["k0"], (1.0, 1))
        self.assertEqual(perf["k2"], (0.0, 1))

    def test_bad_query_pruned_and_good_preferred(self):
        for i in range(8):
            clip(self.con, f"b{i}", "glossy business", 0)
            clip(self.con, f"g{i}", "rainy window night", 1 if i < 6 else 0)
        qs = zabery.query_score(self.con, perf={})
        self.assertTrue(qs["glossy business"]["zrezane"])
        self.assertFalse(qs["rainy window night"]["zrezane"])
        # úspech na TikToku zachráni hľadanie pred zrezaním
        qs2 = zabery.query_score(self.con, perf={"b0": (1.0, 2)})
        self.assertFalse(qs2["glossy business"]["zrezane"])

    def test_score_blends_tiktok_with_more_data(self):
        for i in range(30):
            clip(self.con, f"r{i}", "rain street", 1 if i % 3 else 0, "rain")
            clip(self.con, f"o{i}", "office desk", 1 if i % 3 == 0 else 0, "office")
        rows = list(self.con.execute("SELECT * FROM klipy"))
        bez = zabery.Skore(self.con, rows, perf={})
        self.assertEqual(bez.a, 0.0)
        perf = {f"o{i}": (1.0, 1) for i in range(30)} | {f"r{i}": (0.0, 1) for i in range(30)}
        s = zabery.Skore(self.con, rows, perf=perf)
        self.assertGreater(s.a, 0.5)
        row = lambda q, t: zabery.candidate_row({"id": "x", "text": t}, q, "")  # noqa: E731
        self.assertGreater(bez.p(row("rain street", "rain")), bez.p(row("office desk", "office")))
        self.assertLess(s.p(row("rain street", "rain")) - s.p(row("office desk", "office")),
                        bez.p(row("rain street", "rain")) - bez.p(row("office desk", "office")))

    def test_choose_queries_skips_pruned(self):
        orig = zabery.NICHE_QUERIES
        zabery.NICHE_QUERIES = {"a": ["glossy business", "rainy window night"]}
        try:
            for i in range(8):
                clip(self.con, f"b{i}", "glossy business", 0)
            got = zabery.choose_queries(self.con, 2, random.Random(1))
        finally:
            zabery.NICHE_QUERIES = orig
        self.assertEqual([q for _, q in got], ["rainy window night"])

    def test_model_stats(self):
        clip(self.con, "c1", "rain", 1)
        zabery.log_download(self.con, "c1", "rain", "pixabay", 5_000_000, 2.0, 0.6, "ok")
        zabery.log_download(self.con, "c2", "rain", "pixabay", 0, 0.0, 0.1, "preskocene")
        st = zabery.model_stats(self.con)
        self.assertEqual((st["stahovanie"]["stiahnute"], st["stahovanie"]["preskocene"], st["stahovanie"]["mb_s"]), (1, 1, 2.5))


if __name__ == "__main__":
    unittest.main()
