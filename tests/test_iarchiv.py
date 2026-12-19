import json
import shutil
import subprocess
import sys
import tempfile
import sqlite3
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import iarchiv  # noqa: E402
import zabery  # noqa: E402

HAVE_FF = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))
PD = "http://creativecommons.org/licenses/publicdomain/"


def files(h=480, size=60_000_000, length="600"):
    return [{"name": "x.mp4", "width": 640, "height": h, "size": str(size), "length": length},
            {"name": "x.ogv", "width": 400, "height": 300, "size": "1000", "length": "600"}]


class TestLicence(unittest.TestCase):
    def test_prelinger_ok(self):
        self.assertEqual(iarchiv.licence_check({"collection": ["prelinger", "moviesandfilms"], "licenseurl": PD})[0], "kolekcia")
        self.assertEqual(iarchiv.licence_check({"collection": "prelinger"})[0], "kolekcia")

    def test_prelinger_with_other_licence_skipped(self):
        self.assertIsNone(iarchiv.licence_check({"collection": "prelinger", "licenseurl": "https://creativecommons.org/licenses/by/4.0/"}))

    def test_user_pd_needs_old_year(self):
        self.assertEqual(iarchiv.licence_check({"licenseurl": PD, "year": 1927})[0], "pd-url")
        self.assertIsNone(iarchiv.licence_check({"licenseurl": PD, "year": 1975}))
        self.assertIsNone(iarchiv.licence_check({"licenseurl": PD}))
        self.assertEqual(iarchiv.licence_check({"licenseurl": "https://creativecommons.org/publicdomain/zero/1.0/", "date": "1910-05-01"})[0], "pd-url")

    def test_cc_by_and_none_skipped(self):
        for m in ({"licenseurl": "http://creativecommons.org/licenses/by/3.0/", "year": 1920},
                  {"licenseurl": "http://creativecommons.org/licenses/by-sa/3.0/", "year": 1920}, {"year": 1920}):
            self.assertIsNone(iarchiv.licence_check(m))


class TestJudge(unittest.TestCase):
    def md(self, **kw):
        meta = {"collection": "prelinger", "title": "Manhattan Waterfront", "year": 1950}
        meta.update(kw.pop("meta", {}))
        return {"metadata": meta, "files": kw.get("files", files())}

    def test_ok(self):
        st, info = iarchiv.judge("a", self.md())
        self.assertEqual(st, "ok")
        self.assertEqual(info["dur"], 600)

    def test_skips(self):
        for md, why in [(self.md(meta={"title": "Beer commercial 1950"}), "nevhodný"),
                        (self.md(files=files(h=240)), "mp4"),
                        (self.md(files=files(length="10")), "krátky"),
                        (self.md(files=files(size=3_000_000)), "tok"),
                        (self.md(meta={"collection": "x", "licenseurl": PD, "year": 1999}), "licencia")]:
            st, info = iarchiv.judge("a", md)
            self.assertEqual(st, "skip")
            self.assertIn(why, info["dovod"])

    def test_length_parse(self):
        self.assertEqual(iarchiv.length_s("1:30"), 90)
        self.assertEqual(iarchiv.length_s("00:01:30"), 90)
        self.assertEqual(iarchiv.length_s(None), 0)


class Resp:
    def __init__(self, data=None, path=None):
        self.data, self.path = data, path

    def json(self):
        return self.data

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def iter_content(self, n):
        yield Path(self.path).read_bytes()


class FakeHttp:
    def __init__(self, video):
        self.video, self.calls = video, []

    def get(self, url, **kw):
        self.calls.append(url)
        if "advancedsearch" in url:
            return Resp({"response": {"docs": [{"identifier": "film_a"}, {"identifier": "film_b"}]}})
        if "/metadata/" in url:
            ident = url.rsplit("/", 1)[1]
            meta = {"collection": "prelinger", "title": "City street night rain window streetcar river forest scenic 1950", "subject": ["night", "rain", "window", "river", "forest"], "year": 1950, "creator": "Someone"}
            if ident == "film_b":
                meta["title"] = "Whiskey advertisement"
            return Resp({"metadata": meta, "files": [{"name": f"{ident}.mp4", "width": 640, "height": 480, "size": "9000000", "length": "60"}]})
        return Resp(path=self.video)


