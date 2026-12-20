import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import pipeline_runs


class TestPipelineRuns(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_run_stages_logs_artifacts_and_summary(self):
        run = pipeline_runs.start_run("Render batch", {"song": "spaky", "api_key": "should-not-appear"}, root=self.root)
        with pipeline_runs.track(run, "render", "Video 1/2", "hook H01"):
            run.log("upload token=very-secret-value", "info", "worker")
            run.log("Authorization: Bearer abcdefghijklmnopqrstuvwxyz012345", "info", "worker")
        output = self.root / "video.mp4"
        output.write_bytes(b"video")
        run.artifact(output, "video", "Preview video")
        run.finish("ok", "Vytvorené 1 video")

        detail = pipeline_runs.get_run(run.run_id, root=self.root)
        self.assertEqual(detail["status"], "ok")
        self.assertEqual(detail["name"], "Render batch")
        self.assertEqual(detail["context"]["api_key"], "[REDACTED]")
        self.assertEqual(detail["stages"][0]["label"], "Video 1/2")
        self.assertEqual(detail["stages"][0]["status"], "ok")
        self.assertEqual(detail["artifacts"][0]["size"], 5)
        self.assertIn("[REDACTED]", detail["logs"][0]["text"])
        self.assertNotIn("very-secret-value", detail["logs"][0]["text"])
        self.assertEqual(detail["logs"][1]["text"], "Authorization: [REDACTED]")

        rows = pipeline_runs.list_runs(10, root=self.root)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["id"], run.run_id)
        self.assertNotIn("logs", rows[0])


    def test_instance_track_used_by_gui_records_stage(self):
        run = pipeline_runs.start_run("Caption generation", root=self.root)
        with run.track("caption_generate", "Generovanie caption kandidátov", "offline templates"):
            run.log("Vytváram návrhy", source="caption_review")
        run.finish("ok", "Vytvorené návrhy")

        detail = pipeline_runs.get_run(run.run_id, root=self.root)
        self.assertEqual(detail["status"], "ok")
        self.assertEqual(len(detail["stages"]), 1)
        self.assertEqual(detail["stages"][0]["stage"], "caption_generate")
        self.assertEqual(detail["stages"][0]["status"], "ok")
        self.assertEqual(detail["logs"][0]["text"], "Vytváram návrhy")

    def test_current_run_attaches_to_gui_worker_id(self):
        run = pipeline_runs.start_run("Parent GUI run", root=self.root)
        with mock.patch.dict(os.environ, {"LAVIDE_PIPELINE_RUN_ID": run.run_id}):
            attached, owner = pipeline_runs.current_run("Child render", root=self.root)
        self.assertFalse(owner)
        self.assertEqual(attached.run_id, run.run_id)

    def test_unknown_or_invalid_run_id_is_safe(self):
        self.assertIsNone(pipeline_runs.get_run("../../secret", root=self.root))
        self.assertIsNone(pipeline_runs.get_run("not-a-real-run-id", root=self.root))


if __name__ == "__main__":
    unittest.main()
