import datetime as dt
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import lavide  # noqa: E402


def mk(root: Path, name: str, mt: float) -> Path:
    f = root / name
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_bytes(b"x" * 100)
    import os
    os.utime(f, (mt, mt))
    return f


class Cleanup(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.TemporaryDirectory()
        r = Path(self.t.name)
        (r / "strategy").mkdir()
        self.cfg = {"_dir": r, "paths": {"output": "output", "log_csv": "strategy/videa-log.csv",
                                         "metrics_csv": "strategy/metriky.csv"},
                    "publish": {"folder": "output/na-publikovanie"},
                    "cleanup": {"reserve_gb": 10, "keep_batches": 1, "keep_top": 1}}
        out = r / "output"
        self.f = {n: mk(out, f"s/{n}.mp4", 1000 + i) for i, n in enumerate(
            ["T01_s-a", "T01_s-b", "T01_s-unsent", "T02_s-c"])}
        rec = {f"2026-01-01/0830_s-{x}.mp4": {"asset_id": "A", "kanaly": {"u": {"due": "2026-01-02T08:30:00+00:00"}}}
               for x in "abc"}
        (out / "na-publikovanie").mkdir()
        (out / "na-publikovanie" / ".buffer.json").write_text(json.dumps(rec))
        (out / "s" / "schvalenie.json").write_text(json.dumps({"hlasy": {"s-a": 1}}))

    def tearDown(self):
        self.t.cleanup()

    def test_enough_space_deletes_nothing(self):
        self.assertEqual(lavide.cleanup_output(self.cfg, log=lambda *_: None, free_gb=50), 0)

    def test_low_space_keeps_top_recent_and_unsent(self):
        lavide.cleanup_output(self.cfg, log=lambda *_: None, free_gb=1)
        self.assertTrue(self.f["T01_s-a"].exists())        # top podľa skóre (ÁNO)
        self.assertFalse(self.f["T01_s-b"].exists())       # nahraté, staré, nie top
        self.assertTrue(self.f["T01_s-unsent"].exists())   # nie v Bufferi
        self.assertTrue(self.f["T02_s-c"].exists())        # posledná dávka

    def test_space_check_and_codec(self):
        self.cfg["render"] = {"min_free_gb": 10 ** 6}
        with self.assertRaises(SystemExit):
            lavide.check_free_space(self.cfg)
        args = lavide.video_codec_args({}, False, False)
        self.assertIn("23", args)
        self.assertIn("8M", args)


if __name__ == "__main__":
    unittest.main()