class Temp(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.old = (zabery.ROOT, zabery.KAT, zabery.DB_PATH)
        zabery.ROOT, zabery.KAT = self.tmp, self.tmp / "footage" / "katalog"
        zabery.DB_PATH = zabery.KAT / "katalog.sqlite"
        self.con = zabery.connect(zabery.DB_PATH)
        import fronta   # test nesmie čakať na skutočný zámok databázy, ktorý drží bežiaci panel
        self.old_fronta = (fronta.SUBOR, fronta.INFO)
        fronta.SUBOR, fronta.INFO = self.tmp / "db.lock", self.tmp / "db.info"

    def tearDown(self):
        self.con.close()
        zabery.ROOT, zabery.KAT, zabery.DB_PATH = self.old
        import fronta
        fronta.SUBOR, fronta.INFO = self.old_fronta
        shutil.rmtree(self.tmp, ignore_errors=True)


@unittest.skipUnless(HAVE_FF, "ffmpeg")
class TestRun(Temp):
    def make_video(self):
        f = self.tmp / "src.mp4"
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=640x480:rate=10:duration=60",
                        "-pix_fmt", "yuv420p", str(f)], check=True)
        return f

    def test_end_to_end(self):
        http = FakeHttp(self.make_video())
        n = iarchiv.cmd_ia(self.con, pridaj=4, pauza=0, seed=1, http=http, per_film=2, max_filmov=5)
        self.assertGreaterEqual(n, 1)
        rows = self.con.execute("SELECT * FROM klipy WHERE zdroj='archive'").fetchall()
        self.assertEqual(len(rows), n)
        r = rows[0]
        self.assertEqual((r["sirka"], r["vyska"]), (640, 480))  # celý zdroj bez orezu na 9:16
        self.assertEqual(r["kredit"], 0)
        self.assertIn("Public domain", r["licencia"])
        self.assertTrue(r["rodic"].startswith("ia:film_"))
        st = {r["id"]: (r["stav"], r["dovod"]) for r in self.con.execute("SELECT * FROM ia_filmy")}
        self.assertEqual(st["film_b"][0], "preskoceny")     # reklama sa nesmie použiť
        self.assertEqual(iarchiv.pocet_klipov(self.con), n)
        # druhý beh nesťahuje ten istý film znova
        before = len(http.calls)
        iarchiv.cmd_ia(self.con, pridaj=4, pauza=0, seed=1, http=http, max_filmov=5)
        self.assertFalse([c for c in http.calls[before:] if c.endswith(".mp4")])
        self.assertFalse((zabery.KAT / "ia_raw" / "film_a.mp4").exists(), "surový film sa maže")


@unittest.skipUnless(HAVE_FF, "ffmpeg")
class TestZapisFilmu(Temp):
    """Regresia (po PR 83 hľadanie ticho padalo): zápis filmu do ia_filmy musí fungovať na novej aj na starej schéme tabuľky."""

    def video(self):
        f = self.tmp / "src.mp4"
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=640x480:rate=10:duration=60",
                        "-pix_fmt", "yuv420p", str(f)], check=True)
        return f

    def test_stara_schema_sa_doplni_a_zapis_prejde(self):
        self.con.execute("DROP TABLE IF EXISTS ia_filmy")
        self.con.execute(iarchiv.SCHEMA)   # stará tabuľka bez stĺpcov zhoda, tagy, kolekcia
        self.con.commit()
        n = iarchiv.cmd_ia(self.con, pridaj=2, pauza=0, seed=1, http=FakeHttp(self.video()), per_film=2, max_filmov=5)
        self.assertGreaterEqual(n, 1)
        r = self.con.execute("SELECT stav, kolekcia, zhoda, tagy, klipov FROM ia_filmy WHERE id='film_a'").fetchone()
        self.assertEqual(r[0], "ok")
        self.assertTrue(r[1] and r[2] is not None and r[3] and r[4] == n)

    def test_db_zamok_sa_pocas_stahovania_nedrzi(self):
        import fronta
        video, drzane = self.video(), []

        class Http(FakeHttp):
            def get(self, url, **kw):
                if url.endswith(".mp4"):
                    drzane.append(fronta.drzi())   # zámok nesmie držať hľadanie počas sťahovania
                return super().get(url, **kw)

        iarchiv.cmd_ia(self.con, pridaj=2, pauza=0, seed=1, http=Http(video), per_film=2, max_filmov=5)
        self.assertTrue(drzane)
        self.assertEqual([d for d in drzane if d], [])


