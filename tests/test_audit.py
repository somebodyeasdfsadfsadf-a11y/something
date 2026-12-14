import datetime as dt
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))
import audit  # noqa: E402
import odkazy  # noqa: E402
import publikovanie as pub  # noqa: E402


class AuditTest(unittest.TestCase):
    def test_config_proposal_keeps_comment(self):
        with tempfile.TemporaryDirectory() as t:
            t = Path(t)
            (t / "c.yaml").write_text("publish:\n  buffer:\n    krizovy_podiel: 0.0   # komentár\n", encoding="utf-8")
            audit.zapis([{"id": "a", "nazov": "x", "typ": "config", "kluc": "krizovy_podiel", "hodnota": "0.2"},
                         {"id": "b", "nazov": "y", "typ": "info"}], t / "n.csv")
            audit.rozhodni("a", True, f=t / "n.csv", config=t / "c.yaml")
            audit.rozhodni("b", False, f=t / "n.csv", config=t / "c.yaml")
            self.assertIn("krizovy_podiel: 0.2   # komentár", (t / "c.yaml").read_text(encoding="utf-8"))
            st = {r["id"]: r["stav"] for r in audit.citaj(t / "n.csv")}
            self.assertEqual(st, {"a": "prijate", "b": "zamietnute"})

    def test_badge_new_audit(self):
        with tempfile.TemporaryDirectory() as t:
            t = Path(t)
            (t / "a").mkdir()
            (t / "a" / "2026-12-14.md").write_text("x", encoding="utf-8")
            s = audit.stav(f=t / "n.csv", d=t / "a", videne=t / "v")
            self.assertEqual(s["odznak"], 1)
            audit.videl("2026-12-14", t / "v")
            self.assertEqual(audit.stav(f=t / "n.csv", d=t / "a", videne=t / "v")["odznak"], 0)

    def test_bad_key_rejected(self):
        with self.assertRaises(ValueError):
            audit.nastav_kluc("a: 1\n", "neexistuje", "2")


class CrossAccountTest(unittest.TestCase):
    ACC = [{"nazov": "noc", "siet": "tiktok", "niky": ["piatok_vecer"], "styly": []},
           {"nazov": "vnutro", "siet": "tiktok", "niky": ["introvert"], "styly": []}]

    def test_share_goes_elsewhere(self):
        picks = [pub.pick_account(self.ACC, "tiktok", {"nika": "introvert"}, {}, f"v{i}", 0.2)["nazov"] for i in range(1000)]
        share = picks.count("noc") / len(picks)
        self.assertTrue(0.15 < share < 0.25, share)
        self.assertEqual(picks, [pub.pick_account(self.ACC, "tiktok", {"nika": "introvert"}, {}, f"v{i}", 0.2)["nazov"]
                                 for i in range(1000)])  # deterministické

    def test_off_by_default(self):
        self.assertEqual({pub.pick_account(self.ACC, "tiktok", {"nika": "introvert"}, {}, f"v{i}")["nazov"] for i in range(200)},
                         {"vnutro"})


class OdkazyTest(unittest.TestCase):
    def test_parse_and_report(self):
        cfg = {"odkazy": {"smart_link": "https://ffm.to/x"},
               "publish": {"buffer": {"ucty": [{"nazov": "tt-noc", "siet": "tiktok"}, {"nazov": "tt-hudba", "siet": "tiktok"}]}}}
        self.assertEqual(odkazy.odkazy(cfg)["tt-noc"], "https://ffm.to/x?utm_source=tiktok&utm_medium=bio&utm_campaign=tt-noc")
        self.assertEqual(odkazy.rozober("tt-noc 12, tt-hudba: 3", odkazy.ucty(cfg)), {"tt-noc": 12, "tt-hudba": 3})
        with tempfile.TemporaryDirectory() as t:
            t = Path(t)
            d = dt.date(2026, 12, 21)
            self.assertTrue(odkazy.treba_kliky(cfg, d, t / "k.csv"))
            odkazy.zapis({"tt-noc": 12, "tt-hudba": 3}, d, t / "k.csv")
            self.assertFalse(odkazy.treba_kliky(cfg, d, t / "k.csv"))
            log = [{"video_id": "a", "platforma": "tiktok"}]
            met = [{"video_id": "a", "metrika": "views", "hodnota": "1000", "stiahnute": "2026-12-16"}]
            txt = odkazy.prehlad(met, log, t / "k.csv", t / "p.md")
            self.assertIn("| 2026-W51 | spolu | 15 | 15.0 |", txt)


class PitchAskTest(unittest.TestCase):
    def test_window(self):
        import gui
        cfg = {"dalsie_vydanie": "2027-01-29", "odkazy": {"smart_link": "https://x.y", "bio_hotovo": True}}
        ids = lambda d: {a["id"] for a in gui.audit_asks(cfg, d)}  # noqa: E731
        self.assertNotIn("_pitch", ids(dt.date(2026, 12, 20)))
        self.assertIn("_pitch", ids(dt.date(2027, 1, 10)))
        self.assertNotIn("_pitch", ids(dt.date(2027, 1, 10)) if False else {a["id"] for a in gui.audit_asks(
            cfg | {"pitch_poslany": "2027-01-29"}, dt.date(2027, 1, 10))})


if __name__ == "__main__":
    unittest.main()
