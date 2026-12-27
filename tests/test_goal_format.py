import sys
import unittest
from pathlib import Path

from pydantic import ValidationError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "chronos-core"))
from goals import Budget, CoreError, GoalPlan, check_key, render_note


class GoalFormatTests(unittest.TestCase):
    def test_budget_target_cannot_exceed_ceiling(self):
        with self.assertRaises(ValidationError):
            Budget(currency="PHP", target=12000, ceiling=10000)

    def test_goal_key_cannot_be_used_as_a_file_path(self):
        check_key("camera-goal")
        for key in ("/camera", "../camera", "camera.md", "camera\n", ""):
            with self.subTest(key=key), self.assertRaises(CoreError):
                check_key(key)

    def test_note_distinguishes_amounts_and_escapes_model_markup(self):
        plan = GoalPlan(
            title="Camera goal",
            objective="Save for a camera.",
            budget=Budget(currency="PHP", target=10000, ceiling=12000),
            decision_history=["More storage for field work."],
            open_items=["Start date undecided."],
            reasons=["[link](https://example.com) <tag>"],
        )
        note = render_note("camera-goal", {"id": 12, "plan": plan.model_dump()})
        self.assertIn("- Target: PHP 10,000\n- Spending ceiling: PHP 12,000", note)
        self.assertIn("## Decision history\n\n- More storage for field work.", note)
        self.assertIn("## Open items\n\n- Start date undecided.", note)
        self.assertIn(r"\[link\]\(https://example.com\) &lt;tag&gt;", note)
