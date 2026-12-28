"""Owner review over a separate Unix socket, outside the Hermes account."""

import json
import os
import socket
import subprocess
import sys

from goals import CoreError


SOCKET_PATH = "/run/chronos-approval.sock"
REQUEST_LIMIT = 4096
RESPONSE_LIMIT = 512 * 1024


def handle_request(request, cores):
    if request == {"operation": "list"}:
        pending = [
            {"kind": kind, **record}
            for kind, core in cores.items()
            for record in core.pending()
        ]
        return {"pending": sorted(pending, key=lambda record: record["submitted_at"], reverse=True)}

    if not isinstance(request, dict) or set(request) != {"operation", "kind", "proposal_id"}:
        raise CoreError("Invalid approval request.")
    kind = request["kind"]
    proposal_id = request["proposal_id"]
    if not isinstance(kind, str) or kind not in cores or type(proposal_id) is not int or not 1 <= proposal_id < 2**63:
        raise CoreError("Invalid proposal reference.")

    core = cores[kind]
    match request["operation"]:
        case "preview":
            return core.preview(proposal_id)
        case "approve":
            return {"path": f"{core.folder}/{core.approve(proposal_id).name}"}
        case "decline":
            core.decline(proposal_id)
            return {"discarded": True}
        case _:
            raise CoreError("Invalid approval operation.")


def serve(cores):
    # Only the owner socket launches this command. The Hermes socket runs the MCP server.
    line = sys.stdin.buffer.readline(REQUEST_LIMIT + 1)
    try:
        if len(line) > REQUEST_LIMIT or not line.endswith(b"\n"):
            raise CoreError("Invalid approval request.")
        response = handle_request(json.loads(line), cores)
    except (json.JSONDecodeError, UnicodeError):
        response = {"error": "Invalid approval request."}
    except CoreError as error:
        response = {"error": str(error)}
    print(json.dumps(response, default=str), flush=True)


def call_owner_socket(operation, **reference):
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
        connection.settimeout(10)
        connection.connect(SOCKET_PATH)
        connection.sendall(json.dumps({"operation": operation, **reference}).encode("utf-8") + b"\n")
        with connection.makefile("rb") as response:
            line = response.readline(RESPONSE_LIMIT + 1)
    if len(line) > RESPONSE_LIMIT or not line.endswith(b"\n"):
        raise CoreError("Chronos returned an incomplete review response.")
    result = json.loads(line)
    if "error" in result:
        raise CoreError(result["error"])
    return result


def display_safe(text):
    text = text.replace("\r\n", "\n").expandtabs(4)
    return "".join(
        char if char == "\n" or char.isprintable() else ascii(char)[1:-1]
        for char in text
    )


def review():
    pending = call_owner_socket("list")["pending"]
    if not pending:
        print("No pending Chronos proposals.")
        return

    for position, record in enumerate(pending, start=1):
        print(f"{position}. {record['kind']} {record['key']} (proposal {record['id']})")
    choice = input("Select a proposal number, or press Enter to close: ").strip()
    positions = {str(position): record for position, record in enumerate(pending, start=1)}
    if choice not in positions:
        return

    record = positions[choice]
    reference = {"kind": record["kind"], "proposal_id": record["id"]}
    draft = call_owner_socket("preview", **reference)
    preview = display_safe(
        f"Chronos owner review\n\nProposal {record['id']} for {draft['target']}\n"
        f"Title: {draft['title']}\n\n{draft['markdown']}\n"
    )
    # Display the exact stored revision as text. Never interpret its Markdown or shell syntax.
    subprocess.run(
        ["/usr/bin/less", "-FX"], input=preview.encode("utf-8"), check=True,
        env={**os.environ, "LESSSECURE": "1", "LESS": "", "LESSOPEN": "", "LESSCLOSE": ""},
    )
    decision = input(f"Proposal {record['id']} for {draft['target']}  [y] Approve  [n] Discard  [Enter] Close: ")
    match decision.strip().lower():
        case "y":
            saved = call_owner_socket("approve", **reference)
            if record["kind"] == "memory-file":
                print(f"Updated {saved['path']}. Open a fresh Hermes chat to load the change.")
            else:
                print(f"Saved to PostgreSQL and Obsidian: {saved['path']}")
        case "n":
            call_owner_socket("decline", **reference)
            print("Draft discarded from PostgreSQL.")


if __name__ == "__main__":
    try:
        review()
        input("Press Enter to return to Hermes.")
    except (CoreError, OSError, ValueError, subprocess.SubprocessError) as error:
        print(display_safe(str(error)))
        input("Press Enter to return to Hermes.")
    except (EOFError, KeyboardInterrupt):
        pass
