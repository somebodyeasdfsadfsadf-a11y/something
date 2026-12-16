import datetime as dt
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import odhad  # noqa: E402
import stav  # noqa: E402


class TestOdhad(unittest.TestCase):
    def setUp(self):
        odhad._vzorky.clear()
        odhad._videne.clear()

    def test_trvanie_a_rozsah(self):
        self.assertEqual(odhad.trvanie(300), "5 min")
        self.assertEqual(odhad.trvanie(7200), "2 h")
        self.assertEqual(odhad.rozsah(240, 600), "4 min – 10 min")
        self.assertEqual(odhad.rozsah(300, 300), "5 min")

    def test_eta_z_vzoriek(self):
        v = [(0, 0), (60, 6), (120, 12)]           # 6 krokov za minútu
        e = odhad.eta_rozsah(60, odhad.rychlosti(v))
        self.assertIsNotNone(e)
        lo, hi = e
        self.assertLess(lo, 600)                   # stred 10 min
        self.assertGreater(hi, 600)
        self.assertAlmostEqual(hi / lo, 1.2 / 0.8, places=2)   # minimálny rozsah ±20 %

    def test_rozne_zdroje_dajú_sirsi_rozsah(self):
        v = [(0, 0), (240, 4), (300, 14)]          # od začiatku 2,8/min, posledné okno rýchlejšie
        r = odhad.rychlosti(v, hist=0.05)
        self.assertEqual(len(r), 3)
        lo, hi = odhad.eta_rozsah(10, r)
        self.assertLess(lo, hi)

    def test_bez_dat_nic(self):
        self.assertIsNone(odhad.eta_rozsah(10, []))
        self.assertIsNone(odhad.eta_rozsah(0, [1.0]))
        self.assertEqual(odhad.rychlosti([(0, 0), (5, 3)]), [])   # príliš krátke meranie

    def test_zaznamenaj_reset_pri_poklese(self):
        k = ("x",)
        odhad.zaznamenaj(k, 0, 5)
        odhad.zaznamenaj(k, 30, 8)
        v = odhad.zaznamenaj(k, 40, 1)
        self.assertEqual(v, [(40, 1)])

    def test_odhad_ulohy_zbiera_a_potom_odhaduje(self):
        now = dt.datetime(2026, 12, 16, 12, 0)
        k = ("p", 1)
        r1 = odhad.odhad_ulohy("Render", "render", 1, 10, k, 0, now, [])
        self.assertIn("zbieram", r1["text"])
        r2 = odhad.odhad_ulohy("Render", "render", 4, 10, k, 60, now, [])
        self.assertIn("orientačne", r2["text"])
        self.assertIn("zostáva asi", r2["text"])
        self.assertLess(r2["min_s"], r2["max_s"])

    def test_odhad_ulohy_bez_postupu_z_historie(self):
        now = dt.datetime(2026, 12, 16, 12, 10)
        rows = [{"faza": "render", "vysledok": "ok", "start": "2026-12-16T10:00:00", "koniec": "2026-12-16T10:20:00", "hotovo": None}]
        r = odhad.odhad_ulohy("Render", "render", None, None, ("a",), 0, now, rows, "2026-12-16T12:00:00")
        self.assertIn("typicky 20 min", r["text"])
        self.assertIn("beží už 10 min", r["text"])
        self.assertIn("zostáva asi", r["text"])
        r = odhad.odhad_ulohy("Render", "render", None, None, ("b",), 0, now, [])
        self.assertIn("nie je z čoho", r["text"])

    def test_historia_rychlost(self):
        rows = [{"faza": "tagovanie", "vysledok": "ok", "start": "2026-12-16T10:00:00", "koniec": "2026-12-16T10:10:00", "hotovo": 300},
                {"faza": "tagovanie", "vysledok": "chyba", "start": "2026-12-16T11:00:00", "koniec": "2026-12-16T11:01:00", "hotovo": 1}]
        h = odhad.historia(rows, "tagovanie")
        self.assertAlmostEqual(h["rychlost"], 0.5)
        self.assertEqual(h["n"], 1)

    def test_hlasy_model_a_tempo(self):
        r = odhad.odhad_hlasov(100, 12, (1.0, 2.0, 3.0))
        txt = " ".join(x["text"] for x in r)
        self.assertIn("100 klipov", txt)
        self.assertIn("do 20 treba ešte 8", txt)
        self.assertNotIn("pozor", txt)
        self.assertIn("naučený", " ".join(x["text"] for x in odhad.odhad_hlasov(0, 50, None)))
        self.assertIn("pozor", " ".join(x["text"] for x in odhad.odhad_hlasov(3, 5, None)))

    def test_tempo_hlasovania_z_db(self):
        con = sqlite3.connect(":memory:")
        con.execute("CREATE TABLE hlasy_log(klip TEXT, hlas INTEGER, cas TEXT, ms INTEGER)")
        con.executemany("INSERT INTO hlasy_log VALUES('k',1,'t',?)", [(1000 + 100 * i,) for i in range(20)])
        lo, mid, hi = odhad.tempo_hlasovania(con)
        self.assertTrue(lo < mid < hi)
        con2 = sqlite3.connect(":memory:")
        con2.execute("CREATE TABLE hlasy_log(klip TEXT, hlas INTEGER, cas TEXT, ms INTEGER)")
        self.assertIsNone(odhad.tempo_hlasovania(con2))

    def test_videa(self):
        self.assertIn("nič nečaká", odhad.odhad_videi(0)["text"])
        self.assertIn("20 h", odhad.odhad_videi(3, "auto", 20)["text"])

    def test_plan_zahriatie(self):
        cfg = {"schedule": {"na_ucet_denne": 3, "casy_uctov": ["08:30", "17:30", "20:00"], "posun_uctov_min": 15, "jitter_min": 5,
                            "rozbeh": {"zaciatok": "2026-12-14", "rozbeh_dni": 7, "start_spolu": 4, "po_rozbehu_na_ucet": 2, "krok_dni": 2}},
               "publish": {"buffer": {"ucty": [{"siet": "tiktok", "nazov": "a"}, {"siet": "tiktok", "nazov": "b"}, {"siet": "tiktok", "nazov": "c"}]}}}
        with tempfile.TemporaryDirectory() as d:
            rad = odhad.odhad_planu(cfg, Path(d), dt.datetime(2026, 12, 16, 10, 0))
        txt = " ".join(x["text"] for x in rad)
        self.assertIn("Najbližšie zverejnenie", [x["nazov"] for x in rad])
        self.assertIn("deň 3 od 14.12.", txt)
        self.assertIn("plný výkon 9 denne od", txt)

    def test_prehlad_ma_odhad(self):
        with tempfile.TemporaryDirectory() as d:
            job = {"id": 1, "bezi": True, "nazov": "Týždenná dávka", "krok": "Render", "pokrok": [3, 10]}
            r = stav.prehlad({}, job, Path(d), bd=Path(d) / "beh")
            self.assertEqual(len(r["odhad"]["behy"]), 1)
            self.assertIn("orientačn", r["odhad"]["poznamka"])
            self.assertEqual(r["beh"]["percent"], 30)   # správanie ostáva


if __name__ == "__main__":
    unittest.main()
