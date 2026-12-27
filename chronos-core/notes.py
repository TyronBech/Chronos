"""Validation for user-approved Markdown notes."""

import re

from pydantic import BaseModel, ConfigDict, Field, field_validator

from goals import Text


TERMINAL_CONTROLS = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")


class MarkdownNote(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: Text
    markdown: str = Field(min_length=1, max_length=12000, description="Complete Markdown body, including any headings.")

    @field_validator("title", "markdown")
    @classmethod
    def printable_markdown(cls, value):
        if not value.strip() or TERMINAL_CONTROLS.search(value.replace("\r\n", "\n")):
            raise ValueError("Provide Markdown text without terminal control characters.")
        return value
