"""Weather is optional context, never a personal observation or safety override."""
import asyncio
from datetime import datetime, timezone
import json

import httpx
import pytest
from pydantic import ValidationError
from beauty_agent.weather import KMAWeatherProvider, POLICY, project_weather
from beauty_agent.v3_contracts import RuntimeTurnRequestV3, SLMRequest
from beauty_agent.slm.prompt_builder import build_messages
from beauty_agent.slm.openai_compat_client import OpenAICompatSLMClient
from beauty_agent.control_plane import ControlPlaneV3
from test_control_plane_v3 import _drive_demo_to_stop

NOW = datetime(2026, 12, 1, 1, tzinfo=timezone.utc).timestamp()  # 10:00 KST

def payload(**kw):
    return {'region': 'seoul', 'temperature': 0, 'humidity': 42,
            'observedAt': (NOW - 3600) * 1000,
            'uv': [{'time': (NOW - 3600) * 1000, 'index': 0},
                   {'time': (NOW + 7200) * 1000, 'index': 4}], **kw}

def project(raw):
    return project_weather(raw, 'seoul', fetched_at=NOW, now=NOW)


def test_zero_and_forecast_times_remain_explicit():
    w = project(payload())
    assert w.temperature_c == 0 and w.humidity_percent == 42
    assert w.observation_status == 'available'
    assert [s.index for s in w.uv_forecast] == [0, 4]
    assert w.uv_forecast[0].valid_until == '2026-12-01T03:00:00Z'
    assert w.region_basis == 'app_location_region_not_personal_exposure'


@pytest.mark.parametrize('raw,status', [
    (payload(observedAt=(NOW-7201)*1000), 'stale'),
    (payload(observedAt=(NOW+1)*1000), 'invalid'),
    (payload(observedAt=None), 'missing'),
    (payload(temperature=True, humidity=''), 'missing'),
    (payload(temperature=float('nan'), humidity=101), 'missing'),
    (payload(region='busan'), 'unavailable'), (None, 'unavailable'),
])
def test_bad_observations_are_not_sent_as_current(raw, status):
    w = project(raw)
    assert w.temperature_c is None and w.humidity_percent is None
    assert w.observed_at is None and w.observation_status == status


def test_partial_values_and_invalid_uv_are_independent():
    w = project(payload(humidity=None, uv=[None, {'time': (NOW-10800)*1000, 'index': 2},
           {'time': (NOW+86400)*1000, 'index': 2}, {'time': NOW*1000, 'index': 2},
           {'time': (NOW-3600)*1000, 'index': True}]))
    assert w.temperature_c == 0 and w.observation_status == 'partial'
    assert w.uv_status == 'missing' and not w.uv_forecast


def test_provider_cache_rechecks_freshness_and_keeps_regions_separate():
    calls, clock = [], [NOW]
    def handler(req):
        calls.append(req)
        assert not req.headers.get('authorization') and not req.headers.get('cookie')
        region = req.url.path.split('/')[-1]
        return httpx.Response(200, json=payload(region=region, observedAt=(NOW-7100)*1000))
    p = KMAWeatherProvider(transport=httpx.MockTransport(handler), clock=lambda: clock[0])
    assert asyncio.run(p.get_context('seoul')).observation_status == 'available'
    clock[0] += 101
    assert asyncio.run(p.get_context('seoul')).observation_status == 'stale'
    asyncio.run(p.get_context('busan'))
    assert len(calls) == 2


@pytest.mark.parametrize('response', [httpx.Response(503), httpx.Response(302, headers={'Location':'https://elsewhere.test'}),
    httpx.Response(200, content=b'{'), httpx.Response(200, content=b'x'*(POLICY['max_response_bytes']+1))])
def test_proxy_failure_is_unknown_and_not_retried(response):
    calls = []
    def handler(req):
        calls.append(req)
        return response
    p = KMAWeatherProvider(transport=httpx.MockTransport(handler), clock=lambda: NOW)
    for _ in range(2):
        w = asyncio.run(p.get_context('seoul'))
        assert w.observation_status == 'unavailable' and not w.uv_forecast
    assert len(calls) == 1


