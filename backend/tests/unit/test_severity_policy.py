"""Unit tests for the severity policy (plain rules, no database)."""

from typing import Any

import pytest

from app.incidents.severity import REPEAT_THRESHOLD, refine_severity


@pytest.mark.parametrize(
    ("base", "environment", "restarts", "expected"),
    [
        ("high", "production", None, "critical"),
        ("medium", "production", None, "high"),
        ("low", "production", None, "medium"),
        ("critical", "production", None, "critical"),
        ("high", "staging", None, "high"),
        ("high", "development", None, "medium"),
        ("low", "development", None, "low"),
        ("medium", "staging", REPEAT_THRESHOLD, "high"),
        ("medium", "staging", REPEAT_THRESHOLD - 1, "medium"),
        ("medium", "production", 50, "critical"),
        ("high", "development", 12, "high"),
        ("high", "staging", "12", "critical"),
        ("medium", "staging", "abc", "medium"),
        ("medium", "staging", "-5", "medium"),
        ("medium", "staging", "99999999999", "medium"),
        ("medium", "staging", True, "medium"),
        ("medium", "staging", -3, "medium"),
        ("medium", "staging", None, "medium"),
        ("medium", "staging", 12.5, "medium"),
    ],
)
def test_the_severity_follows_the_environment_and_the_restarts(
    base: Any, environment: str, restarts: object, expected: str
) -> None:
    assert refine_severity(base, environment, restarts).severity == expected


def test_the_decision_explains_itself() -> None:
    decision = refine_severity("high", "production", 12)
    assert (decision.base, decision.severity) == ("high", "critical")
    assert len(decision.reasons) == 2
    assert "production" in decision.reasons[0] and "12 restarts" in decision.reasons[1]


def test_no_rule_no_reason() -> None:
    decision = refine_severity("high", "staging", 3)
    assert decision.severity == "high" and decision.reasons == ()