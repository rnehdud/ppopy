"""Account-scoped synthetic development API; run with python -m tools.slm_dev_server."""
from __future__ import annotations

import argparse
import asyncio
from copy import copy, deepcopy
import hashlib
import os
from pathlib import Path
import time
from typing import Literal
import uuid

from fastapi import Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from starlette.middleware.trustedhost import TrustedHostMiddleware

from tools.slm_dev_store import DevError, POLICY, ROOT, Store
from tools.control_plane_preview import AGENT_ROOT, CatalogSelection
from tools.control_plane_catalog import Catalog, DEFAULT_CATALOG_ROOT
from tools.control_plane_review import ReviewHub
from beauty_agent.control_plane import _ControlPlaneSession
from beauty_agent.control_plane_api import build_hub_from_env
from beauty_agent.v3_contracts import ChoiceSelectionV3, Layer2Selection, RuntimeTurnRequestV3
from skin_engine.kb_preview.app_bridge import AppBridge
from skin_engine.kb_preview.routine import RoutineEngine

FIXTURES = {'default': ROOT / 'examples/afa/routine.json', **{
    path.stem: path for path in (AGENT_ROOT / 'data/fixtures/virtual_users').glob('*.json')}}


class Strict(BaseModel):
    model_config = ConfigDict(extra='forbid')


class Credentials(Strict):
    username: str = Field(pattern=r'^dev-[a-z0-9][a-z0-9_-]{0,47}$')
    password: str = Field(min_length=12, max_length=128)


class Start(Strict):
    request_key: str = Field(min_length=1, max_length=120)
    data_kind: Literal['synthetic_only']  # Explicit at the write boundary.
    fixture: str = 'default'
    goal: Literal['review', 'comfort', 'combination', 'detail'] = 'review'
    products: list[CatalogSelection] | None = Field(default=None, min_length=1, max_length=12)
    source_question: str | None = None
    source_scope: list[Layer2Selection] = Field(default_factory=list)


class Turn(Strict):
    request_key: str = Field(min_length=1, max_length=120)
    expected_revision: int = Field(ge=1)
    choice_selection: ChoiceSelectionV3


def runtime_fingerprint():
    """Do not replay old answers under silently changed code or policies."""
    checksum = hashlib.sha256()
    paths = []
    for folder in (ROOT / 'skin_engine', ROOT / 'tools', AGENT_ROOT / 'beauty_agent'):
        paths.extend(p for p in folder.rglob('*') if p.suffix in ('.py', '.json'))
    paths.extend((AGENT_ROOT / 'data/prompts').glob('*.txt'))
    for path in sorted(paths):
        checksum.update(str(path.relative_to(ROOT)).encode())
        checksum.update(path.read_bytes())
    # Resume under the same generation contract; API-key rotation is not a
    # model change. Saved completed results remain readable under any version.
    for key in ('PPOPY_SLM_BASE_URL', 'PPOPY_SLM_MODEL', 'PPOPY_SLM_PROMPT_PROFILE',
                'PPOPY_SLM_ADAPTER_REVISION'):
        checksum.update(key.encode())
        checksum.update(os.environ.get(key, '').encode())
    return checksum.hexdigest()


class CaptureGenerator:
    def __init__(self, delegate):
        self.delegate, self.calls = delegate, []

    async def generate(self, request):
        entry = {'request': request.model_dump(mode='json')}
        self.calls.append(entry)
        result = await self.delegate.generate(request)
        entry['response_before_guardrail'] = result.model_dump(mode='json')
        return result


def checkpoint(session):
    return {
        'catalog': deepcopy(session.bridge.engine.catalog), 'doc': deepcopy(session.doc),
        'turn_index': session.turn_index, 'last_question_id': session.last_question_id,
        'last_choices': session.last_choices, 'last_controls': session.last_controls,
        'last_afa_result': session.last_afa_result, 'source_question': session.source_question,
        'source_scope': [item.model_dump(mode='json') for item in session.source_scope],
    }


def restore(hub, record):
    saved = deepcopy(record['checkpoint'])
    catalog, doc = saved.pop('catalog'), saved.pop('doc')
    saved['source_scope'] = [Layer2Selection.model_validate(item) for item in saved['source_scope']]
    session = _ControlPlaneSession(request_id=record['id'], fixture_path=FIXTURES[record['fixture']],
                                   bridge=AppBridge(RoutineEngine(catalog=catalog)), doc=doc, **saved)
    hub._sessions[record['id']] = session
    return session


