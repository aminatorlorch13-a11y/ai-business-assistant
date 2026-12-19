from dataclasses import dataclass
from datetime import datetime, timezone

import pytest

from app.assistant.capability import Capability
from app.assistant.execution import CapabilityExecutionRequest
from app.assistant.weather_capability_handlers import WeatherCapabilityHandlers


@dataclass
class WeatherResult:
    temperature_c: float
    condition: str
    observed_at: datetime


class WeatherService:
    def __init__(self):
        self.calls = []

    def current_conditions(self, **kwargs):
        self.calls.append(kwargs)
        return WeatherResult(
            temperature_c=24.5,
            condition="Clear",
            observed_at=datetime(2026, 11, 23, 10, 0, tzinfo=timezone.utc),
        )


def make_request(
    *,
    capability=Capability.WEATHER,
    operation="current",
    business_id="business-1",
    actor_user_id="owner-1",
    arguments=None,
):
    return CapabilityExecutionRequest(
        capability=capability,
        operation=operation,
        business_id=business_id,
        arguments=arguments or {"latitude": -25.746, "longitude": 28.188},
        reason="Owner requested current weather",
        channel="website",
        integration=None,
        actor_user_id=actor_user_id,
    )


def test_current_weather_uses_trusted_actor_and_business_scope():
    service = WeatherService()
    handler = WeatherCapabilityHandlers(service)

    result = handler.current(make_request())

    assert result.success is True
    assert result.capability is Capability.WEATHER
    assert result.operation == "current"
    assert result.business_id == "business-1"
    assert result.data["temperature_c"] == 24.5
    assert result.data["condition"] == "Clear"
    assert result.data["observed_at"] == "2026-11-23T10:00:00+00:00"

    assert len(service.calls) == 1
    call = service.calls[0]
    assert call["business_id"] == "business-1"
    assert call["principal"].business_id == "business-1"
    assert call["principal"].user_id == "owner-1"
    assert call["latitude"] == -25.746
    assert call["longitude"] == 28.188


def test_weather_request_cannot_supply_a_different_actor_or_business():
    service = WeatherService()
    handler = WeatherCapabilityHandlers(service)

    request = make_request(
        business_id="trusted-business",
        actor_user_id="trusted-owner",
        arguments={
            "latitude": -25.746,
            "longitude": 28.188,
            "actor_user_id": "attacker",
            "business_id": "other-business",
        },
    )

    handler.current(request)

    call = service.calls[0]
    assert call["business_id"] == "trusted-business"
    assert call["principal"].business_id == "trusted-business"
    assert call["principal"].user_id == "trusted-owner"


def test_weather_rejects_missing_trusted_actor():
    handler = WeatherCapabilityHandlers(WeatherService())

    with pytest.raises(PermissionError):
        handler.current(make_request(actor_user_id=None))


@pytest.mark.parametrize(
    ("capability", "operation"),
    [
        (Capability.MEMORY, "current"),
        (Capability.WEATHER, "forecast"),
    ],
)
def test_weather_rejects_wrong_capability_or_operation(capability, operation):
    service = WeatherService()
    handler = WeatherCapabilityHandlers(service)

    with pytest.raises(ValueError):
        handler.current(
            make_request(capability=capability, operation=operation)
        )

    assert service.calls == []
