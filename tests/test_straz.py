import datetime as dt
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import iarchiv  # noqa: E402
import straz  # noqa: E402

NOW = dt.datetime(2026, 12, 16, 12, 0, 0)


def chyba(i):
    return {"faza": "stahovanie", "nazov": "x", "koniec": f"2026-12-16T0{i}:00:00", "vysledok": "chyba", "sprava": "no such column: zhoda"}


class TestStraz(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp())

    def test_zaseknuty_beh_sa_ukonci(self):
        zab = []
        orig = straz.beh.pid_zije
        straz.beh.pid_zije = lambda p: True
        try:
            (self.d / "1.json").write_text(json.dumps({"pid": 99999, "tep": "2026-12-16T09:00:00", "faza": "stahovanie", "nazov": "S"}))
            r = straz.kontrola(self.d, NOW, ukonci_fn=lambda p: zab.append(p) or True, oprav_fn=lambda: True)
        finally:
            straz.beh.pid_zije = orig
        self.assertEqual(zab, [99999])
        self.assertIn("stahovanie", r["restart"])
        self.assertEqual(r["upozornenia"], [])

    def test_tri_chyby_opravi_schemu_a_potom_upozorni(self):
        (self.d / "posledne.json").write_text(json.dumps([chyba(1), chyba(2), chyba(3)]))
        n = []
        r = straz.kontrola(self.d, NOW, oprav_fn=lambda: n.append(1) or True)
        self.assertEqual(len(n), 1)
        self.assertIn("stahovanie", r["restart"])
        self.assertEqual(r["upozornenia"], [])
        r = straz.kontrola(self.d, NOW, oprav_fn=lambda: n.append(1) or True)   # po oprave dalej padá -> upozornenie
        self.assertEqual(len(n), 1)
        self.assertTrue(r["upozornenia"])
        self.assertTrue((self.d / "straz-denne.txt").exists())

    def test_zdrave_nic_nehlasi(self):
        r = straz.kontrola(self.d, NOW)
        self.assertEqual((r["upozornenia"], r["opravy"], r["restart"]), ([], [], []))


class TestBestFile(unittest.TestCase):
    def f(self, name, h, mb):
        return {"name": name, "width": h * 4 // 3, "height": h, "size": str(mb * 1_000_000)}

    def test_najmensi_nad_720(self):
        fs = [self.f("a.mp4", 480, 50), self.f("b.mp4", 1080, 200), self.f("c.mp4", 720, 90)]
        self.assertEqual(iarchiv.best_file(fs)["name"], "c.mp4")

    def test_bez_720_berie_najvyssie(self):
        fs = [self.f("a.mp4", 480, 50), self.f("b.mp4", 576, 80)]
        self.assertEqual(iarchiv.best_file(fs)["name"], "b.mp4")


if __name__ == "__main__":
    unittest.main()


class TestHladajPriNedostatku(unittest.TestCase):
    def test_malo_klipov_a_nic_nebezi_spusti_hladanie(self):
        import tempfile
        from unittest import mock
        d = Path(tempfile.mkdtemp())
        con = object()
        with mock.patch("zabery.counts", lambda c: {"zostava": 10}):
            self.assertIn("len 10 klipov", straz.treba_hladat(con, d, NOW))
            r = straz.kontrola(d, NOW, con=con)
            self.assertIn("stahovanie", r["restart"])
            self.assertEqual(straz.treba_hladat(con, d, NOW + dt.timedelta(minutes=5)), "")      # pauza 20 min
            self.assertTrue(straz.treba_hladat(con, d, NOW + dt.timedelta(minutes=30)))
        with mock.patch("zabery.counts", lambda c: {"zostava": 80}):
            self.assertEqual(straz.treba_hladat(con, d, NOW + dt.timedelta(hours=2)), "")        # dosť klipov
