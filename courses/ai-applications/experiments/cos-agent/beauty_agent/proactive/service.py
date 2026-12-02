"""Compose provider context, immutable routine snapshots, and guarded daily output."""

import asyncio
from datetime import datetime, timedelta, timezone
import hashlib
import json
from zoneinfo import ZoneInfo

from ..contracts import ObservationSlot
from .contracts import CachedDailyRecommendation, DailyRecommendationResponse, ProactiveMoment, RoutineUse
from .calendar import CalendarProvider, earliest_matching_outdoor_start, extract_activity_hints
from .cache import DailyRecommendationCache
from .weather import WeatherProvider


def fingerprint(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()


def session_fingerprint(session) -> str:
    return fingerprint({
        "doc": session.doc, "result": session.last_afa_result,
        "last_solution_message": session.last_solution_message,
        "last_solution_status": session.last_solution_status,
        "last_solution_evidence_refs": session.last_solution_evidence_refs,
    })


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
        if weather.status == "known" and weather.change_badges:
            slots["weather.change_badges"] = ObservationSlot(
                variable_id="weather.change_badges", state="known",
                value=list(weather.change_badges),
                source="automated_extraction", confirmed_by_user=False,
            )
        deltas = {
            key: getattr(weather, key)
            for key in ("temp_delta_c", "humidity_delta_pct", "uv_delta")
            if getattr(weather, key) is not None
        }
        if weather.status == "known" and deltas:
            slots["weather.delta_vs_yesterday"] = ObservationSlot(
                variable_id="weather.delta_vs_yesterday", state="known",
                value=deltas, source="automated_extraction", confirmed_by_user=False,
            )
        # Explicit provenance and purpose stay inside the canonical six SLM fields.
        for variable_id, value in {
            "weather.source": {"provider": weather.source, "observed_at": weather.observed_at.isoformat()},
            "schedule.source": "calendar_hint",
            "context.daily_purpose": (
                "앞선 Solution SLM 안내(routine.prior_solution_guidance)와 확정 루틴"
                "(routine.current_use_sequence)을 기준 루틴으로 유지하면서 오늘의 날씨와 추정 활동 힌트에"
                " 비추어 실행 시 참고할 포인트를 재가공해 안내. 제품 교체·루틴 변경·저장 금지."
                " 앞선 안내는 사용자 발화나 과학적 근거가 아닌 모델 출력이며 일정 힌트도 실제 활동 확인이 아님."
            ),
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
            source_stamp = session_fingerprint(session)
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
            if session.last_solution_status == "completed" and session.last_solution_message:
                observations["routine.prior_solution_guidance"] = ObservationSlot(
                    variable_id="routine.prior_solution_guidance", state="known",
                    value=session.last_solution_message, source="automated_extraction",
                    confirmed_by_user=False,
                )
            held = self.hub.daily_must_hold(session)
            # Raw events are excluded from both the hash and cache payload.
            context_hash = fingerprint({
                "policy": "daily-preview-2", "coordinates": [latitude, longitude],
                "weather": weather.model_dump(exclude={"observed_at"}), "hint": hint.model_dump(),
                "routine_context": self.hub._extract_confirmed_observations(session, preserve_scope=True),
                "last_solution_message": session.last_solution_message,
                "last_solution_status": session.last_solution_status,
                "generation_backend": type(self.hub.daily_slm_client or self.hub.slm_client).__name__,
            })
            if held or force_refresh:
                self.cache.invalidate(routine_hash)
            if epoch != self._epoch:
                raise ContextChanged("Daily context was disconnected or invalidated")
            current = self.hub.prepare_daily_session(request_id)
            if session_fingerprint(current) != source_stamp:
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
                if epoch != self._epoch or session_fingerprint(current) != source_stamp:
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
            timeline = build_proactive_timeline(
                rows, weather, calendar, hint, held=(result.status == "held"),
            )
            return DailyRecommendationResponse(
                date=day, routine_hash=routine_hash, routine=rows, weather=weather,
                calendar=calendar, calendar_hint=hint, recommendation=result,
                timeline=timeline, cache_hit=cached is not None,
                generated_at=generated_at, expires_at=expires_at,
            )


def _format_step_names(rows: list[RoutineUse], schedules: set[str]) -> str:
    names = [row.name for row in rows if row.schedule in schedules]
    if not names:
        return "등록된 루틴"
    if len(names) <= 3:
        return " · ".join(names)
    return f"{names[0]} 외 {len(names) - 1}개"


def build_proactive_timeline(
    rows: list[RoutineUse], weather, calendar, hint, *, held: bool,
) -> list[ProactiveMoment]:
    """Build deterministic Morning / Pre-Event / Evening nudges without leaking event titles."""
    if held:
        return []

    badges = list(weather.change_badges) if weather.status == "known" else []
    morning_steps = _format_step_names(rows, {"morning", "both"})
    morning_notes: list[str] = []
    if any(b in badges for b in ("습도 급감", "공기 건조")):
        morning_notes.append("건조함에 대비해 세안 직후 보습제를 꼼꼼히 챙겨주세요.")
    if any(b in badges for b in ("UV 급상승", "자외선 강함")):
        morning_notes.append("자외선 지수가 높아 외출 전 선크림을 빠짐없이 도포해 주세요.")
    if "강수 주의" in badges:
        morning_notes.append("비 소식이 있어 외출 전 가벼운 밀착 마무리를 권장해요.")
    if not morning_notes:
        morning_notes.append("오늘 기온·습도에 맞춰 기존 아침 루틴 순서를 차분히 유지해 주세요.")
    if hint.status == "known":
        window_ko = {"morning": "오전", "afternoon": "오후", "evening": "저녁", "multiple": "여러 시간대"}.get(
            hint.outdoor_window, "오늘"
        )
        morning_notes.append(f"({window_ko} 야외 일정 예정)")

    moments = [
        ProactiveMoment(
            slot="morning",
            time_label="아침 · 외출 전",
            title=f"아침 루틴 준비 ({morning_steps})",
            summary=" ".join(morning_notes)[:240],
            trigger="weather_delta" if badges else "routine_morning",
        )
    ]

    if hint.status == "known":
        outdoor_start = earliest_matching_outdoor_start(calendar.events)
        if outdoor_start is not None:
            nudge_time = (outdoor_start - timedelta(minutes=30)).astimezone(ZoneInfo("Asia/Seoul"))
            activity_ko = {
                "exercise": "야외 운동",
                "extended_outing": "장시간 외출",
                "outdoor": "야외 활동",
            }.get(hint.activity_hint, "야외 활동")
            uv_note = (
                f"최고 UV {weather.uv_index_max} 기준으로 선크림 덧바르기를 준비해 주세요."
                if weather.status == "known" and (weather.uv_index_max or 0) >= 3
                else "야외 노출 전 선크림 상태를 한 번 더 점검해 주세요."
            )
            moments.append(
                ProactiveMoment(
                    slot="pre_event",
                    time_label=f"활동 30분 전 · {nudge_time.strftime('%H:%M')}",
                    title=f"{activity_ko} 전 선케어 리마인드",
                    summary=uv_note,
                    trigger="calendar_pre_event",
                )
            )

    evening_steps = _format_step_names(rows, {"evening", "both"})
    evening_notes: list[str] = []
    if hint.status == "known" or any(row.schedule in {"morning", "both"} for row in rows):
        evening_notes.append("낮 동안 사용한 선크림과 노폐물을 마찰 없이 부드럽게 세안해 주세요.")
    if any(b in badges for b in ("습도 급감", "공기 건조")):
        evening_notes.append("공기가 건조한 날에는 세안 후 물기가 마르기 전에 보습 단계로 바로 이어주세요.")
    else:
        evening_notes.append("세안 직후 기존 저녁 보습 루틴으로 피부 진정을 도와주세요.")

    moments.append(
        ProactiveMoment(
            slot="evening",
            time_label="저녁 · 세안 후",
            title=f"저녁 루틴 마무리 ({evening_steps})",
            summary=" ".join(evening_notes)[:240],
            trigger="routine_evening",
        )
    )
    return moments
