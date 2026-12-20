from __future__ import annotations

import csv
import shutil
import tempfile
import unittest
from pathlib import Path

import caption_review
import lavide
import pipeline_runs
from unittest import mock


PROJECT = Path(__file__).resolve().parents[1]


class CaptionModerationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        shutil.copytree(PROJECT / "strategy", self.root / "strategy")
        shutil.copytree(PROJECT / "tools", self.root / "tools")
        captions = self.root / "strategy" / "captions.csv"
        captions.write_text(
            "song,hook_id,niche,format,on_screen_text,caption,hashtags,slot,lyric_ref,cta_type,screen_tpl,caption_tpl,caption_styl,tag_set\n",
            encoding="utf-8",
        )

    def tearDown(self):
        self.temp.cleanup()

    def test_generation_stages_candidates_without_touching_live_captions(self):
        before = (self.root / "strategy" / "captions.csv").read_bytes()
        result = caption_review.generate_candidates(self.root, "Špaky", 4, seed="test-moderation")
        self.assertGreater(result["created"], 0)
        self.assertLessEqual(result["created"], 4)
        self.assertEqual((self.root / "strategy" / "captions.csv").read_bytes(), before)
        listed = caption_review.list_candidates(self.root, song="Špaky", status="pending", per_page=100)
        self.assertEqual(listed["summary"]["pending"], result["created"])

    def test_inhalujem_generation_runs_inside_pipeline_track(self):
        """Reproduces the exact GUI sequence that previously failed on run.track."""
        run_root = self.root / "pipeline-runs"
        run = pipeline_runs.start_run(
            "Lokálne generovanie caption návrhov",
            {"song": "Inhalujem", "count": 25, "engine": "offline_templates"},
            root=run_root,
        )
        with run.track(
            "caption_generate",
            "Generovanie caption kandidátov",
            "Lokálne šablóny + existujúce lyric hooky",
        ):
            result = caption_review.generate_candidates(
                self.root, "Inhalujem", 25, seed="gui-api-smoke-inhalujem"
            )
        run.log(result["message"], source="caption_review")
        run.artifact(self.root / "strategy" / "caption-review.sqlite3", "database", "Moderovacia fronta")
        run.finish("ok", result["message"])

        self.assertGreater(result["created"], 0)
        queued = caption_review.list_candidates(
            self.root, song="Inhalujem", status="pending", per_page=100
        )
        self.assertEqual(queued["summary"]["pending"], result["created"])
        detail = pipeline_runs.get_run(run.run_id, root=run_root)
        self.assertEqual(detail["status"], "ok")
        self.assertEqual(detail["stages"][0]["stage"], "caption_generate")
        self.assertEqual(detail["stages"][0]["status"], "ok")

    def test_csv_import_and_mixed_bulk_moderation(self):
        csv_text = (
            "lyric_ref,on_screen_text,caption,hashtags,niche,format,slot\n"
            'SP-L1,"POV test 1","Caption test 1","#introvert","introvert","lyric_overlay","weekday_late"\n'
            'SP-L3,"POV test 2","Caption test 2","#nostalgia","zly_den","lyric_overlay","weekend_late"\n'
        )
        imported = caption_review.import_candidates_csv(self.root, "Špaky", csv_text)
        self.assertEqual(imported["created"], 2)
        pending = caption_review.list_candidates(self.root, song="Špaky", status="pending", per_page=100)
        ids = [x["candidate_id"] for x in pending["items"]]
        approved, rejected = ids[0], ids[1]
        result = caption_review.moderate_mixed(self.root, [approved], [rejected])
        self.assertEqual(result["approved"], 1)
        self.assertEqual(result["rejected"], 1)
        self.assertEqual(result["appended"], 1)
        rows = list(csv.DictReader((self.root / "strategy" / "captions.csv").open(encoding="utf-8")))
        self.assertEqual(len(rows), 1)
        self.assertIn(rows[0]["caption"], {"Caption test 1", "Caption test 2"})
        listed = caption_review.list_candidates(self.root, song="Špaky", status="all", per_page=100)
        self.assertEqual(listed["summary"]["approved"], 1)
        self.assertEqual(listed["summary"]["rejected"], 1)

    def test_duplicate_csv_import_is_skipped(self):
        csv_text = 'lyric_ref,on_screen_text,caption\nSP-L1,"Same screen","Same caption"\n'
        first = caption_review.import_candidates_csv(self.root, "Špaky", csv_text)
        second = caption_review.import_candidates_csv(self.root, "Špaky", csv_text)
        self.assertEqual(first["created"], 1)
        self.assertEqual(second["created"], 0)
        self.assertEqual(second["skipped"], 1)

    def test_invalid_hook_reference_is_rejected(self):
        csv_text = 'lyric_ref,on_screen_text,caption\nNO-SUCH-HOOK,"Screen","Caption"\n'
        with self.assertRaises(caption_review.CaptionReviewError):
            caption_review.import_candidates_csv(self.root, "Špaky", csv_text)

    def test_selection_filtered_returns_only_pending_and_caps_at_1000(self):
        csv_text = 'lyric_ref,on_screen_text,caption,niche\nSP-L1,"One","One caption","introvert"\nSP-L3,"Two","Two caption","zly_den"\n'
        caption_review.import_candidates_csv(self.root, "Špaky", csv_text)
        selected = caption_review.select_filtered_candidates(self.root, song="Špaky", niche="introvert")
        self.assertEqual(selected["selected"], 1)
        self.assertEqual(selected["total"], 1)

    def test_large_queue_can_be_moderated_in_safe_batches_of_1000(self):
        rows = ["lyric_ref,on_screen_text,caption,niche"]
        rows.extend(f'SP-L1,"Screen {i}","Caption {i}","introvert"' for i in range(1005))
        imported = caption_review.import_candidates_csv(self.root, "Špaky", "\n".join(rows))
        self.assertEqual(imported["created"], 1005)
        selected = caption_review.select_filtered_candidates(self.root, song="Špaky", niche="introvert")
        self.assertEqual(selected["selected"], 1000)
        self.assertEqual(selected["total"], 1005)
        self.assertTrue(selected["truncated"])
        with self.assertRaises(caption_review.CaptionReviewError):
            caption_review.moderate_mixed(self.root, [f"id{i}" for i in range(1001)], [])

    def test_approved_caption_enters_the_existing_renderer_and_rejected_does_not(self):
        csv_text = (
            "lyric_ref,on_screen_text,caption,niche\n"
            'SP-L1,"Approved screen","Approved caption",""\n'
            'SP-L1,"Rejected screen","Rejected caption",""\n'
        )
        caption_review.import_candidates_csv(self.root, "Špaky", csv_text)
        pending = caption_review.list_candidates(self.root, song="Špaky", status="pending", per_page=20)
        by_screen = {item["row"]["on_screen_text"]: item["candidate_id"] for item in pending["items"]}
        caption_review.moderate_mixed(
            self.root,
            [by_screen["Approved screen"]],
            [by_screen["Rejected screen"]],
        )
        log_csv = self.root / "strategy" / "videa-log.csv"
        (self.root / "strategy" / "fazy.csv").write_text("dim,id,stav\n", encoding="utf-8")
        cfg = {"paths": {"log_csv": str(log_csv), "captions_csv": str(self.root / "strategy" / "captions.csv")},
               "band": {}}
        with mock.patch.object(lavide, "song_meta", lambda _cfg, _song: {"title": "Špaky", "band": {}}):
            active = lavide.load_captions(cfg, "Špaky", {"hook_id": "SP-L1", "uryvok_text": "test lyric"})
        screens = {row["on_screen_text"] for row in active}
        self.assertIn("Approved screen", screens)
        self.assertNotIn("Rejected screen", screens)


if __name__ == "__main__":
    unittest.main()
