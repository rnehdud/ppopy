import asyncio
from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
import json

import pytest

from tools.control_plane_preview import create_app
from tools.control_plane_review import ReviewHub
from beauty_agent.control_plane import ControlPlaneV3
from beauty_agent.proactive.cache import SQLiteDailyCache
from beauty_agent.proactive.calendar import StaticCalendarProvider
from beauty_agent.proactive.contracts import WeatherSnapshot
from beauty_agent.proactive.service import ContextChanged, ProactiveDailyService, fingerprint
from beauty_agent.proactive.weather import StaticWeatherProvider
from beauty_agent.v3_contracts import RuntimeTurnRequestV3, SLMResponse
from fastapi.testclient import TestClient

from test_providers import events

NOW = datetime(2026, 12, 1, 0, 0, tzinfo=timezone.utc)


class Generator:
    def __init__(self):
        self.requests = []
        self.unsafe = False

    async def generate(self, request):
        self.requests.append(request.model_dump(mode="json"))
        return SLMResponse(mode=request.mode, content=(
            "제품을 바르세요" if self.unsafe else
            "확인된 정보 범위에서 참고해 주세요." if request.mode == "solution" else "확인 후 안내할 수 있어요."
        ))


def completed(hub, request_id="daily-test", *, habit_answers=None):
    response = asyncio.run(hub.handle_turn(RuntimeTurnRequestV3(request_id=request_id)))
    while response.status == "awaiting_user":
        q = response.questions[0]
        choice_ids = {c.id for c in q.choices}
        slot = q.id.split("|")[-1]
        if habit_answers and slot in habit_answers and habit_answers[slot] in choice_ids:
            value = habit_answers[slot]
        elif slot == "context.product_discomfort" or q.id == "safety":
            value = "ordinary" if "ordinary" in choice_ids else "unknown"
        elif q.id == "preview.skin_state":
            value = "none" if "none" in choice_ids else "unknown"
        else:
            value = "unknown" if "unknown" in choice_ids else q.choices[0].id
        response = asyncio.run(hub.handle_turn(RuntimeTurnRequestV3(
            request_id=request_id,
            choice_selection={"question_id": q.id, "turn_index": q.turn_index, "choice_id": value},
        )))
    return response


def setup(tmp_path, generator=None, daily_generator=None, *, solution=False):
    generator = generator if generator is not None else Generator()
    hub = ReviewHub(ControlPlaneV3(slm_client=generator, daily_slm_client=daily_generator))
    response = completed(hub, habit_answers={
        "method.friction": "strong", "method.drying": "rubbing_strongly",
    } if solution else None)
    if solution:
        assert response.status == "completed"
    generator.requests.clear()
    weather = StaticWeatherProvider(WeatherSnapshot(
        observed_at=NOW, status="known", source="synthetic_weather", temperature_c=20,
        humidity_pct=30, uv_index_max=9, precipitation_probability=10,
    ))
    calendar = StaticCalendarProvider(events())
    cache = SQLiteDailyCache(tmp_path / "daily.sqlite3")
    now = [NOW]
    service = ProactiveDailyService(hub, weather, calendar, cache, clock=lambda: now[0], ttl_seconds=60)
    return service, generator, now


class WeatherFreeGenerator(Generator):
    """PR #48's weather exclusion, without importing its separate integration."""
    def __init__(self):
        super().__init__()
        self.call_count = 0

    async def generate(self, request):
        if any(key.startswith("weather.") for key in request.confirmed_observations):
            raise ValueError("Weather fields are excluded from this context pipeline")
        self.call_count += 1
        return await super().generate(request)


