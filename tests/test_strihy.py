import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import zabery as z  # noqa: E402


@unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg")
class Strihy(unittest.TestCase):
    def test_tvrdy_strih_sa_najde_a_oznaci_snimky(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "a.mp4"
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=320x240:r=30:d=3",
                            "-f", "lavfi", "-i", "color=c=0x303060:s=320x240:r=30:d=3",
                            "-filter_complex", "[0][1]concat=n=2:v=1:a=0", str(f)], check=True)
            self.assertTrue(any(abs(t - 3.0) < 0.2 for t in z.scene_strihy(f)))
            fr = z.frames(f)
            self.assertTrue(any(x.get("strih") for x in fr))
            for a, b in z.segments(fr, clip_s=6, min_s=1):
                self.assertFalse(any(x.get("strih") for x in fr[a:b]))   # úsek nikdy nepreskočí strih


if __name__ == "__main__":
    unittest.main()
