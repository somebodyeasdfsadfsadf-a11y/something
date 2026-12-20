"""Vypnuté automatické získavanie záberov (2026-12-20): nič sa nesťahuje, render berie len ručnú knižnicu."""
import io
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import yaml  # noqa: E402

import gui  # noqa: E402
import zabery  # noqa: E402


class TestZiskavanie(unittest.TestCase):
    def test_config_ma_ziskavanie_vypnute(self):
        cfg = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8"))
        self.assertFalse(zabery.ziskavanie_zapnute(cfg))
        self.assertFalse(zabery.stock_zapnuty(cfg))
        self.assertFalse(cfg["zabery"]["auto_restart_acquisition"])
        self.assertEqual(zabery.povolene_zdroje(cfg), ("library",))

    def test_bez_zdroja_sa_nic_nevyberie(self):
        cfg = {"zabery": {"archiv": False, "kniznica": False, "vlastne": False, "stock": False}}
        self.assertEqual(zabery.zdroj_sql(cfg), "0")

    def test_rezim_len_archiv_archiv_povoli(self):
        cfg = {"zabery": {"archiv": False}, "render": {}}
        self.assertIn("archive", zabery.povolene_zdroje(zabery.len_archiv(cfg)))

    def test_prikazy_ziskavania_nic_nespustia(self):
        for cmd in sorted(zabery.ZISKAVANIE_PRIKAZY):
            with self.subTest(cmd=cmd), mock.patch.object(sys, "argv", ["zabery.py", cmd]), \
                    mock.patch.object(zabery, "ziskavanie_zapnute", return_value=False), \
                    mock.patch.object(zabery, "connect", side_effect=AssertionError("nesmie sa spustiť")):
                out = io.StringIO()
                with redirect_stdout(out):
                    zabery.main()
                self.assertIn("vypnuté", out.getvalue())

    def test_gui_stare_tlacidla_len_importuju_kniznicu(self):
        with mock.patch.object(gui, "_ziskavanie_zapnute", return_value=False):
            for akcia in ("zabery", "import-own"):
                _, steps = gui.job_steps(akcia)
                self.assertEqual([s[1][-1] for s in steps], ["library-import"])


if __name__ == "__main__":
    unittest.main()