def summary(record):
    return {key: record[key] for key in ('id', 'revision', 'created_at', 'updated_at', 'fixture', 'goal', 'response')}


def envelope(record):
    return {'schema_version': POLICY['schema_version'], 'data_kind': 'synthetic_only',
            'production_enabled': False, 'persisted_in': 'local_synthetic_database', **summary(record)}


def create_app(directory=ROOT / 'outputs/slm-development', *, hub_factory=build_hub_from_env):
    store = Store(directory)
    app = FastAPI(title='Ppopy synthetic developer access', version=POLICY['schema_version'])
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=['127.0.0.1', 'localhost', '[::1]'])
    lock = asyncio.Lock()  # One local worker; no inference while a SQLite transaction is open.
    fingerprint = runtime_fingerprint()
    catalog = Catalog(DEFAULT_CATALOG_ROOT)
    # Build the immutable RAG index and client once. Each turn still gets an
    # isolated session map/capture and current authorization before persistence.
    template_hub = hub_factory()
    app.state.store = store

    @app.middleware('http')
    async def local_boundary(request, call_next):
        if request.headers.get('origin') is not None:
            return JSONResponse(status_code=403, content={'error': {'code': 'cli_only_no_browser_origin'}})
        # Bound actual received bytes as well as Content-Length (chunked requests included).
        data = bytearray()
        async for chunk in request.stream():
            data.extend(chunk)
            if len(data) > POLICY['max_request_bytes']:
                return JSONResponse(status_code=413, content={'error': {'code': 'request_size_limit'}})
        request._body = bytes(data)
        response = await call_next(request)
        response.headers['Cache-Control'] = 'no-store'
        response.headers['X-Content-Type-Options'] = 'nosniff'
        return response

    @app.exception_handler(DevError)
    async def rejected(request, exc):
        return JSONResponse(status_code=exc.status, content={'error': {'code': exc.code}})

    @app.exception_handler(RequestValidationError)
    async def invalid(request, exc):
        return JSONResponse(status_code=422, content={'error': {'code': 'invalid_input'}})

    def authenticated(request: Request):
        authorization = request.headers.get('Authorization', '')
        token = authorization[7:] if authorization.startswith('Bearer ') else None
        return store.owner(token), token

    def make_hub():
        core = copy(template_hub)
        core._sessions = {}
        capture = CaptureGenerator(core.slm_client)
        core.slm_client = capture
        return ReviewHub(core), capture

    async def execute(hub, capture, record, request, username, token, key, payload, expected):
        try:
            response = await hub.handle_turn(request)
        except ValueError:
            raise DevError(400, 'invalid_turn_state') from None
        if store.owner(token) != username:
            raise DevError(401, 'session_expired_or_invalid')
        session = hub._sessions[record['id']]
        record.update(revision=expected + 1, updated_at=time.time(), checkpoint=checkpoint(session),
                      response=response.model_dump(mode='json'))
        record['turns'].append({'revision': record['revision'], 'at': record['updated_at'],
                                'input': request.model_dump(mode='json'), 'response': record['response'],
                                'slm_calls': deepcopy(capture.calls)})
        result = envelope(record)
        store.save(username, key, payload, record, result, expected)
        return result

    @app.get('/health')
    async def health():
        return {'schema_version': POLICY['schema_version'], 'data_kind': 'synthetic_only',
                'production_enabled': False, 'persistence': 'local_sqlite',
                'runtime_fingerprint': fingerprint, 'real_member_db_connected': False}

    @app.post('/dev/v1/users', status_code=201)
    def register(payload: Credentials):
        return store.register(payload.username, payload.password)

    @app.post('/dev/v1/sessions')
    def login(payload: Credentials):
        return store.login(payload.username, payload.password)

    @app.delete('/dev/v1/sessions/current')
    def logout(auth=Depends(authenticated)):
        store.logout(auth[1])
        return {'logged_out': True}

    @app.get('/dev/v1/me')
    def me(auth=Depends(authenticated)):
        return {'username': auth[0], 'data_kind': 'synthetic_only'}

    @app.get('/dev/v1/fixtures')
    def fixtures(auth=Depends(authenticated)):
        return {'fixtures': sorted(FIXTURES)}

    @app.get('/dev/v1/catalog')
    def search(q: str = '', category: str = '', auth=Depends(authenticated)):
        if len(q) > 120 or category not in ('', 'toner', 'serum', 'cream', 'lotion', 'sunscreen', 'cleanser', 'moisturizer'):
            raise DevError(422, 'invalid_search')
        return catalog.search(q, category)

    @app.post('/dev/v1/reviews')
    async def start(payload: Start, auth=Depends(authenticated)):
        username, token = auth
        wire = {'operation': 'start', **payload.model_dump(mode='json')}
        async with lock:
            store.owner(token)
            previous = store.previous_request(username, payload.request_key, wire)
            if previous is not None:
                return previous
            if payload.fixture not in FIXTURES:
                raise DevError(422, 'unknown_fixture')
            rid = uuid.uuid4().hex
            # Validate source selection before creating or invoking a session.
            try:
                request = RuntimeTurnRequestV3(request_id=rid, source_question=payload.source_question, source_scope=payload.source_scope)
            except ValidationError:
                raise DevError(422, 'invalid_source_selection') from None
            hub, capture = make_hub()
            hub.hub.fixture_path = FIXTURES[payload.fixture]
            session = hub._get_or_create_session(rid)
            if payload.products is not None:
                try:
                    session.bridge, session.doc = catalog.start(payload.products, payload.goal)
                except ValueError:
                    raise DevError(422, 'invalid_catalog_selection') from None
            session.doc = session.bridge.edit(session.doc, {'context.goal': payload.goal})
            record = {'id': rid, 'created_at': time.time(), 'fixture': payload.fixture, 'goal': payload.goal,
                      'runtime_fingerprint': fingerprint, 'turns': []}
            return await execute(hub, capture, record, request, username, token, payload.request_key, wire, 0)

    @app.get('/dev/v1/reviews')
    def history(limit: int = POLICY['history_page_size'], offset: int = 0, auth=Depends(authenticated)):
        if not 1 <= limit <= POLICY['history_max_page_size'] or offset < 0:
            raise DevError(422, 'invalid_pagination')
        records, next_offset = store.history(auth[0], limit, offset)
        return {'data_kind': 'synthetic_only', 'reviews': [envelope(r) for r in records], 'next_offset': next_offset}

    @app.get('/dev/v1/reviews/{review_id}')
    def read(review_id: str, auth=Depends(authenticated)):
        return envelope(store.read(auth[0], review_id))

    @app.get('/dev/v1/reviews/{review_id}/context')
    def context(review_id: str, auth=Depends(authenticated)):
        record = store.read(auth[0], review_id)
        state = record['checkpoint']
        return {**envelope(record), 'runtime_fingerprint': record['runtime_fingerprint'],
                'routine_input': state['doc'], 'product_catalog': state['catalog'],
                'questionnaire_history': state['doc']['afa_review']['history'],
                'controls': state['last_controls'], 'turns': record['turns'],
                'history_injected_into_slm': False,
                'training_label_status': 'unreviewed_synthetic_not_ground_truth'}

    @app.post('/dev/v1/reviews/{review_id}/turns')
    async def turn(review_id: str, payload: Turn, auth=Depends(authenticated)):
        username, token = auth
        wire = {'operation': 'turn', 'review_id': review_id, **payload.model_dump(mode='json')}
        async with lock:
            store.owner(token)
            previous = store.previous_request(username, payload.request_key, wire)
            if previous is not None:
                return previous
            record = store.read(username, review_id)
            if record['revision'] != payload.expected_revision:
                raise DevError(409, 'revision_conflict')
            if record['runtime_fingerprint'] != fingerprint:
                raise DevError(409, 'runtime_changed_start_new_review')
            if payload.choice_selection.turn_index != record['checkpoint']['turn_index']:
                raise DevError(409, 'stale_turn_index')
            hub, capture = make_hub()
            restore(hub, record)
            request = RuntimeTurnRequestV3(request_id=review_id, choice_selection=payload.choice_selection)
            return await execute(hub, capture, record, request, username, token, payload.request_key, wire, record['revision'])

    return app


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=int, default=POLICY['port'])
    parser.add_argument('--directory', type=Path, default=ROOT / 'outputs/slm-development')
    args = parser.parse_args()
    import uvicorn
    # Deliberately no public bind or multi-worker option; use SSH port forwarding if needed.
    uvicorn.run(create_app(args.directory), host=POLICY['host'], port=args.port, access_log=False)


if __name__ == '__main__':
    main()