def test_network_timeout_does_not_block_generation():
    def handler(req):
        raise httpx.ReadTimeout('timeout')
    p = KMAWeatherProvider(transport=httpx.MockTransport(handler), clock=lambda: NOW)
    assert asyncio.run(p.get_context('seoul')).uv_status == 'unavailable'


def test_only_solution_accepts_weather_and_old_wire_is_unchanged():
    w = project(payload())
    for mode in ('hold', 'nlu'):
        with pytest.raises(ValidationError):
            SLMRequest(mode=mode, weather_context=w)
    assert 'weather_context' not in json.loads(build_messages(SLMRequest(mode='solution'))[1]['content'])
    with pytest.raises(ValidationError):
        RuntimeTurnRequestV3(request_id='bad', weather_region='../seoul')


@pytest.mark.parametrize("weather_status", [200, 503])
def test_end_to_end_weather_reaches_actual_slm_wire_after_questions_only(weather_status):
    weather_calls, slm_calls = [], []
    def weather_handler(req):
        weather_calls.append(req)
        return httpx.Response(weather_status, json=payload())
    def slm_handler(req):
        body = json.loads(req.content)
        slm_calls.append(json.loads(body['messages'][1]['content']))
        assert '실외 상대습도' in body['messages'][0]['content']
        return httpx.Response(200, json={'choices':[{'message':{'content':'확인된 루틴을 참고해 안내해요.'}}]})
    hub = ControlPlaneV3(weather_provider=KMAWeatherProvider(transport=httpx.MockTransport(weather_handler), clock=lambda: NOW),
        slm_client=OpenAICompatSLMClient('http://model.test', 'mock', transport=httpx.MockTransport(slm_handler)))
    hub.handle_turn_sync(RuntimeTurnRequestV3(request_id='weather', weather_region='seoul'))
    assert not weather_calls and not slm_calls
    _, final = _drive_demo_to_stop(hub, 'weather')
    assert final.status == 'completed' and len(weather_calls) == len(slm_calls) == 1
    wire = slm_calls[0]
    if weather_status == 200:
        assert wire['weather_context']['humidity_percent'] == 42
        assert wire['weather_context']['uv_forecast'][1]['index'] == 4
    else:
        assert wire['weather_context']['humidity_percent'] is None
        assert wire['weather_context']['observation_status'] == 'unavailable'
    assert not ({'weather', 'temperature_c'} & wire['confirmed_observations'].keys())
    assert not ({'kb_judgments','recommendation_plan'} & wire.keys())


def test_safety_hold_never_fetches_weather():
    class NoWeather:
        async def get_context(self, region):
            pytest.fail('weather must not run on a hold')
    hub = ControlPlaneV3(weather_provider=NoWeather())
    hub._determine_stop_mode = lambda result, *, proactive_maintain=False: ('hold', 'synthetic safety hold')
    hub.handle_turn_sync(RuntimeTurnRequestV3(request_id='hold-weather', weather_region='seoul'))
    _, response = _drive_demo_to_stop(hub, 'hold-weather')
    assert response.status == 'held'


@pytest.mark.parametrize('daily_mode', [False, True])
def test_weather_coexists_with_projected_user_context_and_daily_mode(daily_mode):
    request = SLMRequest(mode='solution', weather_context=project(payload()),
        user_context={'context_as_of': '2026-12-04T12:00:00+09:00',
                      'selected_routine': [], 'current_reports': [], 'previous_reports': []})
    before = request.model_dump(mode='json')
    messages = build_messages(request, daily_mode=daily_mode)
    wire = json.loads(messages[1]['content'])
    assert wire['weather_context'] == before['weather_context']
    assert wire['user_context']['schema_version'] == 'authenticated-user-context-v3'
    assert request.model_dump(mode='json') == before
    assert ('읽기 전용 일일 브리핑' in messages[0]['content']) is daily_mode
