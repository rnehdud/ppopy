"""One request per process; authenticated host owns encrypted state and DB writes.

JSON stdin/stdout is an internal boundary, never a public Lambda handler. Keep
the team's engine imports isolated from the operational application's engine.
No account tokens, model keys, or personal payloads are logged or written here.
"""
from __future__ import annotations

import asyncio
from copy import deepcopy
from dataclasses import fields
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
# Lambda distributions carry their own CPU-only dependencies here. They never
# import the host application's skin_engine or a local developer virtualenv.
if (ROOT / 'vendor').is_dir():
    sys.path.insert(0, str(ROOT / 'vendor'))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'courses/ai-applications/experiments/cos-agent'))

from beauty_agent.control_plane import _ControlPlaneSession
from beauty_agent.v3_contracts import RuntimeTurnRequestV3, Layer2Selection
from tools.preview_routine_approval import baseline, completed_session, revision

STATE_SCHEMA = 'ppopy-ios-session-v1'
STATE_FIELDS = tuple(f.name for f in fields(_ControlPlaneSession)
                     if f.name not in {'request_id', 'fixture_path', 'bridge'})


class WorkerSLMBudget:
    """A server-only budget within the existing SLMRequest's validated bounds."""
    def __init__(self, client, seconds):
        self.client, self.seconds = client, seconds

    async def generate(self, request):
        adjusted = type(request).model_validate({**request.model_dump(), 'timeout_seconds': self.seconds})
        return await self.client.generate(adjusted)


def export_session(hub, request_id):
    session = hub._sessions[request_id]
    values = {key: deepcopy(getattr(session, key)) for key in STATE_FIELDS}
    values['source_scope'] = [v.model_dump(mode='json') for v in session.source_scope]
    if values['ios_projection'] is not None:
        values['ios_projection']['confirmed_observations'] = {
            key: value.model_dump(mode='json') for key, value in
            session.ios_projection['confirmed_observations'].items()}
    return json.loads(json.dumps({'schema': STATE_SCHEMA, 'request_id': request_id, 'values': values,
            'catalog': deepcopy(session.bridge.engine.catalog)}, allow_nan=False))


def restore_session(hub, state, request_id):
    from skin_engine.kb_preview.app_bridge import AppBridge
    from skin_engine.kb_preview.routine import RoutineEngine
    state = deepcopy(state)
    # Earlier v1 sessions predate optional regional weather. Missing location
    # stays unknown; every other field and the session identity remain strict.
    if isinstance(state.get('values'), dict):
        state['values'].setdefault('weather_region', None)
    if (set(state) != {'schema', 'request_id', 'values', 'catalog'}
            or state['schema'] != STATE_SCHEMA or state['request_id'] != request_id
            or set(state['values']) != set(STATE_FIELDS)):
        raise ValueError('Original server session required')
    values = deepcopy(state['values'])
    values['source_scope'] = [Layer2Selection.model_validate(v) for v in values['source_scope']]
    if values['ios_projection'] is not None:
        from beauty_agent.contracts import ObservationSlot
        values['ios_projection']['confirmed_observations'] = {
            key: ObservationSlot.model_validate(value) for key, value in
            values['ios_projection']['confirmed_observations'].items()}
    hub._sessions[request_id] = _ControlPlaneSession(
        request_id=request_id, fixture_path=hub.fixture_path,
        bridge=AppBridge(RoutineEngine(catalog=deepcopy(state['catalog']))), **values)


def public_response(response):
    value = response.model_dump(mode='json')
    # Debug traces can contain retrieval/input material. Only bounded diagnostics
    # cross to the authenticated app; the original trace remains server-side.
    trace = value.pop('trace', None) or {}
    value['fallback_used'] = trace.get('slm_fallback_used', False)
    return value


class UnknownWeather:
    async def snapshot(self, latitude, longitude, day):
        from beauty_agent.proactive.contracts import WeatherSnapshot
        return WeatherSnapshot(observed_at=datetime.now(timezone.utc))


