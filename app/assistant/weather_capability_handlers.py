from __future__ import annotations

from dataclasses import asdict
from types import SimpleNamespace

from app.assistant.capability import Capability
from app.assistant.execution import CapabilityExecutionRequest, CapabilityExecutionResult


class WeatherCapabilityHandlers:
    """Tenant-scoped, consent-enforced live weather operations."""

    def __init__(self, weather_context_service):
        if weather_context_service is None:
            raise TypeError("weather_context_service is required.")
        self._weather = weather_context_service

    def current(self, request: CapabilityExecutionRequest) -> CapabilityExecutionResult:
        if request.capability is not Capability.WEATHER:
            raise ValueError("Weather handler received the wrong capability.")
        if request.operation != "current":
            raise ValueError("Unsupported weather operation.")
        if not request.actor_user_id:
            raise PermissionError("An authenticated actor is required for weather access.")

        result = self._weather.current_conditions(
            principal=SimpleNamespace(
                user_id=request.actor_user_id,
                business_id=request.business_id,
            ),
            business_id=request.business_id,
            latitude=request.arguments.get("latitude"),
            longitude=request.arguments.get("longitude"),
        )
        data = asdict(result)
        for field in ("observed_at", "retrieved_at"):
            value = data.get(field)
            if value is not None and hasattr(value, "isoformat"):
                data[field] = value.isoformat()

        return CapabilityExecutionResult(
            success=True,
            capability=request.capability,
            operation=request.operation,
            business_id=request.business_id,
            data=data,
            verification="consent_checked_live_provider_response",
        )
