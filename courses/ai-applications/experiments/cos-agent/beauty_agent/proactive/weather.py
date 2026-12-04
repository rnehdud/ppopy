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


def _numeric(value) -> float | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    return None


def _compute_change_badges(
    *,
    humidity_pct: float,
    uv_index_max: float,
    precipitation_probability: float,
    humidity_delta_pct: float | None,
    uv_delta: float | None,
    temp_delta_c: float | None,
) -> list[str]:
    badges: list[str] = []
    if humidity_delta_pct is not None and humidity_delta_pct <= -15:
        badges.append("습도 급감")
    if uv_delta is not None and uv_delta >= 2.0:
        badges.append("UV 급상승")
    if temp_delta_c is not None and abs(temp_delta_c) >= 6.0:
        badges.append("기온 급변")
    if precipitation_probability >= 60:
        badges.append("강수 주의")
    if uv_index_max >= 6 and "UV 급상승" not in badges:
        badges.append("자외선 강함")
    if humidity_pct <= 35 and "습도 급감" not in badges:
        badges.append("공기 건조")
    return badges


class OpenMeteoWeatherProvider:
    def __init__(self, *, transport: httpx.AsyncBaseTransport | None = None, timeout: float = 8):
        self.transport = transport
        self.timeout = timeout

    async def snapshot(self, latitude: float, longitude: float, day: date) -> WeatherSnapshot:
        unknown = WeatherSnapshot(observed_at=datetime.now(timezone.utc))
        yesterday = day - timedelta(days=1)
        try:
            async with httpx.AsyncClient(transport=self.transport, timeout=self.timeout) as client:
                response = await client.get("https://api.open-meteo.com/v1/forecast", params={
                    "latitude": latitude, "longitude": longitude, "timezone": "Asia/Seoul",
                    "current": "temperature_2m,relative_humidity_2m",
                    "daily": "uv_index_max,precipitation_probability_max,temperature_2m_max,relative_humidity_2m_mean",
                    "start_date": yesterday.isoformat(), "end_date": day.isoformat(),
                })
                response.raise_for_status()
                data = response.json()
            daily = data["daily"]
            times = daily["time"]
            if times == [day.isoformat()]:
                today_idx, prev_idx = 0, None
            elif times == [yesterday.isoformat(), day.isoformat()]:
                today_idx, prev_idx = 1, 0
            else:
                return unknown
            current = data["current"]
            units = data["current_units"]
            daily_units = data["daily_units"]
            if (units["temperature_2m"] != "°C" or units["relative_humidity_2m"] != "%"
                    or daily_units["precipitation_probability_max"] != "%"):
                return unknown
            temp_now = _numeric(current["temperature_2m"])
            hum_now = _numeric(current["relative_humidity_2m"])
            uv_today = _numeric(daily["uv_index_max"][today_idx])
            precip_today = _numeric(daily["precipitation_probability_max"][today_idx])
            if None in (temp_now, hum_now, uv_today, precip_today):
                return unknown

            uv_delta = temp_delta_c = humidity_delta_pct = None
            if prev_idx is not None:
                uv_prev = _numeric(daily["uv_index_max"][prev_idx])
                if uv_prev is not None:
                    uv_delta = round(uv_today - uv_prev, 1)
                temp_max_series = daily.get("temperature_2m_max", [])
                if len(temp_max_series) > today_idx:
                    t_prev, t_today = _numeric(temp_max_series[prev_idx]), _numeric(temp_max_series[today_idx])
                    if t_prev is not None and t_today is not None:
                        temp_delta_c = round(t_today - t_prev, 1)
                hum_mean_series = daily.get("relative_humidity_2m_mean", [])
                if len(hum_mean_series) > today_idx:
                    h_prev, h_today = _numeric(hum_mean_series[prev_idx]), _numeric(hum_mean_series[today_idx])
                    if h_prev is not None and h_today is not None:
                        humidity_delta_pct = round(h_today - h_prev, 1)

            change_badges = _compute_change_badges(
                humidity_pct=hum_now,
                uv_index_max=uv_today,
                precipitation_probability=precip_today,
                humidity_delta_pct=humidity_delta_pct,
                uv_delta=uv_delta,
                temp_delta_c=temp_delta_c,
            )
            observed = datetime.fromisoformat(current["time"]).replace(
                tzinfo=timezone(timedelta(seconds=data["utc_offset_seconds"])))
            return WeatherSnapshot(
                observed_at=observed, status="known",
                temperature_c=temp_now, humidity_pct=hum_now,
                uv_index_max=uv_today,
                precipitation_probability=precip_today,
                temp_delta_c=temp_delta_c,
                humidity_delta_pct=humidity_delta_pct,
                uv_delta=uv_delta,
                change_badges=change_badges,
            )
        except (httpx.HTTPError, ValueError, TypeError, KeyError, IndexError, OverflowError):
            return unknown