def test_prior_solution_and_separate_daily_client_are_read_only(tmp_path):
    from beauty_agent.rag.query_builder import build_query
    from beauty_agent.v3_contracts import SLMRequest

    consultation, daily = WeatherFreeGenerator(), Generator()
    service, _, _ = setup(tmp_path, consultation, daily, solution=True)
    source = service.hub._sessions["daily-test"]
    before = deepcopy((source.doc, source.last_afa_result, source.last_solution_message,
                       source.last_solution_status, source.last_solution_evidence_refs))
    assert source.last_solution_message and source.last_solution_status == "completed"
    assert consultation.call_count == 1
    snapshot = service.hub.prepare_daily_session("daily-test")
    snapshot.last_solution_evidence_refs.append("detached-copy")
    assert "detached-copy" not in source.last_solution_evidence_refs

    result = asyncio.run(service.recommend("daily-test", 0, 0))
    assert result.recommendation.status == "completed"
    assert consultation.call_count == 1 and len(daily.requests) == 1
    request = SLMRequest.model_validate(daily.requests[0])
    slot = request.confirmed_observations["routine.prior_solution_guidance"]
    assert slot.state == "known" and slot.value == before[2]
    assert slot.source == "automated_extraction" and slot.confirmed_by_user is False
    assert "weather.uv_index_max" in request.confirmed_observations
    assert slot.value not in build_query(request.confirmed_observations, request.product_evidence)
    assert (source.doc, source.last_afa_result, source.last_solution_message,
            source.last_solution_status, source.last_solution_evidence_refs) == before


@pytest.mark.parametrize("state,confirmed", [("known", False), ("known", True), ("unknown", False)])
def test_prior_model_guidance_never_enters_retrieval_even_if_mislabelled(state, confirmed):
    from beauty_agent.contracts import ObservationSlot
    from beauty_agent.rag.query_builder import build_query

    guidance = ObservationSlot(variable_id="routine.prior_solution_guidance", state=state,
        value="고유한 이전 모델 안내 문구" if state == "known" else None,
        source="user_report" if confirmed else "automated_extraction", confirmed_by_user=confirmed)
    for key in ("routine.prior_solution_guidance", "row~morning|routine.prior_solution_guidance:copy"):
        assert build_query({key: guidance}, []) == ""


@pytest.mark.parametrize("field,value", [
    ("last_solution_message", "새로 생성된 기준 루틴 안내예요."),
    ("last_solution_status", "held"),
])
def test_changed_prior_solution_invalidates_daily_cache(tmp_path, field, value):
    service, generator, _ = setup(tmp_path, solution=True)
    source = service.hub._sessions["daily-test"]
    original_doc = deepcopy(source.doc)
    assert not asyncio.run(service.recommend("daily-test", 0, 0)).cache_hit
    old_fingerprint = service.cache._connection.execute("SELECT fingerprint FROM daily_recommendation").fetchone()[0]
    assert asyncio.run(service.recommend("daily-test", 0, 0)).cache_hit
    setattr(source, field, value)
    result = asyncio.run(service.recommend("daily-test", 0, 0))
    assert not result.cache_hit and len(generator.requests) == 2
    assert service.cache._connection.execute("SELECT fingerprint FROM daily_recommendation").fetchone()[0] != old_fingerprint
    assert source.doc == original_doc
    observations = generator.requests[-1]["confirmed_observations"]
    if field == "last_solution_status":
        assert "routine.prior_solution_guidance" not in observations
    else:
        assert observations["routine.prior_solution_guidance"]["value"] == value


@pytest.mark.parametrize("stage", ["weather", "generation"])
def test_prior_solution_change_during_daily_request_rejects_stale_result(tmp_path, stage):
    service, generator, _ = setup(tmp_path, solution=True)
    asyncio.run(service.recommend("daily-test", 0, 0))
    source = service.hub._sessions["daily-test"]
    if stage == "weather":
        snapshot = service.weather.snapshot
        async def change(*args):
            source.last_solution_message = "새 기준 루틴"
            return await snapshot(*args)
        service.weather.snapshot = change
    else:
        generate = service.hub.slm_client.generate
        async def change(request):
            source.last_solution_message = "새 기준 루틴"
            return await generate(request)
        service.hub.slm_client.generate = change
    with pytest.raises(ContextChanged):
        asyncio.run(service.recommend("daily-test", 0, 0, force_refresh=stage == "generation"))
    assert service.cache._connection.execute("SELECT COUNT(*) FROM daily_recommendation").fetchone()[0] == 0


def test_prior_solution_uses_guarded_output_instead_of_rejected_model_text(tmp_path):
    class UnsafeConsultation(Generator):
        async def generate(self, request):
            self.requests.append(request.model_dump(mode="json"))
            return SLMResponse(mode=request.mode, content="치료됩니다")

    daily = Generator()
    service, _, _ = setup(tmp_path, UnsafeConsultation(), daily, solution=True)
    source = service.hub._sessions["daily-test"]
    assert source.last_solution_message != "치료됩니다"
    guarded = source.last_solution_message
    assert guarded and source.last_solution_status == "completed"
    asyncio.run(service.recommend("daily-test", 0, 0))
    assert daily.requests[0]["confirmed_observations"]["routine.prior_solution_guidance"]["value"] == guarded
    assert source.last_solution_message == guarded


