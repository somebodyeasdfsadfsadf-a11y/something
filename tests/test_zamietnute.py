import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import iarchiv  # noqa: E402
import zabery  # noqa: E402
import zamietnute  # noqa: E402


class TestZamietnute(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.old = (zabery.ROOT, zabery.KAT, zabery.DB_PATH)
        zabery.ROOT, zabery.KAT = self.tmp, self.tmp / "footage" / "katalog"
        zabery.DB_PATH = zabery.KAT / "katalog.sqlite"
        self.con = zabery.connect(zabery.DB_PATH)
        self.con.execute(iarchiv.SCHEMA)
        iarchiv._stlpce(self.con)

    def tearDown(self):
        self.con.close()
        zabery.ROOT, zabery.KAT, zabery.DB_PATH = self.old
        shutil.rmtree(self.tmp, ignore_errors=True)

    def klip(self, cid, ext):
        f = self.tmp / f"{cid}.mp4"
        f.write_bytes(b"x")
        zabery.upsert(self.con, {"id": cid, "subor": str(f), "zdroj": "archive", "sirka": 640, "vyska": 480, "jas": 0.3, "sytost": 0.2,
                                 "ostrost": 0.05, "pohyb": 0.01, "chvenie": 0.001, "stock_skore": 0.4, "niky": "", "nalady": "",
                                 "tagy": "", "hladanie": "", "rodic": "ia:film"})
        self.con.execute("UPDATE klipy SET ext_json=? WHERE id=?", (json.dumps(ext), cid))
        self.con.commit()

    def test_prehlad_dovody_a_vzorka(self):
        self.klip("a1", {"deti": 0.5, "grafika": 0})
        self.klip("a2", {"deti": 0.0, "grafika": 0.9})
        self.klip("ok", {"deti": 0.0, "grafika": 0.0})
        for i in range(3):
            iarchiv.mark(self.con, f"f{i}", "preskoceny", "čiernobiely náhľad (0.05)")
        iarchiv.mark(self.con, "g1", "preskoceny", "obsah: skóre -2 (zakázané: war)")
        r = zamietnute.prehlad(self.con, {}, vzorka=2)
        d = {g["kategoria"]: g for g in r["dovody"]}
        self.assertEqual(d["Čiernobiele alebo sépiové"]["pocet"], 3)
        self.assertEqual(len(d["Čiernobiele alebo sépiové"]["vzorka"]), 2)
        self.assertEqual(d["Deti"]["pocet"], 1)
        self.assertEqual(d["Text, titulky, karta, logo"]["pocet"], 1)
        self.assertEqual(d["Film nevhodný obsahom (predfilter)"]["pocet"], 1)

    def test_klip_dobry_ide_do_hlasovania(self):
        self.klip("a2", {"deti": 0.0, "grafika": 0.9})
        self.assertNotIn("a2", {c["id"] for c in zabery.all_clips(self.con, aj_nezmerane=True)})
        zamietnute.posud(self.con, "klip", "a2", True, "text, karta alebo grafika")
        self.assertIn("a2", {c["id"] for c in zabery.all_clips(self.con, aj_nezmerane=True)})
        self.assertEqual(zamietnute.prehlad(self.con, {})["povolenych"], 1)

    def test_film_dobry_dostane_stav_povolene(self):
        iarchiv.mark(self.con, "f1", "preskoceny", "obsah: skóre 0")
        zamietnute.posud(self.con, "film", "f1", True, "obsah: skóre 0")
        self.assertEqual(self.con.execute("SELECT stav FROM ia_filmy WHERE id='f1'").fetchone()[0], "povolene")

    def test_navrh_uvolnenia_nad_30_percent(self):
        for i in range(6):
            iarchiv.mark(self.con, f"f{i}", "preskoceny", "čiernobiely náhľad (0.05)")
        iarchiv.mark(self.con, "x", "preskoceny", "čiernobiely náhľad (0.05)")
        for i in range(2):
            zamietnute.posud(self.con, "film", f"f{i}", True, "čiernobiely náhľad")
        for i in range(2, 5):
            zamietnute.posud(self.con, "film", f"f{i}", False, "čiernobiely náhľad")
        g = zamietnute.prehlad(self.con, {})["dovody"]
        navrh = [x["navrh"] for x in g if x["kategoria"].startswith("Čiernobiele")]
        self.assertTrue(navrh and "Navrhujem uvoľniť" in navrh[0])


if __name__ == "__main__":
    unittest.main()
