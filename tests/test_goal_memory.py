import asyncio
import importlib.util
import os
import sys
import tempfile
import unittest
from pathlib import Path
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "chronos-core"))
from chronos import Core, propose_in_chat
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

    def test_chat_confirmation_publishes_only_after_yes(self):
        async def reply(message):
            self.assertIn("Target: PHP 10,000", message)
            self.assertIn("Spending ceiling: PHP 12,000", message)
            self.assertEqual(self.core.recall(self.key)["status"], "not_found")
            return True

        saved = asyncio.run(propose_in_chat(self.core, self.key, sample_plan(), reply))
        self.assertEqual(saved["status"], "approved")
        self.assertTrue((self.vault / f"{self.key}.md").is_file())
        self.assertEqual(self.core.recall(self.key)["revision_id"], saved["revision_id"])

        async def should_not_prompt(_message):
            self.fail("An unchanged approved goal triggered another write prompt.")

        repeated = asyncio.run(propose_in_chat(self.core, self.key, sample_plan(), should_not_prompt))
        self.assertEqual(repeated["status"], "already_approved")

    def test_decline_or_unavailable_prompt_leaves_goal_pending(self):
        for answer, expected_status in (
            (False, "not_approved"), (None, "approval_required"), ("yes", "not_approved")
        ):
            with self.subTest(answer=answer):
                async def reply(_message):
                    return answer

                result = asyncio.run(propose_in_chat(self.core, self.key, sample_plan(), reply))
                self.assertEqual(result["status"], expected_status)
                self.assertIsNone(self.core.show(result["proposal_id"])["approved_at"])
                self.assertEqual(self.core.recall(self.key)["status"], "not_found")
                self.assertFalse(list(self.vault.iterdir()))

    @unittest.skipUnless(importlib.util.find_spec("mcp"), "MCP Python SDK is unavailable")
    def test_mcp_save_then_recall_in_a_fresh_session(self):
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client
        from mcp.types import ElicitResult

        async def confirm(_context, params):
            self.assertIn("Camera goal", params.message)
            self.assertIn("save_goal", params.requestedSchema["properties"])
            return ElicitResult(action="accept", content={"save_goal": True})

        async def scenario():
            core_path = Path(__file__).resolve().parents[1] / "chronos-core"
            code = (
                "from pathlib import Path; from chronos import Core, build_server; "
                f"build_server(Core({self.dsn!r}, Path({str(self.vault)!r}))).run()"
            )
            server = StdioServerParameters(command=sys.executable, args=["-c", code], cwd=core_path)
            async with stdio_client(server) as (reader, writer), ClientSession(
                reader, writer, elicitation_callback=confirm
            ) as client:
                await client.initialize()
                self.assertEqual({tool.name for tool in (await client.list_tools()).tools}, {"propose_goal", "get_goal"})
                result = await client.call_tool("propose_goal", {"goal_key": self.key, "plan": sample_plan().model_dump()})
                self.assertFalse(result.isError, result.content)
                self.assertEqual(result.structuredContent["status"], "approved")
            async with stdio_client(server) as (reader, writer), ClientSession(reader, writer) as client:
                await client.initialize()
                result = await client.call_tool("get_goal", {"goal_key": self.key})
                self.assertFalse(result.isError, result.content)
                self.assertEqual(result.structuredContent["plan"]["budget"]["target"], 10000)

        asyncio.run(scenario())
