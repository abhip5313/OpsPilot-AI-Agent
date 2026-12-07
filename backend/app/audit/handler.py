"""Keeps every audit record (see app/core/audit.py) also in the database.

audit_event() writes one JSON line to the logger opspilot.audit. This handler listens to that logger and copies each
record into the table audit_log. It never raises: if the database fails, the log line is still written and the
failure is counted and reported once. Events that start with approval_ are skipped here because the approval store
saves them itself, in the same transaction as the decision.
"""

import json
import logging

from app.audit.store import AuditStore
from app.core.audit import audit_logger

_problems = logging.getLogger("opspilot.auditdb")  # not a child of opspilot.audit: no loop


class DbAuditHandler(logging.Handler):
    """Copies audit records into an AuditStore."""

    def __init__(self, store: AuditStore, skip_prefixes: tuple[str, ...] = ("approval_", "execution_")) -> None:
        super().__init__(level=logging.INFO)
        self._store = store
        self._skip_prefixes = skip_prefixes
        self.failures = 0
        self.previous_level = logging.NOTSET

    def emit(self, record: logging.LogRecord) -> None:
        try:
            payload = json.loads(record.getMessage())
            if not isinstance(payload, dict):
                return
            event = payload.pop("event", None)
            payload.pop("timestamp", None)
            if not isinstance(event, str) or event.startswith(self._skip_prefixes):
                return
            incident_id = payload.get("incident_id")
            application_id = payload.get("application_id")
            self._store.record(
                event,
                payload,
                incident_id=incident_id if isinstance(incident_id, str) else None,
                application_id=application_id if isinstance(application_id, str) else None,
            )
        except Exception as exc:  # noqa: BLE001 - an audit copy problem must never break the request
            self.failures += 1
            if self.failures == 1:
                _problems.warning("The audit log could not be copied to the database (%s)", type(exc).__name__)


def install_audit_handler(store: AuditStore) -> DbAuditHandler:
    """Start copying audit records into the database. Call remove_audit_handler() to stop."""
    handler = DbAuditHandler(store)
    handler.previous_level = audit_logger.level
    audit_logger.addHandler(handler)
    if audit_logger.getEffectiveLevel() > logging.INFO:
        audit_logger.setLevel(logging.INFO)
    return handler


def remove_audit_handler(handler: DbAuditHandler) -> None:
    """Stop copying and put the logger level back."""
    audit_logger.removeHandler(handler)
    audit_logger.setLevel(handler.previous_level)
    handler.close()