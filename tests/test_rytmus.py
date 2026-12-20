"""Strih do rytmu (2026-12-20): mriežka z celej piesne, strihy na dobách / pol takte, bez sčítavania chyby snímok."""
import shutil
import sys
import tempfile
import unittest
import wave
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import beats  # noqa: E402
import zostrih  # noqa: E402

FPS = 30


def _click_track(path: Path, bpm: float = 104.0, first: float = 0.3, dur: float = 60.0, sr: int = 22050) -> None:
    """Silné kliky na dobách a slabšie na medzidobách (ako hi-hat): krátky úryvok sa ľahko chytí medzidoby."""
    x = np.zeros(int(dur * sr), dtype=np.float32)
    per = 60.0 / bpm
    click = (np.sin(2 * np.pi * 1500 * np.arange(400) / sr) * np.exp(-np.arange(400) / 60)).astype(np.float32)
    t = first
    while t < dur - per:
        i = int(t * sr)
        x[i:i + 400] += click
        j = int((t + per / 2) * sr)
        x[j:j + 400] += 0.6 * click
        t += per
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes((np.clip(x, -1, 1) * 32000).astype("<i2").tobytes())


class TestPlan(unittest.TestCase):
    def test_strihy_su_na_dobach_a_pol_takte(self):
        per = 60 / 104
        doby = zostrih.Doby([round(0.1 + i * per, 4) for i in range(25)], "test", 104, 1.0, index0=3)
        info: list = []
        plan = zostrih.plan_strihov(14.0, 1.4, 2.0, doby, 12, info=info)
        self.assertAlmostEqual(sum(plan), 14.0, places=2)
        cuts = np.cumsum(plan)[:-1]
        for c in cuts:
            i = int(np.argmin([abs(c - b) for b in doby]))
            self.assertLess(abs(c - doby[i]), 0.002, f"strih {c} nie je na dobe")
            self.assertEqual((3 + i) % 2, 0, "pri ~1,4 s zábere a 104 BPM má byť strih na pol takte")
        self.assertTrue(info and all(z["typ"] != "mimo rytmu" for z in info))

    def test_bez_dob_sa_strih_mimo_rytmu_zapise(self):
        info: list = []
        plan = zostrih.plan_strihov(13.0, 1.4, 2.0, None, 12, info=info)
        self.assertEqual(len(info), len(plan) - 1)
        self.assertTrue(all(z["typ"] == "mimo rytmu" for z in info))

    def test_snimky_sa_nescitavaju(self):
        dlzky = [2.077, 1.154, 1.154, 1.154, 1.154, 1.154, 1.154, 1.154, 1.154, 2.5]
        n = zostrih.pocty_snimok(dlzky, FPS)
        self.assertEqual(sum(n), round(sum(dlzky) * FPS))
        t = 0.0
        for d, k in zip(dlzky, np.cumsum(n)):
            t += d
            self.assertLessEqual(abs(k / FPS - t), 0.5 / FPS + 1e-9)


@unittest.skipUnless(shutil.which("ffmpeg"), "treba ffmpeg")
class TestMriezkaPiesne(unittest.TestCase):
    def test_uryvok_sa_neprehodi_na_medzidobu(self):
        with tempfile.TemporaryDirectory() as d:
            audio = Path(d) / "audio.wav"
            _click_track(audio)
            beats._CACHE.clear()
            per = 60 / 104
            for start in (0.0, 7.3, 20.17, 33.9, 45.0):
                doby = zostrih.doby_hudby(audio, start, 13.0, {})
                self.assertTrue(doby, start)
                for b in doby:
                    k = round((start + b - 0.3) / per)
                    self.assertLess(abs(start + b - (0.3 + k * per)), 0.03, f"úryvok {start}: doba {b} mimo")

    def test_potvrdena_prva_doba_ma_prednost(self):
        doby = zostrih.doby_hudby(None, 10.0, 5.0, {"bpm": 120, "prvy_doch_s": 0.25})
        self.assertEqual(doby.zdroj, "BPM + prvá doba (song.yaml)")
        self.assertAlmostEqual(doby[0], 0.25)
        self.assertEqual(doby.index0, 20)


if __name__ == "__main__":
    unittest.main()


@unittest.skipUnless(shutil.which("ffmpeg"), "treba ffmpeg")
class TestEditorRytmu(unittest.TestCase):
    def setUp(self):
        import beat_editor
        self.be = beat_editor
        self.tmp = Path(tempfile.mkdtemp())
        (self.tmp / "songs" / "demo").mkdir(parents=True)
        silence = self.tmp / "ticho.wav"
        _click_track(self.tmp / "klik.wav", bpm=104, first=0.0, dur=40.0)
        import subprocess
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "anullsrc=r=22050:cl=mono", "-t", "2.0", str(silence)], check=True)
        subprocess.run(["ffmpeg", "-v", "error", "-i", str(silence), "-i", str(self.tmp / "klik.wav"), "-filter_complex",
                        "[0][1]concat=n=2:v=0:a=1", str(self.tmp / "songs" / "demo" / "audio.wav")], check=True)
        self.cfg = {"paths": {"songs": "songs"}}
        beats._CACHE.clear()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_navrh_prvej_doby_je_po_tichu_na_dobe(self):
        r = self.be.auto_detect(self.tmp, self.cfg, "demo", 104)
        self.assertIsNone(r["first_beat_s"])
        self.assertAlmostEqual(r["suggested_first_beat_s"], 2.0, delta=0.03)

    def test_ukazka_s_klikmi_je_wav(self):
        data = self.be.click_preview(self.tmp, self.cfg, "demo", 5.0, 104, 2.0)
        self.assertEqual(data[:4], b"RIFF")
        with self.assertRaises(self.be.BeatEditorError):
            self.be.click_preview(self.tmp, self.cfg, "demo", 5.0, None, None)

    def test_bpm_a_jedna_rucna_doba_staci(self):
        doby = zostrih.doby_hudby(None, 10.0, 5.0, {"bpm": 104, "manual_beat_markers_s": [2.0]})
        self.assertEqual(doby.zdroj, "BPM + prvá doba (song.yaml)")
        per = 60 / 104
        self.assertLess(abs((10.0 + doby[0] - 2.0) / per - round((10.0 + doby[0] - 2.0) / per)), 1e-3)