class UnconnectedCalendar:
    def status(self, user_id='default'):
        return {'configured': False, 'connected': False}

    async def snapshot(self, day, user_id='default'):
        from beauty_agent.proactive.contracts import CalendarSnapshot
        return CalendarSnapshot(source='google_calendar', status='unknown')


async def execute(packet, *, hub=None):
    from beauty_agent.control_plane_api import build_hub_from_env
    if not isinstance(packet, dict) or packet.get('action') not in {'turn', 'daily'}:
        raise ValueError('Unsupported agent action')
    if set(packet) - {'action', 'request_id', 'payload', 'catalog', 'state', 'selection'}:
        raise ValueError('Unexpected agent input')
    hub = hub or build_hub_from_env()
    seconds = float(os.environ.get('PPOPY_AGENT_SLM_TIMEOUT_SECONDS', '15'))
    if not 0 < seconds <= 60:
        raise ValueError('Bounded server generation budget required')
    if seconds != 15:
        for name in ('slm_client', 'daily_slm_client'):
            client = getattr(hub, name, None)
            if client is not None and not isinstance(client, WorkerSLMBudget):
                setattr(hub, name, WorkerSLMBudget(client, seconds))
    from tools.control_plane_review import ReviewHub
    if not isinstance(hub, ReviewHub):
        hub = ReviewHub(hub)
    request_id = packet['request_id']
    if packet.get('state') is not None:
        restore_session(hub, packet['state'], request_id)
    if packet['action'] == 'daily':
        # No implicit Seoul coordinates or fabricated calendar for a real app.
        completed_session(hub, request_id)
        from beauty_agent.proactive.service import ProactiveDailyService
        from beauty_agent.proactive.cache import SQLiteDailyCache
        cache = SQLiteDailyCache(':memory:')
        try:
            service = ProactiveDailyService(hub, UnknownWeather(), UnconnectedCalendar(), cache)
            daily = await service.recommend(request_id, None, None, include_debug=False)
            result = daily.model_dump(mode='json')
            result.pop('slm_debug', None)
            result['recommendation'] = public_response(daily.recommendation)
            return {'daily': result}
        finally:
            cache._connection.close()
    if packet.get('state') is None:
        if packet.get('selection') is not None or packet['payload']['request_id'] != request_id:
            raise ValueError('Original request required')
        response = await hub.handle_ios_bridge_turn(request_id, packet['payload'], catalog=packet['catalog'])
    else:
        if packet.get('selection') is None:
            raise ValueError('Explicit follow-up choice required')
        response = await hub.handle_turn(RuntimeTurnRequestV3(
            request_id=request_id, choice_selection=packet['selection']))
    public = public_response(response)
    proposal = None
    if response.status == 'completed':
        session = completed_session(hub, request_id)
        proposal = {'request_id': request_id, 'expected_revision': revision(session),
                    'routine': baseline(session)}
    return {'response': public, 'state': export_session(hub, request_id), 'proposal': proposal}


def main():
    try:
        raw = sys.stdin.buffer.read(2 * 1024 * 1024 + 1)
        if len(raw) > 2 * 1024 * 1024:
            raise ValueError('Agent input too large')
        seconds = float(os.environ.get('PPOPY_AGENT_EXECUTION_TIMEOUT_SECONDS', '20'))
        if not 0 < seconds <= 65:
            raise ValueError('Bounded server execution budget required')
        result = asyncio.run(asyncio.wait_for(execute(json.loads(raw)), timeout=seconds))
        sys.stdout.write(json.dumps(result, ensure_ascii=False, allow_nan=False))
    except Exception:
        # Exception messages may contain input or endpoint credentials.
        sys.stdout.write('{"error":"agent_unavailable"}')
        raise SystemExit(1)


if __name__ == '__main__':
    main()
