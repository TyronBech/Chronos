"""Validation and Markdown for the goal records Chronos publishes."""

import html
import re
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator


KEY_PATTERN = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=600, pattern=r"^[^\r\n\x00]+$")]
Amount = Annotated[int, Field(strict=True, ge=0, le=999_999_999)]


class Budget(BaseModel):
    model_config = ConfigDict(extra="forbid")

    currency: Annotated[str, StringConstraints(pattern=r"^[A-Z]{3}$")]
    target: Amount | None = None
    ceiling: Amount | None = None
    monthly_savings: Amount | None = None

    @model_validator(mode="after")
    def validate_ceiling(self):
        if self.target is not None and self.ceiling is not None and self.target > self.ceiling:
            raise ValueError("Budget target must be at or below the spending ceiling.")
        return self


class GoalPlan(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: Text
    objective: Text
    budget: Budget | None = None
    reasons: list[Text] = Field(default_factory=list, max_length=12)
    conditions: list[Text] = Field(default_factory=list, max_length=12)
    decision_history: list[Text] = Field(default_factory=list, max_length=12)
    open_items: list[Text] = Field(default_factory=list, max_length=12)


class CoreError(Exception):
    pass


def check_key(goal_key):
    if len(goal_key) > 80 or not KEY_PATTERN.fullmatch(goal_key):
        raise CoreError("Use a goal key of up to 80 lowercase letters, numbers, and hyphens.")


def markdown_text(text):
    return re.sub(r"([\\`*_{}\[\]()#+!|~])", r"\\\1", html.escape(text, quote=False))


def render_note(goal_key, record):
    plan = GoalPlan.model_validate(record["plan"])
    lines = [f"# {markdown_text(plan.title)}", "", markdown_text(plan.objective)]
    if plan.budget:
        budget = plan.budget
        lines.extend(["", "## Budget", ""])
        for label, amount in (
            ("Target", budget.target),
            ("Spending ceiling", budget.ceiling),
            ("Monthly savings", budget.monthly_savings),
        ):
            if amount is not None:
                lines.append(f"- {label}: {budget.currency} {amount:,}")
    for heading, items in (
        ("Reasons", plan.reasons),
        ("Conditions", plan.conditions),
        ("Decision history", plan.decision_history),
        ("Open items", plan.open_items),
    ):
        if items:
            lines.extend(["", f"## {heading}", "", *(f"- {markdown_text(item)}" for item in items)])
    lines.extend(["", f"Chronos record `{goal_key}` · revision {record['id']}", ""])
    return "\n".join(lines)
