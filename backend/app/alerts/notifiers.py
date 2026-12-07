"""Where alerts are sent: the log (always) and an optional webhook (Slack, Discord or any URL that takes JSON).

Sending only goes OUT, to the one URL the operator put in ALERT_WEBHOOK_URL. Nothing in an event, an incident or an
API request can choose the address. The URL is a secret: it is never logged, never put in an error and never
returned by the API. Redirects are not followed. The text is redacted again before it leaves the server.
"""

import logging
from typing import Any, Literal, Protocol

import httpx

from app.alerts.models import Alert
from app.core.audit import audit_event
from app.core.redact import redact_secrets

logger = logging.getLogger("opspilot.alerts")

WebhookFormat = Literal["generic", "slack", "discord"]
MAX_TEXT_CHARS = 1800  # Discord accepts 2000 characters


class AlertDeliveryError(Exception):
    """An alert could not be sent. The message is safe to log (it never contains the URL)."""


class Notifier(Protocol):
    """One channel for alerts."""

    name: str

    def send(self, alert: Alert) -> None: ...


def alert_text(alert: Alert) -> str:
    """The alert as one short text for chat tools."""
    text = f"[{alert.severity.upper()}] {alert.title} ({alert.environment})\n{alert.message}"
    return redact_secrets(text)[:MAX_TEXT_CHARS]


class LogNotifier:
    """Writes the alert to the log and the audit log. Always on."""

    name = "log"

    def send(self, alert: Alert) -> None:
        logger.warning("ALERT %s %s: %s", alert.severity, alert.application_id, alert.title)
        audit_event(
            "alert_raised",
            alert_id=alert.id,
            incident_id=alert.incident_id,
            application_id=alert.application_id,
            environment=alert.environment,
            severity=alert.severity,
            kind=alert.kind,
        )


class WebhookNotifier:
    """Posts the alert as JSON to one URL."""

    name = "webhook"

    def __init__(
        self,
        url: str,
        payload_format: WebhookFormat = "generic",
        timeout_seconds: float = 5.0,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        """Raises ValueError if the URL does not start with http:// or https://. transport is for tests."""
        if not url.startswith(("http://", "https://")):
            raise ValueError("The webhook URL must start with http:// or https://")
        self._url = url
        self._format = payload_format
        self._timeout = timeout_seconds
        self._transport = transport

    def _payload(self, alert: Alert) -> dict[str, Any]:
        text = alert_text(alert)
        if self._format == "slack":
            return {"text": text}
        if self._format == "discord":
            return {"content": text}
        return {
            "alert": {
                "id": alert.id,
                "created_at": alert.created_at.isoformat(),
                "kind": alert.kind,
                "severity": alert.severity,
                "title": redact_secrets(alert.title),
                "message": redact_secrets(alert.message),
                "incident_id": alert.incident_id,
                "application_id": alert.application_id,
                "environment": alert.environment,
                "text": text,
            }
        }

    def send(self, alert: Alert) -> None:
        """Raises AlertDeliveryError if the webhook cannot be reached or does not answer with success."""
        try:
            with httpx.Client(timeout=self._timeout, transport=self._transport, follow_redirects=False) as client:
                response = client.post(self._url, json=self._payload(alert))
        except httpx.HTTPError as exc:
            raise AlertDeliveryError(f"The webhook could not be reached ({type(exc).__name__})") from None
        if response.status_code >= 300:
            raise AlertDeliveryError(f"The webhook answered with status {response.status_code}")