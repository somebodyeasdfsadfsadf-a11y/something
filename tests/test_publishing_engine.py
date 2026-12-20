from __future__ import annotations

import datetime as dt
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pipeline_runs
import publishing_engine as engine
import publikovanie as pub

UTC = dt.timezone.utc


class PublishingSnapshotTests(unittest.TestCase):
    def test_snapshot_classifies_posts_and_accounts_without_network(self):
        now = dt.datetime(2027, 1, 10, 8, 0, tzinfo=UTC)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder = root / "publish"
            pub.bf_save(folder, {
                "2027-01-10/1200_v1.mp4": {"kanaly": {
                    "tt-noc": {"siet": "tiktok", "post_id": "p1", "due": "2027-01-10T12:00:00+00:00"},
                    "tt-hudba": {"siet": "tiktok", "post_id": "p2", "due": "2027-01-10T07:00:00+00:00",
                                  "buffer_status": "sent", "stav": "ok"},
                    "tt-vnutro": {"siet": "tiktok", "post_id": "p3", "due": "2027-01-10T13:00:00+00:00",
                                   "buffer_status": "error"},
                }},
            })
            cfg = {"_dir": root, "publish": {"folder": "publish", "buffer": {"enabled": True}}}
            with patch("tools.buffer_fronta.api_key", return_value=""):
                snap = engine.snapshot(cfg, now=now)
            self.assertEqual(snap["total"], 3)
            self.assertEqual(snap["counts"]["scheduled"], 1)
            self.assertEqual(snap["counts"]["published"], 1)
            self.assertEqual(snap["counts"]["error"], 1)
            self.assertFalse(snap["configured"])
            self.assertEqual(len(snap["accounts"]), 3)


class PublishingPreviewTests(unittest.TestCase):
    def test_preview_queries_channels_but_does_not_write_manifest_or_upload(self):
        import datetime as _dt
        import time
        from unittest.mock import Mock
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder = root / "publish"
            due = dt.datetime.now(UTC) + dt.timedelta(days=2)
            day = folder / due.strftime("%Y-%m-%d")
            day.mkdir(parents=True)
            video = day / (due.strftime("%H%M") + "_demo.mp4")
            video.write_bytes(b"video")
            video.with_suffix(".txt").write_text("=== TIKTOK (popis) ===\nDemo caption", encoding="utf-8")
            cfg = {"_dir": root, "paths": {"log_csv": "strategy/videa-log.csv"},
                   "publish": {"folder": "publish", "buffer": {
                       "enabled": True, "platforms": ["tiktok"], "limit_na_kanal": 10,
                   }}, "schedule": {"timezone": "UTC"}}
            buffer_fronta = engine._imports()[1]
            with patch.object(buffer_fronta, "api_key", return_value="fake-key"), \
                 patch.object(engine.pub, "bf_org", return_value="org"), \
                 patch.object(engine.pub, "bf_channels", return_value=[{"id": "ch1", "service": "tiktok", "name": "Test"}]), \
                 patch.object(engine.pub, "bf_upload") as upload, \
                 patch.object(engine.pub, "bf_create_post") as create:
                result = engine.preview(cfg, object(), log=lambda *_: None)
            self.assertTrue(result["preview"])
            self.assertFalse(result["changes_made"])
            self.assertGreaterEqual(result["scheduled_candidates"], 1)
            self.assertFalse((folder / pub.BF_ZAZNAM).exists())
            upload.assert_not_called()
            create.assert_not_called()


