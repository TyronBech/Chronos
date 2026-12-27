import asyncio
import importlib.util
import os
import sys
import tempfile
import unittest
from pathlib import Path
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "chronos-core"))
from approval import display_safe, handle_request
from chronos import MCP_TOOLS, Core, NoteCore
from goals import CoreError, GoalPlan


def sample_plan(**changes):
    data = {
        "title": "Camera goal",
        "objective": "Save for a camera to practice photography.",
        "budget": {"currency": "PHP", "target": 10000, "ceiling": 12000},
        "decision_history": ["Increased the storage requirement for field work."],
    }
    data.update(changes)
    return GoalPlan.model_validate(data)


class GoalMemoryTests(unittest.TestCase):
    def setUp(self):
        self.dsn = f"dbname=chronos_test user=postgres host=127.0.0.1 port={os.environ['CHRONOS_TEST_PORT']} connect_timeout=3"
        folder = tempfile.TemporaryDirectory(dir=os.environ["CHRONOS_TEST_ROOT"])
        self.addCleanup(folder.cleanup)
        self.vault = Path(folder.name)
        self.core = Core(self.dsn, self.vault)
        self.core.init_db()
        self.key = "sample-" + uuid4().hex

    def test_pending_goal_is_not_recalled_and_approval_publishes(self):
        proposal = self.core.propose(self.key, sample_plan())
        self.assertEqual(proposal["status"], "approval_required")
        self.assertEqual(self.core.propose(self.key, sample_plan())["proposal_id"], proposal["proposal_id"])
        self.assertEqual(self.core.recall(self.key)["status"], "not_found")
        self.assertFalse(list(self.vault.iterdir()))

        self.core.approve(proposal["proposal_id"])
        saved = self.core.recall(self.key)
        self.assertEqual(saved["plan"]["budget"]["ceiling"], 12000)
        note = (self.vault / f"{self.key}.md").read_text(encoding="utf-8")
        self.assertIn("Target: PHP 10,000", note)
        self.assertIn("Spending ceiling: PHP 12,000", note)
        self.assertEqual(self.core.propose(self.key, sample_plan())["status"], "already_approved")

    def test_approval_rejects_a_stale_proposal_and_preserves_the_history(self):
        first = self.core.propose(self.key, sample_plan())
        stale = self.core.propose(self.key, sample_plan(title="Old proposal"))
        self.core.approve(first["proposal_id"])
        with self.assertRaisesRegex(CoreError, "newer revision"):
            self.core.approve(stale["proposal_id"])
        revised = self.core.propose(self.key, sample_plan(title="Updated camera goal"))
        self.core.approve(revised["proposal_id"])
        self.assertEqual(self.core.recall(self.key)["plan"]["title"], "Updated camera goal")
        self.assertEqual(self.core.show(first["proposal_id"])["plan"]["title"], "Camera goal")
        self.core.approve(first["proposal_id"])
        self.assertIn("Updated camera goal", (self.vault / f"{self.key}.md").read_text(encoding="utf-8"))

    def test_approval_survives_a_publication_error_and_note_can_be_rebuilt(self):
        proposal = self.core.propose(self.key, sample_plan())
        blocked_path = self.vault / "unavailable"
        blocked_path.write_text("sample", encoding="utf-8")
        with self.assertRaisesRegex(CoreError, "approved in PostgreSQL"):
            Core(self.dsn, blocked_path).approve(proposal["proposal_id"])
        self.assertEqual(self.core.recall(self.key)["status"], "approved")
        self.assertTrue(self.core.publish(self.key).is_file())

    def test_owner_reviews_and_approves_the_exact_pending_goal(self):
        staged = self.core.propose(self.key, sample_plan())
        proposal_id = staged["proposal_id"]
        cores = {"goal": self.core}
        reference = {"kind": "goal", "proposal_id": proposal_id}

        owner_list = handle_request({"operation": "list"}, cores)["pending"]
        self.assertIn(proposal_id, [record["id"] for record in owner_list])
        preview = handle_request({"operation": "preview", **reference}, cores)
        self.assertIn("Target: PHP 10,000", preview["markdown"])
        self.assertIn("Spending ceiling: PHP 12,000", preview["markdown"])
        self.assertEqual(self.core.recall(self.key)["status"], "not_found")
        self.assertFalse(list(self.vault.iterdir()))

        saved = handle_request({"operation": "approve", **reference}, cores)
        self.assertEqual(saved["path"], f"Goals/{self.key}.md")
        self.assertTrue((self.vault / f"{self.key}.md").is_file())
        self.assertEqual(self.core.recall(self.key)["revision_id"], proposal_id)

    def test_owner_cannot_approve_an_expired_goal(self):
        saved = self.core.propose(self.key, sample_plan())
        self.core.approve(saved["proposal_id"])
        draft = self.core.propose(self.key, sample_plan(title="An unanswered draft"))
        with self.core.connect() as conn:
            conn.execute(
                "UPDATE chronos_goal_revisions SET submitted_at = now() - interval '16 minutes' WHERE id = %s",
                (draft["proposal_id"],),
            )

        reference = {"kind": "goal", "proposal_id": draft["proposal_id"]}
        for operation in ("preview", "approve"):
            with self.subTest(operation=operation), self.assertRaises(CoreError):
                handle_request({"operation": operation, **reference}, {"goal": self.core})
        self.assertNotIn(draft["proposal_id"], [record["id"] for record in self.core.pending()])
        self.assertEqual(self.core.recall(self.key)["revision_id"], saved["proposal_id"])
        self.assertGreaterEqual(self.core.expire(), 1)
        with self.assertRaisesRegex(CoreError, "not found"):
            self.core.show(draft["proposal_id"])
        self.assertEqual(self.core.recall(self.key)["revision_id"], saved["proposal_id"])

    def test_approval_panel_displays_terminal_controls_as_text(self):
        self.assertEqual(display_safe("A\x1b[B\r\nC\u202eD"), r"A\x1b[B" + "\n" + r"C\u202eD")

    @unittest.skipUnless(importlib.util.find_spec("mcp"), "MCP Python SDK is unavailable")
    def test_mcp_can_only_propose_and_can_recall_after_owner_approval(self):
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client

        async def scenario():
            core_path = Path(__file__).resolve().parents[1] / "chronos-core"
            code = (
                "from pathlib import Path; from chronos import Core, NoteCore, build_server; "
                f"build_server(Core({self.dsn!r}, Path({str(self.vault)!r})), "
                f"NoteCore({self.dsn!r}, Path({str(self.vault)!r}))).run()"
            )
            server = StdioServerParameters(command=sys.executable, args=["-c", code], cwd=core_path)
            note_core = NoteCore(self.dsn, self.vault)
            note_key = self.key + "-note"

            async with stdio_client(server) as (reader, writer), ClientSession(reader, writer) as client:
                await client.initialize()
                tools = {tool.name: tool for tool in (await client.list_tools()).tools}
                self.assertEqual(set(tools), MCP_TOOLS)
                self.assertNotIn("save_goal", tools["propose_goal"].inputSchema["properties"])
                self.assertNotIn("save_note", tools["propose_note"].inputSchema["properties"])
                result = await client.call_tool("propose_goal", {"goal_key": self.key, "plan": sample_plan().model_dump()})
                self.assertFalse(result.isError, result.content)
                self.assertEqual(result.structuredContent["status"], "approval_required")
                goal_id = result.structuredContent["proposal_id"]
                result = await client.call_tool(
                    "propose_note",
                    {"note_key": note_key, "note": {"title": "Sample note", "markdown": "# Sample note"}},
                )
                self.assertFalse(result.isError, result.content)
                self.assertEqual(result.structuredContent["status"], "approval_required")
                note_id = result.structuredContent["proposal_id"]
                self.assertEqual(self.core.recall(self.key)["status"], "not_found")
                self.assertEqual(note_core.recall(note_key)["status"], "not_found")
                self.assertFalse(list(self.vault.iterdir()))

            handle_request({"operation": "approve", "kind": "goal", "proposal_id": goal_id}, {"goal": self.core})
            handle_request({"operation": "approve", "kind": "note", "proposal_id": note_id}, {"note": note_core})

            async with stdio_client(server) as (reader, writer), ClientSession(reader, writer) as client:
                await client.initialize()
                result = await client.call_tool("get_goal", {"goal_key": self.key})
                self.assertFalse(result.isError, result.content)
                self.assertEqual(result.structuredContent["plan"]["budget"]["target"], 10000)
                result = await client.call_tool("get_note", {"note_key": note_key})
                self.assertFalse(result.isError, result.content)
                self.assertEqual(result.structuredContent["note"]["markdown"], "# Sample note")

        asyncio.run(scenario())
