"""V3.4: every account (and the guest slot) gets its own learned memory."""

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from jarvis_desktop_agent import ScopedLearnedMemory  # noqa: E402


class MemoryScopeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.legacy = root / "jarvis_learned_memory.json"
        self.store = ScopedLearnedMemory(root / "learned_memory", self.legacy)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_new_account_starts_empty(self) -> None:
        self.store.for_scope("user:oguz@127.0.0.1:5005").remember("User builds a JARVIS app")
        friend = self.store.for_scope("user:friend@127.0.0.1:5005")
        self.assertEqual(friend.all(), [])
        self.assertEqual(self.store.for_scope("guest").all(), [])

    def test_edit_delete_and_sources(self) -> None:
        mine = self.store.for_scope("user:oguz@x")
        record = mine.remember("User likes short answers", "auto")
        self.assertEqual(record["source"], "auto")
        updated = mine.update(record["id"], "User likes very short answers")
        self.assertEqual(updated["source"], "user")
        self.assertTrue(mine.delete(record["id"]))
        self.assertEqual(mine.all(), [])

    def test_legacy_file_goes_to_one_owner_only(self) -> None:
        self.legacy.write_text(json.dumps([{"id": "a", "text": "User has a 2080 Super"}]), encoding="utf-8")
        self.assertTrue(self.store.has_legacy())
        self.assertEqual(self.store.claim_legacy("user:oguz@x"), 1)
        self.assertFalse(self.store.has_legacy())
        self.assertEqual(len(self.store.for_scope("user:oguz@x").all()), 1)
        self.assertEqual(self.store.for_scope("guest").all(), [])
        self.assertEqual(self.store.claim_legacy("guest"), 0)

    def test_guest_import_moves_data(self) -> None:
        self.store.for_scope("guest").remember("User prefers dark themes")
        self.assertEqual(self.store.move("guest", "user:oguz@x"), 1)
        self.assertEqual(self.store.for_scope("guest").all(), [])
        self.assertEqual(len(self.store.for_scope("user:oguz@x").all()), 1)

    def test_bad_scopes_and_secrets_are_refused(self) -> None:
        with self.assertRaises(ValueError):
            self.store.for_scope("../../etc")
        with self.assertRaises(ValueError):
            self.store.for_scope("guest").remember("my password is hunter22")


if __name__ == "__main__":
    unittest.main()
