"""Zostrih do rytmu (zostrih.py): rýchle strihy na dobe, farba, poradie, kontrola zlých prestrihov."""
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import zostrih as ZS  # noqa: E402

HAVE_FF = shutil.which("ffmpeg") and shutil.which("ffprobe")


class Plan(unittest.TestCase):
    def test_rychle_strihy_bez_dob(self):
        p = ZS.plan_strihov(13.0, 1.4, 2.0)
        self.assertAlmostEqual(sum(p), 13.0, places=2)
        self.assertGreaterEqual(len(p), 8)
        self.assertGreaterEqual(p[0], 2.0)
        self.assertTrue(all(d <= 1.7 for d in p[1:]), p)

    def test_strihy_na_dobach(self):
        doby = [i * 0.6 for i in range(23)]   # 100 BPM
        p = ZS.plan_strihov(13.0, 1.4, 2.0, doby)
        hrany, t = [], 0.0
        for d in p[:-1]:
            t += d
            hrany.append(round(t, 3))
        self.assertTrue(all(any(abs(h - b) < 1e-3 for b in doby) for h in hrany), hrany)
        self.assertGreaterEqual(p[0], 1.6)
        self.assertTrue(all(0.9 <= d <= 2.5 for d in p[1:]), p)
        self.assertAlmostEqual(sum(p), 13.0, places=2)

    def test_max_zaberov(self):
        self.assertLessEqual(len(ZS.plan_strihov(30.0, 1.0, 2.0, None, 12)), 12)

    def test_kratky_uryvok_jeden_zaber(self):
        self.assertEqual(ZS.plan_strihov(2.5, 1.4, 2.0), [2.5])


class Farba(unittest.TestCase):
    def test_pomer(self):
        self.assertEqual(ZS.pomer_skupina(640, 480), "4:3")
        self.assertEqual(ZS.pomer_skupina(1280, 720), "16:9")
        self.assertEqual(ZS.pomer_skupina(1080, 1920), "zvisle")

    def test_dorovnanie_a_vzdialenost(self):
        tepla = {"r": 0.6, "g": 0.45, "b": 0.3, "jas": 0.48}
        neutral = {"r": 0.45, "g": 0.45, "b": 0.45, "jas": 0.45}
        c = ZS.ciel([tepla, neutral, neutral])
        f, j = ZS.vzdialenost(neutral, c)
        self.assertLess(f, 0.05)
        self.assertLess(j, 0.05)
        zelena = {"r": 0.1, "g": 0.7, "b": 0.1, "jas": 0.45}   # úplne iná scéna: ani zisk 1,25x ju nedorovná
        self.assertGreater(ZS.vzdialenost(zelena, c)[0], 0.16)
        self.assertIn("colorchannelmixer", ZS.filter_farby(tepla, c))

    def test_poradie_bez_skokov(self):
        p = [{"r": 0.5, "g": 0.5, "b": 0.5, "jas": 0.5}, {"r": 0.1, "g": 0.1, "b": 0.1, "jas": 0.1},
             {"r": 0.45, "g": 0.45, "b": 0.45, "jas": 0.45}, {"r": 0.15, "g": 0.15, "b": 0.15, "jas": 0.15}]
        self.assertEqual(ZS.zorad(p, 0), [0, 2, 3, 1])


@unittest.skipUnless(HAVE_FF, "ffmpeg")
class Kontrola(unittest.TestCase):
    def test_zostrih_a_zly_zaber(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            ciste = []
            for i, c in enumerate(["0x806040", "0x705040", "0x907050"]):
                f = d / f"c{i}.mp4"
                subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc2=s=640x480:r=30:d=4",
                                "-vf", f"drawbox=c={c}:t=fill:x=0:y=0:w=320:h=480", str(f)], check=True)
                ciste.append(f)
            # záber so strihom vnútri: polovica testsrc, polovica iná farba
            zly = d / "zly.mp4"
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=640x480:r=30:d=2",
                            "-f", "lavfi", "-i", "color=c=0x2030c0:s=640x480:r=30:d=2",
                            "-filter_complex", "[0][1]concat=n=2:v=1:a=0", str(zly)], check=True)
            zab = [(f, 1.0, 1.5, "") for f in ciste] + [(zly, 1.2, 1.6, "")]
            out = d / "m.mp4"
            self.assertTrue(ZS.montaz(zab, out, 640, 360))
            self.assertAlmostEqual(ZS.dlzka(out), 1.5 * 3 + 1.6, delta=0.1)
            zle = ZS.zle_zabery(out, [1.5, 1.5, 1.5, 1.6])
            self.assertEqual(set(zle), {3}, zle)
            dobre = d / "d.mp4"
            self.assertTrue(ZS.montaz([(f, 1.0, 1.5, "") for f in ciste], dobre, 640, 360))
            self.assertEqual(ZS.zle_zabery(dobre, [1.5, 1.5, 1.5]), {})
            p = ZS.profil(ciste[0], 1.0, 1.5)
            self.assertTrue(p and 0 < p["jas"] < 1)


