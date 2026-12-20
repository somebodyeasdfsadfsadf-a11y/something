import datetime as dt
import json
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest import mock
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import zabery  # noqa: E402

HAVE_FF = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))
STILL = {"jas": 0.15, "sytost": 0.1, "ostrost": 0.03, "pohyb": 0.005, "chvenie": 0.001}


def fr(n, jas=0.3, diff=0.01):
    return [{"jas": jas, "sytost": 0.2, "ostrost": 0.05, "diff": diff} for _ in range(n)]


class Temp(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.old = (zabery.ROOT, zabery.KAT, zabery.OWN_DIR, zabery.DB_PATH)
        zabery.ROOT, zabery.KAT = self.tmp, self.tmp / "footage" / "katalog"
        zabery.OWN_DIR, zabery.DB_PATH = self.tmp / "footage" / "vlastne", zabery.KAT / "katalog.sqlite"
        self.con = zabery.connect(zabery.DB_PATH)

    def tearDown(self):
        self.con.close()
        zabery.ROOT, zabery.KAT, zabery.OWN_DIR, zabery.DB_PATH = self.old
        shutil.rmtree(self.tmp, ignore_errors=True)

    def add(self, cid, zdroj="archive", niky="", hlas=None, stock=0.5, rodic="", text=""):
        f = self.tmp / "clips" / f"{cid}.mp4"
        f.parent.mkdir(exist_ok=True)
        f.write_bytes(b"x")
        zabery.upsert(self.con, {"id": cid, "subor": str(f), "zdroj": zdroj, "rodic": rodic, "sirka": 1080, "vyska": 1920,
                                 **STILL, "stock_skore": stock, "niky": niky, "nalady": "", "tagy": text, "hladanie": text})
        self.con.commit()
        if hlas is not None:
            zabery.vote(self.con, cid, hlas)


class TestLibraryImport(Temp):
    def test_importuje_hotove_klipy_bez_prestrihania_a_opakovane_ich_neimportuje(self):
        library = self.tmp / "footage" / "library"
        clip = library / "introvert" / "night" / "001.mp4"
        clip.parent.mkdir(parents=True)
        original = b"original-video-bytes"
        clip.write_bytes(original)
        metadata = {"dur": 15.0, "w": 1080, "h": 1920, "fps": 30.0}

        with mock.patch.object(zabery, "probe", return_value=metadata) as ffprobe, \
             mock.patch.object(zabery, "analyse_file", side_effect=AssertionError("import nemá dekódovať snímky")):
            self.assertEqual(zabery.cmd_import_library(self.con, library), 1)
            row = self.con.execute("SELECT * FROM klipy WHERE zdroj='library'").fetchone()
            self.assertIsNotNone(row)
            self.assertEqual(row["dlzka_s"], 15.0)
            self.assertEqual(row["subor"], "footage/library/introvert/night/001.mp4")
            self.assertEqual(row["rodic"], "")  # každý 15 s súbor je samostatný klip
            self.assertIn("introvert", row["niky"])
            self.assertEqual(clip.read_bytes(), original)  # nič sa neprekóduje ani nepresunie

            self.assertEqual(zabery.cmd_import_library(self.con, library), 0)
            self.assertEqual(ffprobe.call_count, 1)

    def test_importuje_aj_zmeneny_subor_ale_zachova_stabilne_id(self):
        library = self.tmp / "footage" / "library"
        clip = library / "rain" / "001.mp4"
        clip.parent.mkdir(parents=True)
        clip.write_bytes(b"first")
        metadata = {"dur": 15.0, "w": 1920, "h": 1080, "fps": 30.0}
        with mock.patch.object(zabery, "probe", return_value=metadata):
            self.assertEqual(zabery.cmd_import_library(self.con, library), 1)
            first = self.con.execute("SELECT id FROM klipy").fetchone()[0]
            clip.write_bytes(b"second-version-with-different-size")
            self.assertEqual(zabery.cmd_import_library(self.con, library), 1)
            second = self.con.execute("SELECT id FROM klipy").fetchone()[0]
            self.assertEqual(first, second)
            self.assertEqual(self.con.execute("SELECT COUNT(*) FROM klipy").fetchone()[0], 1)


class TestLibrarySource(Temp):
    def configure(self, library=True):
        (self.tmp / "config.yaml").write_text(
            "zabery:\n  kniznica: " + ("true" if library else "false") + "\n  vlastne: false\n  stock: false\n",
            encoding="utf-8",
        )

    def test_library_is_opt_in_source_and_can_be_disabled(self):
        self.configure(library=True)
        self.add("lib-1", zdroj="library", niky="introvert")
        self.add("arc-1", zdroj="archive", niky="introvert")
        self.add("own-1", zdroj="vlastne", niky="introvert")
        self.assertEqual({r["id"] for r in zabery.all_clips(self.con)}, {"lib-1", "arc-1"})

        self.configure(library=False)
        self.assertEqual({r["id"] for r in zabery.all_clips(self.con)}, {"arc-1"})

    def test_picker_prefers_library_and_does_not_mix_sources_in_one_video(self):
        self.configure(library=True)
        self.add("lib-1", zdroj="library", niky="introvert")
        self.add("lib-2", zdroj="library", niky="introvert")
        self.add("arc-1", zdroj="archive", niky="introvert")
        pk = zabery.Picker(self.con, seed="library-test", stock_podiel=0, kniznica_podiel=1)
        picked = pk.pick_video("introvert", 2)
        self.assertEqual(len(picked), 2)
        self.assertEqual({r["zdroj"] for r in picked}, {"library"})
        self.assertFalse(zabery.kompatibilne(picked[0], self.con.execute("SELECT * FROM klipy WHERE id='arc-1'").fetchone()))

    def test_scene_scan_skips_curated_library(self):
        self.add("lib-1", zdroj="library")
        self.add("arc-1", zdroj="archive")
        with mock.patch.object(zabery, "scene_strihy", return_value=[]) as scenes:
            self.assertEqual(zabery.klipy_so_strihom(self.con), set())
        self.assertEqual(scenes.call_count, 1)
        self.assertEqual(scenes.call_args.args[0].name, "arc-1.mp4")


class TestSegments(unittest.TestCase):
    def test_cut_and_split(self):
        f = fr(40) + [{"jas": 0.3, "sytost": 0.2, "ostrost": 0.05, "diff": 0.5}] + fr(20)
        segs = zabery.segments(f, clip_s=5, min_s=2)
        self.assertTrue(all(b - a >= 8 for a, b in segs))
        self.assertTrue(all(not (a <= 40 < b) for a, b in segs), "strih nesmie byť vnútri klipu")
        self.assertEqual(sum(b - a for a, b in segs), 60)

    def test_dark_pocket_dropped(self):
        segs = zabery.segments(fr(20) + fr(20, jas=0.0) + fr(20), clip_s=5, min_s=2)
        self.assertTrue(all(b <= 20 or a >= 40 for a, b in segs))

    def test_fade_in_out_trimmed(self):
        f = [{"jas": 0.05 + 0.025 * i, "sytost": 0.2, "ostrost": 0.05, "diff": 0.01} for i in range(8)]   # fade-in
        f += fr(40)
        f += [{"jas": 0.3 - 0.03 * i, "sytost": 0.2, "ostrost": 0.05, "diff": 0.01} for i in range(8)]   # fade-out
        (a, b), = zabery.segments(f, clip_s=60, min_s=2, fade=0.25)
        self.assertGreaterEqual(a, 6)
        self.assertLessEqual(b, len(f) - 4)
        (a2, b2), = zabery.segments(f, clip_s=60, min_s=2, fade=0)
        self.assertEqual((a2, b2), (0, len(f)))

    def test_short_dropped(self):
        self.assertEqual(zabery.segments(fr(5), clip_s=6, min_s=2.5), [])


class TestScoreTags(unittest.TestCase):
    def test_stock_score_order(self):
        phone = {"jas": 0.2, "sytost": 0.15, "ostrost": 0.03, "pohyb": 0.03, "chvenie": 0.02}
        gimbal = {"jas": 0.4, "sytost": 0.55, "ostrost": 0.12, "pohyb": 0.03, "chvenie": 0.001}
        own = zabery.stock_score(phone, "vlastne", 1080, 1920, 30)
        ad = zabery.stock_score(gimbal, "stock", 3840, 2160, 60, "cinematic drone city")
        self.assertLess(own, 0.3)
        self.assertGreater(ad, 0.7)

    def test_tags_from_folder(self):
        moods, niches = zabery.auto_tags(STILL, "bubny skuska1")
        self.assertIn("muzikanti", niches)
        self.assertIn("noc", moods)
        _, n2 = zabery.auto_tags({**STILL, "jas": 0.6}, "piatok_vecer klip")
        self.assertIn("piatok_vecer", n2)

    def test_glossy(self):
        self.assertTrue(zabery.is_glossy("Aerial drone shot of city"))
        self.assertFalse(zabery.is_glossy("rain window night"))


class TestStock(Temp):
    def tag(self, cid, ludia=0.0):
        self.con.execute("UPDATE klipy SET ext_json=? WHERE id=?", (json.dumps({"ludia": ludia, "tvar": 0, "deti": 0}), cid))
        self.con.commit()

    def zapni(self):
        (self.tmp / "config.yaml").write_text("zabery:\n  stock: true\n", encoding="utf-8")

    def test_stock_vypnuty_je_mimo_vsetkeho(self):
        for cid, z in (("pix1", "internet"), ("stk1", "stock"), ("arc1", "archive"), ("vl1", "vlastne")):
            self.add(cid, zdroj=z)
        self.assertEqual({r["id"] for r in zabery.all_clips(self.con)}, {"arc1", "vl1"})
        self.assertEqual({c["id"] for c in zabery.queue(self.con)}, {"arc1", "vl1"})
        self.assertEqual(zabery.counts(self.con)["spolu"], 2)
        self.assertEqual({r["id"] for r, _ in zabery.Picker(self.con, seed="x").clips}, {"arc1", "vl1"})

    def test_stock_zapnuty_len_bez_ludi(self):
        self.zapni()
        self.add("pix-ok", zdroj="internet"); self.tag("pix-ok", 0.0)
        self.add("pix-ludia", zdroj="internet"); self.tag("pix-ludia", 0.9)
        self.add("pix-nehodnoteny", zdroj="internet")
        self.assertEqual({r["id"] for r in zabery.all_clips(self.con)}, {"pix-ok"})

    def test_stock_podiel_20_percent(self):
        self.zapni()
        for i in range(10):
            self.add(f"s{i}", zdroj="internet"); self.tag(f"s{i}")
            self.add(f"a{i}", zdroj="archive")
        pk = zabery.Picker(self.con, seed="q", stock_podiel=0.2)
        z = [pk.pick_video("")[0]["zdroj"] for _ in range(20)]
        self.assertEqual(sum(x == "internet" for x in z), 4)

    def test_slova_s_nie_sa_vyradia(self):
        for i in range(5):
            self.add(f"d{i}", zdroj="internet", hlas=0, text="drone city")
        self.assertEqual(zabery.slova_hlasov(self.con)["drone"], (0, 5))
        qs = zabery.choose_queries(self.con, 1000, zabery.random.Random(1))
        self.assertTrue(all("drone" not in q.split() for _, q in qs))


class TestFilm(Temp):
    def clip(self, cid, film, jas=0.3):
        self.add(cid, zdroj="archive", rodic=film)
        self.con.execute("UPDATE klipy SET jas=? WHERE id=?", (jas, cid)); self.con.commit()

    def test_video_z_jedneho_filmu_a_doplnenie_podla_farby(self):
        for i in range(4):
            self.clip(f"a{i}", "ia:A", 0.30)
        for i in range(2):
            self.clip(f"b{i}", "ia:B", 0.31)
        for i in range(2):
            self.clip(f"c{i}", "ia:C", 0.80)
        pk = zabery.Picker(self.con, seed="s", vlastne_podiel=0, stock_podiel=0)
        v1 = pk.pick_video("", 3)
        self.assertEqual({r["rodic"] for r in v1}, {"ia:A"})          # film s dosť klipmi
        v2 = pk.pick_video("", 3)                                   # A už má 1 klip: doplní sa z najpodobnejšieho filmu B, nie C
        self.assertEqual(len(v2), 3)
        self.assertNotIn("ia:C", {r["rodic"] for r in v2})

    def test_skore_filmu_z_hlasov_a_preferencia(self):
        for i in range(4):
            self.clip(f"a{i}", "ia:A"); self.clip(f"b{i}", "ia:B")
        for i in range(3):
            zabery.vote(self.con, f"a{i}", 0)
            zabery.vote(self.con, f"b{i}", 1)
        zabery.vote(self.con, "a0", None)   # späť = odpočíta sa
        self.assertEqual(zabery.filmy_skore(self.con), {"ia:A": (0, 2), "ia:B": (3, 0)})
        self.assertTrue((zabery.ROOT / "strategy" / "filmy_skore.csv").exists())
        pk = zabery.Picker(self.con, seed="s", vlastne_podiel=0, stock_podiel=0, film_prieskum=0.0, min_p=0)
        self.assertEqual({r["rodic"] for r in pk.pick_video("", 1) + pk.pick_video("", 1)} , {"ia:B"})
        self.con.execute("DELETE FROM filmy"); self.con.commit()    # nový katalóg: skóre sa vráti z CSV
        self.assertEqual(zabery.filmy_skore(self.con)["ia:B"], (3, 0))

    def test_prepinac_vypnuty(self):
        for i in range(3):
            self.clip(f"a{i}", "ia:A"); self.clip(f"b{i}", "ia:B")
        pk = zabery.Picker(self.con, seed="s", vlastne_podiel=0, stock_podiel=0, jeden_film=False)
        self.assertEqual(len(pk.pick_video("", 3)), 3)


class TestPicker(Temp):
    def test_rejected_never_and_approved_first(self):
        self.add("a", niky="introvert", hlas=0, stock=0.1)
        self.add("b", niky="introvert", hlas=1, stock=0.6)
        self.add("c", niky="introvert", stock=0.6)
        pk = zabery.Picker(self.con, seed="x")
        picks = [pk.pick("introvert")["id"] for _ in range(4)]
        self.assertNotIn("a", picks)
        self.assertEqual(picks[0], "b")

    def test_every_third_own(self):
        for k in range(6):
            self.add(f"net{k}", niky="piatok_vecer", hlas=1, stock=0.2)
        self.add("vl-1", zdroj="vlastne", niky="muzikanti", stock=0.4)
        pk = zabery.Picker(self.con, seed="y")
        srcs = [pk.pick("piatok_vecer")["zdroj"] for _ in range(9)]
        for end in range(3, 10, 3):
            self.assertGreaterEqual(srcs[:end].count("vlastne"), end // 3, srcs)

    def test_new_own_source_waits_for_yes(self):
        self.add("net", niky="introvert", hlas=1, stock=0.1)
        self.add("vl-c", zdroj="vlastne", niky="introvert", stock=0.3, rodic="footage/vlastne/canvasdownloader_lavide_1.mp4")
        self.add("vl-d", zdroj="vlastne", niky="introvert", stock=0.3, rodic="footage/vlastne/canvasdownloader_lavide_2.mp4", hlas=1)
        self.add("vl-m", zdroj="vlastne", niky="introvert", stock=0.3, rodic="footage/vlastne/izba.mp4")
        pk = zabery.Picker(self.con, seed="q", potvrdit=["canvasdownloader"])
        ids = {c[0]["id"] for c in pk.clips}
        self.assertEqual(ids, {"net", "vl-d", "vl-m"})  # nehlasovaný Canvas čaká, ostatné vlastné idú ako doteraz

    def test_own_fit_preferred(self):
        self.add("net", niky="introvert", hlas=1, stock=0.1)
        self.add("vl-a", zdroj="vlastne", niky="introvert", stock=0.3, rodic="r1")
        self.add("vl-b", zdroj="vlastne", niky="introvert", stock=0.3, rodic="r2")
        pk = zabery.Picker(self.con, seed="z")
        first = [pk.pick("introvert")["id"] for _ in range(2)]
        self.assertEqual(sorted(first), ["vl-a", "vl-b"])

    def test_unvoted_low_p_skipped_after_votes(self):
        for k in range(6):
            self.add(f"good{k}", text="rain window", hlas=1, stock=0.3)
            self.add(f"bad{k}", text="drone city", hlas=0, stock=0.8)
        self.add("new-drone", text="drone city", stock=0.8)
        pk = zabery.Picker(self.con, seed="q", min_p=0.45)
        self.assertNotIn("new-drone", {r["id"] for r, _ in pk.clips})
        # predvolene (jedna vrstva filtra): neodhlasovaný klip je použiteľný hneď, model ho len radí
        self.assertIn("new-drone", {r["id"] for r, _ in zabery.Picker(self.con, seed="q").clips})

    def test_renderovanie_nevola_ziskavanie_novych_zaberov(self):
        self.add("ready", niky="introvert", hlas=1, text="night room")
        variants = [{"song": "s", "hook_id": "h", "clip": "old.mp4", "overlay": "text", "style": {"name": "x"},
                     "format": "archive|x", "video_id": "v", "caption_row": {"niche": "introvert"}}]
        cfg = {"_dir": self.tmp, "zabery": {"dopln_stock": True, "strihy": ["jeden"]}}
        with mock.patch.object(zabery, "cmd_zaloha", side_effect=AssertionError("render nesmie sťahovať")):
            out = zabery.apply_to_variants(cfg, variants, record=False, db=zabery.DB_PATH, build=False)
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["klip_id"], "ready")

    def test_apply_to_variants(self):
        self.add("vl-x", zdroj="vlastne", niky="introvert", stock=0.2)
        self.add("net", niky="introvert", hlas=1)
        vs = [{"song": "spaky", "hook_id": f"h{i}", "clip": "old.mp4", "overlay": f"t{i}", "style": {"name": "s"},
               "format": "stock|s", "zdroj": "stock", "video_id": f"v{i}", "caption_row": {"niche": "introvert"}} for i in range(3)]
        out = zabery.apply_to_variants({"_dir": self.tmp, "zabery": {"strihy": ["jeden"]}}, vs, record=True,
                                       db=zabery.DB_PATH, build=False)
        self.assertEqual(len(out), 3)
        self.assertTrue(all(v["strih"] == "jeden" and v["zaber_typ"] for v in out))
        log = (self.tmp / "strategy" / "zabery-log.csv").read_text(encoding="utf-8")
        self.assertIn("zaber_typ", log)
        self.assertEqual(len(log.strip().splitlines()), 4)
        self.assertTrue(all(v["clip"] != "old.mp4" for v in out))
        self.assertTrue(any(v["zdroj"] == "vlastne" for v in out))
        self.assertTrue(out[0]["format"].startswith(out[0]["zdroj"] + "|"))
        self.assertEqual(self.con.execute("SELECT COUNT(*) FROM pouzitia").fetchone()[0], 3)

    def test_no_catalog_is_noop(self):
        vs = [{"video_id": "v"}]
        self.assertIs(zabery.apply_to_variants({"_dir": self.tmp}, vs, db=self.tmp / "nic.sqlite"), vs)


class TestCuts(Temp):
    def test_cut_plan(self):
        self.assertEqual(zabery.cut_plan("jeden", 10), [10])
        self.assertEqual(zabery.cut_plan("dva", 10), [5, 5])
        r = zabery.cut_plan("rytmus", 12)
        self.assertEqual(len(r), 5)
        self.assertAlmostEqual(sum(r), 12)
        self.assertEqual(zabery.cut_plan("rytmus", 3), [3])

    def test_vzhlad(self):
        self.assertEqual(zabery.vzhlad("noc,pohyb,tlmene"), "noc-pohyb")
        self.assertEqual(zabery.vzhlad("den,pokoj"), "den-pokoj")

    def test_multi_cut_variants_same_look(self):
        for k in range(4):   # jedna téma (noc): do jedného videa idú len zábery, ktoré k sebe patria
            self.add(f"n{k}", niky="piatok_vecer", hlas=1, text="noc: night")
        vs = [{"song": "s", "hook_id": "h", "clip": "o", "overlay": f"t{i}", "style": {"name": "x"}, "format": "stock|x",
               "start": 0, "end": 10, "video_id": f"v{i}", "caption_row": {"niche": "piatok_vecer"}} for i in range(3)]
        out = zabery.apply_to_variants({"_dir": self.tmp}, vs, record=False, db=zabery.DB_PATH, build=False)
        by = {v["strih"]: v for v in out}
        self.assertEqual(set(by), {"jeden", "dva", "rytmus"})
        self.assertEqual(len(by["dva"]["klipy"].split(",")), 2)
        self.assertEqual(len(set(by["rytmus"]["klipy"].split(","))), 4, "rytmus bez opakovania, keď sú len 4 zábery")
        self.assertIn("montaze", by["dva"]["clip"])

    def test_visual_rating_import(self):
        self.add("k1", stock=0.8)
        self.add("k2", stock=0.8)
        f = self.tmp / "h.csv"
        f.write_text("id,niky,stock_skore,poznamka\nk1,introvert zle,0.1,mobilný pocit\n", encoding="utf-8")
        self.assertEqual(zabery.cmd_hodnotenie(self.con, f), 1)
        rows = {r["id"]: r for r in self.con.execute("SELECT * FROM klipy")}
        self.assertAlmostEqual(zabery.eff_stock(rows["k1"]), 0.45)
        self.assertEqual(rows["k1"]["vizual_niky"], "introvert")
        pk = zabery.Picker(self.con, seed="a")
        self.assertEqual(pk.pick("introvert")["id"], "k1")


class TestClipTagger(unittest.TestCase):
    def test_score_with_fake_embeddings(self):
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
        import clip_tagger as ct
        keys = ["amater", "stock"] + list(ct.FEATURE_PROMPTS)
        dim = len(keys)
        unit = lambda i: [1.0 if j == i else 0.0 for j in range(dim)]
        bank = {k: [unit(i)] for i, k in enumerate(keys)}
        img = [0.0] * dim
        img[keys.index("amater")] = 0.6
        img[keys.index("nastroje")] = 0.8
        st, feats, niky = ct.score(img, bank)
        self.assertLess(st, 0.5)
        self.assertEqual(max(feats, key=feats.get), "nastroje")
        self.assertIn("muzikanti", niky)


class TestClipOnnxPrep(unittest.TestCase):
    def test_preprocess_shape_and_range(self):
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
        import clip_tagger as ct
        from PIL import Image
        a = ct.preprocess(Image.new("RGB", (300, 520), (255, 255, 255)))
        self.assertEqual(a.shape, (3, 224, 224))
        self.assertAlmostEqual(float(a[0, 0, 0]), (1 - ct.MEAN[0]) / ct.STD[0], places=3)

    def test_normed(self):
        import numpy as np
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
        import clip_tagger as ct
        self.assertAlmostEqual(float(np.linalg.norm(ct.normed(np.array([[3.0, 4.0]])))), 1.0, places=5)


class TestLearning(Temp):
    def test_model_learns_from_votes(self):
        for k in range(10):
            self.add(f"r{k}", text="rain window phone", hlas=1)
            self.add(f"d{k}", text="drone aerial city", hlas=0)
        self.add("new-rain", text="rain window phone")
        self.add("new-drone", text="drone aerial city")
        rows = {r["id"]: r for r in self.con.execute("SELECT * FROM klipy")}
        m = zabery.Model().fit(list(rows.values()))
        self.assertGreater(m.p(rows["new-rain"]), 0.6)
        self.assertLess(m.p(rows["new-drone"]), 0.4)

    def test_queue_and_bandit(self):
        for k in range(5):
            self.add(f"r{k}", text="rain window", hlas=1)
            self.add(f"x{k}", text="tram window night", hlas=0)
        self.add("cand1", text="rain window")
        self.add("cand2", text="tram window night")
        q = zabery.queue(self.con)
        self.assertEqual([c["id"] for c in q][0], "cand1")
        self.assertEqual(len(q), 2)
        import random
        wins = sum(zabery.choose_queries(self.con, 30, random.Random(s))[:20].count(("zly_den", "rain window")) for s in range(20))
        self.assertGreater(wins, 0)

    def test_manual_tags_survive_reimport(self):
        self.add("k", niky="introvert")
        zabery.vote(self.con, "k", 1, ["muzikanti"])
        zabery.upsert(self.con, {"id": "k", "subor": "s", "zdroj": "internet", "niky": "introvert"})
        r = self.con.execute("SELECT niky, hlas FROM klipy WHERE id='k'").fetchone()
        self.assertEqual((r["niky"], r["hlas"]), ("muzikanti", 1))


class TestServer(Temp):
    def test_vote_roundtrip(self):
        self.add("c1")
        srv = zabery.make_server(zabery.DB_PATH, 0)
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        base = f"http://127.0.0.1:{srv.server_address[1]}"
        try:
            self.assertIn("ÁNO", urllib.request.urlopen(base + "/").read().decode())
            front = json.loads(urllib.request.urlopen(base + "/api/front").read())
            self.assertEqual(front["front"][0]["id"], "c1")
            req = urllib.request.Request(base + "/api/hlas", data=json.dumps({"id": "c1", "hlas": 1, "niky": ["introvert", "zle"]}).encode(),
                                         headers={"Content-Type": "application/json"})
            self.assertEqual(json.loads(urllib.request.urlopen(req).read())["ano"], 1)
            vid = urllib.request.urlopen(urllib.request.Request(base + "/video/c1", headers={"Range": "bytes=0-0"}))
            self.assertEqual(vid.status, 206)
        finally:
            srv.shutdown(); srv.server_close()
        r = zabery.connect(zabery.DB_PATH).execute("SELECT hlas, niky FROM klipy WHERE id='c1'").fetchone()
        self.assertEqual((r["hlas"], r["niky"]), (1, "introvert"))


class TestRychleHlasovanie(Temp):
    def test_log_features_skip_export(self):
        self.add("c1", text="more vlny"); self.add("c2"); self.add("c3")
        zabery.vote(self.con, "c1", 1, None, ms=900, p=0.62)
        zabery.vote(self.con, "c2", 0, None, ms=400, p=0.2)
        zabery.vote(self.con, "c3", None, None, skip=True, ms=100)   # preskočenie nemení klip
        zabery.vote(self.con, "c2", None)                              # späť
        zabery.vote(self.con, "c2", 1, None, ms=300)
        self.assertIsNone(self.con.execute("SELECT hlas FROM klipy WHERE id='c3'").fetchone()["hlas"])
        out = zabery.export_hlasy(self.con, self.tmp / "e.csv")
        import csv
        rows = {r["klip"]: r for r in csv.DictReader(open(out, encoding="utf-8"))}
        self.assertEqual(set(rows), {"c1", "c2"})
        self.assertEqual((rows["c1"]["hlas"], rows["c1"]["ms"], rows["c2"]["hlas"]), ("1", "900", "1"))
        self.assertIn("w=more", json.loads(rows["c1"]["priznaky"]))

    def test_keys_in_page_and_skip_api(self):
        self.add("c1")
        page = zabery.page_html().decode()
        for k in ("'d'", "'a'", "'s'", "'w'", "'q'"):
            self.assertIn(f"k=={k}", page.replace("===", "=="))
        srv = zabery.make_server(zabery.DB_PATH, 0)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{srv.server_address[1]}"
        try:
            req = urllib.request.Request(base + "/api/hlas", data=json.dumps({"id": "c1", "preskoc": True, "ms": 50}).encode(),
                                         headers={"Content-Type": "application/json"})
            self.assertEqual(json.loads(urllib.request.urlopen(req).read())["zostava"], 1)
        finally:
            srv.shutdown(); srv.server_close()


@unittest.skipUnless(HAVE_FF, "ffmpeg nie je nainštalovaný")
class TestImport(Temp):
    def test_import_cuts_and_tags(self):
        d = zabery.OWN_DIR / "bubny"
        d.mkdir(parents=True)
        src = d / "skuska.mp4"
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=360x640:rate=30:duration=7",
                        "-f", "lavfi", "-i", "color=c=0x303060:size=360x640:rate=30:duration=7",
                        "-filter_complex", "[1]noise=alls=40:allf=t[b];[0][b]concat=n=2:v=1[v]", "-map", "[v]",
                        "-c:v", "libx264", "-preset", "ultrafast", str(src)], check=True)
        n = zabery.cmd_import(self.con, clip_s=3.5)
        self.assertGreaterEqual(n, 2)
        rows = self.con.execute("SELECT * FROM klipy").fetchall()
        self.assertTrue(all(r["zdroj"] == "vlastne" and "muzikanti" in r["niky"] for r in rows))
        self.assertTrue(all(zabery.absf(r["subor"]).exists() for r in rows))
        self.assertTrue(all(r["vyska"] > r["sirka"] for r in rows))
        self.assertEqual(zabery.cmd_import(self.con), 0, "nezmenené video sa druhýkrát nereže")
        sheets = zabery.cmd_snimky(self.con)
        self.assertTrue(sheets and sheets[0].exists())
        self.assertIn("vl-", (zabery.KAT / "snimky" / "hodnotenie-vzor.csv").read_text())
        rows = self.con.execute("SELECT * FROM klipy").fetchall()
        files = [(zabery.absf(r["subor"]), 1.5) for r in rows[:3]]
        m = self.tmp / "m.mp4"
        self.assertTrue(zabery.montage(files, m, 360, 640))
        self.assertAlmostEqual(zabery.probe(m)["dur"], 4.5, delta=0.2)
        txt = zabery.cmd_stav(self.con)
        self.assertIn("muzikanti", txt)
        self.assertTrue((zabery.KAT / "CO-NATOCIT.md").exists())


