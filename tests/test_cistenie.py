import datetime as dt
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import cistenie  # noqa: E402

NOW = dt.datetime(2026, 12, 20, 12, 0)


def mk(f: Path, dni: float = 0, n: int = 100) -> Path:
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_bytes(b"x" * n)
    t = (NOW - dt.timedelta(days=dni)).timestamp()
    os.utime(f, (t, t))
    return f


class Cistenie(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.TemporaryDirectory()
        self.r = Path(self.t.name).resolve()
        r, o = self.r, self.r / "output" / "s"
        self.cfg = {"paths": {"output": "output", "log_csv": "strategy/videa-log.csv"},
                    "publish": {"folder": "output/na-publikovanie"}, "render": {"letterbox": {"enabled": True}}}
        self.f = {
            "stara_vzorka": mk(o / "T01_s-old.mp4", 5),
            "nova_vzorka": mk(o / "T01_s-new.mp4", 0.5),
            "zamietnute": mk(o / "T01_s-no.mp4", 5),
            "schvalene": mk(o / "T01_s-yes.mp4", 30),
            "caka": mk(o / "T01_s-wait.mp4", 30),
            "zverejnene": mk(o / "T01_s-pub.mp4", 30),
            "buffer": mk(o / "T01_s-buf.mp4", 30),
            "zamietnute_v_rade": mk(o / "T01_s-nobuf.mp4", 30),
            "release_siroty": mk(o / "R01_s-orphan.mp4", 30),
            "preview": mk(o / "preview" / "P_s-a.mp4", 5),
            "m_zvisly": mk(r / "footage/katalog/montaze/m-aaa.mp4", 3),
            "m_16x9_stary": mk(r / "footage/katalog/montaze/m-bbb-16x9.mp4", 20),
            "m_16x9_pouzity": mk(r / "footage/katalog/montaze/m-ccc-16x9.mp4", 20),
            "m_16x9_novy": mk(r / "footage/katalog/montaze/m-ddd-16x9.mp4", 2),
            "log_stary": mk(r / "app.log.old", 40),
            "log_novy": mk(r / "app.log", 1),
            "beh_stary": mk(r / "stav-beh" / "123.json", 40),
            "beh_posledne": mk(r / "stav-beh" / "posledne.json", 40),
        }
        self.zakaz = [mk(r / "footage/katalog/internet/klip1.mp4", 90), mk(r / "footage/katalog/katalog.sqlite", 90),
                      mk(r / "footage/katalog/modely/clip.onnx", 90), mk(r / "footage/vlastne/zaber.mp4", 90),
                      mk(r / "footage/vstup/dlhe.mp4", 90), mk(r / ".env", 90), mk(r / "config.yaml", 90),
                      mk(r / "songs/s/audio.mp3", 90), mk(r / "strategy/dennik.csv", 90),
                      mk(r / "output/na-publikovanie/2026-12-21/0830_s-q.mp4", 90),
                      mk(r / "output/na-publikovanie/.buffer.json", 90)]
        (o / "variants.json").write_text(json.dumps([
            {"video_id": "s-wait", "clip": "x/m-ccc-16x9.mp4"}, {"video_id": "s-yes"}, {"video_id": "s-no"},
            {"video_id": "s-nobuf"}]), encoding="utf-8")
        (o / "schvalenie.json").write_text(json.dumps({"hlasy": {"s-yes": 1, "s-no": 0, "s-nobuf": 0}}), encoding="utf-8")
        (r / "strategy" / "videa-log.csv").write_text("datum,video_id\n2026-12-01,s-pub\n", encoding="utf-8")
        (r / "output/na-publikovanie/.buffer.json").write_text(json.dumps(
            {"2026-12-21/0830_s-buf.mp4": {"kanaly": {}}, "2026-12-21/0830_s-nobuf.mp4": {"kanaly": {}}}), encoding="utf-8")

    def tearDown(self):
        self.t.cleanup()

    def beh(self, ukaz=False):
        return cistenie.spusti(self.cfg, self.r, ukaz=ukaz, log=lambda *_: None, now=NOW, volne_gb=50)

    def test_maze_len_nepotrebne(self):
        rep = self.beh()
        f = self.f
        for k in ("stara_vzorka", "zamietnute", "preview", "m_zvisly", "m_16x9_stary", "log_stary", "beh_stary"):
            self.assertFalse(f[k].exists(), k)
        for k in ("nova_vzorka", "schvalene", "caka", "zverejnene", "buffer", "zamietnute_v_rade", "release_siroty",
                  "m_16x9_pouzity", "m_16x9_novy", "log_novy", "beh_posledne"):
            self.assertTrue(f[k].exists(), k)
        self.assertEqual(rep["pocet"], 7)
        self.assertGreater(rep["bajty"], 0)

    def test_zakazane_cesty_ostanu(self):
        self.beh()
        for z in self.zakaz:
            self.assertTrue(z.exists(), str(z))

    def test_ukaz_nic_nemaze(self):
        rep = self.beh(ukaz=True)
        self.assertEqual(rep["pocet"], 7)
        for k, f in self.f.items():
            self.assertTrue(f.exists(), k)
        st = json.loads((self.r / "cistenie-stav.json").read_text(encoding="utf-8"))
        self.assertIn("ukaz", st)
        self.assertNotIn("posledne", st)

    def test_stav_posledne_cistenie(self):
        self.beh()
        st = json.loads((self.r / "cistenie-stav.json").read_text(encoding="utf-8"))
        self.assertEqual(st["posledne"]["pocet"], 7)
        self.assertEqual(st["posledne"]["volne_gb"], 50)

    def test_vypnute(self):
        self.cfg["cleanup"] = {"enabled": False}
        self.assertEqual(self.beh()["zmazane"], 0)
        self.assertTrue(self.f["stara_vzorka"].exists())

    def test_ziadny_kandidat_nie_je_zakazany(self):
        """Aj keby bol zber chybný, poistka zakáže všetko, čo je v zakázanej zložke."""
        for z in self.zakaz:
            self.assertTrue(cistenie.zakazana_cesta(z, self.r), str(z))
        self.assertEqual(cistenie.zakazana_cesta(self.r / "footage/katalog/montaze/m-x.mp4", self.r), "")
        self.assertTrue(cistenie.zakazana_cesta(self.r / ".env.local", self.r))
        self.assertTrue(cistenie.zakazana_cesta(Path(self.t.name).parent / "x.mp4", self.r))
        self.assertTrue(cistenie.zakazana_cesta(self.r, self.r))

    def test_symlink_a_podvrhnuty_kandidat(self):
        link = self.r / "output" / "s" / "T09_s-link.mp4"
        link.symlink_to(self.zakaz[0])
        self.assertTrue(cistenie.zakazana_cesta(link, self.r))
        self.beh()
        self.assertTrue(self.zakaz[0].exists())

    def test_zber_nikdy_nevrati_zakazane(self):
        for k in cistenie.zber_kandidatov(self.cfg, self.r, NOW):
            self.assertEqual(cistenie.zakazana_cesta(k["path"], self.r), "", str(k["path"]))

    def test_velky_log_sa_skrati(self):
        big = mk(self.r / "buffer.log", 1, 3 * 1024 * 1024)
        self.cfg["cleanup"] = {"logy_max_mb": 1}
        self.beh()
        self.assertTrue(big.exists())
        self.assertLessEqual(big.stat().st_size, 1024 * 1024)


if __name__ == "__main__":
    unittest.main()
