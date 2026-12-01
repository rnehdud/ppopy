"""Compose provider context, immutable routine snapshots, and guarded daily output."""

import asyncio
from datetime import datetime, timedelta, timezone
import hashlib
import json
from zoneinfo import ZoneInfo

from ..contracts import ObservationSlot
from .contracts import CachedDailyRecommendation, DailyRecommendationResponse, RoutineUse
from .calendar import CalendarProvider, extract_activity_hints
from .cache import DailyRecommendationCache
from .weather import WeatherProvider


def fingerprint(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()


class ContextChanged(ValueError):
    pass


class ProactiveDailyService:
    def __init__(self, hub, weather: WeatherProvider, calendar: CalendarProvider,
                 cache: DailyRecommendationCache, *, ttl_seconds=1800, clock=None):
        if not 0 < ttl_seconds <= 86400:
            raise ValueError("Daily cache TTL must be at most one day")
        self.hub = hub
        self.weather = weather
        self.calendar = calendar
        self.cache = cache
        self.ttl_seconds = ttl_seconds
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self._generation_lock = asyncio.Lock()
        self._epoch = 0

    def invalidate(self, routine_hash=None):
        self._epoch += 1
        self.cache.invalidate(routine_hash)

    async def disconnect(self):
        self.invalidate()
        await self.calendar.disconnect()

    def routine(self, session):
        catalog = session.bridge.engine.catalog
        return [RoutineUse(
            product_id=row["product_id"], version=session.doc["product_versions"][row["product_id"]],
            name=catalog[row["product_id"]]["name"], schedule=row["schedule"],
            order=row.get("order", index),
        ) for index, row in enumerate(session.doc["rows"], start=1)]

    def observations(self, weather, hint):
        slots = {}
        for key in ("temperature_c", "humidity_pct", "uv_index_max", "precipitation_probability"):
            value = getattr(weather, key)
            variable_id = "weather." + key
            slots[variable_id] = ObservationSlot(
                variable_id=variable_id, state=weather.status, value=value,
                source="automated_extraction", confirmed_by_user=False,
            )
        for key in ("outdoor_window", "activity_hint"):
            variable_id = "schedule." + key
            slots[variable_id] = ObservationSlot(
                variable_id=variable_id, state=hint.status,
                value=getattr(hint, key) if hint.status == "known" else None,
                source="automated_extraction", confirmed_by_user=False,
            )
        # Explicit provenance and purpose stay inside the canonical six SLM fields.
        for variable_id, value in {
            "weather.source": {"provider": weather.source, "observed_at": weather.observed_at.isoformat()},
            "schedule.source": "calendar_hint",
            "context.daily_purpose": "오늘의 날씨와 추정 활동에 비추어 기존 루틴을 유지할 때 참고할 짧은 안내. 일정 힌트는 실제 활동 확인이 아님. 루틴 저장·자동 변경 금지.",
        }.items():
            slots[variable_id] = ObservationSlot(
                variable_id=variable_id, state="known", value=value,
                source="automated_extraction", confirmed_by_user=False,
            )
        return slots

    async def recommend(self, request_id, latitude, longitude, *, force_refresh=False):
        async with self._generation_lock:
            epoch = self._epoch
            session = self.hub.prepare_daily_session(request_id)
            source_stamp = fingerprint({"doc": session.doc, "result": session.last_afa_result})
            rows = self.routine(session)
            routine_hash = fingerprint([row.model_dump() for row in rows])
            now = self.clock()
            day = now.astimezone(ZoneInfo("Asia/Seoul")).date()
            weather, calendar = await asyncio.gather(
                self.weather.snapshot(latitude, longitude, day), self.calendar.snapshot(day),
            )
            hint = extract_activity_hints(calendar.events)
            observations = self.observations(weather, hint)
            observations["routine.current_use_sequence"] = ObservationSlot(
                variable_id="routine.current_use_sequence", state="known",
                value=[row.model_dump() for row in rows],
                source="user_report", confirmed_by_user=True,
            )
            held = self.hub.daily_must_hold(session)
            # Raw events are excluded from both the hash and cache payload.
            context_hash = fingerprint({
                "policy": "daily-preview-1", "coordinates": [latitude, longitude],
                "weather": weather.model_dump(exclude={"observed_at"}), "hint": hint.model_dump(),
                "routine_context": self.hub._extract_confirmed_observations(session, preserve_scope=True),
                "generation_backend": type(self.hub.slm_client).__name__,
            })
            if held or force_refresh:
                self.cache.invalidate(routine_hash)
            if epoch != self._epoch:
                raise ContextChanged("Daily context was disconnected or invalidated")
            current = self.hub.prepare_daily_session(request_id)
            if fingerprint({"doc": current.doc, "result": current.last_afa_result}) != source_stamp:
                self.cache.invalidate(routine_hash)
                raise ContextChanged("Routine changed while fetching daily context")
            lookup_now = self.clock()
            if lookup_now.astimezone(ZoneInfo("Asia/Seoul")).date() != day:
                self.cache.invalidate(routine_hash)
                raise ContextChanged("Daily context crossed midnight")
            cached = None if held else self.cache.get(routine_hash, day, context_hash, lookup_now)
            if cached is not None:
                # A cache is shared by content, but the response belongs to this session.
                trace = cached.recommendation.trace
                if trace is not None:
                    trace = trace.model_copy(update={"request_id": request_id, "latency_ms": {}})
                result = cached.recommendation.model_copy(update={"request_id": request_id, "trace": trace})
                generated_at, expires_at = cached.generated_at, cached.expires_at
            else:
                result = await self.hub.generate_daily(session, observations)
                current = self.hub.prepare_daily_session(request_id)
                if epoch != self._epoch or fingerprint({"doc": current.doc, "result": current.last_afa_result}) != source_stamp:
                    self.cache.invalidate(routine_hash)
                    raise ContextChanged("Daily context was disconnected or invalidated")
                generated_at = self.clock()
                if generated_at.astimezone(ZoneInfo("Asia/Seoul")).date() != day:
                    self.cache.invalidate(routine_hash)
                    raise ContextChanged("Daily generation crossed midnight")
                next_day = datetime.combine(day + timedelta(days=1), datetime.min.time(),
                                            ZoneInfo("Asia/Seoul"))
                expires_at = min(generated_at + timedelta(seconds=self.ttl_seconds), next_day)
                if result.status == "held":
                    self.cache.invalidate(routine_hash)
                    expires_at = None
                else:
                    self.cache.put(CachedDailyRecommendation(
                        routine_hash=routine_hash, date=day, context_fingerprint=context_hash,
                        generated_at=generated_at, expires_at=expires_at, recommendation=result,
                    ))
            return DailyRecommendationResponse(
                date=day, routine_hash=routine_hash, routine=rows, weather=weather,
                calendar=calendar, calendar_hint=hint, recommendation=result, cache_hit=cached is not None,
                generated_at=generated_at, expires_at=expires_at,
            )
