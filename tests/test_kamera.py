import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import kamera  # noqa: E402
import lavide  # noqa: E402

HAVE_FF = shutil.which("ffmpeg") and shutil.which("ffprobe")
N = kamera.nastavenie({"render": {"letterbox": {"enabled": True}}})


class Pravidla(unittest.TestCase):
    def test_zoom_a_prahy(self):
        self.assertAlmostEqual(kamera.zoom(640, 480, 1080, 1920), 1.6875)
        self.assertTrue(kamera._posudok(640, 480, 120, 2.0, N, 1080, 1920)[0])
        self.assertFalse(kamera._posudok(320, 240, 120, 2.0, N, 1080, 1920)[0])   # 320x240 -> 3,4x, výška 240
        self.assertTrue(kamera._posudok(480, 360, 120, 2.0, N, 1080, 1920)[0])    # 480x360 -> 2,25x: v páse 1080 px ešte stačí
        self.assertFalse(kamera._posudok(1280, 720, 3, 2.0, N, 1080, 1920)[0])    # takmer čierne
        self.assertTrue(kamera._posudok(1280, 720, 20, 2.0, N, 1080, 1920)[0])    # tma a noc sú povolené
        self.assertFalse(kamera._posudok(1280, 720, 120, 0.2, N, 1080, 1920)[0])  # rozmazané
        self.assertFalse(kamera._posudok(1280, 720, 120, 2.0, N, 1080, 1920, 0.9, 0.0)[0])  # titulná karta, logo, text
        self.assertFalse(kamera._posudok(1280, 720, 120, 2.0, N, 1080, 1920, 0.0, 0.8)[0])  # pásky filmovej pásky
        self.assertTrue(kamera._posudok(1280, 720, 120, 2.0, N, 1080, 1920, 0.1, 0.1)[0])
        self.assertFalse(kamera._posudok(1280, 720, 120, 2.0, N, 1080, 1920, 0.0, 0.0, 0.22)[0])  # dierky filmovej pásky
        self.assertFalse(kamera._posudok(1280, 720, 120, 2.0, N, 1080, 1920, 0.0, 0.0, 0.0, 0.03)[0])  # čiernobiely
        self.assertEqual(kamera.peciatka("vhs", "v1", 1080, 1920, N, 1000, "x.ttf"), "")   # pečiatka len na handycam
        self.assertIn("drawtext", kamera.peciatka("handycam", "v1", 1080, 1920, N, 1000, "x.ttf"))

    def test_ucet_filter(self):
        self.assertEqual(kamera.filter_pre(N, "tt-noc"), "vhs")
        self.assertEqual(kamera.filter_pre(N, "tt-hudba"), "kompakt")
        self.assertEqual(kamera.filter_pre(N, "neznamy"), "handycam")

    def test_zrno_max_10(self):
        for f in kamera.FILTRE.values():
            for part in f.split(","):
                if part.startswith("noise="):
                    self.assertLessEqual(int(part.split("alls=")[1].split(":")[0]), 10)

    def test_filtre_bez_zmenseneho_rozlisenia(self):
        for f in kamera.FILTRE.values():
            self.assertNotIn("scale", f)

    def test_geometria_a_peciatka(self):
        for sw, sh in ((1280, 720), (640, 480), (720, 1280)):
            ch, dole = kamera.retazec(sw, sh, 1080, 1920, N, "vhs")
            self.assertIn("pad=1080:1920", ch)
            self.assertLessEqual(dole, 1920)
            st = kamera.peciatka("handycam", "x-1", 1080, 1920, N, dole, "fonts/Inter-Bold.otf")
            y = int(st.split(":y=")[1].split(":")[0])
            self.assertLessEqual(y + 40, 1920 - N["bottom_safe"])