class PublishingStatusSyncTests(unittest.TestCase):
    def test_sync_updates_status_and_appends_audit_events(self):
        now = dt.datetime(2027, 1, 10, 8, 0, tzinfo=UTC)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder = root / "publish"
            pub.bf_save(folder, {
                "2027-01-10/1200_v1.mp4": {"kanaly": {
                    "tt-noc": {"siet": "tiktok", "post_id": "p1", "due": "2027-01-10T12:00:00+00:00"},
                    "tt-hudba": {"siet": "tiktok", "post_id": "p2", "due": "2027-01-10T13:00:00+00:00"},
                }},
            })
            cfg = {"_dir": root, "publish": {"folder": "publish", "buffer": {"enabled": False}}}
            status_map = {"p1": "sent", "p2": "error"}
            fake_tracker = pipeline_runs.start_run("test", root=root / "runs")
            buffer_fronta = engine._imports()[1]
            with patch.object(buffer_fronta, "api_key", return_value="fake-key"), \
                 patch.object(engine.pub, "bf_post_status", side_effect=lambda rq, key, pid: status_map[pid]), \
                 patch.object(engine.pipeline_runs, "current_run", return_value=(fake_tracker, True)):
                result = engine.sync_statuses(cfg, object(), folder=folder, now=now, force=True, log=lambda *_: None)
            self.assertEqual((result["checked"], result["changed"], result["errors"]), (2, 2, 0))
            saved = pub.bf_record(folder)
            self.assertEqual(saved["2027-01-10/1200_v1.mp4"]["kanaly"]["tt-noc"]["stav"], "ok")
            self.assertEqual(saved["2027-01-10/1200_v1.mp4"]["kanaly"]["tt-hudba"]["buffer_status"], "error")
            self.assertEqual(engine._bucket(saved["2027-01-10/1200_v1.mp4"]["kanaly"]["tt-hudba"], now), "error")
            events = (folder / "publishing-events.jsonl").read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(events), 2)
            self.assertEqual(json.loads(events[0])["event"], "status_changed")

    def test_sync_continues_after_one_api_error(self):
        now = dt.datetime(2027, 1, 10, 8, 0, tzinfo=UTC)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder = root / "publish"
            pub.bf_save(folder, {"2027-01-10/1200_v1.mp4": {"kanaly": {
                "a": {"siet": "tiktok", "post_id": "bad", "due": "2027-01-10T12:00:00+00:00"},
                "b": {"siet": "tiktok", "post_id": "good", "due": "2027-01-10T13:00:00+00:00"},
            }}})
            cfg = {"_dir": root, "publish": {"folder": "publish", "buffer": {"enabled": False}}}
            tracker = pipeline_runs.start_run("test", root=root / "runs")
            buffer_fronta = engine._imports()[1]
            def status(_rq, _key, post_id):
                if post_id == "bad":
                    raise RuntimeError("temporary remote error")
                return "scheduled"
            with patch.object(buffer_fronta, "api_key", return_value="fake-key"), \
                 patch.object(engine.pub, "bf_post_status", side_effect=status), \
                 patch.object(engine.pipeline_runs, "current_run", return_value=(tracker, True)):
                result = engine.sync_statuses(cfg, object(), folder=folder, now=now, force=True, log=lambda *_: None)
            self.assertEqual(result["checked"], 1)
            self.assertEqual(result["errors"], 1)
            self.assertEqual(pub.bf_record(folder)["2027-01-10/1200_v1.mp4"]["kanaly"]["b"]["buffer_status"], "scheduled")
            self.assertIn("status_error", pub.bf_record(folder)["2027-01-10/1200_v1.mp4"]["kanaly"]["a"])
            events = [json.loads(row) for row in (folder / "publishing-events.jsonl").read_text(encoding="utf-8").splitlines()]
            self.assertTrue(any(event["event"] == "status_sync_error" for event in events))

    def test_sync_clears_stale_legacy_published_flag_when_remote_is_queued(self):
        now = dt.datetime(2027, 1, 10, 8, 0, tzinfo=UTC)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder = root / "publish"
            pub.bf_save(folder, {"2027-01-10/1200_v1.mp4": {"kanaly": {
                "a": {"siet": "tiktok", "post_id": "p1", "due": "2027-01-10T12:00:00+00:00",
                      "stav": "ok", "buffer_status": "sent"},
            }}})
            cfg = {"_dir": root, "publish": {"folder": "publish"}}
            tracker = pipeline_runs.start_run("test", root=root / "runs")
            buffer_fronta = engine._imports()[1]
            with patch.object(buffer_fronta, "api_key", return_value="fake-key"), \
                 patch.object(engine.pub, "bf_post_status", return_value="scheduled"), \
                 patch.object(engine.pipeline_runs, "current_run", return_value=(tracker, True)):
                engine.sync_statuses(cfg, object(), folder=folder, now=now, force=True, log=lambda *_: None)
            row = pub.bf_record(folder)["2027-01-10/1200_v1.mp4"]["kanaly"]["a"]
            self.assertEqual(row["stav"], "scheduled")
            self.assertEqual(engine._bucket(row, now), "scheduled")


if __name__ == "__main__":
    unittest.main()
