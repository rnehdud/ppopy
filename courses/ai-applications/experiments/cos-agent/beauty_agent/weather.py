"""Read the existing KMA proxy; keep environmental context separate from user facts."""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import time
from typing import Literal, get_args

import httpx
from pydantic import Field
from .contracts import Contract

POLICY = json.loads(Path(__file__).with_name("weather_policy.json").read_text())
WeatherRegion = Literal["seoul", "busan", "daegu", "incheon", "gwangju", "daejeon",
    "ulsan", "sejong", "suwon", "chuncheon", "cheongju", "hongseong", "jeonju",
    "muan", "andong", "changwon", "jeju"]


class UVForecast(Contract):
    index: int = Field(ge=0, strict=True)
    valid_from: str
    valid_until: str


class WeatherContext(Contract):
    source: Literal["KMA"] = "KMA"
    region: WeatherRegion
    region_basis: Literal["app_location_region_not_personal_exposure"] = "app_location_region_not_personal_exposure"
    fetched_at: str
    evaluated_at: str
    temperature_c: float | None = Field(default=None, gt=-90, lt=70, allow_inf_nan=False)
    humidity_percent: float | None = Field(default=None, ge=0, le=100, allow_inf_nan=False)
    observed_at: str | None = None
    observation_status: Literal["available", "partial", "missing", "stale", "invalid", "unavailable"]
    uv_forecast: list[UVForecast] = Field(default_factory=list)
    uv_status: Literal["available", "missing", "unavailable"]


def _iso(seconds: float) -> str:
    return datetime.fromtimestamp(seconds, timezone.utc).isoformat().replace("+00:00", "Z")


def _number(value):
    try:
        return value if type(value) in (int, float) and math.isfinite(value) else None
    except OverflowError:
        return None


def project_weather(payload, region: WeatherRegion, *, fetched_at: float, now: float) -> WeatherContext:
    result = WeatherContext(region=region, fetched_at=_iso(fetched_at), evaluated_at=_iso(now),
                            observation_status="unavailable", uv_status="unavailable")
    if not isinstance(payload, dict) or payload.get("region") != region:
        return result
    stamp = _number(payload.get("observedAt"))
    result.observation_status = "missing"
    if stamp is not None:
        stamp /= 1000
        if stamp > now or stamp <= 0:
            result.observation_status = "invalid"
        elif now - stamp > POLICY["observation_max_age_seconds"]:
            result.observation_status = "stale"
        else:
            temperature, humidity = _number(payload.get("temperature")), _number(payload.get("humidity"))
            result.temperature_c = temperature if temperature is not None and -90 < temperature < 70 else None
            result.humidity_percent = humidity if humidity is not None and 0 <= humidity <= 100 else None
            count = sum(v is not None for v in (result.temperature_c, result.humidity_percent))
            result.observation_status = ("missing", "partial", "available")[count]
            if count:
                result.observed_at = _iso(stamp)
    # Proxy slots are three-hour daylight forecasts, not observed personal UV exposure.
    slots = payload.get("uv")
    result.uv_status = "missing"
    if isinstance(slots, list):
        valid = {}
        for slot in slots:
            if not isinstance(slot, dict):
                continue
            start, index = _number(slot.get("time")), _number(slot.get("index"))
            if start is None or index is None or index < 0 or int(index) != index:
                continue
            start /= 1000
            end = start + POLICY["uv_slot_seconds"]
            if not (now - POLICY["uv_slot_seconds"] < start < now + POLICY["uv_horizon_seconds"]):
                continue
            kst_hour = datetime.fromtimestamp(start + 9 * 3600, timezone.utc).hour
            if start % POLICY["uv_slot_seconds"] != 0 or not 6 <= kst_hour < 18:
                continue
            valid[start] = UVForecast(index=int(index), valid_from=_iso(start), valid_until=_iso(end))
        result.uv_forecast = [valid[key] for key in sorted(valid)]
        if valid:
            result.uv_status = "available"
    return result


class KMAWeatherProvider:
    """Bounded GET with per-region cache; no cookies, API keys, retries or arbitrary URLs."""
    def __init__(self, *, transport=None, clock=time.time):
        self.transport, self.clock = transport, clock
        self._cache = {}

    async def get_context(self, region: WeatherRegion) -> WeatherContext:
        if region not in get_args(WeatherRegion):
            raise ValueError("unsupported weather region")
        now = self.clock()
        cached = self._cache.get(region)
        if cached is not None and 0 <= now - cached[0] < cached[2]:
            return project_weather(cached[1], region, fetched_at=cached[0], now=now)
        payload = None
        try:
            payload = await asyncio.wait_for(self._fetch(region), timeout=POLICY["timeout_seconds"])
        except (httpx.HTTPError, asyncio.TimeoutError, ValueError):
            pass
        fetched_at = self.clock()
        valid = isinstance(payload, dict) and payload.get("region") == region
        self._cache[region] = (fetched_at, payload, POLICY["cache_seconds"] if valid else POLICY["failure_cache_seconds"])
        return project_weather(payload, region, fetched_at=fetched_at, now=fetched_at)

    async def _fetch(self, region):
        async with httpx.AsyncClient(transport=self.transport, timeout=POLICY["timeout_seconds"],
                                     follow_redirects=False, trust_env=False) as client:
            async with client.stream("GET", POLICY["proxy_url"] + region) as response:
                response.raise_for_status()
                body = bytearray()
                async for chunk in response.aiter_bytes():
                    body.extend(chunk)
                    if len(body) > POLICY["max_response_bytes"]:
                        raise ValueError("weather response too large")
                return json.loads(body)


DEFAULT_WEATHER_PROVIDER = KMAWeatherProvider()
