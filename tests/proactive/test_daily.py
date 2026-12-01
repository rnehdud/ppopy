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


def completed(hub, request_id="daily-test"):
    response = asyncio.run(hub.handle_turn(RuntimeTurnRequestV3(request_id=request_id)))
    while response.status == "awaiting_user":
        q = response.questions[0]
        choice_ids = {c.id for c in q.choices}
        slot = q.id.split("|")[-1]
        if slot == "context.product_discomfort" or q.id == "safety":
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


def setup(tmp_path):
    generator = Generator()
    hub = ReviewHub(ControlPlaneV3(slm_client=generator))
    completed(hub)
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