class TestPickerUcet(Temp):
    def add(self, cid, zdroj="archive"):
        f = self.tmp / f"{cid}.mp4"
        f.write_bytes(b"x")
        zabery.upsert(self.con, {"id": cid, "subor": str(f), "zdroj": zdroj, "sirka": 1080, "vyska": 1920, "jas": 0.3, "sytost": 0.2,
                                 "ostrost": 0.05, "pohyb": 0.01, "chvenie": 0.001, "stock_skore": 0.4, "niky": "", "nalady": "",
                                 "tagy": "", "hladanie": "", "rodic": cid})
        self.con.commit()

    def test_pixabay_only_fallback(self):
        self.add("a1")
        self.add("pixabay-1", "stock")
        for seed in range(8):
            self.assertEqual(zabery.Picker(self.con, seed=str(seed)).pick("")["id"], "a1")

    def test_fallback_runs_only_when_archive_short(self):
        calls = []
        (zabery.ROOT / "config.yaml").write_text("zabery:\n  stock: true\n", encoding="utf-8")
        old = zabery.cmd_stiahni
        zabery.cmd_stiahni = lambda con, n=30: calls.append(n) or 0
        try:
            zabery.cmd_zaloha(self.con)
            self.assertEqual(calls, [30], "bez klipov z Archive sa záloha spustí")
            for i in range(zabery.ZALOHA_POD):
                self.add(f"ia-{i}")
                self.con.execute("UPDATE klipy SET poskytovatel='internet-archive' WHERE id=?", (f"ia-{i}",))
            self.con.commit()
            zabery.cmd_zaloha(self.con)
            self.assertEqual(calls, [30], "s dosť klipmi z Archive sa záloha nespúšťa")
        finally:
            zabery.cmd_stiahni = old


class TestObsahFilmu(unittest.TestCase):
    def test_predfilter_komedia_von_dokument_dnu(self):
        self.assertFalse(iarchiv.predfilter({"title": "A funny comedy starring Joe", "subject": ["city"]})[0])
        self.assertTrue(iarchiv.predfilter({"title": "Scenic city traffic", "subject": ["documentary"]})[0])
        self.assertTrue(iarchiv.predfilter({"title": "Untitled reel"})[0])  # skóre 0 (žiadne slovo) = neutrálny, prejde

    def test_zhoda_s_temou(self):
        self.assertEqual(iarchiv.zhoda_tem({"title": "Night traffic", "subject": ["street", "neon"]}, "noc", "night")[0], 1.0)
        self.assertEqual(iarchiv.zhoda_tem({"title": "Cooking at home"}, "noc", "night")[0], 0.0)
        self.assertLess(iarchiv.zhoda_tem({"description": "a quiet street"}, "ulica")[0], 1.0)


class TestMarkPoDoplneniStlpcov(Temp):
    def test_mark_funguje_aj_po_alter_table(self):
        self.con.execute(iarchiv.SCHEMA)
        iarchiv.zapis_zhodu(self.con, "x", 0.5, "city")       # pridá stĺpce zhoda a tagy
        iarchiv.mark(self.con, "film_1", "ok", "dôvod", 3, "mesto")   # predtým: table ia_filmy has 8 columns but 6 values
        self.assertEqual(self.con.execute("SELECT klipov FROM ia_filmy WHERE id='film_1'").fetchone()[0], 3)


