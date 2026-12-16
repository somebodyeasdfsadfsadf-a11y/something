import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import beh  # noqa: E402
import stav  # noqa: E402


class TestStav(unittest.TestCase):
    def test_faza(self):
        self.assertEqual(stav.faza("CLIP tagovanie klipov"), "tagovanie")
        self.assertEqual(stav.faza("Render dávky"), "render")
        self.assertEqual(stav.faza("Doplniť frontu Buffer"), "planovanie")
        self.assertEqual(stav.faza(""), "")

    def test_cistenie_stav(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(stav.cistenie(Path(d)), {"posledne": {}, "ukaz": {}})
            (Path(d) / "cistenie-stav.json").write_text(json.dumps({"posledne": {"mb": 5.0, "pocet": 2}}), encoding="utf-8")
            self.assertEqual(stav.cistenie(Path(d))["posledne"]["pocet"], 2)

    def test_posledne_chyby(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "app.log"
            f.write_text("ok riadok\nTraceback (most recent call last):\n  ! zlyhalo\nfajn\n", encoding="utf-8")
            self.assertEqual(stav.posledne_chyby(f), ["Traceback (most recent call last):", "! zlyhalo"])
            self.assertEqual(stav.posledne_chyby(Path(d) / "nie.log"), [])

    def test_davky_pocty(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "output" / "pesnicka"
            p.mkdir(parents=True)
            (p / "variants.json").write_text(json.dumps([{"video_id": f"v{i}"} for i in range(4)]), encoding="utf-8")
            (p / "schvalenie.json").write_text(json.dumps({"hlasy": {"v0": 1, "v1": 0}}), encoding="utf-8")
            r = stav.davky({}, Path(d))
            self.assertEqual((r["spolu"], r["schvalene"], r["zamietnute"], r["caka_na_schvalenie"]), (4, 1, 1, 2))

    def test_prehlad_bez_zdrojov(self):
        with tempfile.TemporaryDirectory() as d:
            job = {"bezi": True, "nazov": "Týždenná dávka", "krok": "Render 3/10", "pokrok": [3, 10]}
            r = stav.prehlad({}, job, Path(d))
            self.assertEqual(r["beh"]["percent"], 30)
            self.assertEqual(r["beh"]["faza"], "render")
            self.assertIn("verzia", r)

    def test_tep_zive_a_osirele(self):
        import datetime as dt
        import os
        with tempfile.TemporaryDirectory() as d:
            bd = Path(d)
            now = dt.datetime(2026, 12, 16, 12, 0, 0)
            ok = {"pid": os.getpid(), "faza": "tagovanie", "nazov": "CLIP", "krok": "CLIP 5/10", "hotovo": 5, "celkom": 10,
                  "start": "2026-12-16T11:00:00", "tep": "2026-12-16T11:59:50"}
            (bd / "1.json").write_text(json.dumps(ok), encoding="utf-8")
            (bd / "2.json").write_text(json.dumps(ok | {"pid": 99999999}), encoding="utf-8")        # proces nežije
            (bd / "3.json").write_text(json.dumps(ok | {"tep": "2026-12-16T09:00:00"}), encoding="utf-8")  # tep starý
            self.assertEqual(len(beh.zive(bd, now)), 1)
            r = stav.prehlad({}, {"bezi": False}, bd / "x", now, bd)
            self.assertTrue(r["beh"]["bezi"])
            self.assertEqual((r["beh"]["faza"], r["beh"]["percent"], r["beh"]["zdroj"]), ("tagovanie", 50, "tep"))

    def test_beh_zapis_a_posledne(self):
        import os
        with tempfile.TemporaryDirectory() as d:
            old = beh.DIR
            beh.DIR = Path(d)
            try:
                with beh.beh("render", "Test"):
                    beh.pokrok(2, 4, "video 2/4", min_s=0)
                    self.assertEqual(beh.zive(Path(d))[0]["hotovo"], 2)
                self.assertEqual(beh.zive(Path(d)), [])
                self.assertEqual(beh.posledne(Path(d))[-1]["vysledok"], "ok")
                with self.assertRaises(ValueError):
                    with beh.beh("render", "Zle"):
                        raise ValueError("x")
                self.assertEqual(beh.posledne(Path(d))[-1]["vysledok"], "chyba")
            finally:
                beh.DIR = old

    def test_stare_chyby_su_zvlast(self):
        import datetime as dt
        import dennik
        now = dt.datetime(2026, 12, 16, 12, 0, 0)
        rows = [{"cas": "2026-12-10T10:00:00", "udalost": "Buffer", "detail": "stará", "vysledok": "chyba"},
                {"cas": "2026-12-16T10:00:00", "udalost": "Render", "detail": "nová", "vysledok": "chyba"}]
        orig = dennik.citaj
        dennik.citaj = lambda *a, **k: rows
        try:
            with tempfile.TemporaryDirectory() as d:
                r = stav.prehlad({}, {"bezi": False}, Path(d), now, Path(d) / "b")
        finally:
            dennik.citaj = orig
        self.assertEqual([x["detail"] for x in r["chyby"]["denník"]], ["nová"])
        self.assertEqual([x["detail"] for x in r["chyby"]["stare"]], ["stará"])


if __name__ == "__main__":
    unittest.main()
