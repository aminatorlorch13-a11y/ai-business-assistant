from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import json
import math
import os
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


class WeatherProviderError(RuntimeError):
    """A live weather request failed or returned unusable data."""


@dataclass(frozen=True, slots=True)
class CurrentWeather:
    provider: str
    location_name: str
    region: str
    country: str
    latitude: float
    longitude: float
    timezone: str
    observed_at: datetime
    retrieved_at: datetime
    temperature_c: float
    feels_like_c: float
    humidity_percent: int
    condition: str
    condition_code: int
    wind_kph: float
    wind_direction: str
    precipitation_mm: float
    cloud_percent: int
    is_day: bool

    @property
    def age(self) -> timedelta:
        return self.retrieved_at - self.observed_at

    @property
    def is_fresh(self) -> bool:
        return timedelta(0) <= self.age <= timedelta(minutes=90)


class WeatherAPIProvider:
    """Real WeatherAPI.com current-conditions client.

    Coordinates must come from an explicitly authorized location source.
    The API key is supplied through AMINATION_WEATHERAPI_KEY.
    """

    BASE_URL = "https://api.weatherapi.com/v1/current.json"

    def __init__(
        self,
        *,
        api_key: str | None = None,
        timeout: float = 10.0,
        clock=None,
    ) -> None:
        self.api_key = (api_key or os.environ.get("AMINATION_WEATHERAPI_KEY", "")).strip()
        self.timeout = timeout
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        if not isinstance(timeout, (int, float)) or timeout <= 0 or timeout > 60:
            raise ValueError("Weather request timeout must be between 0 and 60 seconds.")

    def current(self, *, latitude: float, longitude: float) -> CurrentWeather:
        if not self.api_key:
            raise WeatherProviderError(
                "Weather service is not configured. An administrator must configure WeatherAPI credentials."
            )

        latitude = self._coordinate(latitude, -90, 90, "latitude")
        longitude = self._coordinate(longitude, -180, 180, "longitude")
        query = urlencode({
            "key": self.api_key,
            "q": f"{latitude:.6f},{longitude:.6f}",
            "aqi": "no",
        })
        request = Request(
            f"{self.BASE_URL}?{query}",
            headers={"Accept": "application/json", "User-Agent": "AminationAI/1.0"},
        )

        try:
            with urlopen(request, timeout=self.timeout) as response:
                if response.status != 200:
                    raise WeatherProviderError("Weather provider returned an unsuccessful response.")
                payload = json.loads(response.read(1_000_001))
        except HTTPError as exc:
            raise WeatherProviderError(
                f"Weather provider rejected the request (HTTP {exc.code})."
            ) from None
        except (URLError, TimeoutError, OSError):
            raise WeatherProviderError("Weather provider could not be reached.") from None
        except (json.JSONDecodeError, UnicodeDecodeError):
            raise WeatherProviderError("Weather provider returned invalid JSON.") from None

        if not isinstance(payload, dict) or len(json.dumps(payload)) > 1_000_000:
            raise WeatherProviderError("Weather provider returned an invalid response.")

        try:
            location = payload["location"]
            current = payload["current"]
            condition = current["condition"]
            observed_epoch = current["last_updated_epoch"]
            observed_at = datetime.fromtimestamp(int(observed_epoch), timezone.utc)
            retrieved_at = self.clock()
            if retrieved_at.tzinfo is None or retrieved_at.utcoffset() is None:
                raise ValueError("Clock must return a timezone-aware datetime.")

            result = CurrentWeather(
                provider="WeatherAPI.com",
                location_name=self._string(location["name"], "location name"),
                region=self._string(location.get("region", ""), "region", allow_empty=True),
                country=self._string(location["country"], "country"),
                latitude=self._number(location["lat"], "latitude"),
                longitude=self._number(location["lon"], "longitude"),
                timezone=self._string(location["tz_id"], "timezone"),
                observed_at=observed_at,
                retrieved_at=retrieved_at.astimezone(timezone.utc),
                temperature_c=self._number(current["temp_c"], "temperature"),
                feels_like_c=self._number(current["feelslike_c"], "feels-like temperature"),
                humidity_percent=self._integer(current["humidity"], "humidity", 0, 100),
                condition=self._string(condition["text"], "condition"),
                condition_code=self._integer(condition["code"], "condition code", 0, 100000),
                wind_kph=self._number(current["wind_kph"], "wind speed"),
                wind_direction=self._string(current["wind_dir"], "wind direction"),
                precipitation_mm=self._number(current["precip_mm"], "precipitation"),
                cloud_percent=self._integer(current["cloud"], "cloud cover", 0, 100),
                is_day=self._integer(current["is_day"], "day indicator", 0, 1) == 1,
            )
        except (KeyError, TypeError, ValueError, OverflowError, OSError):
            raise WeatherProviderError(
                "Weather provider returned incomplete or invalid weather data."
            ) from None

        if result.observed_at > result.retrieved_at + timedelta(minutes=5):
            raise WeatherProviderError("Weather provider returned a future observation.")
        if not result.is_fresh:
            raise WeatherProviderError("Weather observation is too old to report as current.")

        return result

    @staticmethod
    def _coordinate(value: Any, minimum: float, maximum: float, name: str) -> float:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError(f"{name} must be a valid number.")
        number = float(value)
        if not math.isfinite(number) or not minimum <= number <= maximum:
            raise ValueError(f"{name} is outside its valid range.")
        return number

    @staticmethod
    def _number(value: Any, name: str) -> float:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError(f"Invalid {name}.")
        number = float(value)
        if not math.isfinite(number):
            raise ValueError(f"Invalid {name}.")
        return number

    @staticmethod
    def _integer(value: Any, name: str, minimum: int, maximum: int) -> int:
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValueError(f"Invalid {name}.")
        if not minimum <= value <= maximum:
            raise ValueError(f"Invalid {name}.")
        return value

    @staticmethod
    def _string(value: Any, name: str, *, allow_empty: bool = False) -> str:
        if not isinstance(value, str) or (not allow_empty and not value.strip()):
            raise ValueError(f"Invalid {name}.")
        return value.strip()