class TestBadSlova(unittest.TestCase):
    def test_bez_falosnych_zhod(self):
        # 2026-12-16: slová vyradia len zjavne nevhodné; deti, fajčenie, vojnu a pod. posudzuje CLIP na zábere
        for ok in ("zoom lens over the city", "factory smoke at dusk", "zoology lecture on rivers", "Software in Essex",
                   "a man smoking", "child playing", "F-22 fighter jet flight", "school of fish in the ocean"):
            self.assertFalse(iarchiv.bad_content({"title": ok}), ok)
        self.assertFalse(iarchiv.bad_content({"title": "Air travel", "description": "commercial aviation over the city"}))
        for bad in ("Beer commercial 1950", "xxx video", "Nazi rally", "Movie trailer"):
            self.assertTrue(iarchiv.bad_content({"title": bad}), bad)

    def test_nasa_scifiles_nie_je_zamietnuty_slovami(self):
        m = {"title": "NASA Sci Files - The Case of the Galactic Vacation", "description": "Tree house detectives, kids and students learn about space, school"}
        self.assertFalse(iarchiv.bad_content(m))

    def test_oznac_na_preposudenie_raz(self):
        con = sqlite3.connect(":memory:")
        con.execute(iarchiv.SCHEMA)
        iarchiv._stlpce(con)
        for i, d in (("a", "nevhodný obsah (reklama, ľudia v ťažkej téme, alkohol ...)"), ("b", "čiernobiely náhľad (0.05)"),
                     ("c", "licencia: žiadna"), ("d", "žiadne mp4 s výškou >= 480")):
            con.execute("INSERT INTO ia_filmy(id, stav, dovod) VALUES(?,?,?)", (i, "preskoceny", d))
        con.execute("CREATE TABLE obsah_vyradene(id TEXT PRIMARY KEY, film TEXT, dovod TEXT)")
        con.execute("INSERT INTO obsah_vyradene VALUES('k1','a','obsah: skóre -2')")
        self.assertEqual(iarchiv.oznac_na_preposudenie(con), 3)
        self.assertEqual(iarchiv.oznac_na_preposudenie(con), 0)
        self.assertEqual({r[0] for r in con.execute("SELECT id FROM ia_filmy WHERE stav='znova'")}, {"a", "b", "d"})
        self.assertEqual(con.execute("SELECT COUNT(*) FROM obsah_vyradene").fetchone()[0], 0)

    def test_titulkove_slova_nezamietaju(self):
        m = {"title": "Summer in the City", "description": "A musical short. Directed by J. Smith, starring the cast of ..."}
        ok, skore, _ = iarchiv.predfilter(m)
        self.assertTrue(ok, skore)

    def test_titulky_spatne_vratia_filmy_aj_klipy(self):
        con = sqlite3.connect(":memory:")
        con.execute(iarchiv.SCHEMA)
        iarchiv._stlpce(con)
        con.execute("CREATE TABLE migracie(nazov TEXT PRIMARY KEY, cas TEXT)")
        for m, _ in iarchiv.MIGRACIE[:-1]:
            con.execute("INSERT INTO migracie VALUES(?, '')", (m,))
        con.execute("INSERT INTO ia_filmy(id, stav, dovod) VALUES('a','preskoceny','obsah: skóre -2 (povolené: -; zakázané: directed by)')")
        con.execute("INSERT INTO ia_filmy(id, stav, dovod) VALUES('b','preskoceny','obsah: skóre -2 (povolené: -; zakázané: war)')")
        con.execute("CREATE TABLE obsah_vyradene(id TEXT PRIMARY KEY, film TEXT, dovod TEXT)")
        con.execute("INSERT INTO obsah_vyradene VALUES('k1','x','obsah: skóre -1 (povolené: city; zakázané: musical)')")
        con.execute("INSERT INTO obsah_vyradene VALUES('k2','y','obsah: skóre -2 (povolené: -; zakázané: war)')")
        self.assertEqual(iarchiv.oznac_na_preposudenie(con), 1)
        self.assertEqual({r[0] for r in con.execute("SELECT id FROM obsah_vyradene")}, {"k2"})

    def test_ten_isty_film_pod_inym_id(self):
        con = sqlite3.connect(":memory:")
        con.execute(iarchiv.SCHEMA)
        iarchiv._stlpce(con)
        con.execute("INSERT INTO ia_filmy(id, stav) VALUES('SocialCl1957','ok')")
        iarchiv.zapis_kluc(con, "SocialCl1957", {"title": "Social Class in America (1957)", "year": "1957"}, 960.4)
        self.assertEqual(iarchiv.duplikat(con, "social_class_america", {"title": "social_class_in_america"}, 0), "SocialCl1957")
        self.assertEqual(iarchiv.duplikat(con, "x2", {"title": "Other", "year": "1957"}, 960.0), "SocialCl1957")
        self.assertEqual(iarchiv.duplikat(con, "x3", {"title": "Other film", "year": "1957"}, 700), "")


