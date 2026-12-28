"""Local transport for Chronos to read and update Hermes memory entries."""

import hashlib
import json
import os
import socket
import stat
import sys
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, field_validator

from goals import CoreError, Text
from notes import TERMINAL_CONTROLS


HERMES_HOME = Path("/home/hermes/.hermes")
MEMORY_FILES = {"user": "USER.md", "memory": "MEMORY.md"}
MEMORY_LIMITS = {"user": 1375, "memory": 2200}
MEMORY_SEPARATOR = "\n§\n"
MEMORY_SOCKET = "/run/chronos-memory.sock"
MAX_MEMORY_BYTES = 48000
MAX_MESSAGE = 128 * 1024


class MemoryFileDraft(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: Text
    entries: list[str] = Field(max_length=100)
    base_digest: str = Field(pattern=r"^[a-f0-9]{64}$")

    @field_validator("entries")
    @classmethod
    def validate_entries(cls, values):
        entries = [value.replace("\r\n", "\n").strip() for value in values]
        for entry in entries:
            if not entry or TERMINAL_CONTROLS.search(entry):
                raise ValueError("Each memory entry must contain printable text.")
            if "§" in (line.strip() for line in entry.splitlines()):
                raise ValueError("Pass memory entries separately, without a separator line.")
        if len(set(entries)) != len(entries):
            raise ValueError("Use distinct memory entries.")
        return entries


def memory_entries(markdown):
    return [entry.strip() for entry in markdown.replace("\r\n", "\n").split(MEMORY_SEPARATOR) if entry.strip()]


def memory_markdown(file_key, entries):
    markdown = MEMORY_SEPARATOR.join(entries)
    limit = MEMORY_LIMITS[file_key]
    if len(markdown) > limit:
        raise CoreError(f"{MEMORY_FILES[file_key]} has a {limit}-character budget. Put longer details in a Chronos note.")
    return markdown


def digest(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def memory_request(operation, **data):
    message = json.dumps({"operation": operation, **data}, ensure_ascii=False).encode("utf-8") + b"\n"
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
            connection.settimeout(5)
            connection.connect(MEMORY_SOCKET)
            connection.sendall(message)
            with connection.makefile("rb") as stream:
                line = stream.readline(MAX_MESSAGE + 1)
        if len(line) > MAX_MESSAGE or not line.endswith(b"\n"):
            raise CoreError("Chronos could not read the Hermes memory file response.")
        result = json.loads(line)
    except (OSError, ValueError) as error:
        raise CoreError("The Hermes memory file service is unavailable.") from error
    if "error" in result:
        raise CoreError(result["error"])
    return result


@contextmanager
def memory_directory(home, *, create):
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    root_descriptor = os.open(home, flags)
    try:
        try:
            directory = os.open("memories", flags, dir_fd=root_descriptor)
        except FileNotFoundError:
            if not create:
                yield None
                return
            try:
                os.mkdir("memories", mode=0o700, dir_fd=root_descriptor)
            except FileExistsError:
                pass
            directory = os.open("memories", flags, dir_fd=root_descriptor)
        try:
            yield directory
        finally:
            os.close(directory)
    finally:
        os.close(root_descriptor)


def regular_file(descriptor, filename):
    attributes = os.fstat(descriptor)
    if not stat.S_ISREG(attributes.st_mode) or attributes.st_nlink != 1:
        raise CoreError(f"{filename} must be a regular file with a single link.")


def read_profile_file(directory, filename):
    if directory is None:
        return ""
    try:
        descriptor = os.open(filename, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
    except FileNotFoundError:
        return ""
    with os.fdopen(descriptor, "rb") as stream:
        regular_file(stream.fileno(), filename)
        contents = stream.read(MAX_MEMORY_BYTES + 1)
        if len(contents) > MAX_MEMORY_BYTES:
            raise CoreError(f"{filename} is too large for in-chat editing.")
    return contents.decode("utf-8")


@contextmanager
def lock_memory_file(directory, filename):
    import fcntl

    # Use the same separate lock path as Hermes's native memory writer.
    flags = os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK
    descriptor = os.open(f"{filename}.lock", flags, 0o600, dir_fd=directory)
    try:
        regular_file(descriptor, f"{filename}.lock")
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise CoreError(f"{filename} is busy. Try approving the draft again.") from error
        yield
    finally:
        os.close(descriptor)


def apply_profile_file(directory, filename, markdown, base_digest):
    current = read_profile_file(directory, filename)
    if current == markdown:
        return
    if digest(current) != base_digest:
        raise CoreError(f"{filename} changed after this draft was prepared. Read it and propose the revision again.")

    temporary = f".chronos-profile-{uuid4().hex}.tmp"
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=directory)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(markdown.encode("utf-8"))
            stream.flush()
            os.fsync(stream.fileno())
        if read_profile_file(directory, filename) != current:
            raise CoreError(f"{filename} changed during the save. Propose the change again.")
        os.replace(temporary, filename, src_dir_fd=directory, dst_dir_fd=directory)
    finally:
        try:
            os.unlink(temporary, dir_fd=directory)
        except FileNotFoundError:
            pass


def handle_memory_request(request, home=HERMES_HOME):
    if not isinstance(request, dict):
        raise CoreError("Invalid Hermes memory file request.")
    operation = request.get("operation")
    fields = set(request)
    if (operation, fields) not in (
        ("read", {"operation", "file"}),
        ("apply", {"operation", "file", "draft"}),
    ):
        raise CoreError("Invalid Hermes memory file request.")

    file_key = request["file"]
    if not isinstance(file_key, str) or file_key not in MEMORY_FILES:
        raise CoreError("Choose USER.md or MEMORY.md.")

    filename = MEMORY_FILES[file_key]
    if operation == "apply":
        draft = MemoryFileDraft.model_validate(request["draft"])
        markdown = memory_markdown(file_key, draft.entries)

    with memory_directory(home, create=operation == "apply") as directory:
        if operation == "read":
            markdown = read_profile_file(directory, filename)
            return {"base_digest": digest(markdown), "entries": memory_entries(markdown)}

        with lock_memory_file(directory, filename):
            apply_profile_file(directory, filename, markdown, draft.base_digest)
        return {"updated": True}


def serve():
    line = sys.stdin.buffer.readline(MAX_MESSAGE + 1)
    if not line:
        return
    try:
        if len(line) > MAX_MESSAGE or not line.endswith(b"\n"):
            raise CoreError("Invalid Hermes memory file request size.")
        result = handle_memory_request(json.loads(line))
    except CoreError as error:
        result = {"error": str(error)}
    except (ValueError, OSError):
        result = {"error": "The Hermes memory file could not be accessed. Check the file and the Chronos service."}
    print(json.dumps(result, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    if sys.argv[1:] == ["--init"]:
        with memory_directory(HERMES_HOME, create=True):
            pass
    else:
        serve()
