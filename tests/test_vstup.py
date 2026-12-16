"""Vstup: dlhé video -> klipy 5–10 s na výšku (zabery.cmd_vstup) + varianty a ich nepoužívanie dvakrát."""
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import zabery  # noqa: E402
from test_zabery import HAVE_FF, STILL, Temp, fr  # noqa: E402


class TestSegmentyBlur(unittest.TestCase):
    def test_max_dlzka_a_rozmazanie(self):
        # 24 s ostrého obrazu -> kúsky 5–10 s, nikdy dlhšie
        segs = zabery.segments(fr(96), clip_s=7, min_s=5, max_s=10)
        self.assertTrue(segs and all(5 <= (b - a) / zabery.AFPS <= 10 for a, b in segs), segs)
        # rozmazaný úsek (ostrosť 10x nižšia) sa vyradí, zostanú len ostré kusy >= 5 s
        blurred = [{"jas": 0.3, "sytost": 0.2, "ostrost": 0.005, "diff": 0.01} for _ in range(40)]
        segs = zabery.segments(fr(40) + blurred + fr(40), clip_s=7, min_s=5, max_s=10, blur=0.45)
        self.assertTrue(segs)
        for a, b in segs:
            self.assertFalse(40 <= a < 80 or 40 < b <= 80, f"rozmazaný kus {a}-{b} zostal")


class TestSkupina(Temp):
    def test_varianty_su_jedna_skupina(self):
        self.assertEqual(zabery.skupina("vl-ab12cd-03-v2"), "vl-ab12cd-03")
        self.assertEqual(zabery.skupina("vl-ab12cd-03"), "vl-ab12cd-03")
        self.assertEqual(zabery.skupina("pixabay-5715"), "pixabay-5715")

    def test_variant_toho_isteho_kusku_sa_neopakuje(self):
        for g in ("a", "b", "c"):
            for v in ("", "-v1", "-v2"):
                self.add(f"vl-{g}-01{v}", zdroj="vlastne", niky="introvert", rodic=f"r{g}")
        pk = zabery.Picker(self.con, seed="s")
        ids = [pk.pick("introvert")["id"] for _ in range(3)]
        self.assertEqual(len({zabery.skupina(i) for i in ids}), 3, ids)

    def test_podiel_vlastnych(self):
        self.add("vl-1", zdroj="vlastne", niky="", rodic="r1")
        for k in range(6):
            self.add(f"net{k}", hlas=1, niky="introvert")
        pk = zabery.Picker(self.con, seed="p", vlastne_podiel=1.0)
        src = [pk.pick_video("introvert", 1)[0]["zdroj"] for _ in range(3)]
        self.assertEqual(src[0], "vlastne")  # 100 % = hneď prvé video vlastné


@unittest.skipUnless(HAVE_FF, "ffmpeg nie je nainštalovaný")
class TestVstupFfmpeg(Temp):
    def make_video(self, f: Path):
        # 8 s ostrý šum, 3 s čierna, 8 s ostrý šum (iný zdroj = tvrdý strih), 16:9 480p
        parts = []
        for i, (src, d) in enumerate([("testsrc2=size=640x360:rate=30", 8), ("color=c=black:size=640x360:rate=30", 3),
                                      ("mandelbrot=size=640x360:rate=30", 8)]):
            p = self.tmp / f"p{i}.mp4"
            subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", src, "-t", str(d), "-pix_fmt", "yuv420p", str(p)], check=True)
            parts.append(p)
        lst = self.tmp / "l.txt"
        lst.write_text("".join(f"file '{p}'\n" for p in parts))
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(lst), "-c", "copy", str(f)], check=True)

    def test_dlhe_video_na_klipy(self):
        vstup = self.tmp / "footage" / "vstup"
        vstup.mkdir(parents=True)
        src = vstup / "introvert" / "klip.mp4"
        src.parent.mkdir()
        self.make_video(src)
        n = zabery.cmd_vstup(self.con, {"vstup": {"varianty": 1}}, vstup, min_free_gb=0)
        self.assertGreaterEqual(n, 2)
        rows = self.con.execute("SELECT * FROM klipy WHERE zdroj='vlastne'").fetchall()
        self.assertEqual(len(rows), n)
        for r in rows:
            pr = zabery.probe(Path(r["subor"]) if Path(r["subor"]).is_absolute() else self.tmp / r["subor"])
            self.assertEqual((pr["w"], pr["h"]), (1080, 1920))
            self.assertTrue(4.4 <= pr["dur"] <= 10.6, pr["dur"])
            self.assertIn("introvert", r["tagy"])
            self.assertTrue(r["rodic"].endswith("klip.mp4"))
        self.assertTrue(any(r["id"].endswith("-v1") for r in rows), "chýba variant")
        # čierny úsek sa nedostal do klipov: žiadny klip nie je tmavý
        self.assertTrue(all(r["jas"] > 0.03 for r in rows))
        # zdroj sa presunul, druhé spustenie nič nespraví
        self.assertFalse(src.exists())
        self.assertTrue((vstup / "spracovane" / "introvert" / "klip.mp4").exists())
        self.assertEqual(zabery.cmd_vstup(self.con, {}, vstup, min_free_gb=0), 0)

    def test_auto_vstup_bez_priecinka(self):
        self.assertEqual(zabery.auto_vstup({"_dir": self.tmp}), 0)


