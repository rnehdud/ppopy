"""Compose provider context, immutable routine snapshots, and guarded daily output."""

import asyncio
from datetime import datetime, timedelta, timezone
import hashlib
import json
from time import perf_counter
from zoneinfo import ZoneInfo

from ..contracts import ObservationSlot
from ..rag.handoff import prepare_rag_input
from ..slm.rule_fallback import RuleBaselineFallback
from ..v3_contracts import (
    AFAStepDecision,
    RuntimeTurnResponseV3,
    SLMRequest,
    TurnTrace,
)
from .contracts import (
    CachedDailyRecommendation,
    DailyRecommendationResponse,
    DailySLMDebug,
    MirrorDisplayResponse,
    ProactiveMoment,
    RoutineSnapshot,
    RoutineUse,
)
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
        self._held_users: dict[str, tuple[date, str]] = {}

    def invalidate(self, routine_hash=None, *, user_id: str | None = None):
        self._epoch += 1
        if user_id is None:
            self._held_users.clear()
        else:
            self._held_users.pop(user_id, None)
        self.cache.invalidate(routine_hash, user_id=user_id)

    async def disconnect(self, user_id: str = "default"):
        self.invalidate(user_id=user_id)
        await self.calendar.disconnect(user_id=user_id)

    def routine(self, session):
        catalog = session.bridge.engine.catalog
        return [RoutineUse(
            product_id=row["product_id"], version=session.doc["product_versions"][row["product_id"]],
            name=catalog[row["product_id"]]["name"], schedule=row["schedule"],
            order=row.get("order"),
            period_orders=(row.get("period_orders") or {}) if row.get("confirmation", {}).get("period_orders", {}).get("value") == row.get("period_orders") else {},
        ) for row in session.doc["rows"]]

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

    async def recommend(
        self, request_id, latitude, longitude, *,
        force_refresh=False, user_id: str = "default", include_debug: bool = True,
    ):
        async with self._generation_lock:
            epoch = self._epoch
            session = self.hub.prepare_daily_session(request_id)
            source_stamp = session_fingerprint(session)
            rows = self.routine(session)
            routine_hash = fingerprint([row.model_dump() for row in rows])
            now = self.clock()
            day = now.astimezone(ZoneInfo("Asia/Seoul")).date()
            weather, calendar = await asyncio.gather(
                self.weather.snapshot(latitude, longitude, day),
                self.calendar.snapshot(day, user_id=user_id),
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
                "policy": "daily-preview-2", "user_id": user_id, "coordinates": [latitude, longitude],
                "weather": weather.model_dump(exclude={"observed_at"}), "hint": hint.model_dump(),
                "routine_context": self.hub._extract_confirmed_observations(session, preserve_scope=True),
                "last_solution_message": session.last_solution_message,
                "last_solution_status": session.last_solution_status,
                "generation_backend": type(self.hub.daily_slm_client or self.hub.slm_client).__name__,
            })
            if held or force_refresh:
                self.cache.invalidate(routine_hash, user_id=user_id)
            if epoch != self._epoch:
                raise ContextChanged("Daily context was disconnected or invalidated")
            current = self.hub.prepare_daily_session(request_id)
            if session_fingerprint(current) != source_stamp:
                self.cache.invalidate(routine_hash, user_id=user_id)
                raise ContextChanged("Routine changed while fetching daily context")
            lookup_now = self.clock()
            if lookup_now.astimezone(ZoneInfo("Asia/Seoul")).date() != day:
                self.cache.invalidate(routine_hash, user_id=user_id)
                raise ContextChanged("Daily context crossed midnight")
            cached = None if held else self.cache.get(routine_hash, day, context_hash, lookup_now, user_id=user_id)
            if cached is not None:
                # A cache is shared by content, but the response belongs to this session.
                trace = cached.recommendation.trace
                if trace is not None:
                    trace = trace.model_copy(update={"request_id": request_id, "latency_ms": {}})
                result = cached.recommendation.model_copy(update={"request_id": request_id, "trace": trace})
                generated_at, expires_at = cached.generated_at, cached.expires_at
                self._held_users.pop(user_id, None)
                timeline = cached.timeline or build_proactive_timeline(
                    rows, weather, calendar, hint, held=False,
                )
            else:
                result = await self.hub.generate_daily(session, observations)
                current = self.hub.prepare_daily_session(request_id)
                if epoch != self._epoch or session_fingerprint(current) != source_stamp:
                    self.cache.invalidate(routine_hash, user_id=user_id)
                    raise ContextChanged("Daily context was disconnected or invalidated")
                generated_at = self.clock()
                if generated_at.astimezone(ZoneInfo("Asia/Seoul")).date() != day:
                    self.cache.invalidate(routine_hash, user_id=user_id)
                    raise ContextChanged("Daily generation crossed midnight")
                next_day = datetime.combine(day + timedelta(days=1), datetime.min.time(),
                                            ZoneInfo("Asia/Seoul"))
                expires_at = min(generated_at + timedelta(seconds=self.ttl_seconds), next_day)
                timeline = build_proactive_timeline(
                    rows, weather, calendar, hint, held=(result.status == "held"),
                )
                if result.status == "held":
                    self.cache.invalidate(routine_hash, user_id=user_id)
                    self._held_users[user_id] = (day, result.hold_reason or "안전 확인이 필요해 일일 추천을 보류해요.")
                    expires_at = None
                else:
                    self._held_users.pop(user_id, None)
                    self.cache.put(CachedDailyRecommendation(
                        user_id=user_id,
                        routine_hash=routine_hash, date=day, context_fingerprint=context_hash,
                        generated_at=generated_at, expires_at=expires_at, recommendation=result,
                        routine=rows, weather=weather, schedule_signal=hint, timeline=timeline,
                    ))
            slm_debug = None
            if include_debug:
                combined_obs = self.hub._extract_confirmed_observations(session, preserve_scope=True)
                combined_obs.update(observations)
                product_evidence, _ = self.hub._extract_product_evidence(session)
                slm_debug = DailySLMDebug(
                    prior_solution_status=session.last_solution_status,
                    prior_solution_message=session.last_solution_message,
                    prior_solution_evidence_refs=list(session.last_solution_evidence_refs or []),
                    daily_slm_mode=(
                        result.trace.slm_mode if result.trace and result.trace.slm_mode
                        else ("hold" if result.status == "held" else "solution")
                    ),
                    daily_observations={k: v.model_dump(mode="json") for k, v in combined_obs.items()},
                    daily_product_evidence=product_evidence,
                    rag_chunk_refs=list(result.trace.rag_chunk_refs) if result.trace else [],
                )
            return DailyRecommendationResponse(
                date=day, routine_hash=routine_hash, routine=rows, weather=weather,
                calendar=calendar, calendar_hint=hint, recommendation=result,
                timeline=timeline, cache_hit=cached is not None,
                generated_at=generated_at, expires_at=expires_at,
                slm_debug=slm_debug,
            )

    async def recommend_for_snapshot(
        self, snapshot: RoutineSnapshot, latitude: float, longitude: float, *,
        force_refresh: bool = False, include_debug: bool = False,
    ) -> DailyRecommendationResponse:
        """Standalone entry point for schedulers/external apps without an in-memory session."""
        async with self._generation_lock:
            epoch = self._epoch
            user_id = snapshot.user_id
            rows = list(snapshot.routine)
            routine_hash = fingerprint([row.model_dump() for row in rows])
            now = self.clock()
            day = now.astimezone(ZoneInfo("Asia/Seoul")).date()
            weather, calendar = await asyncio.gather(
                self.weather.snapshot(latitude, longitude, day),
                self.calendar.snapshot(day, user_id=user_id),
            )
            hint = extract_activity_hints(calendar.events)
            confirmed_obs: dict[str, ObservationSlot] = {
                key: ObservationSlot.model_validate({"variable_id": key, **val})
                for key, val in snapshot.confirmed_observations.items()
                if not key.startswith("product.")
            }
            observations = self.observations(weather, hint)
            observations["routine.current_use_sequence"] = ObservationSlot(
                variable_id="routine.current_use_sequence", state="known",
                value=[row.model_dump() for row in rows],
                source="user_report", confirmed_by_user=True,
            )
            if snapshot.prior_solution_status == "completed" and snapshot.prior_solution_message:
                observations["routine.prior_solution_guidance"] = ObservationSlot(
                    variable_id="routine.prior_solution_guidance", state="known",
                    value=snapshot.prior_solution_message, source="automated_extraction",
                    confirmed_by_user=False,
                )
            confirmed_obs.update(observations)
            held = snapshot.must_hold
            slm_client = getattr(self.hub, "daily_slm_client", None) or self.hub.slm_client
            context_hash = fingerprint({
                "policy": "daily-snapshot-1", "user_id": user_id, "coordinates": [latitude, longitude],
                "weather": weather.model_dump(exclude={"observed_at"}), "hint": hint.model_dump(),
                "routine_context": {k: v.model_dump(mode="json") for k, v in confirmed_obs.items()},
                "product_evidence": snapshot.product_evidence,
                "prior_solution_message": snapshot.prior_solution_message,
                "prior_solution_status": snapshot.prior_solution_status,
                "generation_backend": type(slm_client).__name__,
            })
            if held or force_refresh:
                self.cache.invalidate(routine_hash, user_id=user_id)
            lookup_now = self.clock()
            cached = None if held else self.cache.get(routine_hash, day, context_hash, lookup_now, user_id=user_id)
            request_id = f"daily-{user_id}-{day.isoformat()}"
            if cached is not None:
                trace = cached.recommendation.trace
                if trace is not None:
                    trace = trace.model_copy(update={"request_id": request_id, "latency_ms": {}})
                result = cached.recommendation.model_copy(update={"request_id": request_id, "trace": trace})
                generated_at, expires_at = cached.generated_at, cached.expires_at
                self._held_users.pop(user_id, None)
                timeline = cached.timeline or build_proactive_timeline(rows, weather, calendar, hint, held=False)
            else:
                result = await self._generate_from_snapshot(request_id, snapshot, confirmed_obs, slm_client)
                if epoch != self._epoch:
                    self.cache.invalidate(routine_hash, user_id=user_id)
                    raise ContextChanged("Daily context was disconnected or invalidated")
                generated_at = self.clock()
                next_day = datetime.combine(day + timedelta(days=1), datetime.min.time(), ZoneInfo("Asia/Seoul"))
                expires_at = min(generated_at + timedelta(seconds=self.ttl_seconds), next_day)
                timeline = build_proactive_timeline(rows, weather, calendar, hint, held=(result.status == "held"))
                if result.status == "held":
                    self.cache.invalidate(routine_hash, user_id=user_id)
                    self._held_users[user_id] = (day, result.hold_reason or "안전 확인이 필요해 일일 추천을 보류해요.")
                    expires_at = None
                else:
                    self._held_users.pop(user_id, None)
                    self.cache.put(CachedDailyRecommendation(
                        user_id=user_id,
                        routine_hash=routine_hash, date=day, context_fingerprint=context_hash,
                        generated_at=generated_at, expires_at=expires_at, recommendation=result,
                        routine=rows, weather=weather, schedule_signal=hint, timeline=timeline,
                    ))
            slm_debug = None
            if include_debug:
                slm_debug = DailySLMDebug(
                    prior_solution_status=snapshot.prior_solution_status,
                    prior_solution_message=snapshot.prior_solution_message,
                    prior_solution_evidence_refs=list(snapshot.prior_solution_evidence_refs),
                    daily_slm_mode=(
                        result.trace.slm_mode if result.trace and result.trace.slm_mode
                        else ("hold" if result.status == "held" else "solution")
                    ),
                    daily_observations={k: v.model_dump(mode="json") for k, v in confirmed_obs.items()},
                    daily_product_evidence=list(snapshot.product_evidence),
                    rag_chunk_refs=list(result.trace.rag_chunk_refs) if result.trace else [],
                )
            return DailyRecommendationResponse(
                date=day, routine_hash=routine_hash, routine=rows, weather=weather,
                calendar=calendar, calendar_hint=hint, recommendation=result,
                timeline=timeline, cache_hit=cached is not None,
                generated_at=generated_at, expires_at=expires_at,
                slm_debug=slm_debug,
            )

    async def _generate_from_snapshot(
        self, request_id: str, snapshot: RoutineSnapshot,
        confirmed_obs: dict[str, ObservationSlot], slm_client,
    ) -> RuntimeTurnResponseV3:
        start = perf_counter()
        latency_ms: dict[str, float] = {}
        slm_mode = "hold" if snapshot.must_hold else "solution"
        hold_reason = (snapshot.hold_reason or "안전 확인이 필요해 일일 추천을 보류해요.") if snapshot.must_hold else None
        allowed_refs = [
            str(p["evidence_ref"])
            for p in snapshot.product_evidence
            if p.get("status") == "verified" and p.get("evidence_ref")
        ]
        slm_request = SLMRequest(
            mode=slm_mode,
            confirmed_observations=confirmed_obs,
            product_evidence=list(snapshot.product_evidence),
            rag_chunks=[],
            allowed_evidence_refs=allowed_refs,
            distractor_refs=[],
        )
        rag_chunk_refs: list[str] = []
        retriever = getattr(self.hub, "retriever", None)
        if slm_mode == "solution" and retriever is not None:
            rag_start = perf_counter()
            prepared = prepare_rag_input(slm_request, retriever, top_k=getattr(self.hub, "top_k", 5))
            latency_ms["rag_ms"] = round((perf_counter() - rag_start) * 1000.0, 3)
            if prepared.request is not None:
                slm_request = prepared.request
            rag_chunk_refs = [c.evidence_ref for c in prepared.retrieval.chunks]

        slm_start = perf_counter()
        raw_response = await slm_client.generate(slm_request)
        latency_ms["slm_ms"] = round((perf_counter() - slm_start) * 1000.0, 3)

        guard_start = perf_counter()
        guard_result = self.hub.guardrail.validate(slm_request, raw_response)
        latency_ms["guardrail_ms"] = round((perf_counter() - guard_start) * 1000.0, 3)
        final_response = guard_result.safe_response
        latency_ms["total_ms"] = round((perf_counter() - start) * 1000.0, 3)
        return RuntimeTurnResponseV3(
            request_id=request_id,
            status="held" if slm_mode == "hold" else "completed",
            message=final_response.content,
            questions=[],
            hold_reason=hold_reason,
            evidence_refs=list(final_response.cited_evidence_refs),
            requires_approval=True,
            saved=False,
            trace=TurnTrace(
                request_id=request_id,
                turn_index=1,
                nlu_skipped_fast_path=True,
                afa_decision=AFAStepDecision(
                    action="stop",
                    stop_reason="sufficient" if slm_mode == "solution" else "insufficient",
                    policy_source="myopic_voi",
                ),
                rag_chunk_refs=rag_chunk_refs,
                slm_mode=slm_mode,
                slm_fallback_used=final_response.fallback_used,
                guardrail_flags=list(guard_result.flags),
                latency_ms=latency_ms,
            ),
        )

    def get_mirror_latest(self, user_id: str = "default") -> MirrorDisplayResponse:
        """Read-only, privacy-safe projection for the output-only Smart Mirror UI."""
        now = self.clock()
        day = now.astimezone(ZoneInfo("Asia/Seoul")).date()
        held = self._held_users.get(user_id)
        if held is not None and held[0] == day:
            return MirrorDisplayResponse(
                user_id=user_id, date=day, status="held", hold_reason=held[1],
            )
        cached = self.cache.get_latest(user_id, day, now)
        if cached is None:
            return MirrorDisplayResponse(user_id=user_id, date=day, status="empty")
        return MirrorDisplayResponse(
            user_id=user_id,
            date=day,
            status="ready",
            weather=cached.weather,
            schedule_signal=cached.schedule_signal,
            routine=cached.routine,
            timeline=cached.timeline,
            briefing_message=cached.recommendation.message,
            evidence_refs=list(cached.recommendation.evidence_refs),
            generated_at=cached.generated_at,
            expires_at=cached.expires_at,
        )


def _format_step_names(rows: list[RoutineUse], schedules: set[str], *, max_chars: int = 55) -> str:
    names = [row.name for row in rows if row.schedule in schedules]
    if not names:
        return "등록된 루틴"
    if len(names) <= 3:
        joined = " · ".join(names)
        if len(joined) <= max_chars:
            return joined
    if len(names) > 1:
        suffix = f" 외 {len(names) - 1}개"
        head = names[0]
        limit = max_chars - len(suffix)
        if len(head) > limit:
            head = head[: max(1, limit - 1)].rstrip() + "…"
        return head + suffix
    return names[0][: max_chars - 1].rstrip() + "…"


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
