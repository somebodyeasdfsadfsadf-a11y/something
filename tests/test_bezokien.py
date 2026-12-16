import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import bezokien  # noqa: E402


class BezOkien(unittest.TestCase):
    def test_vlajky_zachovaju_existujuce(self):
        nizka = 0x4000   # BELOW_NORMAL_PRIORITY_CLASS (sťahovanie), predtým obchádzalo záplatu
        v = bezokien.vlajky(nizka)
        self.assertTrue(v & nizka)
        self.assertTrue(v & bezokien.NO_WINDOW)

    def test_vlajky_bez_povodnych(self):
        self.assertEqual(bezokien.vlajky(None), bezokien.NO_WINDOW)
        self.assertEqual(bezokien.vlajky(0), bezokien.NO_WINDOW)

    def test_mimo_windows_nic_nemeni(self):
        if sys.platform.startswith("win"):
            self.skipTest("test pre Linux/macOS")
        orig = subprocess.Popen.__init__
        self.assertFalse(bezokien.aplikuj(vzdy=True))
        self.assertIs(subprocess.Popen.__init__, orig)


if __name__ == "__main__":
    unittest.main()
