"""Audit logging for security-relevant agent actions."""

import json
import logging
from datetime import datetime, timezone
from typing import Any

audit_logger = logging.getLogger("opspilot.audit")


def audit_event(event: str, **fields: Any) -> None:
    """Write one structured audit record (JSON) to the audit logger.

    Later modules will also persist these records in PostgreSQL.
    """
    record: dict[str, Any] = {
        "event": event,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        **fields,
    }
    audit_logger.info(json.dumps(record, default=str))
