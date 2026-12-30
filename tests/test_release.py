import hashlib
import tempfile
import unittest
from pathlib import Path

from tests.release import prepare


class Release(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.dist = self.root / "dist"
        self.dist.mkdir()
        (self.dist / "orcavault.py").write_bytes(b"sample")
        (self.root / "releases").mkdir()
        self.notes = self.root / "releases/v1.2.3.md"
        self.notes.write_text("Test release", encoding="utf-8")

    def test_digest_matches_download(self):
        prepare(self.root, "v1.2.3", "1.2.3", b"sample")
        digest = hashlib.sha256(b"sample").hexdigest()
        self.assertEqual(
            (self.dist / "orcavault.py.sha256").read_bytes(), f"{digest}  orcavault.py\n".encode()
        )
        self.assertIn(digest, (self.dist / "notes.md").read_text(encoding="utf-8"))

    def test_reject_mismatch_and_unstable_tags(self):
        for tag in ("v1.2.2", "v1.2.3-rc.1", "v1.2.3/extra"):
            with self.subTest(tag=tag), self.assertRaises(ValueError):
                prepare(self.root, tag, "1.2.3", b"sample")
        with self.assertRaises(ValueError):
            prepare(self.root, "v1.2.3", "1.2.3", b"old")
        self.notes.write_bytes(b" ")
        with self.assertRaises(ValueError):
            prepare(self.root, "v1.2.3", "1.2.3", b"sample")