def test_daily_backend_change_does_not_reuse_consultation_backend_cache(tmp_path):
    class OtherDailyGenerator(Generator):
        pass

    service, original, _ = setup(tmp_path, solution=True)
    asyncio.run(service.recommend("daily-test", 0, 0))
    assert asyncio.run(service.recommend("daily-test", 0, 0)).cache_hit
    daily = OtherDailyGenerator()
    service.hub.hub.daily_slm_client = daily
    result = asyncio.run(service.recommend("daily-test", 0, 0))
    assert not result.cache_hit and len(daily.requests) == 1
    assert len(original.requests) == 1


def test_daily_cache_privacy_ttl_refresh_and_routine_immutability(tmp_path):
    service, generator, now = setup(tmp_path)
    original = deepcopy(service.hub._sessions["daily-test"].doc)
    first = asyncio.run(service.recommend("daily-test", 37.5665, 126.978))
    assert first.recommendation.status == "completed" and not first.cache_hit
    assert first.recommendation.trace.slm_mode == "solution"
    assert first.recommendation.trace.guardrail_flags == []
    assert first.calendar.events == events()
    assert first.ephemeral_cache and not first.persisted_to_routine and not first.saved
    request = generator.requests[0]
    obs = request["confirmed_observations"]
    assert obs["weather.uv_index_max"]["value"] == 9
    assert obs["schedule.activity_hint"]["value"] == "exercise"
    assert obs["schedule.activity_hint"]["confirmed_by_user"] is False
    assert obs["routine.current_use_sequence"]["value"] == [row.model_dump() for row in first.routine]
    serialized = json.dumps(request, ensure_ascii=False)
    cache_bytes = (tmp_path / "daily.sqlite3").read_bytes()
    for forbidden in ("15:00 ○○피부과 예약", "14:00 한강 러닝", "피부과", "14:00", "15:00", "synthetic-refresh"):
        assert forbidden not in serialized
        assert forbidden.encode() not in cache_bytes
    second = asyncio.run(service.recommend("daily-test", 37.5665, 126.978))
    assert second.cache_hit and len(generator.requests) == 1
    assert second.recommendation.trace.latency_ms == {}
    assert second.recommendation.trace.request_id == "daily-test"
    assert second.recommendation.trace.slm_fallback_used == first.recommendation.trace.slm_fallback_used
    now[0] += timedelta(seconds=61)
    assert not asyncio.run(service.recommend("daily-test", 37.5665, 126.978)).cache_hit
    assert len(generator.requests) == 2
    assert not asyncio.run(service.recommend("daily-test", 37.5665, 126.978, force_refresh=True)).cache_hit
    assert service.hub._sessions["daily-test"].doc == original


@pytest.mark.parametrize("hold_type", ["SAFETY_HOLD", "STOP_HOLD", "GLOBAL_SAFETY_STOP", "mode_hold"])
def test_safety_hold_bypasses_and_invalidates_existing_cache(tmp_path, hold_type):
    service, generator, now = setup(tmp_path)
    first = asyncio.run(service.recommend("daily-test", 37.5665, 126.978))
    source = service.hub._sessions["daily-test"]
    if hold_type == "GLOBAL_SAFETY_STOP":
        source.last_afa_result["stop_trigger"] = hold_type
    elif hold_type == "mode_hold":
        source.doc["context"]["discomfort"] = "current"
    else:
        source.last_afa_result["judgment"] = {"status": hold_type}
    result = asyncio.run(service.recommend("daily-test", 37.5665, 126.978))
    assert result.recommendation.status == "held" and not result.cache_hit and result.expires_at is None
    assert generator.requests[-1]["mode"] == "hold" and not generator.requests[-1]["rag_chunks"]
    count = service.cache._connection.execute("SELECT COUNT(*) FROM daily_recommendation").fetchone()[0]
    assert count == 0