if __name__ == "__main__":
    unittest.main()


class TestKolekcie(Temp):
    def test_licencia_nasa_a_stock(self):
        self.assertEqual(iarchiv.licence_check({"collection": ["nasa"]})[0], "kolekcia")
        self.assertIsNone(iarchiv.licence_check({"collection": ["nasa"], "licenseurl": "https://creativecommons.org/licenses/by/4.0/"}))
        self.assertEqual(iarchiv.licence_check({"collection": "stock_footage", "licenseurl": "https://creativecommons.org/publicdomain/zero/1.0/", "year": 2012})[0], "pd-url")
        self.assertIsNone(iarchiv.licence_check({"collection": "stock_footage", "licenseurl": "http://creativecommons.org/licenses/by-nc-nd/2.5/"}))
        self.assertIsNone(iarchiv.licence_check({"collection": "opensource_movies", "licenseurl": "https://creativecommons.org/publicdomain/mark/1.0/", "year": 2024}))

    def test_odmietni_z_docu(self):
        pn, kol = iarchiv.pred_nastavenie(), iarchiv.KOLEKCIE
        self.assertIsNone(iarchiv.odmietni_z_docu({"identifier": "x"}, kol, pn, "mesto", "city"))
        self.assertIn("licencia", iarchiv.odmietni_z_docu({"identifier": "x", "collection": "community", "title": "City street"}, kol, pn, "mesto", "city"))
        self.assertIn("obsah", iarchiv.odmietni_z_docu({"identifier": "x", "collection": "nasa", "title": "Astronaut crew interview"}, kol, pn, "vesmir", "earth orbit"))
        self.assertIsNone(iarchiv.odmietni_z_docu({"identifier": "x", "collection": "nasa", "title": "Aurora over Earth orbit", "subject": ["space", "aurora"]}, kol, pn, "vesmir", "aurora"))

    def test_mark_po_pridani_stlpcov_nepada(self):
        self.con.execute(iarchiv.SCHEMA)
        iarchiv.mark(self.con, "a", "ok", "", 2, "mesto", "nasa")
        iarchiv.zapis_zhodu(self.con, "a", 0.5, "city")
        iarchiv.mark(self.con, "b", "preskoceny", "x", 0, "mesto", "prelinger")  # predtým: počet stĺpcov nesedel
        self.assertEqual(self.con.execute("SELECT kolekcia FROM ia_filmy WHERE id='b'").fetchone()[0], "prelinger")

    def test_skore_kolekcii_utlmi_slabu(self):
        import random
        self.con.execute(iarchiv.SCHEMA)
        for i in range(30):
            iarchiv.mark(self.con, f"s{i}", "bez-klipov", "", 0, "t", "slaba")
            iarchiv.mark(self.con, f"d{i}", "ok", "", 3, "t", "dobra")
        prvy = [iarchiv.skore_kolekcii(self.con, random.Random(i), ["slaba", "dobra"])[0] for i in range(40)]
        self.assertGreater(prvy.count("dobra"), 35)

    def test_limiter_rozostup(self):
        import time
        lim = iarchiv.Limiter(0.05)
        t = time.monotonic()
        for _ in range(4):
            lim.wait()
        self.assertGreaterEqual(time.monotonic() - t, 0.14)

    def test_search_docs_dotaz(self):
        class H:
            def get(self, url, **kw):
                self.p = kw["params"]
                return Resp({"response": {"docs": [{"identifier": "z"}, {"title": "bez id"}]}})
        h = H()
        docs = iarchiv.search_docs(h, "aurora", "nasa", 100, 1)
        self.assertEqual([d["identifier"] for d in docs], ["z"])
        self.assertIn("collection:nasa", h.p["q"])
        self.assertIn("licenseurl", h.p["fl[]"])
        iarchiv.search_docs(h, "x", "stock_footage", 100, 1)
        self.assertIn("licenseurl:(*publicdomain*)", h.p["q"])


