import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import lavide  # noqa: E402


def cand(vid, hook, clip, overlay, row=True):
    return {"video_id": vid, "hook_id": hook, "clip": clip, "overlay": overlay,
            "caption_row": {"caption": "x"} if row else None}


class ReplacementTest(unittest.TestCase):
    def setUp(self):
        self.rej = cand("r1", "SP-L1", "a.mp4", "veta A")

    def pick(self, cands, batch=()):
        return lavide.pick_replacement(self.rej, cands, {"r1", "ok1"}, {"a.mp4"}, {("SP-L1", "veta A")}, set(batch))

    def test_never_rejected_clip_or_text(self):
        cs = [cand("x1", "SP-L1", "a.mp4", "veta B"), cand("x2", "SP-L1", "b.mp4", "veta A")]
        self.assertIsNone(self.pick(cs))

    def test_skips_taken_ids(self):
        self.assertIsNone(self.pick([cand("ok1", "SP-L2", "c.mp4", "veta C")]))

    def test_prefers_caption_row_then_same_hook_then_new_clip(self):
        cs = [cand("x1", "SP-L1", "b.mp4", "POV text", row=False),
              cand("x2", "SP-L2", "b.mp4", "veta C"),
              cand("x3", "SP-L1", "b.mp4", "veta B"),
              cand("x4", "SP-L1", "c.mp4", "veta B")]
        self.assertEqual(self.pick(cs, batch=["b.mp4"])["video_id"], "x4")
        self.assertEqual(self.pick(cs[:3])["video_id"], "x3")
        self.assertEqual(self.pick(cs[:2])["video_id"], "x2")

    def test_empty_overlay_is_last_resort(self):
        cs = [cand("x1", "SP-L1", "b.mp4", ""), cand("x2", "SP-L3", "c.mp4", "veta D")]
        self.assertEqual(self.pick(cs)["video_id"], "x2")


if __name__ == "__main__":
    unittest.main()
