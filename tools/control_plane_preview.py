"""Serve the separate no-Recommendation-Plan UI with the team API and an additive purpose-start adapter."""
from __future__ import annotations

import argparse
from pathlib import Path
import sys
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field
from fastapi import Request

ROOT = Path(__file__).resolve().parents[1]
AGENT_ROOT = ROOT / 'courses/ai-applications/experiments/cos-agent'
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(AGENT_ROOT))
from tools.preview_routine_approval import (
    RoutineApproval, RoutinePatch, ApprovalConflict, completed_session,
    baseline, revision, preview_patch, apply_approval,
)


from beauty_agent.weather import WeatherRegion


class CatalogSelection(BaseModel):
    model_config = ConfigDict(extra='forbid')
    product_id: str = Field(min_length=1, max_length=160)
    version: str = Field(pattern=r'^[0-9a-f]{64}$')
    schedule: Literal['morning', 'evening', 'both']


class PurposeStart(BaseModel):
    model_config = ConfigDict(extra='forbid')
    request_id: str = Field(min_length=1, max_length=120)
    weather_region: WeatherRegion | None = None
    goal: Literal['review', 'comfort', 'combination', 'detail']
    products: list[CatalogSelection] | None = Field(default=None, min_length=1, max_length=12)
    deployment_context: Literal['synthetic_test'] = 'synthetic_test'


class IOSBridgeTurn(BaseModel):
    model_config = ConfigDict(extra='forbid')
    request_id: str = Field(min_length=1, max_length=120)
    context_as_of: str = Field(min_length=1, max_length=80)
    field_context: dict
    goal: Literal['review', 'comfort', 'combination', 'detail'] = 'review'
    draft: dict | None = None
    turn: dict | None = None
    deployment_context: Literal['synthetic_test'] = 'synthetic_test'