@unittest.skipUnless(HAVE_FF, "ffmpeg")
class Render(unittest.TestCase):
    def _mk(self, tmp, name, size, extra=""):
        f = tmp / name
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc2=s={size}:r=30:d=6",
                        "-vf", f"format=yuv420p{extra}", str(f)], check=True)
        return f

    def test_kvalita_klipu(self):
        tmp = Path(tempfile.mkdtemp())
        ostry = self._mk(tmp, "a.mp4", "1280x720")
        rozmazany = self._mk(tmp, "b.mp4", "1280x720", ",scale=160:90,scale=1280:720,gblur=sigma=6")
        maly = self._mk(tmp, "c.mp4", "320x240")
        self.assertTrue(kamera.kvalita_ok(ostry, N)[0])
        self.assertFalse(kamera.kvalita_ok(rozmazany, N)[0])
        self.assertFalse(kamera.kvalita_ok(maly, N)[0])

    def test_render_letterbox(self):
        tmp = Path(tempfile.mkdtemp())
        clips = [self._mk(tmp, f"c{i}.mp4", "1280x720", f",hue=h={i * 70}") for i in range(4)]
        aud = tmp / "a.wav"
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i",
                        "aevalsrc='0.9*sin(2*PI*1000*t)*lt(mod(t,0.5),0.03)':s=44100:d=20", str(aud)], check=True)
        (tmp / "fonts").mkdir()
        shutil.copy(ROOT / "fonts" / "Inter-Bold.otf", tmp / "fonts" / "Inter-Bold.otf")
        ass = ("[Script Info]\nScriptType: v4.00+\nPlayResX: 1080\nPlayResY: 1920\n\n[V4+ Styles]\nFormat: Name, Fontname, Fontsize, "
               "PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, "
               "Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\nStyle: D,Arial,60,"
               "&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,2,0,5,10,10,10,1\n\n[Events]\nFormat: Layer, "
               "Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\nDialogue: 0,0:00:00.50,0:00:12.00,D,,0,0,0,,test\n")
        orig = lavide.build_ass, lavide.list_clips
        lavide.build_ass = lambda *a, **k: ass
        lavide.list_clips = lambda cfg, song: {"stock": clips}
        try:
            for ucet, strih in (("tt-vnutro", 1), ("tt-noc", 4), ("tt-hudba", 1)):
                cfg = {"_dir": tmp, "paths": {}, "render": {"crf": 30, "preset": "ultrafast", "encoder": "cpu",
                                                            "fonts_dir": "fonts", "letterbox": {"enabled": True}}}
                v = {"song": "x", "title": "x", "video_id": f"x-{ucet}", "start": 2.0, "end": 12.0, "overlay": "t",
                     "zdroj": "stock", "clip": str(clips[0]), "ucet": ucet, "style": {"strih_klipy": strih}}
                out = tmp / f"{ucet}.mp4"
                lavide.render_one(cfg, {}, v, aud, out)
                r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height",
                                    "-of", "csv=p=0", str(out)], capture_output=True, text=True)
                self.assertEqual(r.stdout.strip(), "1080,1920")
                # horný pruh (y 0-200) je čierny, obraz sa nestratil (stred nie je čierny)
                for y, cmp in ((100, "<"), (900, ">")):
                    r = subprocess.run(["ffmpeg", "-v", "error", "-ss", "2", "-i", str(out), "-frames:v", "1",
                                        "-vf", f"crop=1080:20:0:{y},signalstats,metadata=print:key=lavfi.signalstats.YAVG:file=-",
                                        "-f", "null", "-"], capture_output=True, text=True)
                    yavg = float(r.stdout.split("YAVG=")[1].split()[0])
                    self.assertTrue(yavg < 20 if cmp == "<" else yavg > 30, (ucet, y, yavg))
        finally:
            lavide.build_ass, lavide.list_clips = orig


if __name__ == "__main__":
    unittest.main()


class Farba(unittest.TestCase):
    """2026-12-16: farebné nočné a tmavé zábery s čiernymi pruhmi sa vyraďovali ako čiernobiele (sýtosť 0,00-0,08)."""

    def snimka(self, rgb, pruhy=True, jas=1.0):
        import numpy as np
        rng = np.random.default_rng(1)
        a = np.zeros((90, 160, 3), dtype=np.float32)
        base = np.array(rgb, dtype=np.float32) * jas
        a[:] = base + rng.normal(0, 6, (90, 160, 3))
        if pruhy:
            a[:15], a[-15:] = 0, 0
        return np.clip(a, 0, 255).astype(np.uint8)

    def test_tmava_farebna_noc_nie_je_cb(self):
        import numpy as np
        a = self.snimka((10, 20, 45))               # tmavomodrá noc s pruhmi
        a[40:50, 60:100] = (230, 180, 40)           # svetlá
        x = kamera.farba_snimky(a)
        self.assertFalse(kamera.cb_snimka(x, 0.09), x)
        stara = float(((a.astype(np.float32).max(axis=2) - a.min(axis=2)) / 255.0).mean())
        self.assertLess(stara, 0.12)                # staré meranie by ho vyradilo

    def test_cb_a_sepia(self):
        self.assertTrue(kamera.cb_snimka(kamera.farba_snimky(self.snimka((120, 120, 120))), 0.09))
        self.assertTrue(kamera.cb_snimka(kamera.farba_snimky(self.snimka((160, 125, 95))), 0.09))    # sépia

    def test_farebna_priroda(self):
        import numpy as np
        a = self.snimka((60, 120, 50))
        a[:45] = np.clip(self.snimka((120, 160, 210))[:45], 0, 255)   # obloha
        self.assertFalse(kamera.cb_snimka(kamera.farba_snimky(a), 0.09))

    def test_cela_tma_sa_neda_posudit(self):
        self.assertIsNone(kamera.farba_snimky(self.snimka((5, 5, 5), pruhy=False)))
