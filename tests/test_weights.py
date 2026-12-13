import datetime as dt
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import lavide  # noqa: E402

TODAY = dt.date(2026, 3, 30)


def hooks():
    return [{"lyric_ref": k, "piesen": "Špaky", "vaha": "1.0", "stav": ""} for k in ("A", "B", "C")] + [
        {"lyric_ref": "Z", "piesen": "Špaky", "vaha": "0", "stav": "ručne vypnutý"}]


def make(first_day="2026-03-01"):
    log, met = [], []
    # A: 8 videí, väčšina úspešných; B: 8 videí, žiadne; C: 2 videá priemerné
    spec = {"A": [30] * 7 + [2], "B": [1] * 7 + [2], "C": [5, 5]}
    for h, rates in spec.items():
        for i, r in enumerate(rates):
            vid = f"{h}{i}"
            log.append({"datum": first_day, "video_id": vid, "hook_id": h})
            for lab, val in (("Views", 1000), ("Shares", r * 0.5), ("Saves", r * 0.5)):
                met.append({"stiahnute": "2026-03-29", "video_id": vid, "platforma": "tiktok", "metrika": lab, "hodnota": str(val)})
    return log, met


class WeightsTest(unittest.TestCase):
    def test_warmup_keeps_weights(self):
        log, met = make(first_day="2026-03-25")
        out, notes = lavide.recompute_weights(hooks(), log, met, TODAY)
        self.assertEqual([h["vaha"] for h in out], ["1.0", "1.0", "1.0", "0"])

    def test_good_hook_up_bad_hook_dropped(self):
        log, met = make()
        out, _ = lavide.recompute_weights(hooks(), log, met, TODAY, seed="t")
        w = {h["lyric_ref"]: float(h["vaha"]) for h in out}
        self.assertEqual(w["B"], 0.0)  # 8 videí bez úspechu
        self.assertGreater(w["A"], w["C"])
        self.assertEqual(w["Z"], 0.0)  # ručne vypnutý ostáva 0

    def test_youtube_views_not_counted(self):
        log = [{"datum": "2026-03-01", "video_id": "v1", "hook_id": "A"}]
        met = [{"stiahnute": "2026-03-29", "video_id": "v1", "platforma": p, "metrika": m, "hodnota": v}
               for p, m, v in (("tiktok", "Views", "1000"), ("tiktok", "Shares", "10"),
                               ("youtube", "Views", "9000"), ("youtube", "Favorites", "0"), ("youtube", "Likes", "50"))]
        t = lavide.video_totals(log, met)["v1"]
        self.assertEqual((t["views"], t["shares"]), (1000.0, 10.0))

    def test_no_data(self):
        out, notes = lavide.recompute_weights(hooks(), [], [], TODAY)
        self.assertEqual(float(out[0]["vaha"]), 1.0)


if __name__ == "__main__":
    unittest.main()


class BatchTest(unittest.TestCase):
    def test_batch_ids_and_summary(self):
        import csv, tempfile
        with tempfile.TemporaryDirectory() as t:
            t = Path(t)
            cfg = {"paths": {"log_csv": str(t / "videa-log.csv"), "batches_csv": str(t / "batches.csv")}}
            self.assertEqual(lavide.next_batch_id(cfg, "test"), "T01")
            lavide.register_batch(cfg, "T01", "test", "spaky", 3)
            lavide.register_batch(cfg, "R01", "release", "spaky", 3)
            self.assertEqual(lavide.next_batch_id(cfg, "test"), "T02")
            self.assertEqual(lavide.next_batch_id(cfg, "release"), "R02")
            log, met = make()
            for r in log:
                r["nika"] = "introvert"; r["batch"] = "R01"
            rep = {}
            h, notes = lavide.recompute_weights(hooks(), log, met, TODAY, seed="t", report=rep)
            lavide.write_summary(cfg, h, log, notes, rep)
            md = (t / "tyzden-sumar.md").read_text(encoding="utf-8")
            self.assertIn("| B |", md)
            self.assertIn("R01: 18", md)
