"""Report ku každému videu: strihy s odchýlkou od doby, zábery s dôvodom, vyradené zábery."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import report_videa  # noqa: E402
import zostrih  # noqa: E402


class TestReport(unittest.TestCase):
    def test_analyza_strihov(self):
        per = 60 / 104
        doby = [round(0.1 + i * per, 4) for i in range(25)]
        plan = zostrih.plan_strihov(13.0, 1.4, 2.0, zostrih.Doby(doby, "t", 104, 1.0, index0=0), 12)
        rows = report_videa.analyza_strihov(plan, doby, 0)
        self.assertEqual(len(rows), len(plan) - 1)
        self.assertTrue(all(r["na_dobe"] for r in rows), rows)
        self.assertTrue(all(r["doba_v_takte"] in (1, 3) for r in rows), rows)

    def test_strih_mimo_doby_je_oznaceny(self):
        rows = report_videa.analyza_strihov([1.0, 1.25, 2.0], [0.0, 0.5, 1.0, 1.5, 2.0], None)
        self.assertTrue(rows[0]["na_dobe"])
        self.assertFalse(rows[1]["na_dobe"])
        self.assertAlmostEqual(abs(rows[1]["odchylka_ms"]), 250, delta=20)

    def test_zapis_md_a_json(self):
        v = {"video_id": "SP-01-a", "song": "spaky", "hook_id": "SP-L1", "start": 20.17, "end": 34.6,
             "overlay": "POV: piatok", "caption_row": {"caption": "introvert na párty", "niche": "introvert"},
             "style": {"name": "A"}, "ucet": "nostalgia",
             "report": {"doby": {"zdroj": "BPM + prvá doba (song.yaml)", "bpm": 104, "istota": 1.0, "pocet": 25},
                        "strihy": report_videa.analyza_strihov([1.0, 1.25, 2.0], [0.0, 0.5, 1.0, 1.5, 2.0]),
                        "zabery": [{"id": "lib-1", "subor": "a.mp4", "zdroj": "library", "niky": "introvert",
                                    "dlzka_s": 1.0, "preco": "test"}],
                        "vyradene": [{"id": "lib-2", "dovod": "prelínačka"}]}}
        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / "T01_SP-01-a.mp4"
            md = report_videa.zapis(out, v)
            text = md.read_text(encoding="utf-8")
            for kus in ("SP-L1", "104 BPM", "mimo", "lib-2", "prelínačka", "introvert na párty"):
                self.assertIn(kus, text)
            data = json.loads(out.with_suffix(".report.json").read_text(encoding="utf-8"))
            self.assertEqual(data["report"]["zabery"][0]["id"], "lib-1")

    def test_chyba_nezhodi_render(self):
        self.assertIsNone(report_videa.zapis(Path("/neexistuje/x/y.mp4"), {"video_id": "x"}))


if __name__ == "__main__":
    unittest.main()
