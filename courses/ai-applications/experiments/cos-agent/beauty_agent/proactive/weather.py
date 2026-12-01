"""Open-Meteo current conditions and same-day forecast maxima."""

from datetime import date, datetime, timedelta, timezone
from typing import Protocol

import httpx

from .contracts import WeatherSnapshot


class WeatherProvider(Protocol):
    async def snapshot(self, latitude: float, longitude: float, day: date) -> WeatherSnapshot: ...


class StaticWeatherProvider:
    def __init__(self, weather: WeatherSnapshot):
        self.weather = weather

    async def snapshot(self, latitude: float, longitude: float, day: date) -> WeatherSnapshot:
        return self.weather.model_copy(deep=True)


class OpenMeteoWeatherProvider:
    def __init__(self, *, transport: httpx.AsyncBaseTransport | None = None, timeout: float = 8):
        self.transport = transport
        self.timeout = timeout

    async def snapshot(self, latitude: float, longitude: float, day: date) -> WeatherSnapshot:
        unknown = WeatherSnapshot(observed_at=datetime.now(timezone.utc))
        try:
            async with httpx.AsyncClient(transport=self.transport, timeout=self.timeout) as client:
                response = await client.get("https://api.open-meteo.com/v1/forecast", params={
                    "latitude": latitude, "longitude": longitude, "timezone": "Asia/Seoul",
                    "current": "temperature_2m,relative_humidity_2m",
                    "daily": "uv_index_max,precipitation_probability_max",
                    "start_date": day.isoformat(), "end_date": day.isoformat(),
                })
                response.raise_for_status()
                data = response.json()
            if data["daily"]["time"] != [day.isoformat()]:
                return unknown
            current = data["current"]
            units = data["current_units"]
            daily_units = data["daily_units"]
            if (units["temperature_2m"] != "°C" or units["relative_humidity_2m"] != "%"
                    or daily_units["precipitation_probability_max"] != "%"):
                return unknown
            observed = datetime.fromisoformat(current["time"]).replace(
                tzinfo=timezone(timedelta(seconds=data["utc_offset_seconds"])))
            return WeatherSnapshot(
                observed_at=observed, status="known",
                temperature_c=current["temperature_2m"], humidity_pct=current["relative_humidity_2m"],
                uv_index_max=data["daily"]["uv_index_max"][0],
                precipitation_probability=data["daily"]["precipitation_probability_max"][0],
            )
        except (httpx.HTTPError, ValueError, TypeError, KeyError, IndexError, OverflowError):
            return unknown
