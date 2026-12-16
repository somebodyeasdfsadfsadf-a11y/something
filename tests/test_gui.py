import datetime as dt
import json
import shutil
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import dennik  # noqa: E402
import dotazy  # noqa: E402
import gui  # noqa: E402
import lavide  # noqa: E402
import zabery  # noqa: E402


class TestRozober(unittest.TestCase):
    def test_labels_next_line(self):
        t = "Zhliadnutia videa\n1,2 tis.\nPáči sa mi to\n85\nKomentáre 4\nZdieľania 12\nUloženia\n30"
        self.assertEqual(gui.rozober_metriky(t), {"views": 1200, "likes": 85, "comments": 4, "shares": 12, "saves": 30})

    def test_plain_numbers_in_order(self):
        self.assertEqual(gui.rozober_metriky("1.5K 85 4 12 30"),
                         {"views": 1500, "likes": 85, "comments": 4, "shares": 12, "saves": 30})

    def test_english_and_spaces(self):
        r = gui.rozober_metriky("Video views: 12 345\nLikes 1,1K\nShares 7\nFavorites 9")
        self.assertEqual(r, {"views": 12345, "likes": 1100, "shares": 7, "saves": 9})

    def test_ignores_unlabelled_lines(self):
        r = gui.rozober_metriky("Priemerný čas pozerania 5,2 s\nZhliadnutia 300\nNoví sledovatelia 4")
        self.assertEqual(r, {"views": 300})

    def test_empty(self):
        self.assertEqual(gui.rozober_metriky(""), {})


class TestConfigEdit(unittest.TestCase):
    TXT = "publish:\n  mode: manual\n  folder: output/na-publikovanie   # komentár\n  platforms: [tiktok]\n\nweekly_song: spaky\n"

    def test_section_value_keeps_comment(self):
        out = gui.set_config_value(self.TXT, "publish", "folder", "C:/Users/ja/Google Drive/LaVide")
        self.assertIn('  folder: "C:/Users/ja/Google Drive/LaVide"   # komentár', out)
        self.assertIn("  mode: manual", out)
        import yaml
        self.assertEqual(yaml.safe_load(out)["publish"]["folder"], "C:/Users/ja/Google Drive/LaVide")

    def test_top_level(self):
        out = gui.set_config_value(self.TXT, None, "weekly_song", "stavy")
        import yaml
        self.assertEqual(yaml.safe_load(out)["weekly_song"], "stavy")

    def test_env(self):
        d = Path(tempfile.mkdtemp())
        try:
            f = d / ".env"
            (d / ".env.example").write_text("PEXELS_API_KEY=\nPIXABAY_API_KEY=\n", encoding="utf-8")
            gui.set_env("PEXELS_API_KEY", "abc", f)
            gui.set_env("NOVY", "1", f)
            self.assertEqual(f.read_text(encoding="utf-8"), "PEXELS_API_KEY=abc\nPIXABAY_API_KEY=\nNOVY=1\n")
        finally:
            shutil.rmtree(d)


class TestTikTok(unittest.TestCase):
    def test_connected_and_job(self):
        full = {"TIKTOK_CLIENT_KEY": "a", "TIKTOK_CLIENT_SECRET": "b", "TIKTOK_REFRESH_TOKEN": "c"}
        self.assertTrue(gui.tiktok_connected(full))
        self.assertFalse(gui.tiktok_connected({**full, "TIKTOK_REFRESH_TOKEN": ""}))
        nazov, steps = gui.job_steps("tiktok")
        self.assertIn("tools/tiktok_login.py", steps[0][1])
        self.assertIn("tiktok", gui.JOB_TYP)
        self.assertIn("--nahravanie", gui.job_steps("tiktok", "nahravanie")[1][0][1])
        self.assertFalse(gui.tiktok_upload_ok({**full, "TIKTOK_SCOPES": "user.info.basic,video.list"}))
        self.assertTrue(gui.tiktok_upload_ok({**full, "TIKTOK_SCOPES": "user.info.basic,video.list,video.upload"}))


