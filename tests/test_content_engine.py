import csv
import json
import shutil
import sys
import tempfile
import unittest
from unittest import mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import content_engine as C  # noqa: E402


class FakeProvider:
    name = "fake"
    model = "offline-test"

    def __init__(self, items):
        self.items = items
        self.calls = 0

    def generate(self, system_prompt, user_prompt, count):
        self.calls += 1
        self.system_prompt = system_prompt
        self.user_prompt = user_prompt
        return self.items, {"total_tokens": 123}


def make_item(concept="Introvert na piatkovej akcii"):
    return {
        "concept": concept,
        "hook_ref": "TST-L1",
        "niche": "introvert",
        "screen_text": "v piatok chcem ostať doma",
        "caption": "introvert na párty, poznáš to? TestSong",
        "hashtags": ["#introvert", "#piatok", "#lavide"],
        "cta_type": "comment",
        "visual_brief": "Človek pri okne večer, svetlá mesta v pozadí, pokojná ručná kamera.",
        "style_notes": "Jemný handheld, prirodzené svetlo.",
    }


class ContentEngineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "songs" / "test-song").mkdir(parents=True)
        (self.root / "songs" / "test-song" / "song.yaml").write_text("title: TestSong\n", encoding="utf-8")
        (self.root / "songs" / "test-song" / "lyrics.txt").write_text("Téma: introvert medzi ľuďmi.\nPrvý verš\nDruhý verš\n", encoding="utf-8")
        (self.root / "strategy").mkdir()
        self._csv("hooky.csv", [
            {"lyric_ref": "TST-L1", "piesen": "TestSong", "nalada": "každodenná", "uryvok_text": "Prvý verš\nDruhý verš", "vaha": "1", "stav": "aktívne"},
            {"lyric_ref": "TST-L2", "piesen": "TestSong", "nalada": "záloha", "uryvok_text": "Neaktívny hook", "vaha": "0", "stav": "vypnuté"},
        ])
        self._csv("hook-niky.csv", [{"lyric_ref": "TST-L1", "niches": "introvert;sk_cz_hudba"}])
        self._csv("niky-tagy.csv", [{"niche": "introvert", "n1": "#introvert", "n2": "#socialnabateria"},
                                    {"niche": "sk_cz_hudba", "n1": "#novahudba", "n2": "#akustika"}])
        self._csv("captions.csv", [], fields=C.CAPTION_FIELDS)
        (self.root / "bezpecnost.yaml").write_bytes((ROOT / "bezpecnost.yaml").read_bytes())
        (self.root / "strategy" / "KONTEXT-PROMPT.md").write_text("Listener point of view.", encoding="utf-8")
        (self.root / "strategy" / "niky.md").write_text("introvert", encoding="utf-8")
        (self.root / "strategy" / "tiktok-captions-pravidla.md").write_text("Short honest captions.", encoding="utf-8")
        (self.root / "strategy" / "vitazi.md").write_text("No proven winner yet.", encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def _csv(self, name, rows, fields=None):
        path = self.root / "strategy" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        fields = fields or list(rows[0].keys())
        with path.open("w", encoding="utf-8", newline="") as fh:
            writer = csv.DictWriter(fh, fieldnames=fields)
            writer.writeheader()
            writer.writerows(rows)

    def test_load_context_only_active_hooks_and_allowed_niches(self):
        ctx = C.load_context(self.root, "TestSong")
        self.assertEqual(ctx["song_slug"], "test-song")
        self.assertEqual(ctx["song_title"], "TestSong")
        self.assertEqual([x["lyric_ref"] for x in ctx["hooks"]], ["TST-L1"])
        self.assertEqual(ctx["hooks"][0]["niches"], ["introvert", "sk_cz_hudba"])

    def test_generate_saves_draft_but_does_not_change_live_captions(self):
        provider = FakeProvider([make_item()])
        before = (self.root / "strategy" / "captions.csv").read_bytes()
        draft = C.generate_draft(self.root, "test-song", "introvert na piatkovej akcii", 1, provider=provider)
        self.assertEqual(draft["status"], "draft")
        self.assertEqual(draft["items"][0]["lyric_excerpt"], "Prvý verš")
        self.assertEqual(provider.calls, 1)
        self.assertIn("listener/viewer", provider.system_prompt)
        self.assertEqual((self.root / "strategy" / "captions.csv").read_bytes(), before)
        stored = C.get_draft(self.root, draft["draft_id"])
        self.assertEqual(stored["draft_id"], draft["draft_id"])
        self.assertTrue(C.list_drafts(self.root))

    def test_approval_exports_caption_and_visual_brief_only_after_review(self):
        draft = C.generate_draft(self.root, "test-song", count=1, provider=FakeProvider([make_item()]))
        result = C.approve_draft(self.root, draft["draft_id"])
        self.assertEqual(result["approved"], 1)
        rows = C._read_csv(self.root / "strategy" / "captions.csv")
        briefs = C._read_csv(self.root / "strategy" / "content-briefs.csv")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["song"], "TestSong")
        self.assertEqual(rows[0]["lyric_ref"], "TST-L1")
        self.assertIn("v piatok chcem ostať doma|Prvý verš", rows[0]["on_screen_text"])
        self.assertEqual(len(briefs), 1)
        self.assertIn("Človek pri okne", briefs[0]["visual_brief"])
        self.assertEqual(C.get_draft(self.root, draft["draft_id"])["status"], "approved")
        with self.assertRaises(C.ContentError):
            C.approve_draft(self.root, draft["draft_id"])

    def test_approval_is_rolled_back_if_one_export_file_cannot_be_written(self):
        draft = C.generate_draft(self.root, "test-song", count=1, provider=FakeProvider([make_item()]))
        captions = self.root / "strategy" / "captions.csv"
        briefs = self.root / "strategy" / "content-briefs.csv"
        draft_path = self.root / "content" / "drafts" / f"{draft['draft_id']}.json"
        before_captions = captions.read_bytes()
        before_draft = draft_path.read_bytes()
        real_replace = C.os.replace
        failed = {"once": False}

        def fail_briefs_once(src, dst):
            if Path(dst) == briefs and not failed["once"]:
                failed["once"] = True
                raise OSError("simulated disk write failure")
            return real_replace(src, dst)

        with mock.patch("content_engine.os.replace", side_effect=fail_briefs_once):
            with self.assertRaisesRegex(OSError, "simulated disk write failure"):
                C.approve_draft(self.root, draft["draft_id"])

        self.assertEqual(captions.read_bytes(), before_captions)
        self.assertFalse(briefs.exists())
        self.assertEqual(draft_path.read_bytes(), before_draft)

    def test_partial_approval_and_rejection_are_explicit(self):
        items = [make_item("Introvert na akcii"), make_item("Tichý návrat domov")]
        items[1]["screen_text"] = "po akcii chcem len ticho"
        items[1]["caption"] = "introvert po večeri, poznáš to? TestSong"
        items[1]["visual_brief"] = "Prázdna nočná ulica, človek kráča domov, pokojný záber."
        draft = C.generate_draft(self.root, "test-song", count=2, provider=FakeProvider(items))
        C.approve_draft(self.root, draft["draft_id"], ["item-001"])
        self.assertEqual(C.get_draft(self.root, draft["draft_id"])["status"], "partially_approved")
        result = C.reject_draft(self.root, draft["draft_id"], ["item-002"])
        self.assertEqual(result["rejected"], 1)
        self.assertEqual(C.get_draft(self.root, draft["draft_id"])["status"], "completed")

    def test_unknown_hook_and_unsafe_output_fail_closed(self):
        bad = make_item()
        bad["hook_ref"] = "NOT-REAL"
        with self.assertRaises(C.ContentError):
            C.generate_draft(self.root, "test-song", count=1, provider=FakeProvider([bad]))
        unsafe = make_item()
        unsafe["screen_text"] = "počkaj do konca, neuveríš"
        with self.assertRaises(C.ContentError):
            C.generate_draft(self.root, "test-song", count=1, provider=FakeProvider([unsafe]))
        self.assertFalse(list((self.root / "content" / "drafts").glob("*.json")))

    def test_count_mismatch_does_not_save_a_draft(self):
        with self.assertRaises(C.ContentError):
            C.generate_draft(self.root, "test-song", count=2, provider=FakeProvider([make_item()]))
        self.assertFalse(list((self.root / "content" / "drafts").glob("*.json")))

    def test_provider_requires_secret_and_model_without_exposing_values(self):
        with self.assertRaisesRegex(C.ContentError, "LAVIDE_CONTENT_API_KEY"):
            C.OpenAICompatibleProvider({})

    def test_json_extractor_accepts_fenced_json(self):
        obj = C._extract_json('```json\n{"items": []}\n```')
        self.assertEqual(obj, {"items": []})


if __name__ == "__main__":
    unittest.main()
