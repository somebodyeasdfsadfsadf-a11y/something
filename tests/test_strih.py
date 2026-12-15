import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import beats  # noqa: E402
import lavide  # noqa: E402

HAVE_FF = shutil.which("ffmpeg") and shutil.which("ffprobe")


class PlanCuts(unittest.TestCase):
    def test_pocet_a_min_dlzka(self):
        grid = [i * 0.58 for i in range(22)]
        for n in (3, 4, 6):
            for bt in (grid, None):
                cuts = beats.plan_cuts(13.0, n, bt)
                self.assertEqual(len(cuts), n - 1)
                segs = beats.segments(13.0, cuts)
                self.assertAlmostEqual(sum(segs), 13.0, places=2)
                self.assertGreaterEqual(min(segs), 1.19)
                self.assertGreaterEqual(segs[0], 2.5)  # háčik sa musí prečítať

    def test_strihy_na_dobe(self):
        grid = [i * 0.5 for i in range(26)]
        for c in beats.plan_cuts(13.0, 4, grid):
            self.assertTrue(any(abs(c - b) < 1e-6 for b in grid[::4]))

    def test_jeden_klip(self):
        self.assertEqual(beats.plan_cuts(13.0, 1, None), [])


@unittest.skipUnless(HAVE_FF, "ffmpeg")
class Render(unittest.TestCase):
    def test_render_multi(self):
        tmp = Path(tempfile.mkdtemp())
        clips = []
        for i in range(4):
            f = tmp / f"c{i}.mp4"
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=720x1280:r=30:d=8",
                            "-vf", f"hue=h={i * 70}", "-pix_fmt", "yuv420p", str(f)], check=True)
            clips.append(f)
        aud = tmp / "a.wav"  # kliky po 0,5 s = 120 BPM
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i",
                        "aevalsrc='0.9*sin(2*PI*1000*t)*lt(mod(t,0.5),0.03)':s=44100:d=20", str(aud)], check=True)
        orig = lavide.build_ass, lavide.list_clips
        lavide.build_ass = lambda *a, **k: "[Script Info]\nScriptType: v4.00+\nPlayResX: 1080\nPlayResY: 1920\n\n[V4+ Styles]\nFormat: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\nStyle: D,Arial,60,&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,2,0,5,10,10,10,1\n\n[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\nDialogue: 0,0:00:00.50,0:00:12.00,D,,0,0,0,,test\n"
        lavide.list_clips = lambda cfg, song: {"stock": clips}
        try:
            cfg = {"_dir": tmp, "render": {"crf": 30, "preset": "ultrafast", "encoder": "cpu"}, "paths": {}}
            v = {"song": "x", "title": "x", "video_id": "x-1", "start": 2.0, "end": 15.0, "overlay": "t", "zdroj": "stock",
                 "clip": str(clips[0]), "style": {"strih_klipy": 4}}
            out = tmp / "o.mp4"
            lavide.render_one(cfg, {}, v, aud, out)
            r = subprocess.run(["ffprobe", "-v", "error", "-count_frames", "-select_streams", "v:0", "-show_entries",
                                "stream=nb_read_frames", "-of", "csv=p=0", str(out)], capture_output=True, text=True)
            self.assertAlmostEqual(int(r.stdout.strip()), 390, delta=2)
            d = lavide.probe_duration(out)
            self.assertAlmostEqual(d, 13.0, delta=0.1)
        finally:
            lavide.build_ass, lavide.list_clips = orig
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
