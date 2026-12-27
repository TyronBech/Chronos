"""Local goal proposals, explicit approvals, and published Chronos notes."""

import argparse
import asyncio
import json
import sys
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any
from uuid import uuid4

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field, StrictBool, ValidationError
from goals import CoreError, GoalPlan, check_key, render_note


DATABASE = "dbname=chronos user=chronoscore host=/var/run/postgresql connect_timeout=5"
NOTES = Path("/srv/chronos/vault/Goals")


class Core:
    def __init__(self, database=DATABASE, notes=NOTES):
        self.database = database
        self.notes = notes

    def connect(self):
        return psycopg.connect(self.database, row_factory=dict_row)

    def init_db(self):
        with self.connect() as conn:
            conn.execute((Path(__file__).with_name("schema.sql")).read_text(encoding="utf-8"))

    @staticmethod
    def lock_goal(conn, goal_key):
        conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s)::bigint)", (goal_key,))

    @staticmethod
    def approved(conn, goal_key):
        return conn.execute(
            """SELECT * FROM chronos_goal_revisions
               WHERE goal_key = %s AND approved_at IS NOT NULL
               ORDER BY id DESC LIMIT 1""",
            (goal_key,),
        ).fetchone()

    def propose(self, goal_key, plan):
        check_key(goal_key)
        payload = plan.model_dump(mode="json")
        with self.connect() as conn:
            self.lock_goal(conn, goal_key)
            current = self.approved(conn, goal_key)
            if current is not None and current["plan"] == payload:
                return {"status": "already_approved", "goal_key": goal_key, "revision_id": current["id"]}
            base = current["id"] if current is not None else None
            pending = conn.execute(
                """SELECT id FROM chronos_goal_revisions
                   WHERE goal_key = %s AND approved_at IS NULL
                     AND based_on IS NOT DISTINCT FROM %s AND plan = %s
                   ORDER BY id DESC LIMIT 1""",
                (goal_key, base, Jsonb(payload)),
            ).fetchone()
            if pending is None:
                pending = conn.execute(
                    """INSERT INTO chronos_goal_revisions (goal_key, based_on, plan)
                       VALUES (%s, %s, %s) RETURNING id""",
                    (goal_key, base, Jsonb(payload)),
                ).fetchone()
        return {
            "status": "approval_required",
            "goal_key": goal_key,
            "proposal_id": pending["id"],
            "message": "The owner must review and approve this proposal in the Ubuntu terminal before it becomes a saved goal.",
        }

    def recall(self, goal_key):
        check_key(goal_key)
        with self.connect() as conn:
            record = self.approved(conn, goal_key)
        if record is None:
            return {"status": "not_found", "goal_key": goal_key}
        return {
            "status": "approved",
            "goal_key": goal_key,
            "revision_id": record["id"],
            "approved_at": record["approved_at"].isoformat(),
            "plan": record["plan"],
        }

    @staticmethod
    def proposal(conn, proposal_id):
        record = conn.execute("SELECT * FROM chronos_goal_revisions WHERE id = %s", (proposal_id,)).fetchone()
        if record is None:
            raise CoreError(f"Proposal {proposal_id} was not found.")
        return record

    def show(self, proposal_id):
        with self.connect() as conn:
            return self.proposal(conn, proposal_id)

    def approve(self, proposal_id):
        with self.connect() as conn:
            goal_key = self.proposal(conn, proposal_id)["goal_key"]
            self.lock_goal(conn, goal_key)
            record = self.proposal(conn, proposal_id)
            if record["approved_at"] is None:
                current = self.approved(conn, goal_key)
                base = current["id"] if current is not None else None
                if base != record["based_on"]:
                    raise CoreError("A newer revision was approved. Ask Hermes to propose the change again.")
                conn.execute(
                    "UPDATE chronos_goal_revisions SET approved_at = now() WHERE id = %s",
                    (proposal_id,),
                )
        try:
            return self.publish(goal_key)
        except (OSError, psycopg.Error) as error:
            raise CoreError(
                f"Goal {goal_key} is approved in PostgreSQL. Obsidian publication failed. "
                f"Retry with the publish command after checking the vault. {error}"
            ) from error

    def publish(self, goal_key):
        check_key(goal_key)
        with self.connect() as conn:
            self.lock_goal(conn, goal_key)
            record = self.approved(conn, goal_key)
            if record is None:
                raise CoreError(f"No approved goal exists for {goal_key}.")
            target = self.notes / f"{goal_key}.md"
            with NamedTemporaryFile(mode="w", encoding="utf-8", dir=self.notes, delete=False) as handle:
                temporary = Path(handle.name)
                try:
                    handle.write(render_note(goal_key, record))
                    handle.close()
                    temporary.chmod(0o640)
                    temporary.replace(target)
                finally:
                    handle.close()
                    temporary.unlink(missing_ok=True)
            return target


