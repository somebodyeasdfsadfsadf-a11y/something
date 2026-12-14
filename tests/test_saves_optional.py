"""Uloženia sú nepovinné: chýbajúce sa nesmú prejaviť ako horší výsledok a nič sa nerozbije."""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))
import analyza  # noqa: E402
import captions_bandit  # noqa: E402
import fazy  # noqa: E402
import lavide  # noqa: E402


def met(vid, plat, **vals):
    return [{"stiahnute": "2027-01-20", "video_id": vid, "platforma": plat, "metrika": k, "hodnota": str(v)}
            for k, v in vals.items()]


# v1 má vyplnené uloženia, v2 nie; zdieľania rovnaké -> nesmú sa líšiť
MIXED = met("v1", "tiktok", views=1000, shares=10, saves=40) + met("v2", "tiktok", views=1000, shares=10)
FULL = met("v1", "tiktok", views=1000, shares=10, saves=40) + met("v2", "tiktok", views=1000, shares=10, saves=0)
NONE = met("v1", "tiktok", views=1000, shares=10, likes=50) + met("v2", "tiktok", views=1000, shares=30, likes=60)


class SavesOptional(unittest.TestCase):
    def test_lavide_totals(self):
        t = lavide.video_totals([], MIXED)
        self.assertEqual(t["v1"]["saves"], 0.0)
        self.assertEqual(t["v1"], t["v2"])
        self.assertEqual(lavide.video_totals([], FULL)["v1"]["saves"], 40.0)

    def test_fazy_rates(self):
        r = fazy.video_rates(MIXED)
        self.assertEqual(r["v1"], r["v2"])
        self.assertEqual(r["v1"], 10.0)
        self.assertEqual(fazy.video_rates(FULL)["v1"], 50.0)
        self.assertEqual(fazy.video_rates(NONE), {"v1": 10.0, "v2": 30.0})

    def test_captions_bandit_rates(self):
        r = captions_bandit.video_rates([], MIXED)
        self.assertEqual(r["v1"], r["v2"])
        self.assertEqual(captions_bandit.video_rates([], FULL)["v1"], 50.0)

    def test_instagram_saves_stay_when_tiktok_missing(self):
        per = {("a", "tiktok"): {"views": 1, "shares": 1}, ("a", "instagram"): {"views": 1, "saves": 2}}
        lavide.consistent_saves(per)
        self.assertEqual(per[("a", "instagram")]["saves"], 2)

    def test_analyza_rows(self):
        log = [{"video_id": "v1", "hook_id": "H1"}, {"video_id": "v2", "hook_id": "H2"}]
        rows = analyza.platform_rows(log, MIXED)
        self.assertEqual(len(rows), 2)
        self.assertTrue(all("saves" not in r for r in rows))

    def test_weights_without_saves(self):
        import datetime as dt
        log, metrics = [], []
        for h, sh in (("A", [15] * 7 + [1]), ("B", [1] * 8)):  # ako test_weights, ale bez uložení
            for i, x in enumerate(sh):
                vid = f"{h}{i}"
                log.append({"datum": "2026-03-01", "video_id": vid, "hook_id": h, "piesen": "Špaky"})
                metrics += met(vid, "tiktok", views=1000, shares=x, likes=50, comments=3)
        hooks = [{"lyric_ref": k, "piesen": "Špaky", "vaha": "1.0", "stav": ""} for k in ("A", "B")]
        new, notes = lavide.recompute_weights(hooks, log, metrics, dt.date(2026, 3, 30), seed="t")
        w = {h["lyric_ref"]: float(h["vaha"]) for h in new}
        self.assertGreater(w["A"], w["B"])
        self.assertEqual(w["B"], 0.0)


if __name__ == "__main__":
    unittest.main()
