import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import gui  # noqa: E402
import spotify_zber as sz  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
TOKEN = "apify_api_" + "SECRETTOKEN1234567890"


class Resp:
    def __init__(self, code=200, data=None):
        self.status_code, self._d = code, data

    def json(self):
        return self._d


class RQ:
    class RequestException(Exception):
        pass

    def __init__(self, resp=None, exc=None):
        self.resp, self.exc, self.calls = resp, exc, []

    def post(self, url, **kw):
        self.calls.append((url, kw))
        if self.exc:
            raise self.exc
        return self.resp


ITEMS = [{"type": "artist", "monthlyListeners": 120, "followers": 40,
          "topTracks": [{"name": "Špaky", "playcount": 1000}, {"name": "Stavy", "playcount": 500}]},
         {"type": "track", "name": "Špaky", "playcount": 1000}]


class TestZber(unittest.TestCase):
    def test_riadky_bez_duplikatov(self):
        r = sz.riadky(ITEMS, "2026-12-15")
        self.assertEqual([x["pieseň"] for x in r], ["Špaky", "Stavy"])
        self.assertEqual(r[0]["mesacni_posluchaci"], "120")

    def test_prirastky_su_rozdiel(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "s.csv"
            sz.pripis(sz.riadky(ITEMS, "2026-12-15"), f)
            it2 = [{"type": "track", "name": "Špaky", "playcount": 1030}]
            sz.pripis(sz.riadky(it2, "2026-12-16"), f)
            sz.pripis(sz.riadky(it2, "2026-12-16"), f)  # opakovaný zber nerobí duplikát
            self.assertEqual(sz.prirastky(f), [{"datum": "2026-12-16", "pieseň": "Špaky", "streamy": 30}])

    def test_zber_posiela_token_v_hlavicke_nie_v_url(self):
        rq = RQ(Resp(200, ITEMS))
        with tempfile.TemporaryDirectory() as d:
            ok, t = sz.zber(rq, TOKEN, ["https://open.spotify.com/artist/x"], "2026-12-15", Path(d) / "s.csv")
        self.assertTrue(ok)
        url, kw = rq.calls[0]
        self.assertNotIn(TOKEN, url)
        self.assertEqual(kw["headers"]["Authorization"], f"Bearer {TOKEN}")
        self.assertNotIn(TOKEN, t)

    def test_chyba_neobsahuje_token(self):
        rq = RQ(exc=RQ.RequestException(f"boom {TOKEN}"))
        ok, t = sz.zber(rq, TOKEN, ["https://open.spotify.com/artist/x"])
        self.assertFalse(ok)
        self.assertNotIn(TOKEN, t)

    def test_maska(self):
        self.assertEqual(sz.maskuj(TOKEN), "…7890")
        self.assertNotIn("SECRET", gui._maskuj(TOKEN))
        self.assertEqual(gui._maskuj(TOKEN), "…7890")


class TestTajomstva(unittest.TestCase):
    def test_env_je_v_gitignore(self):
        r = subprocess.run(["git", "check-ignore", ".env"], cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, ".env musí byť v .gitignore")

    def test_ulozeny_token_sa_nedostane_do_commitnutych_suborov(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / ".env"
            gui.set_env("APIFY_TOKEN", TOKEN, f)
            self.assertIn(TOKEN, f.read_text(encoding="utf-8"))
        # set_env nastaví aj os.environ: po teste ho odstráň
        import os
        os.environ.pop("APIFY_TOKEN", None)
        files = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True).stdout.splitlines()
        for fn in files:
            p = ROOT / fn
            if p.suffix in (".py", ".md", ".yaml", ".csv", ".txt", ".yml", ".example", "") and p.is_file():
                txt = p.read_text(encoding="utf-8", errors="ignore")
                self.assertNotIn("apify_api_" + "SECRET", txt, fn)
                self.assertNotRegex(txt, "APIFY_" + r"TOKEN=\S", fn)


if __name__ == "__main__":
    unittest.main()