class TestVeto(Temp):
    def test_zamietnute_prezije_vynulovany_stlpec(self):
        self.add("a")
        self.add("b")
        zabery.vote(self.con, "a", 0)
        zabery.vote(self.con, "b", 0)
        zabery.vote(self.con, "b", None)   # späť = už nie je zamietnutý
        self.con.execute("UPDATE klipy SET hlas=NULL")   # napr. nový katalóg bez stĺpca hlas
        self.con.commit()
        self.assertEqual(zabery.zamietnute(self.con), {"a"})
        self.assertEqual(zabery.zamietnute_z_db(zabery.DB_PATH), {"a"})
        self.assertEqual([r["id"] for r in zabery.all_clips(self.con)], ["b"])

    def test_ludia_su_tvrdy_filter_ale_vlastne_nie(self):
        self.add("p")
        self.add("o")
        self.add("v", zdroj="vlastne")
        self.add("nt")   # bez CLIP tagov
        self.add("d")    # dieťa: zakázané vždy
        for cid, j in (("p", {"ludia": 0.4, "deti": 0}), ("o", {"ludia": 0.05, "tvar": 0.02, "deti": 0}), ("v", {"tvar": 0.9}),
                       ("d", {"deti": 0.6})):
            self.con.execute("UPDATE klipy SET ext_json=? WHERE id=?", (json.dumps(j), cid))
        self.con.commit()
        self.assertEqual(zabery.s_ludmi(self.con, 0.25) - {"nt"}, {"p", "d"})   # prah ľudí zapnutý v config.yaml
        self.assertEqual(zabery.s_ludmi(self.con) - {"nt"}, {"d"})              # predvolene ľudia povolení, deti nie
        self.con.execute("UPDATE klipy SET ext_json=? WHERE id='nt'", (json.dumps({"ludia": 0.0}),))   # CLIP z čias pred príznakom deti
        self.con.commit()
        self.assertIn("nt", zabery.s_ludmi(self.con))                           # bez príznaku deti = nehodnotený, nevyberie sa
        self.assertEqual(zabery.zamietnute_z_db(zabery.DB_PATH, 0.25) - {"nt"}, {"p", "d"})

    def test_bez_pouzitelnych_klipov_nevrati_zamietnuty(self):
        self.add("a", hlas=0)
        f = self.tmp / "clips" / "a.mp4"
        out = zabery.apply_to_variants({"_dir": self.tmp}, [{"clip": str(f), "video_id": "v"}], build=False)
        self.assertEqual(out, [])


if __name__ == "__main__":
    unittest.main()


class TestLibraryImportHlasky(Temp):
    def test_prazdny_a_nepodporovany_obsah_sa_vysvetli(self):
        import io
        from contextlib import redirect_stdout
        library = self.tmp / "footage" / "library"
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(zabery.cmd_import_library(self.con, library), 0)
        self.assertTrue(library.is_dir(), "chýbajúci priečinok knižnice sa má vytvoriť")
        self.assertIn("vytvoril som ho", out.getvalue())
        (library / "noc").mkdir()
        (library / "noc" / "a.txt").write_text("x")
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(zabery.cmd_import_library(self.con, library), 0)
        self.assertIn(".txt", out.getvalue())
        self.assertIn("nie sú žiadne videá", out.getvalue())

    def test_stare_formaty_sa_importuju(self):
        library = self.tmp / "footage" / "library" / "noc"
        library.mkdir(parents=True)
        for ext in (".avi", ".mpg", ".wmv"):
            (library / f"klip{ext}").write_bytes(b"x")
        with mock.patch.object(zabery, "probe", return_value={"dur": 8.0, "w": 720, "h": 576, "fps": 25.0}):
            self.assertEqual(zabery.cmd_import_library(self.con, library.parent), 3)