class TestDotazy(unittest.TestCase):
    def test_add_answer_cancel(self):
        d = Path(tempfile.mkdtemp())
        try:
            f = d / "dotazy.csv"
            self.assertTrue(dotazy.pridaj("hashtagy", "Pošli screenshot", "preto", typ="subor", f=f))
            self.assertFalse(dotazy.pridaj("hashtagy", "znova", f=f))
            dotazy.pridaj("x y!", "Áno?", typ="ano_nie", f=f)
            self.assertEqual([r["id"] for r in dotazy.otvorene(f)], ["hashtagy", "x-y"])
            self.assertTrue(dotazy.odpovedz("x-y", "ÁNO", f=f))
            dotazy.zrus("hashtagy", f=f)
            self.assertEqual(dotazy.otvorene(f), [])
            self.assertEqual(dotazy.citaj(f)[1]["odpoved"], "ÁNO")
        finally:
            shutil.rmtree(d)


class TestDennik(unittest.TestCase):
    def test_log_summary_health_report(self):
        d = Path(tempfile.mkdtemp())
        try:
            f, rep = d / "dennik.csv", d / "dennik-report.md"
            now = dt.datetime(2027, 1, 10, 12)
            dennik.zapis("davka", "Týždenná dávka", "dávka R01: 15 videí", f=f, report=rep, now=now - dt.timedelta(days=2))
            dennik.zapis("metriky", "Spracovanie metrík", "boom", "chyba", f=f, report=rep, now=now - dt.timedelta(days=1))
            rows = dennik.citaj(f)
            h = dennik.zdravie(rows, now)
            self.assertEqual(h[0]["stav"], "ok")
            self.assertEqual(h[1]["stav"], "pozor")
            self.assertEqual(h[2]["stav"], "chyba")
            dennik.zapis("metriky", "Spracovanie metrík", "ok", f=f, report=rep, now=now)
            h = dennik.zdravie(dennik.citaj(f), now)
            self.assertIn("opravilo", h[2]["text"])
            self.assertIn("Záznamy za posledných 7 dní: 3", dennik.suhrn(dennik.citaj(f), now)[0])
            self.assertIn("## Zdravie", rep.read_text(encoding="utf-8"))
        finally:
            shutil.rmtree(d)

    def test_key_lines(self):
        lines = ["── krok", "  [1/3] x.mp4", "  -> dávka R02: 3 videí v output", "nič", "  ! YouTube: chyba"]
        self.assertEqual(gui.key_lines(lines), "-> dávka R02: 3 videí v output · ! YouTube: chyba")


class TestApprovalFilter(unittest.TestCase):
    def test_publish_skips_rejected_and_unapproved(self):
        d = Path(tempfile.mkdtemp())
        try:
            cfg = {"_dir": d, "paths": {"output": "output"}}
            out = d / "output" / "spaky"
            out.mkdir(parents=True)
            (out / "schvalenie.json").write_text(json.dumps({"hlasy": {"a": 1, "b": 0}}), encoding="utf-8")
            self.assertEqual(lavide.load_approval(cfg, "spaky"), {"a": 1, "b": 0})
            self.assertEqual(lavide.load_approval(cfg, "ina"), {})
        finally:
            shutil.rmtree(d)


class TestRadenieTem(unittest.TestCase):
    def test_videa_zoradene_podla_temy(self):
        d = Path(tempfile.mkdtemp())
        old = gui.ROOT, gui.S
        try:
            gui.ROOT, gui.S = d, d / "strategy"
            (d / "strategy").mkdir()
            out = d / "output" / "spaky"
            out.mkdir(parents=True)
            vs = [{"video_id": f"v{i}", "hook_id": h, "overlay": "t", "caption_row": {"niche": n}}
                  for i, (n, h) in enumerate([("zly_den", "SP-L2"), ("introvert", "SP-L1"), ("zly_den", "SP-L1"), ("introvert", "SP-L3")])]
            (out / "variants.json").write_text(json.dumps(vs), encoding="utf-8")
            r = gui.videos_for_review({"_dir": d, "paths": {"output": "output"}}, "spaky")
            self.assertEqual([x["tema"] for x in r], ["introvert", "introvert", "zly_den", "zly_den"])
            self.assertEqual([x["tema_i"] for x in r], [1, 2, 1, 2])
            self.assertEqual({x["tema_n"] for x in r}, {2})
            self.assertEqual([x["tema_poradie"] for x in r], [1, 1, 2, 2])
        finally:
            gui.ROOT, gui.S = old
            shutil.rmtree(d)


