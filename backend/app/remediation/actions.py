"""The allowlist of changes OpsPilot may make.

Everything else is refused, whatever an approval or a request says. To add an action: add it here, to the Literal
ActionType in app/approvals/models.py, to the writer (k8s_writer.py) and to the executor, and write the tests.
"""

from collections.abc import Sequence
from dataclasses import dataclass

# Never changed, even if someone lists them in EXECUTOR_ALLOWED_NAMESPACES.
PROTECTED_NAMESPACES = frozenset({"kube-system", "kube-public", "kube-node-lease"})


@dataclass(frozen=True)
class ActionSpec:
    action_type: str
    description: str


ALLOWED_ACTIONS: dict[str, ActionSpec] = {
    "rollout_restart": ActionSpec(
        "rollout_restart",
        "Rolling restart of one Deployment: the pods are replaced one by one, nothing is deleted.",
    ),
}


def namespace_problem(namespace: str, allowed: Sequence[str]) -> str | None:
    """A refusal code if the namespace may not be changed, else None."""
    if namespace in PROTECTED_NAMESPACES:
        return "namespace_protected"
    if allowed and namespace not in allowed:
        return "namespace_not_allowed"
    return None