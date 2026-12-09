"""Who may call what. One table, first match wins. A path that no rule names needs the administrator role
(deny by default). tests/unit/test_auth_policy.py checks that every path of the API is named here."""

import re

from app.auth.models import Role

PUBLIC = None
_ID = r"[^/]+"

# (methods, path pattern, role). PUBLIC (None) means no login is needed for that call.
_RULES: tuple[tuple[frozenset[str], re.Pattern[str], Role | None], ...] = tuple(
    (frozenset(methods.split(",")), re.compile(f"^{pattern}$"), role)
    for methods, pattern, role in [
        # public: probes, the login itself, and the GitHub webhook (it is protected by its signature)
        ("GET", r"/health", PUBLIC),
        ("GET", r"/health/ready", PUBLIC),
        ("GET", r"/api/v1/auth/status", PUBLIC),
        ("POST", r"/api/v1/auth/login", PUBLIC),
        ("POST", r"/api/v1/webhooks/github", PUBLIC),
        # any logged-in user
        ("GET", r"/api/v1/auth/me", Role.VIEWER),
        ("POST", r"/api/v1/auth/password", Role.VIEWER),
        # administrator
        ("GET,POST", r"/api/v1/users", Role.ADMIN),
        ("PATCH", rf"/api/v1/users/{_ID}", Role.ADMIN),
        ("POST", r"/api/v1/clusters", Role.ADMIN),
        ("POST", r"/api/v1/applications", Role.ADMIN),
        ("PATCH", rf"/api/v1/applications/{_ID}", Role.ADMIN),
        # approver: decide, and make a change
        ("POST", rf"/api/v1/approvals/{_ID}/(approve|reject|dry-run|execute)", Role.APPROVER),
        # operator
        ("GET", r"/api/v1/audit", Role.OPERATOR),
        ("GET", r"/api/v1/security/.*", Role.OPERATOR),
        ("POST", r"/api/v1/chat", Role.OPERATOR),
        ("POST", r"/api/v1/analysis/logs", Role.OPERATOR),
        ("POST", r"/api/v1/diagnosis/(incident|logs)", Role.OPERATOR),
        ("POST", r"/api/v1/incidents", Role.OPERATOR),
        ("POST", rf"/api/v1/incidents/{_ID}/(analyze|approvals)", Role.OPERATOR),
        ("PATCH", rf"/api/v1/incidents/{_ID}", Role.OPERATOR),
        ("POST", rf"/api/v1/alerts/{_ID}/acknowledge", Role.OPERATOR),
        ("POST", rf"/api/v1/executions/{_ID}/verify", Role.OPERATOR),
        ("POST", r"/api/v1/memory/notes", Role.OPERATOR),
        ("DELETE", rf"/api/v1/memory/notes/{_ID}", Role.OPERATOR),
        # every other read
        ("GET", r"/api/v1/.*", Role.VIEWER),
    ]
)


def required_role(method: str, path: str) -> Role | None:
    """The role a call needs, PUBLIC (None) if no login is needed. Unknown calls need the administrator."""
    verb = method.upper()
    for methods, pattern, role in _RULES:
        if verb in methods and pattern.match(path):
            return role
    return Role.ADMIN


def is_explicit(method: str, path: str) -> bool:
    """True if a rule names this call (used by the test that every path is covered)."""
    verb = method.upper()
    return any(verb in methods and pattern.match(path) for methods, pattern, _ in _RULES)
