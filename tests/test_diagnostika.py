import tempfile
import unittest
from pathlib import Path

import diagnostika


class TestLocalPreflight(unittest.TestCase):
    def test_does_not_create_files_and_never_returns_secret_values(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            before = sorted(p.relative_to(root).as_posix() for p in root.rglob("*"))
            report = diagnostika.preflight(
                root,
                {"weekly_song": "missing", "publish": {"buffer": {"enabled": True}}},
                {"BUFFER_API_KEY": "super-secret-buffer-token", "LAVIDE_CONTENT_API_KEY": "other-secret"},
            )
            after = sorted(p.relative_to(root).as_posix() for p in root.rglob("*"))
        self.assertEqual(before, after)
        self.assertNotIn("super-secret-buffer-token", repr(report))
        self.assertNotIn("other-secret", repr(report))
        self.assertTrue(any(c["id"] == "content_api" and c["status"] == "skipped" for c in report["checks"]))
        self.assertTrue(any(c["id"] == "stock_api" and c["status"] == "skipped" for c in report["checks"]))

    def test_footage_counts_are_read_only_when_catalog_exists(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            library = root / "footage" / "library" / "city"
            library.mkdir(parents=True)
            (library / "one.mp4").write_bytes(b"not-a-real-video")
            report = diagnostika.preflight(root, {}, {})
            footage = next(c for c in report["checks"] if c["id"] == "footage")
            self.assertEqual(footage["status"], "warning")
            self.assertIn("1 video súborov", footage["message"])
            self.assertFalse((root / "footage" / "katalog" / "katalog.sqlite").exists())


if __name__ == "__main__":
    unittest.main()
