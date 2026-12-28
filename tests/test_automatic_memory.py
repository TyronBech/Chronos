import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "chronos-core"))
from chronos import Core, MemoryFileCore, NoteCore
from goals import CoreError, GoalPlan
from notes import MarkdownNote
from memory_files import digest, memory_markdown


class AutomaticMemoryTests(unittest.TestCase):
    def setUp(self):
        port = os.environ["CHRONOS_TEST_PORT"]
        self.database = f"dbname=chronos_test user=postgres host=127.0.0.1 port={port} connect_timeout=3"
        workspace = tempfile.TemporaryDirectory(dir=os.environ["CHRONOS_TEST_ROOT"])
        self.addCleanup(workspace.cleanup)
        self.marker = Path(workspace.name) / "automatic-memory"
        self.vault = Path(workspace.name) / "vault"
        self.vault.mkdir()
        self.notes = NoteCore(self.database, self.vault)
        self.notes.init_db()
        self.enterContext(patch("chronos.AUTOMATIC_MEMORY", self.marker))
        self.key = "automatic-" + uuid4().hex
        self.note = MarkdownNote(title="Learning trial", markdown="# Learning trial\n\nA one-week experiment.")

    def test_flag_gates_auto_saves_and_leaves_owner_review_available(self):
        with self.assertRaisesRegex(CoreError, "Automatic saves are unavailable"):
            self.notes.propose(self.key, self.note, automatic=True)
        self.assertFalse(list(self.vault.iterdir()))
        self.assertEqual(self.notes.recall(self.key)["status"], "not_found")

        proposal = self.notes.propose(self.key, self.note)
        self.assertEqual(proposal["status"], "approval_required")
        self.notes.approve(proposal["proposal_id"])
        self.assertEqual(self.notes.recall(self.key)["save_source"], "owner")

    def test_auto_note_saves_without_pending_review_and_tracks_history(self):
        self.marker.touch()
        saved = self.notes.propose(self.key, self.note, expected_revision_id=None, automatic=True)
        self.assertEqual(saved["status"], "saved")
        self.assertEqual(saved["save_source"], "automatic")
        self.assertEqual(saved["target"], f"Notes/{self.key}.md")
        self.assertNotIn(self.key, [row["key"] for row in self.notes.pending()])
        self.assertEqual((self.vault / f"{self.key}.md").read_text(encoding="utf-8"), self.note.markdown)

        first_id = saved["revision_id"]
        revised = MarkdownNote(title="Learning trial", markdown="# Learning trial\n\nThe trial ran for one week.")
        with self.assertRaisesRegex(CoreError, "differs"):
            self.notes.propose(self.key, revised, expected_revision_id=None, automatic=True)
        self.notes.propose(self.key, revised, expected_revision_id=first_id, automatic=True)
        latest = self.notes.recall(self.key)
        self.assertEqual(latest["note"]["markdown"], revised.markdown)
        self.assertEqual(latest["history"][1]["save_source"], "automatic")
        self.assertEqual(self.notes.recall(self.key, first_id)["note"]["markdown"], self.note.markdown)

    def test_automatic_mode_does_not_authorize_goal_edits(self):
        self.marker.touch()
        goal = Core(self.database, self.vault)
        with self.assertRaisesRegex(CoreError, "Automatic saves are unavailable"):
            goal.propose(self.key, GoalPlan(title="Example", objective="Test owner review"), automatic=True)

    def test_auto_memory_adds_and_corrects_one_entry(self):
        self.marker.touch()
        current_entries = ["Keep unrelated preferences."]
        writes = []

        def broker(operation, file, **payload):
            self.assertEqual(file, "user")
            current_digest = digest(memory_markdown(file, current_entries))
            if operation == "read":
                return {"entries": current_entries.copy(), "base_digest": current_digest}
            draft = payload["draft"]
            self.assertEqual(draft["base_digest"], current_digest)
            current_entries[:] = draft["entries"]
            writes.append(current_entries.copy())

        memory = MemoryFileCore(self.database, request=broker)
        result = memory.remember_entry("user", "Use one example.")
        self.assertEqual(result["status"], "saved")
        self.assertEqual(result["target"], "Hermes/memories/USER.md")
        record = memory.show(result["revision_id"])
        self.assertEqual(record["approval_source"], "automatic")
        self.assertEqual(memory.remember_entry("user", "Use one example.")["status"], "unchanged")
        memory.remember_entry("user", "Use two examples.", replaces="Use one example.")
        self.assertEqual(current_entries, ["Keep unrelated preferences.", "Use two examples."])
        self.assertEqual(len(writes), 2)
        self.assertFalse(memory.pending())
