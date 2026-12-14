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
            log.append({"datum": first_day, "video_id": vid, "hook_id": h, "piesen": "Špaky"})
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

    def test_no_data(self):
        out, notes = lavide.recompute_weights(hooks(), [], [], TODAY)
        self.assertEqual(float(out[0]["vaha"]), 1.0)


if __name__ == "__main__":
    unittest.main()


class TikTokCaptionsTest(unittest.TestCase):
    def test_upload_writes_captions(self):
        import tempfile
        with tempfile.TemporaryDirectory() as t:
            t = Path(t)
            cfg = {"paths": {"log_csv": str(t / "videa-log.csv")},
                   "postiz": {"platforms": {"tiktok": {"content_posting_method": "UPLOAD"}}}}
            log = [{"platforma": "tiktok", "datum": "2027-01-10T21:30:00+01:00", "video_id": "v1", "popis": "ahoj Špaky", "text_na_obrazovke": "x"},
                   {"platforma": "instagram", "datum": "2027-01-10T21:30:00+01:00", "video_id": "v1", "popis": "ig"},
                   {"platforma": "tiktok", "datum": "2026-01-01T12:30:00+01:00", "video_id": "old", "popis": "staré"}]
            lavide.write_tiktok_captions(cfg, log, now=dt.datetime(2027, 1, 9, tzinfo=dt.timezone.utc))
            md = (t / "tiktok-popisy.md").read_text(encoding="utf-8")
            self.assertIn("ahoj Špaky", md)
            self.assertNotIn("staré", md)
            self.assertNotIn("ig", md.split("zverejni.")[1])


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


class ExploreTest(unittest.TestCase):
    def test_explore_floor_and_new_song_equal(self):
        log, met = make()
        hs = hooks() + [{"lyric_ref": "N1", "piesen": "Nová", "vaha": "1.0", "stav": ""},
                        {"lyric_ref": "N2", "piesen": "Nová", "vaha": "1.0", "stav": ""}]
        out, _ = lavide.recompute_weights(hs, log, met, TODAY, seed="t", explore=0.2)
        w = {h["lyric_ref"]: float(h["vaha"]) for h in out}
        self.assertEqual((w["N1"], w["N2"]), (1.0, 1.0))  # nová pieseň bez videí: nededí nič
        live = [w["A"], w["C"]]
        self.assertGreaterEqual(min(live) / sum(live), 0.2 / 2 - 0.01)  # aspoň podiel skúmania
        self.assertAlmostEqual(sum(live), 2.0, delta=0.05)