class SaveGoalConfirmation(BaseModel):
    save_goal: StrictBool = Field(description="Choose Yes to save the reviewed goal to Chronos.")


async def propose_in_chat(core, goal_key, plan, confirm):
    proposal = core.propose(goal_key, plan)
    if proposal["status"] != "approval_required":
        return proposal

    proposal_id = proposal["proposal_id"]
    preview = render_note(goal_key, {"id": proposal_id, "plan": plan.model_dump(mode="json")})
    answer = await confirm(f"Save this goal to Chronos?\n\n{preview}")
    if answer is None:
        return proposal
    if answer is not True:
        return {
            **proposal,
            "status": "not_approved",
            "message": "The goal is still pending. Ask again only if the user requests it.",
        }

    note = core.approve(proposal_id)
    return {
        "status": "approved",
        "goal_key": goal_key,
        "revision_id": proposal_id,
        "obsidian_note": f"Goals/{note.name}",
    }


def build_server(core):
    from mcp.server.fastmcp import Context, FastMCP
    from mcp.shared.exceptions import McpError

    server = FastMCP(
        "Chronos Core",
        instructions="Use only explicitly requested personal goal changes. The proposal tool shows the owner a confirmation. Recall uses approved records.",
    )

    @server.tool()
    async def propose_goal(goal_key: str, plan: GoalPlan, ctx: Context) -> dict[str, Any]:
        """Propose a requested goal and show an approval prompt. Keep budget amounts, reasons, and unknowns distinct."""
        async def confirm(message):
            try:
                async with asyncio.timeout(120):
                    response = await ctx.elicit(message=message, schema=SaveGoalConfirmation)
            except (McpError, ValidationError, TimeoutError):
                return None
            if response.action != "accept":
                return False
            return getattr(response.data, "save_goal", None) is True

        return await propose_in_chat(core, goal_key, plan, confirm)

    @server.tool()
    def get_goal(goal_key: str) -> dict[str, Any]:
        """Look up an approved personal goal by its key, such as iphone-goal."""
        return core.recall(goal_key)

    return server


async def check_mcp():
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    relay = StdioServerParameters(
        command="/usr/bin/socat", args=["STDIO", "UNIX-CONNECT:/run/chronos-core.sock"]
    )
    async with asyncio.timeout(15):
        async with stdio_client(relay) as (reader, writer), ClientSession(reader, writer) as client:
            await client.initialize()
            tools = {tool.name for tool in (await client.list_tools()).tools}
            if tools != {"propose_goal", "get_goal"}:
                raise CoreError(f"Unexpected MCP tools: {', '.join(sorted(tools))}.")
            result = await client.call_tool("get_goal", {"goal_key": f"setup-check-{uuid4().hex}"})
            if result.isError or (result.structuredContent or {}).get("status") != "not_found":
                raise CoreError("The MCP lookup could not verify a connection to PostgreSQL.")
    print("Chronos MCP and PostgreSQL lookup verified.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("serve")
    commands.add_parser("init")
    commands.add_parser("check")
    commands.add_parser("check-mcp")
    commands.add_parser("show").add_argument("proposal_id", type=int)
    commands.add_parser("approve").add_argument("proposal_id", type=int)
    commands.add_parser("publish").add_argument("goal_key")
    options = parser.parse_args()
    core = Core()
    try:
        match options.command:
            case "serve":
                build_server(core).run(transport="stdio")
            case "init":
                core.init_db()
            case "check":
                with core.connect() as conn:
                    settings = conn.execute(
                        """SELECT current_user AS db_user, current_setting('listen_addresses') = '' AS socket_only,
                                  EXISTS (SELECT 1 FROM pg_extension WHERE extname = 'vector') AS pgvector"""
                    ).fetchone()
                if settings != {"db_user": "chronoscore", "socket_only": True, "pgvector": True}:
                    raise CoreError(f"Expected local socket-only PostgreSQL with pgvector. Found {settings}.")
                print("PostgreSQL peer connection and pgvector verified.")
            case "check-mcp":
                asyncio.run(check_mcp())
            case "show":
                print(json.dumps(core.show(options.proposal_id), ensure_ascii=False, indent=2, default=str))
            case "approve":
                print(f"Goal approved. Obsidian note: {core.approve(options.proposal_id)}")
            case "publish":
                print(f"Obsidian note: {core.publish(options.goal_key)}")
    except (CoreError, OSError, psycopg.Error) as error:
        print(f"Chronos Core: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
