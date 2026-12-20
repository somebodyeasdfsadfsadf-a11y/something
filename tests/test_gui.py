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
import beat_editor  # noqa: E402
import dennik  # noqa: E402
import dotazy  # noqa: E402
import gui  # noqa: E402
import lavide  # noqa: E402
import pipeline_runs  # noqa: E402
import zabery  # noqa: E402

PROJECT = Path(__file__).resolve().parents[1]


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


class TestSongDiscovery(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.old_root, self.old_config = gui.ROOT, gui.CONFIG
        gui.ROOT = self.tmp
        gui.CONFIG = self.tmp / "config.yaml"

    def tearDown(self):
        gui.ROOT, gui.CONFIG = self.old_root, self.old_config
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_uses_configured_songs_path_and_named_audio_files(self):
        songs_dir = self.tmp / "media" / "tracks"
        song_dir = songs_dir / "demo"
        song_dir.mkdir(parents=True)
        (song_dir / "lyrics.txt").write_text("Text piesne", encoding="utf-8")
        (song_dir / "demo-master.wav").write_bytes(b"audio")
        (song_dir / "song.yaml").write_text("title: Demo Track\n", encoding="utf-8")
        gui.CONFIG.write_text("paths:\n  songs: media/tracks\n", encoding="utf-8")

        found = gui.songs()
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["id"], "demo")
        self.assertEqual(found[0]["nazov"], "Demo Track")
        self.assertTrue(found[0]["audio"])
        self.assertTrue(found[0]["lyrics"])
        self.assertTrue(found[0]["ready"])
        self.assertEqual(gui.song_catalog()["priecinok"], "media/tracks")

    def test_audio_only_song_is_visible_with_missing_lyrics(self):
        song_dir = self.tmp / "songs" / "without-lyrics"
        song_dir.mkdir(parents=True)
        (song_dir / "audio.mp3").write_bytes(b"audio")
        gui.CONFIG.write_text("paths:\n  songs: songs\n", encoding="utf-8")

        found = gui.songs()
        self.assertEqual(len(found), 1)
        self.assertTrue(found[0]["audio"])
        self.assertFalse(found[0]["lyrics"])
        self.assertFalse(found[0]["ready"])
        self.assertIn("lyrics.txt", found[0]["missing"])

    def test_empty_song_folder_returns_actionable_message(self):
        (self.tmp / "songs").mkdir()
        gui.CONFIG.write_text("paths:\n  songs: songs\n", encoding="utf-8")
        info = gui.song_catalog()
        self.assertEqual(info["piesne"], [])
        self.assertIn("lyrics.txt", info["sprava"])