class TestServer(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        t = self.tmp
        self.old = {m: {k: getattr(m, k) for k in ks} for m, ks in (
            (gui, ("ROOT", "S", "ENV", "CONFIG", "SCREENS")), (dennik, ("SUBOR", "REPORT")), (dotazy, ("SUBOR", "ODPOVEDE")),
            (zabery, ("ROOT", "KAT", "OWN_DIR", "DB_PATH")))}
        gui.ROOT, gui.S, gui.ENV, gui.CONFIG, gui.SCREENS = t, t / "strategy", t / ".env", t / "config.yaml", t / "strategy" / "shots"
        dennik.SUBOR, dennik.REPORT = t / "strategy" / "dennik.csv", t / "strategy" / "dennik-report.md"
        dotazy.SUBOR, dotazy.ODPOVEDE = t / "strategy" / "dotazy.csv", t / "strategy" / "odpovede"
        zabery.ROOT, zabery.KAT = t, t / "footage" / "katalog"
        zabery.OWN_DIR, zabery.DB_PATH = t / "footage" / "vlastne", zabery.KAT / "katalog.sqlite"
        (t / "strategy").mkdir()
        (t / "songs" / "spaky").mkdir(parents=True)
        (t / "songs" / "spaky" / "lyrics.txt").write_text("la la", encoding="utf-8")
        (t / "songs" / "spaky" / "song.yaml").write_text("title: Špaky\n", encoding="utf-8")
        (t / "config.yaml").write_text("paths:\n  output: output\npublish:\n  mode: manual\n  folder: output/na-publikovanie\nweekly_song: spaky\n",
                                       encoding="utf-8")
        out = t / "output" / "spaky"
        out.mkdir(parents=True)
        (out / "R01_v1.mp4").write_bytes(b"0123456789")
        (t / "secret.mp4").write_bytes(b"x")
        v = {"video_id": "spaky-v1", "song": "spaky", "title": "Špaky", "uryvok_text": "u", "overlay": "veta", "batch": "R01",
             "style": {"name": "A-dennik"}, "file": str(out / "R01_v1.mp4"), "caption_row": {"caption": "popis {title}", "niche": "introvert"}}
        (out / "variants.json").write_text(json.dumps([v]), encoding="utf-8")
        self.srv = gui.make_server(0)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.srv.server_address[1]}"

    def tearDown(self):
        self.srv.shutdown(); self.srv.server_close()
        for m, vals in self.old.items():
            for k, v in vals.items():
                setattr(m, k, v)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def get(self, path):
        return json.loads(urllib.request.urlopen(self.base + path).read())

    def post(self, path, body, raw=None):
        req = urllib.request.Request(self.base + path, data=raw if raw is not None else json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"})
        return json.loads(urllib.request.urlopen(req).read())

    def test_pages_and_overview(self):
        html = urllib.request.urlopen(self.base + "/").read().decode()
        for word in ("Čo potrebujem od teba", "Týždenná dávka", "Denník a postup", "Na mobil", "Metriky"):
            self.assertIn(word, html)
        self.assertIn("ÁNO", urllib.request.urlopen(self.base + "/zabery").read().decode())
        o = self.get("/api/prehlad")
        self.assertEqual(o["piesne"][0]["nazov"], "Špaky")
        self.assertTrue(o["model"]["vety"])
        self.assertIn("tiktok", o["nastavenia"])
        self.assertIn("Pripojiť TikTok", html)
        self.assertFalse(self.post("/api/tiktok", {})["ok"])  # bez Client key/secret sa nič nespustí
        self.assertFalse(self.post("/api/tiktok/schranka", {"kluc": "../../etc/passwd"})["ok"])
        with self.assertRaises(ValueError):
            gui.job_steps("schranka", "../../etc/passwd")
        self.assertEqual(self.get("/api/front")["stav"]["spolu"], 0)

    def test_vypni_vm_je_chranene(self):
        from unittest import mock
        self.assertIn("vm", self.get("/api/vm"))

        def volaj(hlavicky):
            req = urllib.request.Request(self.base + "/api/vypni-vm", data=b"{}", headers={"Content-Type": "application/json", **hlavicky})
            try:
                return urllib.request.urlopen(req).status, None
            except urllib.error.HTTPError as e:
                return e.code, json.loads(e.read())

        self.assertEqual(volaj({})[0], 403)  # bez vlastnej hlavičky (cudzia stránka ju nepošle) sa nič nespustí
        fake = mock.Mock(returncode=1)
        with mock.patch.object(gui.subprocess, "run", return_value=fake), mock.patch.object(gui.sys, "platform", "linux"):
            kod, j = volaj({"X-LaVide": "1"})
        self.assertEqual(kod, 409)  # chýba sudoers pravidlo => nič sa nevypne
        self.assertFalse(j["ok"])

    def test_review_and_approve(self):
        v = self.get("/api/videa")["videa"]
        self.assertEqual((v[0]["video_id"], v[0]["popis"], v[0]["hlas"]), ("spaky-v1", "popis Špaky", None))
        self.post("/api/schval", {"piesen": "spaky", "video_id": "spaky-v1", "hlas": 1})
        self.assertEqual(self.get("/api/videa")["videa"][0]["hlas"], 1)
        f = urllib.request.urlopen(urllib.request.Request(self.base + v[0]["subor"], headers={"Range": "bytes=2-4"}))
        self.assertEqual((f.status, f.read()), (206, b"234"))

    def test_quick_vote_mode_and_vote_validation(self):
        html = urllib.request.urlopen(self.base + "/").read().decode()
        for marker in ("Rýchle hlasovanie", "ArrowRight", "ArrowLeft", "e.repeat", 'id="rvcnt"', "rvUndo"):
            self.assertIn(marker, html)
        for bad in (2, "1", True, -1, 0.5):
            with self.assertRaises(urllib.error.HTTPError) as e:
                self.post("/api/schval", {"piesen": "spaky", "video_id": "spaky-v1", "hlas": bad})
            self.assertEqual(e.exception.code, 400)
        self.assertEqual(self.get("/api/videa")["videa"][0]["hlas"], None)
        self.post("/api/schval", {"piesen": "spaky", "video_id": "spaky-v1", "hlas": 1})
        self.assertEqual(self.get("/api/videa")["videa"][0]["hlas"], 1)
        self.post("/api/schval", {"piesen": "spaky", "video_id": "spaky-v1", "hlas": None})  # Z = späť
        self.assertEqual(self.get("/api/videa")["videa"][0]["hlas"], None)

    def test_file_guard(self):
        for p in ("/subor?p=" + str(self.tmp / "secret.mp4"), "/subor?p=/etc/passwd"):
            with self.assertRaises(urllib.error.HTTPError) as e:
                urllib.request.urlopen(self.base + p)
            self.assertEqual(e.exception.code, 404)

    def test_asks_and_answers(self):
        ids = [a["id"] for a in self.get("/api/dotazy")["dotazy"]]
        self.assertIn("_audio", ids)
        self.assertIn("_videa", ids)
        dotazy.pridaj("hashtagy", "Ktoré hashtagy?", "model nevie", typ="text", zdroj="analyza")
        self.assertIn("hashtagy", [a["id"] for a in self.get("/api/dotazy")["dotazy"]])
        self.post("/api/dotaz", {"id": "hashtagy", "odpoved": "#lavide"})
        self.assertEqual(dotazy.citaj()[0]["odpoved"], "#lavide")
        self.post("/api/dotaz", {"id": "_pexels", "odpoved": "kluc123"})
        self.assertIn("PEXELS_API_KEY=kluc123", (self.tmp / ".env").read_text(encoding="utf-8"))
        self.post("/api/dotaz", {"id": "_zlozka", "odpoved": "D:\\Drive\\LaVide"})
        self.assertIn('folder: "D:/Drive/LaVide"', (self.tmp / "config.yaml").read_text(encoding="utf-8"))
        self.assertTrue(any(r["typ"] == "nastavenie" for r in dennik.citaj()))

    def test_upload_audio_and_screenshot(self):
        r = self.post("/api/nahraj?ciel=audio&piesen=spaky&nazov=master.mp3", None, raw=b"ID3fake")
        self.assertTrue(r["ok"])
        self.assertEqual((self.tmp / "songs" / "spaky" / "audio.mp3").read_bytes(), b"ID3fake")
        self.assertNotIn("_audio", [a["id"] for a in self.get("/api/dotazy")["dotazy"]])
        self.post("/api/nahraj?ciel=screenshot&video_id=spaky-v1&nazov=a.png", None, raw=b"png")
        self.assertEqual(len(list((self.tmp / "strategy" / "shots").glob("*spaky-v1*.png"))), 1)
        with self.assertRaises(urllib.error.HTTPError):
            self.post("/api/nahraj?ciel=audio&piesen=../../x&nazov=a.mp3", None, raw=b"x")
        with self.assertRaises(urllib.error.HTTPError):
            self.post("/api/nahraj?ciel=vlastne&nazov=virus.exe", None, raw=b"x")

    def test_diary(self):
        dennik.zapis("davka", "Týždenná dávka", "dávka R01")
        j = self.get("/api/dennik")
        self.assertEqual(j["zaznamy"][0]["udalost"], "Týždenná dávka")
        self.assertTrue(j["zdravie"])


if __name__ == "__main__":
    unittest.main()


class TestPanelStart(unittest.TestCase):
    """Panel sa nesmie po štarte „rozsypať“: JavaScript musí byť platný a karta Stav musí mať dáta aj v prázdnom stave."""

    def test_javascript_je_platny(self):
        import re
        import shutil
        import subprocess
        node = shutil.which("node")
        if not node:
            self.skipTest("node nie je nainštalovaný")
        for nazov, html in (("panel", gui.APP), ("hlasovanie", zabery.PAGE)):   # všetky stránky s vlastným JavaScriptom
            for i, js in enumerate(re.findall(r"<script>(.*?)</script>", html, re.S)):
                with self.subTest(stranka=nazov, skript=i), tempfile.TemporaryDirectory() as d:
                    f = Path(d) / "app.js"
                    f.write_text(js, encoding="utf-8")
                    r = subprocess.run([node, "--check", str(f)], capture_output=True, text=True)
                    self.assertEqual(r.returncode, 0, r.stderr)

    def test_stav_v_prazdnom_stave_bez_nastavenia_a_so_starym_zamkom(self):
        import automat
        import stav
        from unittest import mock
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            lock = root / "automat.lock"
            lock.write_text("Náhrada za NIE", encoding="utf-8")   # starý zámok z predošlej verzie
            with mock.patch.object(gui, "FRONTA_NASTAVENIE", root / "chyba.json"), mock.patch.object(automat, "ZAMOK", lock):
                p = gui.priority_stav()
                r = stav.prehlad({}, gui.JOB, root=root, bd=root) | {"priority": p}
        self.assertEqual([x["id"] for x in p["poradie"]], gui.PREDVOLENE_PORADIE)
        self.assertTrue(p["predvolene"])
        for k in ("fronta", "beh", "priority"):
            self.assertIn(k, r)
        self.assertIn("zamok", r["beh"])
        self.assertIn("subezne", p)
        json.dumps(r)   # odpoveď musí byť serializovateľná
