"""Health check for a local Ollama server."""

import httpx
from pydantic import BaseModel, Field

from app.core.config import Settings


class OllamaStatus(BaseModel):
    """Result of checking the Ollama server."""

    reachable: bool
    model_available: bool = False
    available_models: list[str] = Field(default_factory=list)
    error: str | None = None


def _model_present(wanted: str, names: list[str]) -> bool:
    """Return True if the wanted model is installed (handles the implicit :latest tag)."""
    if wanted in names:
        return True
    if ":" not in wanted:
        return f"{wanted}:latest" in names
    return False


def check_ollama(
    settings: Settings,
    transport: httpx.BaseTransport | None = None,
    timeout: float = 5.0,
) -> OllamaStatus:
    """Ask Ollama which models it has and report whether ours is available.

    Never raises for network problems: failures are returned in the status.
    The optional transport lets tests replace the real network.
    """
    url = f"{settings.ollama_base_url.rstrip('/')}/api/tags"
    try:
        with httpx.Client(transport=transport, timeout=timeout) as client:
            response = client.get(url)
            response.raise_for_status()
            payload = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        return OllamaStatus(reachable=False, error=f"{type(exc).__name__}: {exc}")

    if not isinstance(payload, dict):
        return OllamaStatus(reachable=False, error="Unexpected response format from Ollama")

    names = [
        str(item.get("name", ""))
        for item in payload.get("models", [])
        if isinstance(item, dict)
    ]
    return OllamaStatus(
        reachable=True,
        model_available=_model_present(settings.ollama_model, names),
        available_models=names,
    )