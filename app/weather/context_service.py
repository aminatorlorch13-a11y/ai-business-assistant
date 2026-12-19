from __future__ import annotations

import math

from app.weather.weatherapi_provider import WeatherAPIProvider


class WeatherAccessDenied(PermissionError):
    """The authenticated user has not authorized weather access."""


class WeatherContextService:
    """Fetch live weather only under an active, tenant-scoped permission."""

    REQUIRED_PROVIDER = "weatherapi"
    REQUIRED_SCOPE = "weather.current.read"

    def __init__(
        self,
        *,
        weather_provider: WeatherAPIProvider,
        permission_repository=None,
        integration_repository=None,
    ):
        self.permissions = permission_repository
        self.legacy_integrations = integration_repository
        self.provider = weather_provider

        if permission_repository is None and integration_repository is None:
            raise TypeError("A permission repository is required.")

    def current_conditions(
        self,
        *,
        principal,
        business_id: str,
        latitude: float,
        longitude: float,
        connection_id: str | None = None,
    ):
        user_id = getattr(principal, "user_id", None)
        principal_business_id = getattr(principal, "business_id", None)

        if (
            not isinstance(user_id, str)
            or not user_id.strip()
            or not isinstance(business_id, str)
            or not business_id.strip()
            or principal_business_id != business_id
        ):
            raise WeatherAccessDenied("Authenticated business context is required.")

        if (
            isinstance(latitude, bool)
            or not isinstance(latitude, (int, float))
            or not math.isfinite(float(latitude))
            or not -90 <= float(latitude) <= 90
            or isinstance(longitude, bool)
            or not isinstance(longitude, (int, float))
            or not math.isfinite(float(longitude))
            or not -180 <= float(longitude) <= 180
        ):
            raise ValueError("A valid, explicitly authorized location is required.")

        if self.permissions is not None:
            permitted = self.permissions.has_permission(
                business_id=business_id,
                user_id=user_id,
                provider=self.REQUIRED_PROVIDER,
                scope=self.REQUIRED_SCOPE,
            )
        else:
            # Compatibility for isolated legacy tests only. Production wiring
            # always supplies the platform-wide permission repository.
            if not isinstance(connection_id, str) or not connection_id.strip():
                raise WeatherAccessDenied(
                    "An authorized weather connection is required."
                )
            permitted = self.legacy_integrations.has_permission(
                connection_id=connection_id,
                business_id=business_id,
                user_id=user_id,
                scope=self.REQUIRED_SCOPE,
            )

        if permitted is not True:
            raise WeatherAccessDenied(
                "Weather access has not been authorized or has been revoked."
            )

        return self.provider.current(
            latitude=float(latitude),
            longitude=float(longitude),
        )
