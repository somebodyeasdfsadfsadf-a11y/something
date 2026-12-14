import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import rozlozenie  # noqa: E402

CFG = {"render": {"font": "Inter"}}
V = {"start": 0.0, "end": 12.0, "video_id": "spaky-SP-L1-abc123",
     "caption_row": {"slot": "weekday_late", "niche": "piatok_vecer"}}


class TestRozlozenie(unittest.TestCase):
    def test_bez_layoutu_vrati_none(self):
        self.assertIsNone(rozlozenie.build({}, V, "a|b", CFG, {"name": "veta-vers"}))

    def test_dennik_bez_casu_a_bez_versa(self):
        ass = rozlozenie.build({}, V, "Plán na piatok: len na jedno|veď rád milujem všetkých", CFG,
                               {"name": "A-dennik", "layout": "dennik"})
        self.assertNotIn("Stamp,,0,0,0", ass)
        self.assertIn("plán na piatok", ass)
        self.assertNotIn("milujem", ass)

    def test_dennik_cas_volitelny(self):
        ass = rozlozenie.dennik("veta", "piatok, 23:48", 10, "Inter", {"stamp": True})
        self.assertIn("Stamp,,0,0,0,,piatok, 23:48", ass)

    def test_dennik_formy(self):
        pov = {**V, "caption_row": {"format": "pov"}}
        cit = {**V, "caption_row": {"format": "lyric_overlay"}}
        ov = "kamoš si myslí, že som duša party|mám nárok na vrátenie / tejto noci?"
        st = {"name": "A-dennik", "layout": "dennik"}
        self.assertIn("pov: kamoš", rozlozenie.build({}, pov, ov, CFG, st))
        c = rozlozenie.build({}, cit, ov, CFG, st)
        self.assertIn("„mám nárok na vrátenie", c)
        self.assertNotIn("kamoš", c)

    def test_peciatka_je_stabilna(self):
        self.assertEqual(rozlozenie.stamp_for(V), rozlozenie.stamp_for(dict(V)))
        self.assertEqual(rozlozenie.stamp_for({**V, "caption_row": {"stamp": "nedeľa, 22:10"}}), "nedeľa, 22:10")

    def test_vers_len_vers_riadky_po_sebe(self):
        ass = rozlozenie.build({}, V, "veta hore|mám nárok na vrátenie / tejto noci?", CFG,
                               {"name": "B-vers", "layout": "vers"})
        self.assertNotIn("veta hore", ass)
        ev = [l for l in ass.splitlines() if l.startswith("Dialogue")]
        self.assertEqual(len(ev), 2)
        self.assertLess(ev[0].split(",")[1], ev[1].split(",")[1])

    def test_vers_bez_versa_berie_spievane_riadky(self):
        al = {"lines": ["prvý riadok", "druhý riadok"],
              "words": [{"w": "prvý", "start": 1, "end": 2, "line": 0}, {"w": "druhý", "start": 3, "end": 4, "line": 1}]}
        ass = rozlozenie.build(al, V, "len veta", CFG, {"name": "B-vers", "layout": "vers"})
        self.assertIn("prvý riadok", ass)
        self.assertIn("druhý riadok", ass)


if __name__ == "__main__":
    unittest.main()
