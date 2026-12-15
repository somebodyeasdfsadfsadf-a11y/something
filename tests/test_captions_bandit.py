import csv
import datetime as dt
import random
import shutil
import sys
import tempfile
import unittest
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import captions_bandit as B  # noqa: E402


def write(p, rows):
    with open(p, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader(); w.writerows(rows)


class Bandit(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        s = Path(self.tmp.name)
        for f in (B.TPL, B.STYLY, B.SADY, B.NTAGY, B.HNIKY, B.HOOKS, B.FAZY):
            shutil.copy(f, s / f.name)
        self.old = {k: getattr(B, k) for k in ("CAPS", "HOOKS", "LOG", "METRICS", "TPL", "STYLY", "SADY", "NTAGY", "HNIKY", "FAZY")}
        for k, v in self.old.items():
            setattr(B, k, s / v.name)
        B.ARM_FILES = {"caption_styl": B.STYLY, "tag_set": B.SADY}

    def tearDown(self):
        for k, v in self.old.items():
            setattr(B, k, v)
        B.ARM_FILES = {"caption_styl": B.STYLY, "tag_set": B.SADY}
        self.tmp.cleanup()

    def test_generate_balanced_and_unique(self):
        rows = B.generate("Špaky", 12, seed="t", today=dt.date(2026, 3, 1))
        self.assertEqual(len(rows), 12)
        # štartová množina (strategy/fazy.csv): 2 štýly popisu, 2 sady hashtagov, 3 niky
        self.assertEqual(set(Counter(r["caption_styl"] for r in rows).values()), {6})
        self.assertEqual(set(Counter(r["tag_set"] for r in rows).values()), {6})
        self.assertTrue({r["niche"] for r in rows} <= {"introvert", "rano_po", "situationship", "sk_cz_hudba", "muzikanti"})
        self.assertEqual(len({(r["on_screen_text"], r["caption"]) for r in rows}), 12)
        self.assertNotIn("silvester", {r["niche"] for r in rows})  # mimo sezóny
        for r in rows:
            tags = r["hashtags"].split()
            self.assertTrue(3 <= len(tags) <= 4 and "#lavide" in tags and "#fyp" not in tags)
        B.append(rows)
        more = B.generate("Špaky", 5, seed="u", today=dt.date(2026, 3, 1))
        self.assertTrue({m["hook_id"] for m in more}.isdisjoint({r["hook_id"] for r in rows}))

    def test_weights_warmup_then_winner(self):
        log, met = [], []
        rng = random.Random(1)
        for i in range(24):
            sada = ["N2_SK", "N1_SKCZ", "N2_CZ", "N1_ZANER"][i % 4]
            vid = f"v{i}"
            log.append({"datum": "2026-01-01", "video_id": vid, "caption_styl": "kratke", "tag_set": sada})
            r = 40 if sada == "N2_SK" else 5
            for lab, val in (("Views", 1000), ("Shares", r * rng.uniform(0.8, 1.2)), ("Saves", 1)):
                met.append({"stiahnute": "2026-02-01", "video_id": vid, "platforma": "tiktok", "metrika": lab, "hodnota": val})
        B.recompute(log, met, dt.date(2026, 1, 10), 0.2)
        self.assertEqual({r["vaha"] for r in B.read(B.SADY)}, {"1.0"})  # warm-up
        B.recompute(log, met, dt.date(2026, 2, 1), 0.2)
        w = {r["id"]: float(r["vaha"]) for r in B.read(B.SADY)}
        self.assertGreater(w["N2_SK"], 2.5)
        self.assertGreaterEqual(min(w.values()), 0.2 - 1e-9)  # explore: nikto pod 20 % / 4 * 4
        self.assertAlmostEqual(sum(w.values()), 4, places=1)


if __name__ == "__main__":
    unittest.main()


class AnalyzaDims(unittest.TestCase):
    def test_tag_set_in_report(self):
        import analyza as A
        log = [{"video_id": f"v{i}", "hook_id": "A", "caption_styl": "kratke", "tag_set": "X" if i < 6 else "Y"} for i in range(12)]
        met = [{"stiahnute": "d", "video_id": f"v{i}", "platforma": "tiktok", "metrika": lab, "hodnota": val}
               for i in range(12) for lab, val in (("Views", 1000), ("Shares", 30 if i < 6 else 2), ("Saves", 1))]
        rows, _notes, sig = A.tiktok(log, met)
        self.assertTrue(any(r["parameter"].startswith("sada hashtagov X: zdieľania") and r["n"] == "6 kreatív" and r["interval"] for r in rows))
        self.assertTrue(any(s["dim"] == "sada hashtagov" and s["grp"] == "X" for s in sig))
