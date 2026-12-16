import json
import shutil
import subprocess
import sys
import tempfile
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
                        (self.md(files=files(h=360)), "mp4"),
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

    def tearDown(self):
        self.con.close()
        zabery.ROOT, zabery.KAT, zabery.DB_PATH = self.old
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
        self.assertFalse(iarchiv.predfilter({"title": "Untitled reel"})[0])  # nič povolené = skóre 0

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


if __name__ == "__main__":
    unittest.main()