def test_sqlite_key_expiration_invalidation_and_type_boundary(tmp_path):
    service, _, now = setup(tmp_path)
    first = asyncio.run(service.recommend("daily-test", 0, 0))
    row = service.cache._connection.execute("SELECT fingerprint FROM daily_recommendation").fetchone()[0]
    assert service.cache.get(first.routine_hash, first.date, "wrong", now[0]) is None
    assert service.cache.get(first.routine_hash, date(2026, 12, 2), row, now[0]) is None
    assert service.cache.get(first.routine_hash, first.date, row, now[0]) is not None
    assert service.cache.get(first.routine_hash, first.date, row, first.expires_at) is None
    asyncio.run(service.recommend("daily-test", 0, 0))
    service.cache.invalidate(first.routine_hash)
    assert service.cache.get(first.routine_hash, first.date, row, now[0]) is None


def test_guardrail_blocks_invalid_daily_output(tmp_path):
    service, generator, _ = setup(tmp_path)
    service.hub._sessions["daily-test"].last_afa_result["judgment"] = {"status": "SAFETY_HOLD"}
    generator.unsafe = True
    result = asyncio.run(service.recommend("daily-test", 0, 0))
    assert result.recommendation.status == "held"
    assert result.recommendation.trace.slm_fallback_used
    assert "hold_recommendation" in result.recommendation.trace.guardrail_flags
    assert result.recommendation.message != "제품을 바르세요"


def test_disconnect_invalidates_inflight_generation(tmp_path):
    service, generator, _ = setup(tmp_path)
    async def generate(request):
        await service.disconnect()
        return SLMResponse(mode=request.mode, content="확인이 필요해요.")
    service.hub.slm_client.generate = generate
    with pytest.raises(ContextChanged):
        asyncio.run(service.recommend("daily-test", 0, 0))
    assert service.cache._connection.execute("SELECT COUNT(*) FROM daily_recommendation").fetchone()[0] == 0


def test_changed_safety_context_during_weather_fetch_cannot_reuse_cache(tmp_path):
    service, generator, _ = setup(tmp_path)
    asyncio.run(service.recommend("daily-test", 0, 0))
    original_snapshot = service.weather.snapshot
    async def changed_weather(*args):
        service.hub._sessions["daily-test"].last_afa_result["judgment"] = {"status": "SAFETY_HOLD"}
        return await original_snapshot(*args)
    service.weather.snapshot = changed_weather
    with pytest.raises(ContextChanged):
        asyncio.run(service.recommend("daily-test", 0, 0))
    assert len(generator.requests) == 1
    assert service.cache._connection.execute("SELECT COUNT(*) FROM daily_recommendation").fetchone()[0] == 0


def test_cache_expiring_during_weather_fetch_is_not_reused(tmp_path):
    service, generator, now = setup(tmp_path)
    asyncio.run(service.recommend("daily-test", 0, 0))
    snapshot = service.weather.snapshot
    async def delayed_weather(*args):
        now[0] += timedelta(seconds=61)
        return await snapshot(*args)
    service.weather.snapshot = delayed_weather
    result = asyncio.run(service.recommend("daily-test", 0, 0))
    assert not result.cache_hit and len(generator.requests) == 2


@pytest.mark.parametrize("stage", ["weather", "generation"])
def test_request_crossing_seoul_midnight_does_not_return_yesterday_context(tmp_path, stage):
    service, generator, now = setup(tmp_path)
    now[0] = NOW.replace(hour=14, minute=59, second=59)
    if stage == "weather":
        snapshot = service.weather.snapshot
        async def cross_day(*args):
            now[0] += timedelta(seconds=2)
            return await snapshot(*args)
        service.weather.snapshot = cross_day
    else:
        generate = service.hub.slm_client.generate
        async def cross_day(request):
            now[0] += timedelta(seconds=2)
            return await generate(request)
        service.hub.slm_client.generate = cross_day
    with pytest.raises(ContextChanged):
        asyncio.run(service.recommend("daily-test", 0, 0))
    assert service.cache._connection.execute("SELECT COUNT(*) FROM daily_recommendation").fetchone()[0] == 0


