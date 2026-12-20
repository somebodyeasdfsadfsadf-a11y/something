import sys
import tempfile
import shutil
import subprocess
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import beat_editor  # noqa: E402
import beats  # noqa: E402
import zostrih  # noqa: E402
import zabery  # noqa: E402


class BeatGridTests(unittest.TestCase):
    def test_bpm_anchor_does_not_create_beats_inside_intro(self):
        grid = beats.grid_from_bpm(120, 4.0, 0.0, 8.0)
        self.assertEqual(grid[:3], [4.0, 4.5, 5.0])
        self.assertTrue(all(x >= 4.0 for x in grid))

    def test_bpm_grid_preserves_global_bar_phase_after_excerpt_start(self):
        grid, offset = beats.grid_from_bpm_indexed(120, 4.0, 5.1, 5.0)
        self.assertAlmostEqual(grid[0], 0.4, places=3)
        self.assertEqual(offset, 3)
        cuts = beats.plan_cuts(5.0, 2, grid, every=4, first_min=0.1, min_seg=0.5,
                               tail_s=0.5, beat_index_offset=offset)
        self.assertTrue(cuts)
        self.assertTrue(any(abs(c - grid[i]) < 1e-6 and (i + offset) % 4 == 0
                            for c in cuts for i in range(len(grid))))

    def test_manual_markers_are_relative_to_excerpt(self):
        self.assertEqual(beats.grid_from_markers([1, 2, 3, 4, 5], 2.0, 2.5), [0.0, 1.0, 2.0])

    def test_cut_editor_prefers_manual_markers(self):
        markers = [4.0, 4.5, 5.0, 5.5, 6.0]
        got = zostrih.doby_hudby(None, 3.0, 4.0, {"manual_beat_markers_s": markers})
        self.assertEqual(got, [1.0, 1.5, 2.0, 2.5, 3.0])

    def test_cut_editor_prefers_bpm_anchor_before_auto_detection(self):
        got = zostrih.doby_hudby(None, 0.0, 8.0, {"bpm": 120, "prvy_doch_s": 3.0})
        self.assertEqual(got[:3], [3.0, 3.5, 4.0])


class BeatEditorStorageTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.song = self.root / "songs" / "song-a"
        self.song.mkdir(parents=True)
        (self.song / "audio.mp3").write_bytes(b"not-real-audio")
        (self.song / "song.yaml").write_text(
            "title: Demo\n# Keep this note\n# bpm: 100\nstock_queries: [city night]\n",
            encoding="utf-8",
        )
        self.cfg = {"paths": {"songs": "songs"}}

    def tearDown(self):
        self.tmp.cleanup()

    @patch("beat_editor._duration", return_value=90.0)
    def test_save_preserves_existing_song_yaml_and_stores_grid(self, _duration):
        result = beat_editor.save_state(self.root, self.cfg, {
            "song": "song-a", "bpm": 118.5, "first_beat_s": 7.32,
            "manual_markers_s": [8.5, 7.5, 8.0, 8.5],
        })
        self.assertTrue(result["ok"])
        text = (self.song / "song.yaml").read_text(encoding="utf-8")
        self.assertIn("# Keep this note", text)
        self.assertIn("stock_queries: [city night]", text)
        self.assertEqual(sum(1 for line in text.splitlines() if line.startswith("bpm:")), 1)
        import yaml
        parsed = yaml.safe_load(text)
        self.assertEqual(parsed["bpm"], 118.5)
        self.assertEqual(parsed["prvy_doch_s"], 7.32)
        self.assertEqual(parsed["manual_beat_markers_s"], [7.5, 8.0, 8.5])


    @patch("beat_editor._duration", return_value=90.0)
    def test_repeated_save_does_not_duplicate_beat_editor_comment(self, _duration):
        payload = {"song": "song-a", "bpm": 120, "first_beat_s": 3.5,
                   "manual_markers_s": [3.5, 4.0, 4.5]}
        beat_editor.save_state(self.root, self.cfg, payload)
        beat_editor.save_state(self.root, self.cfg, payload)
        text = (self.song / "song.yaml").read_text(encoding="utf-8")
        comment = "# Beat grid edited in LaVide: BPM + first beat anchor and optional exact manual beat markers."
        self.assertEqual(text.count(comment), 1)

    def test_render_audio_lookup_accepts_descriptive_filename(self):
        (self.song / "audio.mp3").unlink()
        audio = self.song / "Inhalujem-master.wav"
        audio.write_bytes(b"not-real-audio")
        found = zabery._audio_piesne({"_dir": str(self.root), "paths": {"songs": "songs"}}, "song-a")
        self.assertEqual(found, audio)

    @patch("beat_editor._duration", return_value=20.0)
    def test_rejects_marker_outside_track(self, _duration):
        with self.assertRaises(beat_editor.BeatEditorError):
            beat_editor.save_state(self.root, self.cfg, {
                "song": "song-a", "bpm": 120, "first_beat_s": 2.0,
                "manual_markers_s": [21.0],
            })

    def test_rejects_path_traversal(self):
        with self.assertRaises(beat_editor.BeatEditorError):
            beat_editor.song_dir(self.root, self.cfg, "../secret")

    @unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg")
    def test_auto_detector_suggests_tempo_but_does_not_guess_first_beat(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            song = root / "songs" / "demo"
            song.mkdir(parents=True)
            audio = song / "audio.wav"
            subprocess.run([
                "ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i",
                "aevalsrc='0.9*sin(2*PI*1000*t)*lt(mod(t-3,0.5),0.025)*gte(t,3)':s=44100:d=35",
                str(audio),
            ], check=True)
            result = beat_editor.auto_detect(root, {"paths": {"songs": "songs"}}, "demo")
            self.assertAlmostEqual(result["bpm"], 120.0, delta=2.0)
            self.assertIsNone(result["first_beat_s"])

    @patch("beat_editor._duration", return_value=90.0)
    def test_state_reads_legacy_fields(self, _duration):
        (self.song / "song.yaml").write_text("title: Demo\nbpm: 120\nprvy_doch_s: 4.25\n", encoding="utf-8")
        state = beat_editor.get_state(self.root, self.cfg, "song-a", include_waveform=False)
        self.assertEqual(state["bpm"], 120.0)
        self.assertEqual(state["first_beat_s"], 4.25)
        self.assertEqual(state["waveform"] if "waveform" in state else None, None)


if __name__ == "__main__":
    unittest.main()
