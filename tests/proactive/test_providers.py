import asyncio
import base64
from datetime import date, datetime, timezone
import hashlib
import json
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from beauty_agent.proactive.calendar import (
    GoogleCalendarOAuthProvider, SCOPE, earliest_matching_outdoor_start, extract_activity_hints,
)
from beauty_agent.proactive.contracts import CalendarEventSummary
from beauty_agent.proactive.weather import OpenMeteoWeatherProvider

DAY = date(2026, 12, 1)


@pytest.mark.parametrize("failure", [None, "timeout", "http", "missing", "date", "units", "nan"])
def test_weather_unknown_on_unusable_response(failure):
    def handler(request):
        assert request.url.params["latitude"] == "37.5665"
        assert request.url.params["timezone"] == "Asia/Seoul"
        if failure == "timeout":
            raise httpx.ReadTimeout("unavailable")
        data = {
            "utc_offset_seconds": 32400, "current": {
                "time": "2026-12-01T07:00", "temperature_2m": 15, "relative_humidity_2m": 40,
            },
            "current_units": {"temperature_2m": "°C", "relative_humidity_2m": "%"},
            "daily_units": {"precipitation_probability_max": "%"},
            "daily": {"time": [DAY.isoformat()], "uv_index_max": [8], "precipitation_probability_max": [20]},
        }
        if failure == "missing":
            data["daily"]["uv_index_max"] = []
        if failure == "date":
            data["daily"]["time"] = ["2026-12-02"]
        if failure == "units":
            data["current_units"]["temperature_2m"] = "°F"
        if failure == "nan":
            data["daily"]["uv_index_max"] = [None]
        return httpx.Response(503 if failure == "http" else 200, json=data)
    result = asyncio.run(OpenMeteoWeatherProvider(transport=httpx.MockTransport(handler)).snapshot(37.5665, 126.978, DAY))
    assert result.status == ("unknown" if failure else "known")
    if failure:
        assert result.uv_index_max is result.temperature_c is None
    else:
        assert result.uv_index_max == 8 and result.humidity_pct == 40
        assert result.observed_at.isoformat() == "2026-12-01T07:00:00+09:00"


def events():
    return [
        CalendarEventSummary(title="15:00 ○○피부과 예약", start="2026-12-01T15:00:00+09:00", end="2026-12-01T16:00:00+09:00"),
        CalendarEventSummary(title="14:00 한강 러닝", start="2026-12-01T14:00:00+09:00", end="2026-12-01T15:00:00+09:00"),
    ]


def test_activity_hints_are_enum_only_and_do_not_infer_medical_context():
    hint = extract_activity_hints(events())
    assert hint.activity_hint == "exercise" and hint.outdoor_window == "afternoon"
    assert hint.source == "calendar_hint"
    assert extract_activity_hints(events()[:1]).status == "unknown"
    tennis_event = CalendarEventSummary(
        title="14:00 테니스", start="2026-12-01T14:00:00+09:00", end="2026-12-01T15:30:00+09:00",
    )
    tennis_hint = extract_activity_hints([tennis_event])
    assert tennis_hint.activity_hint == "exercise" and tennis_hint.outdoor_window == "afternoon"
    assert "테니스" not in tennis_hint.model_dump_json()
    data = hint.model_dump_json()
    assert all(event.title not in data for event in events())
    assert "14:00" not in data and "15:00" not in data and "피부과" not in data


def test_oauth_pkce_cookie_binding_replay_refresh_and_disconnect(tmp_path):
    calls = []
    def handler(request):
        calls.append(request)
        if str(request.url).endswith("/token"):
            return httpx.Response(200, json={
                "access_token": "synthetic-access", "refresh_token": "synthetic-refresh",
                "expires_in": 3600, "scope": SCOPE,
            })
        if str(request.url).endswith("/revoke"):
            return httpx.Response(200)
        return httpx.Response(200, json={"items": [
            {"summary": event.title, "start": {"dateTime": event.start.isoformat()},
             "end": {"dateTime": event.end.isoformat()}} for event in events()
        ]})
    now = [datetime(2026, 12, 1, tzinfo=timezone.utc).timestamp()]
    provider = GoogleCalendarOAuthProvider(
        client_id="synthetic-client", client_secret="synthetic-secret",
        redirect_uri="http://127.0.0.1:4188/preview/auth/google/callback",
        token_path=tmp_path / "outputs/token.json", transport=httpx.MockTransport(handler), clock=lambda: now[0],
    )
    url, nonce = provider.login()
    params = parse_qs(urlsplit(url).query)
    assert params["scope"] == [SCOPE] and params["code_challenge_method"] == ["S256"]
    with pytest.raises(ValueError):
        asyncio.run(provider.callback("code", "wrong-state", nonce))
    with pytest.raises(ValueError):
        asyncio.run(provider.callback("code", params["state"][0], "wrong-browser"))
    assert not calls and not provider.token_path.exists()
    url, nonce = provider.login()
    params = parse_qs(urlsplit(url).query)
    asyncio.run(provider.callback("synthetic-code", params["state"][0], nonce))
    body = parse_qs(calls[0].content.decode())
    challenge = base64.urlsafe_b64encode(hashlib.sha256(body["code_verifier"][0].encode()).digest()).rstrip(b"=").decode()
    assert params["code_challenge"] == [challenge]
    with pytest.raises(ValueError):
        asyncio.run(provider.callback("synthetic-code", params["state"][0], nonce))
    assert provider.status() == {"connected": True, "configured": True}
    snapshot = asyncio.run(provider.snapshot(DAY))
    assert snapshot.status == "known" and snapshot.events == events()
    now[0] += 3601
    assert asyncio.run(provider.snapshot(DAY)).status == "known"
    assert any("refresh_token" in str(call.content) for call in calls)
    asyncio.run(provider.disconnect())
    assert not provider.token_path.exists() and not provider.status()["connected"]
    assert asyncio.run(provider.snapshot(DAY)).status == "unknown"


