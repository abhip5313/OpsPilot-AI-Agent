"""Read-only access to the Prometheus HTTP API.

Only two GET calls exist: an instant query and the target list. There is no
method that writes, deletes or reloads anything. The query text is never taken
from an API caller; it is built from fixed templates (see prometheus_snapshot.py).
"""

import math
from typing import Any, Protocol

import httpx

from app.core.exceptions import PrometheusQueryError, PrometheusUnavailableError
from app.core.redact import sanitize_log_line
from app.integrations.prometheus_models import PromSample, TargetInfo

MAX_SAMPLES = 1000
MAX_TEXT_CHARS = 300


class PrometheusReader(Protocol):
    """What the rest of OpsPilot may ask of Prometheus."""

    def query(self, promql: str) -> list[PromSample]: ...

    def list_targets(self) -> list[TargetInfo]: ...


def _clip(value: Any, limit: int = MAX_TEXT_CHARS) -> str:
    """Text that comes from Prometheus is untrusted: cut it and redact secrets."""
    return sanitize_log_line(str(value))[:limit]


def _error_text(body: Any) -> str:
    if isinstance(body, dict) and body.get("error"):
        return _clip(body["error"])
    return "Prometheus rejected the query"


def _parse_sample(item: Any) -> PromSample | None:
    """Convert one result item; returns None for anything malformed or NaN/Inf."""
    if not isinstance(item, dict):
        return None
    metric = item.get("metric")
    value = item.get("value")
    if not isinstance(metric, dict) or not isinstance(value, list) or len(value) != 2:
        return None
    try:
        number = float(value[1])
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number):
        return None
    labels = {_clip(key, 100): _clip(val, 200) for key, val in metric.items()}
    return PromSample(labels=labels, value=number)


class PrometheusHttpReader:
    """Prometheus reader built on httpx. Connects lazily, so Prometheus may be down at startup."""

    def __init__(
        self,
        base_url: str,
        timeout_seconds: float = 10.0,
        client: httpx.Client | None = None,
    ) -> None:
        # A ready-made client can be injected (tests use httpx.MockTransport).
        self._client = client or httpx.Client(base_url=base_url.rstrip("/"), timeout=timeout_seconds)

    def close(self) -> None:
        self._client.close()

    def _get_json(self, path: str, params: dict[str, str]) -> dict[str, Any]:
        try:
            response = self._client.get(path, params=params)
        except httpx.TimeoutException as exc:
            raise PrometheusUnavailableError("Prometheus request timed out") from exc
        except httpx.HTTPError as exc:
            raise PrometheusUnavailableError("Prometheus cannot be reached") from exc

        try:
            body: Any = response.json()
        except ValueError:
            body = None

        if response.status_code in (400, 422):
            raise PrometheusQueryError(_error_text(body))
        if response.status_code >= 400:
            raise PrometheusUnavailableError(f"Prometheus answered HTTP {response.status_code}")
        if not isinstance(body, dict):
            raise PrometheusUnavailableError("Prometheus returned an unexpected response")
        if body.get("status") != "success":
            raise PrometheusQueryError(_error_text(body))
        return body

    def query(self, promql: str) -> list[PromSample]:
        """Run an instant query and return at most MAX_SAMPLES valid samples."""
        body = self._get_json("/api/v1/query", {"query": promql})
        data = body.get("data")
        if not isinstance(data, dict) or data.get("resultType") != "vector":
            raise PrometheusQueryError("Prometheus did not return an instant vector")
        result = data.get("result")
        if not isinstance(result, list):
            raise PrometheusQueryError("Prometheus returned no result list")
        samples: list[PromSample] = []
        for item in result[:MAX_SAMPLES]:
            sample = _parse_sample(item)
            if sample is not None:
                samples.append(sample)
        return samples

    def list_targets(self) -> list[TargetInfo]:
        """Return the active scrape targets, sorted by job name."""
        body = self._get_json("/api/v1/targets", {"state": "active"})
        data = body.get("data")
        active = data.get("activeTargets") if isinstance(data, dict) else None
        if not isinstance(active, list):
            raise PrometheusQueryError("Prometheus returned an unexpected target list")
        targets: list[TargetInfo] = []
        for item in active:
            if not isinstance(item, dict):
                continue
            labels = item.get("labels")
            job = labels.get("job") if isinstance(labels, dict) else None
            last_error = item.get("lastError")
            scrape_url = item.get("scrapeUrl")
            targets.append(
                TargetInfo(
                    job=_clip(job or "unknown", 100),
                    health=_clip(item.get("health") or "unknown", 20),
                    last_error=_clip(last_error) if last_error else None,
                    scrape_url=_clip(scrape_url) if scrape_url else None,
                )
            )
        return sorted(targets, key=lambda target: target.job)