if __name__ == "__main__":
    unittest.main()


class Kompatibilita(unittest.TestCase):
    @staticmethod
    def r(rodic="", hladanie="", w=640, h=480, zdroj="archive", ext=""):
        return {"rodic": rodic, "hladanie": hladanie, "tagy": "", "sirka": w, "vyska": h, "zdroj": zdroj, "ext_json": ext}

    def test_pomer_zdroj_tema_obsah(self):
        import zabery as Z
        a = self.r("ia:a", "mesto: city")
        self.assertTrue(Z.kompatibilne(a, self.r("ia:a", "")))                        # ten istý film
        self.assertFalse(Z.kompatibilne(a, self.r("ia:a", "", 1280, 720)))           # iný pomer strán
        self.assertTrue(Z.kompatibilne(a, self.r("ia:b", "mesto: bridge")))          # iný film, rovnaká téma
        self.assertFalse(Z.kompatibilne(a, self.r("ia:b", "voda: river")))           # iná téma
        self.assertFalse(Z.kompatibilne(a, self.r("ia:b", "")))                      # bez témy
        self.assertFalse(Z.kompatibilne(a, self.r("", "mesto: city", zdroj="stock")))  # archív so stockom nie
        kanc = '{"interier": 0.8, "mesto": 0.1, "deti": 0.0}'
        ulica = '{"interier": 0.05, "mesto": 0.9, "deti": 0.0}'
        self.assertFalse(Z.kompatibilne(self.r("ia:a", "mesto: city", ext=kanc), self.r("ia:b", "mesto: city", ext=ulica)))
        self.assertTrue(Z.kompatibilne(self.r("ia:a", "mesto: city", ext=kanc), self.r("ia:b", "mesto: city", ext=kanc)))

    def test_tema_stocku_zo_slov(self):
        import zabery as Z
        self.assertEqual(Z.tema_klipu(self.r(hladanie="heavy rain storm")), "dazd")
        self.assertEqual(Z.tema_klipu(self.r(hladanie="voda: harbor")), "voda")
        self.assertEqual(Z.tema_klipu(self.r(hladanie="")), "")


class TemaFilmu(unittest.TestCase):
    def test_najlepsia_tema(self):
        import iarchiv
        t, zh, _ = iarchiv.tema_filmu({"title": "San Francisco harbor and bridge", "subject": ["city"]}, "voda", "harbor")
        self.assertIn(t, ("mesto", "voda"))
        self.assertGreaterEqual(zh, iarchiv.MIN_ZHODA)
        # jeden tag v popise stačí (predtým 0.25 < 0.35 = falošné zamietnutie)
        self.assertGreaterEqual(iarchiv.tema_filmu({"description": "a quiet street"}, "mesto")[1], iarchiv.MIN_ZHODA)
        self.assertEqual(iarchiv.tema_filmu({"title": "Cooking at home"}, "noc", "night")[1], 0.0)


@unittest.skipUnless(HAVE_FF, "ffmpeg")
class Prelinacka(unittest.TestCase):
    def test_prelinacka_sa_najde_pohyb_nie(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            pre = d / "pre.mp4"
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=320x240:r=30:d=3",
                            "-f", "lavfi", "-i", "color=c=0xd0c020:s=320x240:r=30:d=3",
                            "-filter_complex", "[0][1]xfade=transition=fade:duration=1.2:offset=1", str(pre)], check=True)
            self.assertGreater(ZS.prelinacka(pre), 0)
            pan = d / "pan.mp4"
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=640x240:r=30:d=3",
                            "-vf", "crop=320:240:t*100:0", str(pan)], check=True)
            self.assertEqual(ZS.prelinacka(pan), 0.0)
