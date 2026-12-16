import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import stav  # noqa: E402


class TestStav(unittest.TestCase):
    def test_faza(self):
        self.assertEqual(stav.faza("CLIP tagovanie klipov"), "tagovanie")
        self.assertEqual(stav.faza("Render dávky"), "render")
        self.assertEqual(stav.faza("Doplniť frontu Buffer"), "planovanie")
        self.assertEqual(stav.faza(""), "")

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


if __name__ == "__main__":
    unittest.main()