if __name__ == "__main__":
    unittest.main()


class TestUcetAKategorie(Temp):
    CFG = {"publish": {"buffer": {"ucty": [{"nazov": "tt-a", "niky": ["introvert"]}, {"nazov": "tt-h", "niky": ["sk_cz_hudba"]}]}},
           "zabery": {"strihy": ["jeden"], "dopln_stock": False}}

    def vs(self, n, niche="introvert", klipy=1):
        return [{"song": "s", "hook_id": f"h{i}", "clip": "o", "overlay": f"t{i}", "style": {"name": "x", "strih_klipy": klipy},
                 "format": "stock|x", "start": 0, "end": 12, "video_id": f"{niche}{i}", "caption_row": {"niche": niche}} for i in range(n)]

    def test_na_ucte_sa_zaber_neopakuje_a_radsej_menej_videi(self):
        # zostrih do rytmu: 12 s úryvok = 8 záberov (~1,4 s), 16 záberov jednej témy stačí presne na 2 videá
        for k in range(16):
            self.add(f"s{k}", niky="introvert", hlas=1, text="mesto: city")
        cfg = {"_dir": self.tmp, **self.CFG}
        a = zabery.apply_to_variants(cfg, self.vs(2, klipy=2), record=True, db=zabery.DB_PATH, build=False)
        self.assertEqual(len(a), 2)
        self.assertTrue(all(len(v["klipy"].split(",")) == 8 for v in a), [v["klipy"] for v in a])
        # 16 záberov je minutých: ďalšie video na tom istom účte sa nevyrobí
        b = zabery.apply_to_variants(cfg, self.vs(3, klipy=2), record=True, db=zabery.DB_PATH, build=False)
        self.assertEqual(b, [])
        self.assertEqual(zabery.cerstve_na_ucet(cfg, self.con, zabery.DB_PATH)["tt-a"], 0)
        # iný účet tie isté zábery smie použiť
        self.con.execute("UPDATE klipy SET niky='introvert,sk_cz_hudba'")
        self.con.commit()
        c = zabery.apply_to_variants(cfg, self.vs(1, niche="sk_cz_hudba"), record=True, db=zabery.DB_PATH, build=False)
        self.assertEqual(len(c), 1)

    def test_v_jednej_davke_sa_zaber_na_ucte_neopakuje(self):
        for k in range(6):
            self.add(f"s{k}", niky="introvert", hlas=1)
        cfg = {"_dir": self.tmp, **self.CFG}
        out = zabery.apply_to_variants(cfg, self.vs(6), record=False, db=zabery.DB_PATH, build=False)
        ids = [v["klip_id"] for v in out]
        self.assertEqual(len(ids), len(set(ids)))

    def test_rytmus_bez_dost_zaberov_sa_nevyrobi(self):
        self.add("s0", niky="introvert", hlas=1)
        cfg = {"_dir": self.tmp, **self.CFG}
        self.assertEqual(zabery.apply_to_variants(cfg, self.vs(1, klipy=4), record=False, db=zabery.DB_PATH, build=False), [])

    def test_kapelove_len_pre_hudobne_niky(self):
        self.add("vl-k", zdroj="vlastne", niky="", rodic="footage/vstup/spracovane/kapelove/skuska.mp4")
        self.add("vl-a", zdroj="vlastne", niky="", rodic="footage/vstup/spracovane/ambientne/izba.mp4")
        pk = zabery.Picker(self.con, seed="k")
        self.assertEqual({r["id"] for r in (pk.pick("introvert") for _ in range(4)) if r}, {"vl-a"})
        self.assertIn("vl-k", {pk.pick("sk_cz_hudba")["id"] for _ in range(6)})
