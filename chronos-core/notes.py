"""Validation for user-approved Markdown notes."""

import re

from pydantic import BaseModel, ConfigDict, Field, field_validator

from goals import CoreError, Text


TERMINAL_CONTROLS = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")
FOLDER_NAME = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9 _-]{0,62}[A-Za-z0-9])?")
RESERVED_FOLDER = re.compile(r"secrets|con|prn|aux|nul|com[0-9]|lpt[0-9]", re.IGNORECASE)


def check_folder(name):
    if not FOLDER_NAME.fullmatch(name) or RESERVED_FOLDER.fullmatch(name):
        raise CoreError("Use one folder name with up to 64 letters, numbers, spaces, hyphens, or underscores.")
    return name


class MarkdownNote(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: Text
    markdown: str = Field(min_length=1, max_length=12000, description="Complete Markdown body, including any headings.")
    folder: str | None = Field(
        default=None,
        description="Category under Notes. Omit to keep the current folder. Use null for the Notes root.",
    )

    @field_validator("folder")
    @classmethod
    def valid_folder(cls, value):
        if value is not None:
            try:
                check_folder(value)
            except CoreError as error:
                raise ValueError(str(error)) from error
        return value

    @field_validator("title", "markdown")
    @classmethod
    def printable_markdown(cls, value):
        if not value.strip() or TERMINAL_CONTROLS.search(value.replace("\r\n", "\n")):
            raise ValueError("Provide Markdown text without terminal control characters.")
        return value
