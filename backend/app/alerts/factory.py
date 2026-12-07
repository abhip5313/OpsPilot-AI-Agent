"""Build the alert service for the event worker (the API only reads the alerts, it needs the store only)."""

import logging

from app.alerts.notifiers import LogNotifier, Notifier, WebhookNotifier
from app.alerts.service import AlertService
from app.alerts.store import SqlAlertStore
from app.core.config import Settings

logger = logging.getLogger("opspilot.alerts")


def build_alert_service(settings: Settings) -> AlertService | None:
    """The alert service, or None if ALERTS_ENABLED is false. The database is opened when the first alert is saved."""
    if not settings.alerts_enabled:
        return None
    notifiers: list[Notifier] = [LogNotifier()]
    secret = settings.alert_webhook_url
    url = secret.get_secret_value().strip() if secret is not None else ""
    if url:
        try:
            notifiers.append(
                WebhookNotifier(url, settings.alert_webhook_format, settings.alert_webhook_timeout_seconds)
            )
        except ValueError:
            logger.warning("ALERT_WEBHOOK_URL is ignored: it must start with http:// or https://")
    return AlertService(
        SqlAlertStore(settings.database_url.get_secret_value()), notifiers, settings.alert_min_severity
    )