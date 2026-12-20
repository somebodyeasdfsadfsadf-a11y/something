"""Cutoff piesne (pouzit_od_s / pouzit_do_s): úryvky len vnútri, koniec na konci riadku, vyradené s dôvodom."""
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import beat_editor  # noqa: E402
import lavide  # noqa: E402

CFG = {"hooks": {"preroll_s": 0.25, "length_s": 13, "min_s": 8, "max_s": 20}}


def aligned(n_lines=12, line_s=3.0, start=10.0):
    words = []
    for li in range(n_lines):
        t = start + li * line_s
        words.append({"line": li, "w": f"slovo{li}", "start": t, "end": t + line_s - 0.5})
    return {"words": words, "lines": [f"riadok {i}" for i in range(n_lines)]}


class TestHookWindow(unittest.TestCase):
    def test_bez_cutoffu_rovnako_ako_predtym(self):
        al = aligned()
        self.assertEqual(lavide.hook_window(al, 2, CFG, 100.0), lavide.hook_window(al, 2, CFG, 100.0, 0.0, None))

    def test_koniec_na_konci_riadku_pred_cutoffom(self):
        al = aligned()
        s, e = lavide.hook_window(al, 0, CFG, 100.0, 0.0, 22.0)
        self.assertLessEqual(e, 22.0)
        self.assertIn(round(e - 0.6, 2), {round(w["end"], 2) for w in al["words"]} | {22.0 - 0.6})

    def test_zaciatok_pred_cutoffom_sa_vyradi(self):
        self.assertIsNone(lavide.hook_window(aligned(), 0, CFG, 100.0, 15.0, None))

    def test_prikratky_sa_vyradi(self):
        self.assertIsNone(lavide.hook_window(aligned(), 0, CFG, 100.0, 0.0, 15.0))

    def test_cutoff_zo_song_yaml(self):
        self.assertEqual(lavide.cutoff({"pouzit_od_s": "2,5", "pouzit_do_s": 500}, 100.0), (2.5, 100.0))
        self.assertEqual(lavide.cutoff({}, 100.0), (0.0, 100.0))


@unittest.skipUnless(shutil.which("ffmpeg"), "treba ffmpeg")
class TestEditorCutoff(unittest.TestCase):
    def setUp(self):
        import subprocess
        self.tmp = Path(tempfile.mkdtemp())
        self.song = self.tmp / "songs" / "demo"
        self.song.mkdir(parents=True)
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=f=440:d=60", str(self.song / "audio.wav")], check=True)
        (self.song / "song.yaml").write_text("title: Demo\nbpm: 104\n", encoding="utf-8")
        self.cfg = {"paths": {"songs": "songs"}}

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_ulozenie_nacitanie_a_zachovanie(self):
        beat_editor.save_state(self.tmp, self.cfg, {"song": "demo", "bpm": 104, "first_beat_s": 1.0,
                                                    "cutoff_od_s": 5.0, "cutoff_do_s": 40.0})
        st = beat_editor.get_state(self.tmp, self.cfg, "demo", include_waveform=False)
        self.assertEqual((st["cutoff_od_s"], st["cutoff_do_s"]), (5.0, 40.0))
        beat_editor.save_state(self.tmp, self.cfg, {"song": "demo", "bpm": 104, "first_beat_s": 1.0})   # stará stránka
        st = beat_editor.get_state(self.tmp, self.cfg, "demo", include_waveform=False)
        self.assertEqual((st["cutoff_od_s"], st["cutoff_do_s"]), (5.0, 40.0))
        beat_editor.save_state(self.tmp, self.cfg, {"song": "demo", "bpm": 104, "cutoff_od_s": None, "cutoff_do_s": None})
        st = beat_editor.get_state(self.tmp, self.cfg, "demo", include_waveform=False)
        self.assertEqual((st["cutoff_od_s"], st["cutoff_do_s"]), (None, None))

    def test_neplatny_cutoff(self):
        with self.assertRaises(beat_editor.BeatEditorError):
            beat_editor.save_state(self.tmp, self.cfg, {"song": "demo", "cutoff_od_s": 30.0, "cutoff_do_s": 33.0})

    def test_uryvky_a_zastarany_cutoff(self):
        b = self.song / "build"
        b.mkdir()
        (b / "hooks.json").write_text(json.dumps([{"hook_id": "H1", "start": 10, "end": 22, "uryvok_text": "x"}]))
        (b / "hooks-meta.json").write_text(json.dumps({"cutoff": [0.0, 60.0], "vyradene": []}))
        st = beat_editor.get_state(self.tmp, self.cfg, "demo", include_waveform=False)
        self.assertEqual(st["hooks"][0]["hook_id"], "H1")
        self.assertFalse(st["hooks_stale"])
        beat_editor.save_state(self.tmp, self.cfg, {"song": "demo", "cutoff_od_s": 12.0})
        self.assertTrue(beat_editor.get_state(self.tmp, self.cfg, "demo", include_waveform=False)["hooks_stale"])


class TestLoadHooks(unittest.TestCase):
    def test_zmena_cutoffu_prepocita(self):
        with tempfile.TemporaryDirectory() as d:
            sd = Path(d)
            (sd / "build").mkdir()
            (sd / "build" / "hooks.json").write_text("[]")
            (sd / "build" / "hooks-meta.json").write_text(json.dumps({"cutoff": [0.0, 60.0]}))
            with mock.patch.object(lavide, "song_dir", return_value=sd), \
                    mock.patch.object(lavide, "find_audio", return_value=sd / "a.wav"), \
                    mock.patch.object(lavide, "probe_duration", return_value=60.0), \
                    mock.patch.object(lavide, "cmd_hooks", return_value=[{"hook_id": "nove"}]) as ch:
                with mock.patch.object(lavide, "song_meta", return_value={}):
                    self.assertEqual(lavide.load_hooks({}, "x"), [])
                    ch.assert_not_called()
                with mock.patch.object(lavide, "song_meta", return_value={"pouzit_od_s": 5}):
                    self.assertEqual(lavide.load_hooks({}, "x"), [{"hook_id": "nove"}])


if __name__ == "__main__":
    unittest.main()
