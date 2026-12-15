import csv
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import spotify_import as si  # noqa: E402

MASTER = "datum,den_v_tyzdni,ucet_streamy,streamy_Špaky\n2026-12-01,Tue,10,3\n2026-12-02,Wed,12,4\n"


class TestZluc(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp())
        (self.d / "raw").mkdir()
        self.m = self.d / "master.csv"
        self.m.write_text(MASTER, encoding="utf-8")

    def rows(self):
        with self.m.open(encoding="utf-8", newline="") as f:
            return list(csv.DictReader(f))

    def test_piesen_novy_den_a_prepis_bez_duplicit(self):
        (self.d / "raw" / "2026-12-04_Špaky-timeline.csv").write_text(
            "﻿date,streams\n2026-12-02,9\n2026-12-03,5\n", encoding="utf-8")
        self.assertEqual(si.zluc(self.m, self.d / "raw"), 2)
        r = self.rows()
        self.assertEqual([x["datum"] for x in r], ["2026-12-01", "2026-12-02", "2026-12-03"])
        self.assertEqual(r[1]["streamy_Špaky"], "9")
        self.assertEqual(r[2]["den_v_tyzdni"], "Thu")
        self.assertEqual(si.zluc(self.m, self.d / "raw"), 0)  # druhý beh nič nemení

    def test_audience_a_neznamy_subor(self):
        (self.d / "raw" / "aud.csv").write_text(
            "date,listeners,monthly listeners,monthly active listeners,super listeners,streams,playlist adds,saves,followers\n"
            "2026-12-02,5,50,40,3,20,1,2,60\n", encoding="utf-8")
        (self.d / "raw" / "ine.csv").write_text("a,b\n1,2\n", encoding="utf-8")
        si.zluc(self.m, self.d / "raw")
        r = self.rows()[1]
        self.assertEqual((r["ucet_streamy"], r["ucet_ulozenia"], r["ucet_followeri"]), ("20", "2", "60"))


if __name__ == "__main__":
    unittest.main()