def test_additive_daily_http_widgets_cache_and_disconnect(tmp_path):
    service, generator, _ = setup(tmp_path)
    client = TestClient(create_app(service.hub.hub, daily_service=service))
    status = client.get("/preview/auth/google/status")
    assert status.json() == {"configured": False, "connected": False}
    assert client.get("/preview/auth/google/login", follow_redirects=False).status_code == 503
    first = client.post("/preview/daily/recommendation", json={"request_id": "daily-test"})
    assert first.status_code == 200, first.text
    assert first.headers["cache-control"] == "no-store"
    second = client.post("/preview/daily/recommendation", json={})
    assert second.json()["cache_hit"]
    assert client.post("/preview/daily/recommendation", json={"request_id": "absent"}).status_code == 409
    assert client.post("/preview/daily/recommendation", json={"latitude": 91}).status_code == 422
    assert client.post("/preview/auth/google/disconnect", headers={"origin":"https://other.example"}).status_code == 403
    assert client.post("/preview/auth/google/disconnect").json()["connected"] is False
    assert client.delete("/preview/daily/cache").json()["invalidated"] is True


def test_proactive_timeline_and_weather_deltas_respect_privacy_and_hold(tmp_path):
    service, generator, _ = setup(tmp_path)
    service.weather = StaticWeatherProvider(WeatherSnapshot(
        observed_at=NOW, status="known", temperature_c=10, humidity_pct=30,
        uv_index_max=7, precipitation_probability=20,
        temp_delta_c=-6.5, humidity_delta_pct=-18.0, uv_delta=2.5,
        change_badges=["습도 급감", "UV 급상승"],
    ))
    result = asyncio.run(service.recommend("daily-test", 37.5665, 126.978))
    assert [moment.slot for moment in result.timeline] == ["morning", "pre_event", "evening"]
    assert result.timeline[1].time_label == "활동 30분 전 · 13:30"
    timeline_json = json.dumps([m.model_dump() for m in result.timeline], ensure_ascii=False)
    assert "한강 러닝" not in timeline_json and "피부과" not in timeline_json
    obs = generator.requests[0]["confirmed_observations"]
    assert obs["weather.change_badges"]["value"] == ["습도 급감", "UV 급상승"]
    assert obs["weather.delta_vs_yesterday"]["value"]["humidity_delta_pct"] == -18.0

    # Without outdoor events, pre_event slot is omitted.
    service.calendar = StaticCalendarProvider([])
    no_event = asyncio.run(service.recommend("daily-test", 37.5665, 126.978, force_refresh=True))
    assert [moment.slot for moment in no_event.timeline] == ["morning", "evening"]

    # Safety HOLD suppresses all proactive timeline moments.
    service.hub._sessions["daily-test"].doc["context"]["discomfort"] = "current"
    held = asyncio.run(service.recommend("daily-test", 37.5665, 126.978))
    assert held.recommendation.status == "held" and held.timeline == []


def test_standalone_snapshot_and_mirror_latest_isolate_users(tmp_path):
    from beauty_agent.proactive.contracts import RoutineSnapshot, RoutineUse

    service, generator, _ = setup(tmp_path)
    assert service.get_mirror_latest("user-a").status == "empty"

    snap_a = RoutineSnapshot(
        user_id="user-a",
        routine=[RoutineUse(product_id="P1", version="v1", name="합성 로션", schedule="both", order=1)],
        confirmed_observations={"context.goal": {"state": "known", "value": "review", "confirmed_by_user": True}},
        prior_solution_status="completed",
        prior_solution_message="기존 보습 루틴을 유지해 주세요.",
    )
    res_a = asyncio.run(service.recommend_for_snapshot(snap_a, 37.5665, 126.978, include_debug=False))
    assert res_a.recommendation.status == "completed" and res_a.slm_debug is None
    mirror_a = service.get_mirror_latest("user-a")
    assert mirror_a.status == "ready" and mirror_a.output_only is True
    assert mirror_a.schedule_signal.activity_hint == "exercise"
    assert "한강 러닝" not in mirror_a.model_dump_json() and "피부과" not in mirror_a.model_dump_json()
    assert service.get_mirror_latest("user-b").status == "empty"

    snap_hold = RoutineSnapshot(
        user_id="user-a",
        routine=snap_a.routine,
        must_hold=True,
        hold_reason="따가움이 지속되어 보류합니다.",
    )
    held_a = asyncio.run(service.recommend_for_snapshot(snap_hold, 37.5665, 126.978))
    assert held_a.recommendation.status == "held"
    mirror_held = service.get_mirror_latest("user-a")
    assert mirror_held.status == "held" and mirror_held.timeline == [] and mirror_held.briefing_message == ""
