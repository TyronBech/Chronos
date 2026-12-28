import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "chronos-core"))
from approval import handle_request
from chronos import NoteCore
from goals import CoreError
from notes import MarkdownNote
from pydantic import ValidationError
from semantic import SemanticSearch, chunks


class MarkdownValidationTests(unittest.TestCase):
    def test_control_characters_are_rejected(self):
        for markdown in ("    ", "invisible\x1b[2J", "first\rpretend"):
            with self.subTest(markdown=markdown), self.assertRaises(ValidationError):
                MarkdownNote(title="Sample", markdown=markdown)
        with self.assertRaises(ValidationError):
            MarkdownNote(title="Hidden\x1b", markdown="# Example")

    def test_chunks_use_the_title_and_retain_long_text(self):
        note = MarkdownNote(title="Sample", markdown=("a" * 700) + ("b" * 800) + "last sentence")
        excerpts = list(chunks(note.model_dump(), note.markdown))
        self.assertEqual(len(excerpts), 3)
        self.assertTrue(all(excerpt.startswith("Sample\n") for excerpt in excerpts))
        self.assertTrue(excerpts[-1].endswith("last sentence"))


class NoteMemoryTests(unittest.TestCase):
    def setUp(self):
        self.dsn = f"dbname=chronos_test user=postgres host=127.0.0.1 port={os.environ['CHRONOS_TEST_PORT']} connect_timeout=3"
        folder = tempfile.TemporaryDirectory(dir=os.environ["CHRONOS_TEST_ROOT"])
        self.addCleanup(folder.cleanup)
        self.vault = Path(folder.name)
        self.core = NoteCore(self.dsn, self.vault)
        self.core.init_db()
        self.key = "sample-note-" + uuid4().hex
        self.first = MarkdownNote(title="Sample profile", markdown="# Profile\r\n\r\n- Test fixture\r\n")

    def test_discard_deletes_the_pending_note_body(self):
        staged = self.core.propose(self.key, self.first)
        reference = {"kind": "note", "proposal_id": staged["proposal_id"]}
        cores = {"note": self.core}
        self.assertEqual(handle_request({"operation": "preview", **reference}, cores)["markdown"], self.first.markdown)
        self.assertEqual(handle_request({"operation": "decline", **reference}, cores), {"discarded": True})
        self.assertEqual(self.core.recall(self.key)["status"], "not_found")
        self.assertFalse(list(self.vault.iterdir()))
        with self.core.connect() as conn:
            stored = conn.execute(
                "SELECT note FROM chronos_note_revisions WHERE id = %s", (staged["proposal_id"],)
            ).fetchone()
        self.assertIsNone(stored)

    def test_owner_approval_publishes_exact_markdown_and_keeps_revisions(self):
        initial_id = self.core.propose(self.key, self.first)["proposal_id"]
        cores = {"note": self.core}
        saved = handle_request({"operation": "approve", "kind": "note", "proposal_id": initial_id}, cores)
        self.assertEqual(saved["path"], f"Notes/{self.key}.md")
        self.assertEqual((self.vault / f"{self.key}.md").read_bytes(), self.first.markdown.encode("utf-8"))

        new_note = MarkdownNote(title="Sample profile", markdown="# Profile\n\n- Revised fixture")
        with self.assertRaisesRegex(CoreError, "draft's base"):
            self.core.propose(self.key, new_note, expected_revision_id=None)
        updated = self.core.propose(self.key, new_note, expected_revision_id=initial_id)
        updated_id = updated["proposal_id"]
        handle_request({"operation": "approve", "kind": "note", "proposal_id": updated_id}, cores)

        latest = NoteCore(self.dsn, self.vault).recall(self.key)
        self.assertEqual(latest["note"], new_note.model_dump(exclude_none=True))
        self.assertEqual([item["revision_id"] for item in latest["history"]], [updated_id, initial_id])
        self.assertEqual(self.core.recall(self.key, initial_id)["note"], self.first.model_dump(exclude_none=True))
        with self.assertRaisesRegex(CoreError, "no longer awaiting"):
            handle_request({"operation": "decline", "kind": "note", "proposal_id": updated_id}, cores)
        with self.core.connect() as conn:
            rows = conn.execute(
                "SELECT revision_id FROM chronos_current_memories WHERE kind = 'note' AND memory_key = %s",
                (self.key,),
            ).fetchall()
        self.assertEqual(rows, [{"revision_id": updated_id}])

    def test_move_keeps_key_content_and_folder_on_following_revision(self):
        marker = self.vault.parent / f"{self.key}-automatic"
        self.enterContext(patch("chronos.AUTOMATIC_MEMORY", marker))
        initial = self.core.propose(self.key, self.first)["proposal_id"]
        self.core.approve(initial)
        self.assertEqual(self.core.create_folder("Learning")["target"], "Notes/Learning")
        self.assertEqual(self.core.list_folders()["folders"], ["Learning"])
        move = self.core.move(self.key, "Learning", initial)
        self.assertEqual(move["status"], "approval_required")
        target = f"Notes/Learning/{self.key}.md"
        self.assertEqual(self.core.preview(move["proposal_id"])["target"], target)
        reference = {"operation": "approve", "kind": "note", "proposal_id": move["proposal_id"]}
        self.assertEqual(handle_request(reference, {"note": self.core})["path"], target)
        self.assertFalse((self.vault / f"{self.key}.md").exists())
        self.assertEqual((self.vault / "Learning" / f"{self.key}.md").read_bytes(), self.first.markdown.encode())
        self.assertEqual(self.core.recall(self.key, initial)["target"], f"Notes/{self.key}.md")

        revised = MarkdownNote(title="Revised", markdown="A revised note.")
        next_id = self.core.propose(self.key, revised, expected_revision_id=move["proposal_id"])["proposal_id"]
        self.assertEqual(self.core.approve(next_id).parent.name, "Learning")
        with self.assertRaisesRegex(CoreError, "draft's base"):
            self.core.move(self.key, None, initial)
        self.assertEqual(self.core.recall(self.key)["revision_id"], next_id)

    def test_move_refuses_to_overwrite_an_unrelated_note(self):
        marker = self.vault / "automatic-mode"
        marker.touch()
        self.enterContext(patch("chronos.AUTOMATIC_MEMORY", marker))
        initial = self.core.propose(self.key, self.first, automatic=True)["revision_id"]
        self.core.create_folder("Career")
        destination = self.vault / "Career" / f"{self.key}.md"
        destination.write_text("An unrelated note.", encoding="utf-8")
        with self.assertRaisesRegex(CoreError, "different file"):
            self.core.move(self.key, "Career", initial)
        self.assertEqual(self.core.recall(self.key)["revision_id"], initial)
        self.assertEqual(destination.read_text(encoding="utf-8"), "An unrelated note.")
        destination.unlink()
        saved = self.core.move(self.key, "Career", initial)
        self.assertEqual(saved["status"], "saved")
        self.assertEqual(self.core.recall(self.key)["target"], saved["target"])
        returned = self.core.move(self.key, None, saved["revision_id"])
        self.assertEqual(returned["target"], f"Notes/{self.key}.md")
        self.assertFalse(destination.exists())

    def test_category_paths_cannot_point_outside_notes(self):
        for name in ("../Career", "Notes/Career", r"C:\Career", ".obsidian", "secrets"):
            with self.subTest(name=name), self.assertRaises(CoreError):
                self.core.create_folder(name)
        with tempfile.TemporaryDirectory(dir=self.vault.parent) as other:
            link = self.vault / "External"
            try:
                link.symlink_to(other, target_is_directory=True)
            except (NotImplementedError, OSError):
                return
            with self.assertRaisesRegex(CoreError, "ordinary directories"):
                self.core.create_folder("External")
            self.assertNotIn("External", self.core.list_folders()["folders"])

    def test_vector_search_excludes_pending_and_superseded_notes(self):
        with self.core.connect() as conn:
            available = conn.execute(
                "SELECT EXISTS (SELECT 1 FROM pg_extension WHERE extname = 'vector') AS installed"
            ).fetchone()
            if not available["installed"]:
                self.skipTest("pgvector is unavailable in the test database")
            conn.execute((Path(__file__).resolve().parents[1] / "chronos-core" / "search.sql").read_text())

        class TestModel:
            @staticmethod
            def query_embed(texts):
                for _text in texts:
                    yield [1.0] + [0.0] * 383

            @staticmethod
            def passage_embed(texts):
                for text in texts:
                    if self.key in text:
                        yield [1.0] + [0.0] * 383
                    else:
                        yield [0.0, 1.0] + [0.0] * 382

        search = SemanticSearch(self.core)
        search.model = TestModel()
        initial = self.core.propose(self.key, MarkdownNote(title=self.key, markdown="Initial detail"))
        self.assertNotIn(self.key, [item["memory_key"] for item in search.find("anything")])

        self.core.approve(initial["proposal_id"])
        self.assertEqual(search.find("anything")[0]["revision_id"], initial["proposal_id"])
        revised = self.core.propose(
            self.key,
            MarkdownNote(title=self.key, markdown="New detail"),
            expected_revision_id=initial["proposal_id"],
        )
        self.core.approve(revised["proposal_id"])
        first = search.find("anything")[0]
        self.assertEqual(first["memory_key"], self.key)
        self.assertEqual(first["revision_id"], revised["proposal_id"])
        self.assertIn("New detail", first["excerpt"])