def create_app(hub=None, *, catalog=None, daily_service=None):
    import mimetypes
    mimetypes.init()
    mimetypes.add_type('text/javascript', '.mjs')
    from beauty_agent.control_plane_api import create_control_plane_app, build_hub_from_env
    from beauty_agent.v3_contracts import RuntimeTurnRequestV3, RuntimeTurnResponseV3
    from fastapi.responses import JSONResponse
    from fastapi.staticfiles import StaticFiles

    runtime_hub = hub if hub is not None else build_hub_from_env()
    from tools.control_plane_review import ReviewHub
    runtime_hub = ReviewHub(runtime_hub)
    app = create_control_plane_app(runtime_hub)

    @app.get('/preview/catalog')
    async def search_catalog(q: str = '', category: str = ''):
        if catalog is None:
            return JSONResponse(status_code=503, content={'error':{'code':'catalog_not_configured'}})
        if len(q)>120 or category not in ('','toner','serum','cream','lotion','sunscreen','cleanser','moisturizer'):
            return JSONResponse(status_code=422, content={'error':{'code':'invalid_search'}})
        return catalog.search(q, category)

    @app.post('/preview/start', response_model=RuntimeTurnResponseV3)
    async def start_with_purpose(payload: PurposeStart):
        if runtime_hub.get_session_snapshot(payload.request_id) is not None:
            return JSONResponse(status_code=409, content={'error': {'code': 'session_exists'}})
        prepared = None
        if catalog is not None:
            try:
                prepared = catalog.start(payload.products, payload.goal)
            except ValueError:
                return JSONResponse(status_code=422, content={'error': {'code': 'catalog_selection_required'}})
        elif payload.products is not None:
            return JSONResponse(status_code=503, content={'error': {'code': 'catalog_not_configured'}})
        session = runtime_hub._get_or_create_session(payload.request_id)
        if prepared is not None:
            session.bridge, session.doc = prepared
        session.doc = session.bridge.edit(session.doc, {'context.goal': payload.goal})
        return await runtime_hub.handle_turn(RuntimeTurnRequestV3(request_id=payload.request_id, weather_region=payload.weather_region))

    from beauty_agent.proactive.api import install_daily_routes
    install_daily_routes(app, runtime_hub, daily_service, catalog=catalog)

    def approval_error(error):
        return JSONResponse(status_code=409 if isinstance(error,ApprovalConflict) else 422,
                            content={'error':{'code':str(error) if isinstance(error,ApprovalConflict) else 'invalid_routine_patch'}})

    @app.get('/preview/routine/proposal')
    async def routine_proposal(request_id: str):
        try:
            session=completed_session(runtime_hub,request_id)
            return {'request_id':request_id,'expected_revision':revision(session),'routine':baseline(session),
                'allowed_actions':['keep','update','pause','remove'],
                'schedules':['morning','evening','both'],
                'frequencies':['regular','occasional','unknown','0','1','2','3','4','5','6','7'],
                'saved':False,'persisted_to_db':False}
        except ValueError as error:return approval_error(error)

    @app.post('/preview/routine/proposal')
    async def routine_proposal_diff(payload: RoutinePatch):
        try:
            result=preview_patch(completed_session(runtime_hub,payload.request_id),payload,
                                 catalog=catalog.products if catalog else None)
            result.pop('aws_handoff_payload')  # A preview is not yet explicit user approval.
            return {'preview_applied':False,'saved':False,'persisted_to_db':False,**result}
        except ValueError as error:return approval_error(error)

    @app.post('/preview/routine/approve')
    async def routine_approve(payload: RoutineApproval, request: Request):
        from urllib.parse import urlsplit
        origin=request.headers.get('origin')
        if request.headers.get('sec-fetch-site')=='cross-site' or origin and urlsplit(origin).netloc != request.url.netloc:
            return JSONResponse(status_code=403,content={'error':{'code':'cross_origin_rejected'}})
        try:
            return apply_approval(completed_session(runtime_hub,payload.request_id),payload,
                                  catalog=catalog.products if catalog else None)
        except ValueError as error:return approval_error(error)

    @app.post('/preview/ios-bridge/turn', response_model=RuntimeTurnResponseV3)
    async def ios_bridge_turn(payload: IOSBridgeTurn):
        try:
            return await runtime_hub.handle_ios_bridge_turn(
                payload.request_id, payload.model_dump(),
                catalog=catalog.products if catalog is not None else None)
        except ValueError:
            return JSONResponse(status_code=422, content={'error':{'code':'invalid_ios_context'}})

    @app.get('/preview/ios-bridge/sample')
    async def ios_bridge_sample():
        from datetime import datetime, timedelta
        from zoneinfo import ZoneInfo
        from uuid import uuid4
        now = datetime.now(ZoneInfo('Asia/Seoul'))
        choices = list(catalog.products.values()) if catalog is not None else []
        product = next((p for p in choices if p.get('role') == 'cleanser'), None)
        return {'request_id':'ios-synthetic-'+uuid4().hex, 'context_as_of':now.isoformat(),
            'field_context':{'schema':'synthetic-ios-field-context-v1','portfolio_revision':1,
                'routine':[{'row_id':'r1','product_id':product['id'] if product else 'synthetic-unverified',
                    'product_version':product['version'] if product else None,
                    'schedule':'evening','site':'face','frequency':{'raw_value':'7'}}],
                'uses':[{'id':'r1~evening','product_id':product['id'] if product else 'synthetic-unverified','session':'evening','site':'face'}],
                'facts':{'history:r1~evening|method.friction':{
                    'field':'method.friction','scope':'r1~evening','state':'known','value':'gentle',
                    'source':'user_report','observed_at':(now-timedelta(days=3)).isoformat(),'reused':True},
                    **{key:{'field':key.split('|')[-1],'state':'known','value':value,
                            'source':'user_report','observed_at':now.isoformat(),'reused':False}
                       for key,value in {'preview.skin_state':'none','safety':'ordinary',
                           'r1~evening|context.product_discomfort':'ordinary',
                           'r1~evening|method.friction':'strong',
                           'r1~evening|method.drying':'rubbing_strongly'}.items()}},
                'judgment':{'synthetic_ignored':True}}}

    # Static files follow the additive API routes.
    app.mount('/', StaticFiles(directory=ROOT / 'app-preview', html=True), name='preview')
    return app


def load_local_env(env_path: Path | None = None) -> None:
    """Populate unset environment variables from a local ignored .env file."""
    import os

    target = env_path if env_path is not None else ROOT / '.env'
    if not target.is_file():
        return
    for raw_line in target.read_text(encoding='utf-8-sig').splitlines():
        line = raw_line.strip()
        if not line or line.startswith('#'):
            continue
        if line.startswith('export '):
            line = line[7:].strip()
        if '=' not in line:
            continue
        key, value = line.split('=', 1)
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ('"', "'"):
            value = value[1:-1]
        if key and value:
            os.environ.setdefault(key, value)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=int, default=4188)
    parser.add_argument('--fixture', type=Path, help='Synthetic routine fixture (server-owned)')
    parser.add_argument('--catalog-root', type=Path, help='Override the bundled read-only catalog root')
    args = parser.parse_args()
    import os
    load_local_env()
    if args.fixture:
        os.environ['PPOPY_AFA_FIXTURE'] = str(args.fixture.resolve(strict=True))
    import uvicorn
    from tools.control_plane_catalog import Catalog, DEFAULT_CATALOG_ROOT
    catalog_root = args.catalog_root or (None if args.fixture else DEFAULT_CATALOG_ROOT)
    catalog = Catalog(catalog_root) if catalog_root else None
    from beauty_agent.control_plane_api import build_hub_from_env
    hub = build_hub_from_env()
    uvicorn.run(create_app(hub, catalog=catalog), host='127.0.0.1', port=args.port, access_log=False)


if __name__ == '__main__':
    main()