def test_expired_oauth_state_is_rejected_without_network(tmp_path):
    provider = GoogleCalendarOAuthProvider(
        client_id="test", client_secret="test", redirect_uri="http://127.0.0.1/callback",
        token_path=tmp_path / "token.json", clock=lambda: 1,
    )
    url, nonce = provider.login()
    provider.clock = lambda: 1000
    with pytest.raises(ValueError):
        asyncio.run(provider.callback("code", parse_qs(urlsplit(url).query)["state"][0], nonce))


@pytest.mark.parametrize("payload", [[], {"items": [None]}, {"items": "broken"}, {"nextPageToken": "more"}])
def test_malformed_or_incomplete_calendar_is_unknown(tmp_path, payload):
    provider = GoogleCalendarOAuthProvider(
        client_id="test", client_secret="test", redirect_uri="http://127.0.0.1/callback",
        token_path=tmp_path / "token.json", clock=lambda: 1,
        transport=httpx.MockTransport(lambda request: httpx.Response(200, json=payload)),
    )
    provider._save({"access_token": "synthetic", "expires_at": 10000})
    result = asyncio.run(provider.snapshot(DAY))
    assert result.status == "unknown" and result.events == []


def test_sqlite_token_store_isolates_users(tmp_path):
    from beauty_agent.proactive.token_store import SQLiteTokenStore

    store = SQLiteTokenStore(tmp_path / "tokens.sqlite3")
    provider = GoogleCalendarOAuthProvider(
        client_id="c", client_secret="s", redirect_uri="http://127.0.0.1/cb",
        token_store=store, clock=lambda: 1,
    )
    store.put("user-a", {"access_token": "tok-a", "expires_at": 10000})
    assert provider.status("user-a")["connected"] is True
    assert provider.status("user-b")["connected"] is False
    asyncio.run(provider.disconnect("user-a"))
    assert provider.status("user-a")["connected"] is False


def test_weather_computes_day_over_day_deltas_and_change_badges():
    def handler(request):
        assert request.url.params["start_date"] == "2026-11-30"
        assert request.url.params["end_date"] == "2026-12-01"
        data = {
            "utc_offset_seconds": 32400,
            "current": {"time": "2026-12-01T07:00", "temperature_2m": 8.0, "relative_humidity_2m": 32.0},
            "current_units": {"temperature_2m": "°C", "relative_humidity_2m": "%"},
            "daily_units": {"precipitation_probability_max": "%"},
            "daily": {
                "time": ["2026-11-30", "2026-12-01"],
                "uv_index_max": [3.0, 6.5],
                "precipitation_probability_max": [10, 70],
                "temperature_2m_max": [18.0, 11.0],
                "relative_humidity_2m_mean": [65.0, 42.0],
            },
        }
        return httpx.Response(200, json=data)

    result = asyncio.run(OpenMeteoWeatherProvider(transport=httpx.MockTransport(handler)).snapshot(37.5665, 126.978, DAY))
    assert result.status == "known"
    assert result.temp_delta_c == -7.0
    assert result.humidity_delta_pct == -23.0
    assert result.uv_delta == 3.5
    assert result.change_badges == ["습도 급감", "UV 급상승", "기온 급변", "강수 주의"]


def test_earliest_matching_outdoor_start_ignores_medical_events():
    start = earliest_matching_outdoor_start(events())
    assert start is not None
    assert start.isoformat() == "2026-12-01T14:00:00+09:00"
    assert earliest_matching_outdoor_start(events()[:1]) is None
