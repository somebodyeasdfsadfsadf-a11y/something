import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import beats  # noqa: E402
import format_lv1 as lv  # noqa: E402


def karta(**kw):
    k = {"video_id": "v1", "ucet": "A", "hook_veta": "v piatok sa tvárim, že som extrovert", "sablona": "T1",
         "rytmus": "R1", "motiv": "nočná ulica pov", "caption": "poznáš to?", "vlastny_zaber": ""}
    k.update(kw)
    return k


class Lv1(unittest.TestCase):
    def test_grid_a_takt(self):
        g = beats.grid_from_bpm(100, 0.2, 31.0, 12.0)
        self.assertAlmostEqual(g[1] - g[0], 0.6, places=3)
        self.assertEqual(beats.beats_per_cut(100), 4)
        self.assertEqual(beats.beats_per_cut(170), 8)

    def test_bez_strihu_na_konci(self):
        g = beats.grid_from_bpm(100, 0.0, 0.0, 12.0)
        for n in (3, 4):
            self.assertLessEqual(max(beats.plan_cuts(12.0, n, g)), 12.0 - 1.5 + 1e-6)

    def test_karta(self):
        self.assertEqual(lv.kontrola_karty(karta()), [])
        self.assertTrue(lv.kontrola_karty(karta(hook_veta="a b c d e f g h i")))
        self.assertTrue(lv.kontrola_karty(karta(sablona="T3")))
        self.assertTrue(lv.kontrola_karty(karta(ucet="")))

    def test_sada(self):
        self.assertTrue(lv.kontrola_sady([karta(video_id="1"), karta(video_id="2", ucet="B")]))
        sada = [karta(video_id=str(i), hook_veta=f"h{i}") for i in range(3)]
        self.assertTrue(lv.kontrola_sady(sada))
        sada[0]["vlastny_zaber"] = "1"
        self.assertEqual(lv.kontrola_sady(sada), [])

    def test_video(self):
        self.assertEqual(lv.kontrola_videa(12, [4, 8], 330, 1000), [])
        self.assertTrue(lv.kontrola_videa(12, [4, 11], 330, 1000))
        self.assertTrue(lv.kontrola_videa(12, [4], 330, 1350))


if __name__ == "__main__":
    unittest.main()
