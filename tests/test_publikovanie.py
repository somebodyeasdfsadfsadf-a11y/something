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
            old = {k: os.environ.pop(k, None) for k in ("YOUTUBE_API_KEY", "IG_ACCESS_TOKEN", "YOUTUBE_CHANNEL_ID")}
            try:
                lavide.cmd_metrics_free(cfg)
            finally:
                for k, val in old.items():
                    if val is not None:
                        os.environ[k] = val
            man = pub.read_manual(t / "strategy" / "metriky-rucne.csv")
            self.assertEqual({r["platforma"] for r in man}, {"tiktok", "youtube"})


if __name__ == "__main__":
    unittest.main()
