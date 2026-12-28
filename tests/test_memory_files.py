import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "chronos-core"))
from approval import handle_request
from chronos import Core, MCP_TOOLS, MemoryFileCore, expire_retired_soul_drafts
from goals import CoreError
from memory_files import MemoryFileDraft, digest, handle_memory_request, memory_entries, memory_markdown
from pydantic import ValidationError


ORIGINAL = "# Owner instructions"


class HermesMemoryTests(unittest.TestCase):
    def test_compatible_format_and_budgets(self):
        draft = MemoryFileDraft(
            title="Preferences", entries=["  Use compact examples.  ", "Review draft before publishing."],
            base_digest=digest(""),
        )
        markdown = memory_markdown("user", draft.entries)
        self.assertEqual(markdown, "Use compact examples.\n§\nReview draft before publishing.")
        self.assertEqual(memory_entries(markdown), draft.entries)
        with self.assertRaisesRegex(CoreError, "1375"):
            memory_markdown("user", ["a" * 1376])
        for bad_entries in (["one\n§\ntwo"], ["a", "a"], ["  "]):
            with self.subTest(entries=bad_entries), self.assertRaises(ValidationError):
                MemoryFileDraft(title="Invalid", entries=bad_entries, base_digest=digest(""))

    def test_only_owner_approval_applies_the_selected_file(self):
        port = os.environ["CHRONOS_TEST_PORT"]
        database = f"dbname=chronos_test user=postgres host=127.0.0.1 port={port} connect_timeout=3"
        contents = {"user": ["Keep explanations short."], "memory": ["Use test fixtures."]}

        def broker(operation, file, **data):
            current = digest(memory_markdown(file, contents[file]))
            if operation == "read":
                return {"entries": contents[file], "base_digest": current}
            draft = MemoryFileDraft.model_validate(data["draft"])
            if draft.base_digest != current:
                raise CoreError("Memory file changed.")
            contents[file] = draft.entries
            return {"updated": True}

        memory = MemoryFileCore(database, request=broker)
        memory.init_db()
        updated = ["Keep explanations short.", "Give one example."]
        draft = MemoryFileDraft(title="Revise USER.md", entries=updated, base_digest=memory.read("user")["base_digest"])
        proposal = memory.stage(draft, "user")
        reference = {"kind": "memory-file", "proposal_id": proposal["proposal_id"]}
        preview = handle_request({"operation": "preview", **reference}, {"memory-file": memory})
        self.assertEqual(preview["target"], "Hermes/memories/USER.md")
        self.assertEqual(preview["markdown"], memory_markdown("user", updated))
        self.assertEqual(contents["user"], ["Keep explanations short."])
        self.assertEqual(handle_request({"operation": "approve", **reference}, {"memory-file": memory}),
                         {"path": "Hermes/memories/USER.md"})
        self.assertEqual(contents["user"], updated)
        self.assertEqual(contents["memory"], ["Use test fixtures."])
        self.assertIsNotNone(memory.show(proposal["proposal_id"])["approved_at"])

    @unittest.skipUnless(os.name == "posix", "Hermes file service uses POSIX directory descriptors")
    def test_memory_broker_rejects_paths_and_preserves_other_profile_files(self):
        with tempfile.TemporaryDirectory() as folder:
            home = Path(folder)
            (home / "SOUL.md").write_text(ORIGINAL, encoding="utf-8")
            user = handle_memory_request({"operation": "read", "file": "user"}, home)
            self.assertEqual(user["entries"], [])
            draft = MemoryFileDraft(title="Preference", entries=["Show one example."], base_digest=user["base_digest"])
            request = {"operation": "apply", "file": "user", "draft": draft.model_dump()}
            handle_memory_request(request, home)
            target = home / "memories" / "USER.md"
            self.assertEqual(target.read_text(encoding="utf-8"), "Show one example.")
            self.assertEqual((home / "SOUL.md").read_text(encoding="utf-8"), ORIGINAL)
            target.write_text("Changed outside the panel.", encoding="utf-8")
            with self.assertRaisesRegex(CoreError, "changed"):
                handle_memory_request(request, home)
            with self.assertRaises(CoreError):
                handle_memory_request({"operation": "read", "file": "../SOUL.md"}, home)
            self.assertEqual(target.read_text(encoding="utf-8"), "Changed outside the panel.")

    def test_retired_soul_tools_and_requests_are_unavailable(self):
        self.assertTrue({"get_memory_file", "propose_memory_file", "remember_memory"} <= MCP_TOOLS)
        self.assertTrue({"get_soul", "propose_soul"}.isdisjoint(MCP_TOOLS))

        for request in (
            {"operation": "read", "file": "soul"},
            {"operation": "apply", "file": "soul", "draft": {}},
            {"operation": "read"},
        ):
            with self.subTest(request=request), self.assertRaises(CoreError):
                handle_memory_request(request)

    def test_legacy_cleanup_expires_only_old_pending_soul_drafts(self):
        port = os.environ["CHRONOS_TEST_PORT"]
        database = f"dbname=chronos_test user=postgres host=127.0.0.1 port={port} connect_timeout=3"
        with Core(database).connect() as conn:
            conn.execute(
                """CREATE TEMP TABLE chronos_soul_revisions (
                       id int PRIMARY KEY,
                       submitted_at timestamptz,
                       approved_at timestamptz
                   ) ON COMMIT DROP"""
            )
            conn.execute(
                """INSERT INTO chronos_soul_revisions VALUES
                       (1, now() - interval '30 minutes', NULL),
                       (2, now() - interval '30 minutes', now()),
                       (3, now(), NULL)"""
            )
            self.assertEqual(expire_retired_soul_drafts(conn), 1)
            rows = conn.execute("SELECT id FROM chronos_soul_revisions ORDER BY id").fetchall()
            self.assertEqual(rows, [{"id": 2}, {"id": 3}])
