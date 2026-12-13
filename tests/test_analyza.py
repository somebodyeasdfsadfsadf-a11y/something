import datetime as dt
import math
import random
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import analyza as A  # noqa: E402


class StatsTest(unittest.TestCase):
    def test_wilson_known(self):
        ph, lo, hi = A.wilson(52, 205)
        self.assertAlmostEqual(ph, 0.2537, places=3)
        self.assertAlmostEqual(lo, 0.1990, places=2)
        self.assertAlmostEqual(hi, 0.3172, places=2)

    def test_two_prop(self):
        z, p = A.two_prop_z(52, 205, 247, 3487)
        self.assertGreater(z, 9)
        self.assertLess(p, 0.001)

    def test_spearman_exact(self):
        rho, p, how = A.spearman_perm([0, 1, 2, 3, 4], [1774, 1657, 492, 939, 203])
        self.assertAlmostEqual(rho, -0.9)
        self.assertAlmostEqual(p, 5 / 120, places=6)  # 0,042 ako v prehľade
        self.assertIn("exaktný", how)

    def test_perm_diff_detects_and_not(self):
        rng = random.Random(0)
        a = [rng.gauss(10, 1) for _ in range(12)]
        b = [rng.gauss(5, 1) for _ in range(12)]
        self.assertLess(A.perm_diff(a, b), 0.01)
        c = [rng.gauss(5, 1) for _ in range(12)]
        self.assertGreater(A.perm_diff(b, c), 0.05)


class EndToEnd(unittest.TestCase):
    def test_full_run_with_planted_effect(self):
        import csv, shutil
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            st = root / "strategy"
            shutil.copytree(A.ROOT / "strategy" / "data", st / "data")
            log, met = [], []
            rng = random.Random(3)
            for i in range(20):
                hook = "A" if i < 10 else "B"
                vid = f"v{i}"
                log.append({"video_id": vid, "hook_id": hook, "piesen": "Špaky", "zdroj_zaberu": "stock", "styl": "x",
                            "nika": "n", "batch": "R01", "datum": "2026-01-01"})
                views = rng.randint(500, 5000)
                share = (30 if hook == "A" else 5) * views / 1000 * rng.uniform(0.8, 1.2)
                for lab, val in (("Views", views), ("Shares", share), ("Saves", share / 2)):
                    met.append({"stiahnute": "2026-02-01", "video_id": vid, "platforma": "tiktok", "metrika": lab, "hodnota": val})
            for name, rows in (("videa-log.csv", log), ("metriky.csv", met)):
                with open(st / name, "w", newline="", encoding="utf-8") as fh:
                    w = csv.DictWriter(fh, fieldnames=list(rows[0]))
                    w.writeheader(); w.writerows(rows)
            A.main(root, dt.date(2026, 2, 2))
            md = (st / "tyzden-analyza.md").read_text(encoding="utf-8")
            self.assertIn("háčik **A**", md)
            self.assertIn("AUTO:START", (st / "model-prehlad.md").read_text(encoding="utf-8"))
            A.main(root, dt.date(2026, 2, 9))  # druhý beh nesmie spadnúť, história rastie
            self.assertTrue((st / "model-historia.csv").exists())


if __name__ == "__main__":
    unittest.main()