class TestZakazVlogs(Temp):
    def test_vlogs_nikdy(self):
        self.assertIsNone(iarchiv.licence_check({"collection": ["vlogs", "prelinger"]}))
        self.assertIsNone(iarchiv.licence_check({"collection": ["nasa", "Vlogs"]}))
        self.assertTrue(iarchiv.bad_content({"title": "my daily vlog"}))
        self.assertNotIn("vlogs", iarchiv.kolekcie_nastavenie())

    def test_vlogs_zakaz_sa_neda_vypnut_configom(self):
        (zabery.ROOT / "config.yaml").write_text("archiv:\n  zakazane_kolekcie: [iny]\n  kolekcie:\n    vlogs: {licencia: kolekcia}\n", encoding="utf-8")
        self.assertIn("vlogs", iarchiv.zakazane_kolekcie())
        self.assertIn("iny", iarchiv.zakazane_kolekcie())
        self.assertNotIn("vlogs", iarchiv.kolekcie_nastavenie())

    def test_dopyt_vylucuje_vlogs(self):
        class H:
            def get(self, url, **kw):
                self.q = kw["params"]["q"]
                return Resp({"response": {"docs": []}})
        h = H()
        iarchiv.search_docs(h, "city", "prelinger", 10, 1)
        self.assertIn("-collection:vlogs", h.q)


@unittest.skipUnless(HAVE_FF, "ffmpeg")
class TestZnovaPosudene(Temp):
    def test_film_zamietnuty_starym_filtrom_sa_spracuje(self):
        f = self.tmp / "src.mp4"
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=640x480:rate=10:duration=60",
                        "-pix_fmt", "yuv420p", str(f)], check=True)
        self.con.execute(iarchiv.SCHEMA)
        iarchiv.mark(self.con, "film_a", "preskoceny", "nevhodný obsah (reklama, ľudia v ťažkej téme, alkohol ...)", 0, "voda", "nasa")
        iarchiv.cmd_ia(self.con, pridaj=2, pauza=0, seed=1, http=FakeHttp(f), per_film=2, max_filmov=1)
        self.assertEqual(self.con.execute("SELECT stav FROM ia_filmy WHERE id='film_a'").fetchone()[0], "ok")


class TestRelevancia(unittest.TestCase):
    def test_prednaska_z_biologie_neprejde(self):
        pn = iarchiv.pred_nastavenie()
        self.assertFalse(iarchiv.predfilter({"title": "Fundamentals of Biology, Lecture 3", "description": "life on earth and nature"}, pn)[0])
        self.assertTrue(iarchiv.predfilter({"title": "[Home Movies: San Francisco]", "description": "street scenes"}, pn)[0])
        self.assertTrue(iarchiv.predfilter({"title": "Western U.S. travel", "subject": ["highway", "river"]}, pn)[0])
