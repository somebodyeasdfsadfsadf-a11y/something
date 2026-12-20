"""Celý výber záberov + zostrih z ručnej knižnice vyrobí podklady reportu (na skutočných malých videách)."""
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import zabery  # noqa: E402

HAVE_FF = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))


@unittest.skipUnless(HAVE_FF, "treba ffmpeg")
class TestReportE2E(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.old = (zabery.ROOT, zabery.KAT, zabery.OWN_DIR, zabery.DB_PATH)
        zabery.ROOT, zabery.KAT = self.tmp, self.tmp / "footage" / "katalog"
        zabery.OWN_DIR, zabery.DB_PATH = self.tmp / "footage" / "vlastne", zabery.KAT / "katalog.sqlite"

    def tearDown(self):
        zabery.ROOT, zabery.KAT, zabery.OWN_DIR, zabery.DB_PATH = self.old
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_report_ma_doby_strihy_a_zabery(self):
        lib = self.tmp / "footage" / "library" / "introvert"
        lib.mkdir(parents=True)
        for i in range(8):
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i",
                            f"cellauto=s=360x640:r=30:rule={18 + i * 12}:seed={i + 1},format=yuv420p,colorchannelmixer=rr=0.8:gg=0.6:bb=0.5,trim=duration=6", "-pix_fmt", "yuv420p",
                            str(lib / f"{i:03d}.mp4")], check=True)
        song = self.tmp / "songs" / "demo"
        song.mkdir(parents=True)
        (song / "song.yaml").write_text("bpm: 104\nprvy_doch_s: 0.1\n", encoding="utf-8")
        con = zabery.connect(zabery.DB_PATH)
        self.assertEqual(zabery.cmd_import_library(con, self.tmp / "footage" / "library"), 8)
        con.close()
        cfg = {"_dir": str(self.tmp), "zabery": {"archiv": False, "kniznica": True, "vlastne": False, "stock": False},
               "render": {}, "zostrih": {"min_klipov": 4, "min_zaberov": 4}}
        v = {"video_id": "T-1", "song": "demo", "start": 20.17, "end": 32.17, "caption_row": {"niche": "introvert"},
             "style": {"name": "A", "strih_klipy": 6}, "clip": "", "hook_id": "H1", "overlay": "text"}
        out = zabery.apply_to_variants(cfg, [v], record=False, build=True)
        self.assertEqual(len(out), 1, "video sa malo vyrobiť")
        rep = out[0].get("report")
        self.assertTrue(rep, "chýbajú podklady reportu")
        self.assertEqual(rep["doby"]["zdroj"], "BPM + prvá doba (song.yaml)")
        self.assertGreaterEqual(len(rep["zabery"]), 4)
        self.assertEqual(len(rep["strihy"]), len(rep["zabery"]) - 1)
        self.assertTrue(all(z["zdroj"] == "library" for z in rep["zabery"]))
        # strihy na dobe okrem tých, ktoré musel posunúť krátky klip (tie report poctivo označí ako mimo)
        self.assertTrue(all(s["na_dobe"] or s["odchylka_ms"] is not None for s in rep["strihy"]))
        na_dobe = sum(s["na_dobe"] for s in rep["strihy"])
        self.assertGreaterEqual(na_dobe, len(rep["strihy"]) - 1, rep["strihy"])


if __name__ == "__main__":
    unittest.main()
