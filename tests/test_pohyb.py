import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import lavide  # noqa: E402
import pohyb  # noqa: E402
import rozlozenie  # noqa: E402

HAVE_FF = shutil.which("ffmpeg") and shutil.which("ffprobe")


class Cisté(unittest.TestCase):
    def test_prechody_deterministicke_a_nie_vsade(self):
        a = pohyb.plan_transitions(200, "x-1")
        self.assertEqual(a, pohyb.plan_transitions(200, "x-1"))
        self.assertTrue(any(k is None for k in a))
        self.assertTrue({k for k in a if k} <= {"zoom", "blur", "flash"})
        self.assertFalse(any(x == y == "flash" for x, y in zip(a, a[1:])))
        self.assertTrue(all(k is None for k in pohyb.plan_transitions(10, "x", 0.0)))

    def test_mriezka_dob(self):
        self.assertIsNone(pohyb.beat_grid(None))
        self.assertIsNone(pohyb.beat_grid([0.0, 0.05, 0.1]))
        per, ph = pohyb.beat_grid([0.2 + 0.5 * i for i in range(10)])
        self.assertAlmostEqual(per, 0.5)
        self.assertAlmostEqual(ph, 0.2)

    def test_skore_uprednostni_ostry_kontrastny(self):
        rng = np.random.default_rng(1)
        dobry = (rng.random((256, 144)) * 255).astype(np.uint8)
        tma = np.full((256, 144), 8, np.uint8)
        ploche = np.full((256, 144), 128, np.uint8)
        self.assertGreater(pohyb.frame_score(dobry), pohyb.frame_score(tma))
        self.assertGreater(pohyb.frame_score(dobry), pohyb.frame_score(ploche))

    def test_uvod_najlepsi_klip_trvania_ostanu(self):
        segs = [("a", 0.0, 3.0), ("b", 1.0, 4.0), ("c", 2.0, 6.0)]
        sc = {"a": 0.2, "b": 0.9, "c": 0.5}
        out = pohyb.best_first(segs, lambda s: sc[s[0]])
        self.assertEqual([s[0] for s in out], ["b", "a", "c"])
        self.assertEqual([s[2] for s in out], [3.0, 4.0, 6.0])

    def test_text_mimo_spodnych_300px(self):
        self.assertLessEqual(pohyb.safe_y(1700, 3, 46) + int(3 * 46 * 1.25), 1920 - 300)
        self.assertEqual(pohyb.safe_y(360, 2, 46), 360)

    def test_typografia_uctu(self):
        cfg = {"typografia": {"tt-noc": {"size": 40}, "_predvolene": {"size": 44}},
               "publish": {"buffer": {"ucty": [{"nazov": "tt-noc", "niky": ["piatok_vecer"]}]}}}
        self.assertEqual(pohyb.typo_for(cfg, "piatok_vecer")["size"], 40)
        self.assertEqual(pohyb.typo_for(cfg, "iná")["size"], 44)
        v = {"start": 0, "end": 10, "caption_row": {"niche": "piatok_vecer"}}
        ass = rozlozenie.build({}, v, "plán na piatok: len na jedno", cfg, {"layout": "dennik", "name": "rytmus-4"})
        self.assertIn(",40,", ass)

    def test_text_dlhy_sa_posunie_hore(self):
        cfg = {"typografia": {"_predvolene": {"y": 1750}}}
        v = {"start": 0, "end": 10, "caption_row": {}}
        ass = rozlozenie.build({}, v, "veta " * 30, cfg, {"layout": "dennik", "name": "rytmus-4"})
        mv = int([l for l in ass.splitlines() if l.startswith("Style: Note")][0].split(",")[-2])
        self.assertLessEqual(mv, 1620)


@unittest.skipUnless(HAVE_FF, "ffmpeg")
class Render(unittest.TestCase):
    def _cfg(self, tmp):
        return {"_dir": tmp, "render": {"crf": 30, "preset": "ultrafast", "encoder": "cpu",
                                        "pohyb": {"prechod_pravdep": 1.0}}, "paths": {}}

    def test_ken_burns_na_obrazku(self):
        tmp = Path(tempfile.mkdtemp())
        try:
            img = tmp / "s.png"
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=800x1200", "-frames:v", "1", str(img)], check=True)
            aud = tmp / "a.wav"
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i",
                            "aevalsrc='0.9*sin(2*PI*1000*t)*lt(mod(t,0.5),0.03)':s=44100:d=8", str(aud)], check=True)
            orig = lavide.build_ass
            lavide.build_ass = lambda *a, **k: "[Script Info]\nScriptType: v4.00+\nPlayResX: 1080\nPlayResY: 1920\n\n[V4+ Styles]\nFormat: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\nStyle: D,Arial,60,&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,2,0,5,10,10,10,1\n\n[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\nDialogue: 0,0:00:00.50,0:00:04.00,D,,0,0,0,,test\n"
            try:
                v = {"song": "x", "title": "x", "video_id": "kb-1", "start": 1.0, "end": 5.0, "overlay": "t", "zdroj": "stock",
                     "clip": str(img), "style": {}}
                out = tmp / "o.mp4"
                lavide.render_one(self._cfg(tmp), {}, v, aud, out)
                self.assertAlmostEqual(lavide.probe_duration(out), 4.0, delta=0.15)
            finally:
                lavide.build_ass = orig
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_clip_score_a_prechody_v_renderi(self):
        tmp = Path(tempfile.mkdtemp())
        try:
            f = tmp / "c.mp4"
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=360x640:r=30:d=3",
                            "-pix_fmt", "yuv420p", str(f)], check=True)
            self.assertGreater(pohyb.clip_score(f, 0.0), 0.0)
            kinds = ["zoom", "blur", "flash"]
            mf = pohyb.motion_filters(540, 960, (0.5, 0.1), [0.5, 1.2, 2.0], kinds, pohyb.settings({}))
            out = tmp / "o.mp4"
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(f), "-vf", mf.rstrip(",") + ",format=yuv420p",
                            str(out)], check=True)
            self.assertTrue(out.exists())
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
