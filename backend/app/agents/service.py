"""Shared structured AI service used by interactive restaurant features."""

import logging
from typing import Any

from app.agents.providers import ProviderError, get_provider

logger = logging.getLogger(__name__)


class AIService:
    """Small provider-neutral facade around the configured server-side AI client."""

    def __init__(self, provider=None):
        self.provider = provider or get_provider()

    @property
    def name(self) -> str:
        return self.provider.name

    @property
    def mode(self) -> str:
        return self.provider.mode

    def generate_json(self, feature: str, instructions: str, context: dict[str, Any]) -> dict[str, Any]:
        """Generate and validate an object without exposing provider credentials."""
        result = self.provider.generate(feature, instructions, context)
        if not isinstance(result, dict):
            raise ValueError("The AI provider returned an invalid structured response.")
        return result


def get_ai_service() -> AIService:
    return AIService()


def ai_http_error(exc: Exception, feature: str):
    """Map provider failures to safe, consistent API errors."""
    from fastapi import HTTPException

    if isinstance(exc, ProviderError):
        detail = {"message": exc.public_message, "category": exc.category}
        diagnostic = getattr(exc, "diagnostic_metadata", None)
        if callable(diagnostic):
            detail["diagnostic"] = diagnostic()
        elif exc.diagnostic_message:
            detail["diagnostic"] = {"message": exc.diagnostic_message[:240], "http_status": exc.status_code}
        return HTTPException(503, detail)
    if isinstance(exc, RuntimeError):
        return HTTPException(503, {"message": str(exc), "category": "configuration"})
    logger.error("%s failed (%s).", feature, type(exc).__name__)
    return HTTPException(503, {
        "message": f"{feature} could not be completed. Check backend AI configuration and retry.",
        "category": "provider_error",
    })
