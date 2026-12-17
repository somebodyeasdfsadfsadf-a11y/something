import os
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import gui  # noqa: E402
import zabery  # noqa: E402


class TestLenArchiv(unittest.TestCase):
    CFG = {"zabery": {"stock": True, "stock_podiel": 0.2, "vlastne": True, "vlastne_podiel": 0.3, "jeden_film": False},
           "render": {"footage_mix": {"archive": 0.8, "stock": 0.2}, "letterbox": {"enabled": False, "max_zoom": 2.5},
                      "styles": [{"name": "jeden", "strih_klipy": 1}, {"name": "r4", "strih_klipy": 4, "strih_s": 1.6},
                                 {"name": "r6", "strih_klipy": 6, "strih_s": 1.25}, {"name": "pomaly", "strih_klipy": 4, "strih_s": 2.4}]}}

    def test_len_archiv_bez_stocku_a_vlastnych(self):
        c = zabery.len_archiv(self.CFG)
        self.assertFalse(zabery.stock_zapnuty(c))
        self.assertFalse(zabery.vlastne_zapnute(c))
        self.assertEqual(c["zabery"]["stock_podiel"], 0.0)
        self.assertTrue(c["zabery"]["jeden_film"])
        self.assertEqual(c["render"]["footage_mix"], {"archive": 1.0})
        self.assertTrue(c["render"]["letterbox"]["enabled"])
        self.assertEqual(c["render"]["letterbox"]["max_zoom"], 2.5)
        self.assertEqual([s["name"] for s in c["render"]["styles"]], ["r4", "r6"])
        self.assertTrue(self.CFG["zabery"]["stock"])   # pôvodný config sa nemení

    def test_cfg_zo_suboru_v_rezime(self):
        with mock.patch.dict(os.environ, {zabery.LEN_ARCHIV_ENV: "1"}):
            self.assertFalse(zabery.stock_zapnuty())
            self.assertFalse(zabery.vlastne_zapnute())

    def test_panel_tlacidlo(self):
        n, st = gui.job_steps("vzorka", "pies|4|archiv")
        self.assertIn("len archív", n)
        cmd = next(c for _, c, _ in st if "vzorka" in c)
        self.assertEqual(cmd[-5:], ["--piesen", "pies", "-n", "4", "--len-archiv"])
        self.assertNotIn("--len-archiv", next(c for _, c, _ in gui.job_steps("vzorka", "pies|4")[1] if "vzorka" in c))
        with self.assertRaises(ValueError):
            gui.job_steps("vzorka", "pies|4|zle")
        self.assertIn("Skúšobné videá len z archívu", gui.HTML if hasattr(gui, "HTML") else Path(gui.__file__).read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
