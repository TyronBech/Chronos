import asyncio
import importlib.util
import os
import sys
import tempfile
import unittest
from pathlib import Path
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "chronos-core"))
from chronos import Core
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

    @unittest.skipUnless(importlib.util.find_spec("mcp"), "MCP Python SDK is unavailable")
    def test_mcp_save_then_recall_in_a_fresh_session(self):
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client

        async def scenario():
            core_path = Path(__file__).resolve().parents[1] / "chronos-core"
            code = (
                "from pathlib import Path; from chronos import Core, build_server; "
                f"build_server(Core({self.dsn!r}, Path({str(self.vault)!r}))).run()"
            )
            server = StdioServerParameters(command=sys.executable, args=["-c", code], cwd=core_path)
            async with stdio_client(server) as (reader, writer), ClientSession(reader, writer) as client:
                await client.initialize()
                self.assertEqual({tool.name for tool in (await client.list_tools()).tools}, {"propose_goal", "get_goal"})
                result = await client.call_tool("propose_goal", {"goal_key": self.key, "plan": sample_plan().model_dump()})
                self.assertFalse(result.isError, result.content)
                proposal_id = result.structuredContent["proposal_id"]

            self.core.approve(proposal_id)
            async with stdio_client(server) as (reader, writer), ClientSession(reader, writer) as client:
                await client.initialize()
                result = await client.call_tool("get_goal", {"goal_key": self.key})
                self.assertFalse(result.isError, result.content)
                self.assertEqual(result.structuredContent["plan"]["budget"]["target"], 10000)

        asyncio.run(scenario())