class TestServer(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        t = self.tmp
        self.content_job_before = dict(gui.CONTENT_JOB)
        with gui.CONTENT_JOB_LOCK:
            gui.CONTENT_JOB.update({"running": False, "status": "idle", "song": "", "idea": "", "started_at": "",
                                   "finished_at": "", "draft_id": "", "error": "", "message": ""})
        self.old = {m: {k: getattr(m, k) for k in ks} for m, ks in (
            (gui, ("ROOT", "S", "ENV", "CONFIG", "SCREENS")), (dennik, ("SUBOR", "REPORT")), (dotazy, ("SUBOR", "ODPOVEDE")),
            (pipeline_runs, ("RUNS_DIR",)), (zabery, ("ROOT", "KAT", "OWN_DIR", "DB_PATH")))}
        gui.ROOT, gui.S, gui.ENV, gui.CONFIG, gui.SCREENS = t, t / "strategy", t / ".env", t / "config.yaml", t / "strategy" / "shots"
        dennik.SUBOR, dennik.REPORT = t / "strategy" / "dennik.csv", t / "strategy" / "dennik-report.md"
        dotazy.SUBOR, dotazy.ODPOVEDE = t / "strategy" / "dotazy.csv", t / "strategy" / "odpovede"
        pipeline_runs.RUNS_DIR = t / "pipeline-runs"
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
        with gui.CONTENT_JOB_LOCK:
            gui.CONTENT_JOB.update(self.content_job_before)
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
        for word in ("Čo potrebujem od teba", "Týždenná dávka", "Content Studio", "Denník a postup", "Na mobil", "Metriky"):
            self.assertIn(word, html)
        self.assertIn("ÁNO", urllib.request.urlopen(self.base + "/zabery").read().decode())
        o = self.get("/api/prehlad")
        self.assertEqual(o["piesne"][0]["nazov"], "Špaky")
        catalog = self.get("/api/piesne")
        self.assertEqual(catalog["piesne"][0]["id"], "spaky")
        self.assertFalse(catalog["piesne"][0]["ready"])  # test fixture má iba lyrics.txt
        self.assertIn("audio", catalog["piesne"][0]["missing"])
        self.assertTrue(o["model"]["vety"])
        self.assertIn("tiktok", o["nastavenia"])
        self.assertIn("Pripojiť TikTok", html)
        self.assertFalse(self.post("/api/tiktok", {})["ok"])  # bez Client key/secret sa nič nespustí
        self.assertFalse(self.post("/api/tiktok/schranka", {"kluc": "../../etc/passwd"})["ok"])
        with self.assertRaises(ValueError):
            gui.job_steps("schranka", "../../etc/passwd")
        self.assertEqual(self.get("/api/front")["stav"]["spolu"], 0)

    def test_beat_editor_api_audio_range_and_song_metadata(self):
        from unittest import mock
        audio = self.tmp / "songs" / "spaky" / "audio.wav"
        audio.write_bytes(b"0123456789abcdef")
        with mock.patch.object(beat_editor, "_duration", return_value=42.0), \
             mock.patch.object(beat_editor, "_waveform", return_value=[0.1, 0.4, 0.8, 0.2]):
            state = self.get("/api/beats?song=spaky")
            self.assertEqual(state["duration_s"], 42.0)
            self.assertEqual(state["waveform"], [0.1, 0.4, 0.8, 0.2])
            saved = self.post("/api/beats/save", {
                "song": "spaky", "bpm": 120.0, "first_beat_s": 6.25,
                "manual_markers_s": [6.25, 6.75, 7.25, 7.75],
            })
            self.assertTrue(saved["ok"])
            text = (self.tmp / "songs" / "spaky" / "song.yaml").read_text(encoding="utf-8")
            self.assertIn("bpm: 120", text)
            self.assertIn("prvy_doch_s: 6.25", text)
            self.assertIn("manual_beat_markers_s:", text)

        req = urllib.request.Request(self.base + "/audio?song=spaky", headers={"Range": "bytes=2-5"})
        with urllib.request.urlopen(req) as response:
            self.assertEqual(response.status, 206)
            self.assertEqual(response.read(), b"2345")
            self.assertIn("audio/", response.headers.get("Content-Type", ""))

        html = urllib.request.urlopen(self.base + "/").read().decode()
        self.assertIn("Audio & beat alignment", html)
        self.assertIn("beatTap()", html)

    def test_pixabay_is_optional_for_local_library_workflow(self):
        status = gui.setup_status(gui.load_cfg())
        pixabay = next(x for x in status["kroky"] if x["id"] == "pixabay")
        self.assertTrue(pixabay["nepovinne"])
        self.assertNotIn("pixabay", status["zostava"])
        html = urllib.request.urlopen(self.base + "/").read().decode()
        self.assertIn("Voliteľné: Pixabay / Pexels", html)
        self.assertIn("autocut ani renderovanie", html)

    def test_caption_generation_endpoint_runs_offline_and_records_pipeline(self):
        import csv
        import caption_review

        source_strategy = PROJECT / "strategy"
        for name in (
            "hooky.csv", "caption-sablony.csv", "caption-styly.csv",
            "hashtag-sady.csv", "hook-niky.csv", "niky-tagy.csv", "fazy.csv",
        ):
            shutil.copy2(source_strategy / name, self.tmp / "strategy" / name)
        shutil.copytree(PROJECT / "tools", self.tmp / "tools")
        with (self.tmp / "strategy" / "captions.csv").open("w", encoding="utf-8", newline="") as fh:
            csv.writer(fh).writerow([
                "song", "hook_id", "niche", "format", "on_screen_text", "caption", "hashtags",
                "slot", "lyric_ref", "cta_type", "screen_tpl", "caption_tpl", "caption_styl", "tag_set",
            ])

        inhalujem_dir = self.tmp / "songs" / "inhalujem"
        inhalujem_dir.mkdir(parents=True)
        (inhalujem_dir / "lyrics.txt").write_text("Test lyrics", encoding="utf-8")
        (inhalujem_dir / "song.yaml").write_text("title: Inhalujem\n", encoding="utf-8")

        response = self.post("/api/captions/generate", {"song": "inhalujem", "count": 25})
        self.assertTrue(response["ok"], response)
        self.assertGreater(response["created"], 0)
        self.assertLessEqual(response["created"], 25)
        queue = caption_review.list_candidates(self.tmp, song="Inhalujem", status="pending", per_page=100)
        self.assertEqual(queue["summary"]["pending"], response["created"])
        run = pipeline_runs.get_run(response["run_id"])
        self.assertIsNotNone(run)
        self.assertEqual(run["status"], "ok")
        self.assertEqual(run["stages"][0]["stage"], "caption_generate")
        self.assertEqual(run["stages"][0]["status"], "ok")

    def test_content_studio_api_has_safe_empty_state_and_validates_generation(self):
        state = self.get("/api/content/state")
        self.assertIn(state["status"], ("idle", "ok", "error"))
        self.assertFalse(state["running"])
        self.assertIsInstance(self.get("/api/content/drafts")["drafts"], list)
        with self.assertRaises(urllib.error.HTTPError) as missing:
            urllib.request.urlopen(self.base + "/api/content/draft?id=not-a-draft")
        self.assertEqual(missing.exception.code, 404)
        def post_error(path, payload):
            req = urllib.request.Request(self.base + path, data=json.dumps(payload).encode(),
                                         headers={"Content-Type": "application/json"})
            try:
                urllib.request.urlopen(req)
            except urllib.error.HTTPError as exc:
                return exc.code, json.loads(exc.read())
            self.fail("Očakávaná bola HTTP chyba.")
        code, bad = post_error("/api/content/generate", {"song": "missing-song", "idea": "", "count": 3})
        self.assertEqual(code, 400)
        self.assertFalse(bad["ok"])
        self.assertIn("pieseň", bad["chyba"])
        code, bad_count = post_error("/api/content/generate", {"song": "spaky", "idea": "", "count": 99})
        self.assertEqual(code, 400)
        self.assertFalse(bad_count["ok"])
        self.assertIn("1 až 8", bad_count["chyba"])

    def test_content_generation_runs_in_background_and_updates_state(self):
        import content_engine
        import time
        from unittest import mock
        finished = threading.Event()
        fake_draft = {"draft_id": "draft-20261217-162100-a1b2c3", "items": [{}, {}, {}]}

        def fake_generate(*args, **kwargs):
            finished.set()
            return fake_draft

        with mock.patch.object(content_engine, "generate_draft", side_effect=fake_generate):
            started = self.post("/api/content/generate", {"song": "spaky", "idea": "večerný návrat", "count": 3})
            self.assertTrue(started["ok"])
            self.assertTrue(finished.wait(2))
            deadline = time.monotonic() + 2
            state = gui.content_job_snapshot()
            while state["running"] and time.monotonic() < deadline:
                time.sleep(0.01)
                state = gui.content_job_snapshot()
        self.assertEqual(state["status"], "ok")
        self.assertEqual(state["draft_id"], fake_draft["draft_id"])
        self.assertIn("3 návrhmi", state["message"])

    def test_gui_job_records_child_stdout_and_status(self):
        import sys
        state = {"id": 71, "nazov": "Test pipeline", "bezi": True, "krok": "", "pokrok": None,
                 "riadky": [], "lane": "a", "fronta": []}
        gui._run("Test pipeline", [("Jednoduchý krok", [sys.executable, "-c", "print('pipeline-log-ok')"], False)],
                 "test-pipeline", state)
        detail = pipeline_runs.get_run(state["pipeline_run_id"])
        self.assertEqual(detail["status"], "ok")
        self.assertTrue(any("pipeline-log-ok" in row["text"] for row in detail["logs"]))
        self.assertEqual(detail["stages"][0]["status"], "ok")

    def test_publishing_snapshot_api_and_gui_controls(self):
        import publishing_engine
        from unittest import mock
        snap = self.get("/api/publishing/snapshot")
        self.assertIn("counts", snap)
        self.assertIn("posts", snap)
        self.assertEqual(snap["total"], 0)
        self.assertFalse(snap["configured"])
        html = urllib.request.urlopen(self.base + "/").read().decode()
        for marker in ('id="bfpreview"', 'id="bfsync"', 'loadBuf()', 'bfPreview()', 'bfSync()', 'Prehľad príspevkov'):
            self.assertIn(marker, html)
        self.assertIn("publishing_engine.py", str(gui.job_steps("buffer-sync")))
        self.assertIn("publishing_engine.py", str(gui.job_steps("buffer-preview")))
        with mock.patch.object(gui, "buffer_key", return_value="test-key"), \
             mock.patch.object(gui, "start_job", return_value=(True, "Zaradené")) as start:
            self.assertTrue(self.post("/api/publishing/preview", {})["ok"])
            self.assertTrue(self.post("/api/publishing/sync", {})["ok"])
        self.assertEqual([call.args[0] for call in start.call_args_list], ["buffer-preview", "buffer-sync"])

    def test_publishing_actions_require_buffer_key(self):
        from unittest import mock
        with mock.patch.object(gui, "buffer_key", return_value=""):
            preview = self.post("/api/publishing/preview", {})
            sync = self.post("/api/publishing/sync", {})
        self.assertFalse(preview["ok"])
        self.assertFalse(sync["ok"])
        self.assertIn("Buffer API", preview["sprava"])
        self.assertIn("Buffer API", sync["sprava"])

    def test_gui_navigation_is_task_oriented_and_legacy_tools_are_collapsed(self):
        html = urllib.request.urlopen(self.base + "/").read().decode()
        import re
        primary = re.search(r'<div class="side-group"><div class="side-label">PRACOVNÝ TOK</div>(.*?)</div>', html, re.S)
        self.assertIsNotNone(primary)
        main_tabs = re.findall(r'data-t="([^"]+)"', primary.group(1))
        self.assertEqual(main_tabs, ["stav", "tyzden", "videa", "zabery", "buffer"])
        self.assertIn('<details class="side-more" id="more-tools">', html)
        self.assertIn('data-t="testlab"', html)
        self.assertIn('id="home-live"', html)
        self.assertIn('id="create-test-btn"', html)
        self.assertNotIn('id="cg-experiment"', html)
        self.assertNotIn("Experimentálne Content Studio", html)
        self.assertEqual(html.count('id="song"'), 1)
        self.assertEqual(html.count('id="go"'), 1)
        self.assertIn("moreTabs.has(t)", html)

    def test_test_render_is_local_and_never_uses_git_or_publishing_steps(self):
        from unittest import mock
        name, steps = gui.job_steps("test-render", "spaky|1")
        self.assertEqual(name, "Testovací render (bez publikovania)")
        self.assertEqual(len(steps), 1)
        command = steps[0][1]
        self.assertIn("lavide.py", command)
        self.assertIn("vzorka", command)
        self.assertNotIn("git", command)
        self.assertNotIn("publishing_engine.py", command)
        with mock.patch.object(gui, "start_job", return_value=(True, "Zaradené")) as start:
            result = self.post("/api/spusti", {"akcia": "test-render", "piesen": "spaky", "pocet": 1})
        self.assertTrue(result["ok"])
        self.assertEqual(start.call_args.args, ("test-render", "spaky|1"))
        for bad in ({"piesen": "missing", "pocet": 1}, {"piesen": "spaky", "pocet": 4}):
            with self.assertRaises(urllib.error.HTTPError) as err:
                self.post("/api/spusti", {"akcia": "test-render", **bad})
            self.assertEqual(err.exception.code, 400)

    def test_local_preflight_is_recorded_in_pipeline_without_disclosing_secrets(self):
        from unittest import mock
        with mock.patch.dict(gui.os.environ, {"BUFFER_API_KEY": "secret-must-not-leak"}):
            report = self.post("/api/diagnostics/run", {})
        self.assertTrue(report["run_id"])
        self.assertNotIn("secret-must-not-leak", json.dumps(report))
        detail = pipeline_runs.get_run(report["run_id"])
        self.assertIsNotNone(detail)
        self.assertEqual(detail["name"], "Lokálna kontrola pripravenosti")
        self.assertTrue(detail["stages"])
        self.assertIn("local_preflight", [x["stage"] for x in detail["stages"]])

    def test_pipeline_history_api_and_gui(self):
        run = pipeline_runs.start_run("Test render", {"song": "spaky"})
        with pipeline_runs.track(run, "render_video", "Video 1/1", "hook H01"):
            run.log("FFmpeg render started")
        run.finish("ok", "Vytvorené jedno video")
        listing = self.get("/api/pipeline/runs?limit=10")
        self.assertEqual(listing["runs"][0]["id"], run.run_id)
        detail = self.get("/api/pipeline/run?id=" + run.run_id)
        self.assertEqual(detail["stages"][0]["label"], "Video 1/1")
        self.assertEqual(detail["status"], "ok")
        with self.assertRaises(urllib.error.HTTPError):
            urllib.request.urlopen(self.base + "/api/pipeline/run?id=../../secret")
        html = urllib.request.urlopen(self.base + "/").read().decode()
        for marker in ('data-t="pipeline"', 'id="pipeline"', 'loadPipeline()', 'Výstupy', 'pl-shell', 'pl-graph', 'Informácie o behu', 'Podrobnosti behu'):
            self.assertIn(marker, html)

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
