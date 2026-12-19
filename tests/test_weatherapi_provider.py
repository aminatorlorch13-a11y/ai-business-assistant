import json
from datetime import datetime, timedelta, timezone
from urllib.error import URLError

import pytest

from app.weather.weatherapi_provider import (
    WeatherAPIProvider,
    WeatherProviderError,
)


def weather_payload(observed_at):
    return {
        "location": {
            "name": "Johannesburg",
            "region": "Gauteng",
            "country": "South Africa",
            "lat": -26.2041,
            "lon": 28.0473,
            "tz_id": "Africa/Johannesburg",
        },
        "current": {
            "last_updated_epoch": int(observed_at.timestamp()),
            "temp_c": 23.5,
            "feelslike_c": 24.0,
            "humidity": 45,
            "condition": {"text": "Partly cloudy", "code": 1003},
            "wind_kph": 12.0,
            "wind_dir": "NE",
            "precip_mm": 0.0,
            "cloud": 40,
            "is_day": 1,
        },
    }


class Response:
    status = 200

    def __init__(self, payload):
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self, limit):
        return json.dumps(self.payload).encode()


def test_current_weather_returns_provider_attribution_and_timestamps(monkeypatch):
    now = datetime(2026, 11, 22, 8, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(
        "app.weather.weatherapi_provider.urlopen",
        lambda request, timeout: Response(weather_payload(now - timedelta(minutes=5))),
    )
    provider = WeatherAPIProvider(api_key="test-key", clock=lambda: now)

    result = provider.current(latitude=-26.2041, longitude=28.0473)

    assert result.provider == "WeatherAPI.com"
    assert result.location_name == "Johannesburg"
    assert result.country == "South Africa"
    assert result.temperature_c == 23.5
    assert result.condition == "Partly cloudy"
    assert result.is_fresh is True
    assert result.retrieved_at == now


def test_missing_api_key_fails_without_network_access():
    provider = WeatherAPIProvider(api_key="")

    with pytest.raises(WeatherProviderError, match="not configured"):
        provider.current(latitude=-26.2, longitude=28.0)


@pytest.mark.parametrize(
    ("latitude", "longitude"),
    [(91, 28), (-91, 28), (-26, 181), (-26, -181), (float("nan"), 28)],
)
def test_invalid_coordinates_are_rejected(latitude, longitude):
    provider = WeatherAPIProvider(api_key="test-key")

    with pytest.raises(ValueError):
        provider.current(latitude=latitude, longitude=longitude)


def test_stale_observation_is_not_returned_as_current(monkeypatch):
    now = datetime(2026, 11, 22, 8, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(
        "app.weather.weatherapi_provider.urlopen",
        lambda request, timeout: Response(weather_payload(now - timedelta(hours=3))),
    )
    provider = WeatherAPIProvider(api_key="test-key", clock=lambda: now)

    with pytest.raises(WeatherProviderError, match="too old"):
        provider.current(latitude=-26.2, longitude=28.0)


def test_network_failure_is_reported_without_fabricating_weather(monkeypatch):
    def fail(request, timeout):
        raise URLError("offline")

    monkeypatch.setattr("app.weather.weatherapi_provider.urlopen", fail)
    provider = WeatherAPIProvider(api_key="test-key")

    with pytest.raises(WeatherProviderError, match="could not be reached"):
        provider.current(latitude=-26.2, longitude=28.0)


def test_incomplete_provider_response_is_rejected(monkeypatch):
    monkeypatch.setattr(
        "app.weather.weatherapi_provider.urlopen",
        lambda request, timeout: Response({"location": {}, "current": {}}),
    )
    provider = WeatherAPIProvider(
        api_key="test-key",
        clock=lambda: datetime.now(timezone.utc),
    )

    with pytest.raises(WeatherProviderError, match="incomplete or invalid"):
        provider.current(latitude=-26.2, longitude=28.0)


from types import SimpleNamespace

from app.weather.context_service import (
    WeatherAccessDenied,
    WeatherContextService,
)


class IntegrationPermissionFixture:
    def __init__(self, allowed):
        self.allowed = allowed
        self.calls = []

    def has_permission(self, **kwargs):
        self.calls.append(kwargs)
        return self.allowed


class WeatherProviderFixture:
    def __init__(self):
        self.calls = []
        self.result = object()

    def current(self, **kwargs):
        self.calls.append(kwargs)
        return self.result


def weather_service(allowed=True):
    integrations = IntegrationPermissionFixture(allowed)
    provider = WeatherProviderFixture()
    service = WeatherContextService(
        integration_repository=integrations,
        weather_provider=provider,
    )
    principal = SimpleNamespace(
        user_id="user-1",
        business_id="business-1",
    )
    return service, integrations, provider, principal


def test_weather_context_requires_active_user_permission():
    service, integrations, provider, principal = weather_service(False)

    with pytest.raises(WeatherAccessDenied, match="not been authorized"):
        service.current_conditions(
            principal=principal,
            business_id="business-1",
            connection_id="connection-1",
            latitude=-26.2,
            longitude=28.0,
        )

    assert integrations.calls[0]["scope"] == "weather.current.read"
    assert provider.calls == []


def test_weather_context_checks_tenant_before_permission_or_provider():
    service, integrations, provider, principal = weather_service(True)

    with pytest.raises(WeatherAccessDenied, match="business context"):
        service.current_conditions(
            principal=principal,
            business_id="another-business",
            connection_id="connection-1",
            latitude=-26.2,
            longitude=28.0,
        )

    assert integrations.calls == []
    assert provider.calls == []


def test_weather_context_uses_authorized_connection_and_location():
    service, integrations, provider, principal = weather_service(True)

    result = service.current_conditions(
        principal=principal,
        business_id="business-1",
        connection_id="connection-1",
        latitude=-26.2041,
        longitude=28.0473,
    )

    assert result is provider.result
    assert integrations.calls == [{
        "connection_id": "connection-1",
        "business_id": "business-1",
        "user_id": "user-1",
        "scope": "weather.current.read",
    }]
    assert provider.calls == [{
        "latitude": -26.2041,
        "longitude": 28.0473,
    }]


@pytest.mark.parametrize(
    ("latitude", "longitude"),
    [(91, 28), (-26, 181), (True, 28), (-26, float("inf"))],
)
def test_weather_context_rejects_invalid_location(latitude, longitude):
    service, integrations, provider, principal = weather_service(True)

    with pytest.raises(ValueError, match="authorized location"):
        service.current_conditions(
            principal=principal,
            business_id="business-1",
            connection_id="connection-1",
            latitude=latitude,
            longitude=longitude,
        )

    assert integrations.calls == []
    assert provider.calls == []


def test_weather_context_rejects_missing_connection():
    service, integrations, provider, principal = weather_service(True)

    with pytest.raises(WeatherAccessDenied, match="authorized weather connection"):
        service.current_conditions(
            principal=principal,
            business_id="business-1",
            connection_id="",
            latitude=-26.2,
            longitude=28.0,
        )

    assert integrations.calls == []
    assert provider.calls == []
