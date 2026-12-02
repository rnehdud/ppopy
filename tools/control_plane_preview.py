"""Serve the separate no-Recommendation-Plan UI with the team API and an additive purpose-start adapter."""
from __future__ import annotations

import argparse
from pathlib import Path
import sys
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

ROOT = Path(__file__).resolve().parents[1]
AGENT_ROOT = ROOT / 'courses/ai-applications/experiments/cos-agent'
sys.path.insert(0, str(ROOT))  # Support the documented `python tools/...py` invocation.
sys.path.insert(0, str(AGENT_ROOT))


class CatalogSelection(BaseModel):
    model_config = ConfigDict(extra='forbid')
    product_id: str = Field(min_length=1, max_length=160)
    version: str = Field(pattern=r'^[0-9a-f]{64}$')
    schedule: Literal['morning', 'evening', 'both']


class PurposeStart(BaseModel):
    model_config = ConfigDict(extra='forbid')
    request_id: str = Field(min_length=1, max_length=120)
    goal: Literal['review', 'comfort', 'combination', 'detail']
    products: list[CatalogSelection] | None = Field(default=None, min_length=1, max_length=12)
    deployment_context: Literal['synthetic_test'] = 'synthetic_test'


def create_app(hub=None, *, catalog=None, daily_service=None):
    import mimetypes
    # Windows registry MIME associations may otherwise serve ES modules as text/plain.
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
        return await runtime_hub.handle_turn(RuntimeTurnRequestV3(request_id=payload.request_id))

    from beauty_agent.proactive.api import install_daily_routes
    install_daily_routes(app, runtime_hub, daily_service, catalog=catalog)

    # Read-only mirror: separate assets, same-origin API, no contract changes.
    app.mount('/mirror', StaticFiles(directory=ROOT / 'smart-mirror', html=True), name='mirror')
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
    hub = None
    deployed_app = os.environ.get('PPOPY_MODAL_DEPLOYED_APP', '').strip()
    if deployed_app:
        from beauty_agent.control_plane import ControlPlaneV3
        from beauty_agent.modal_inference import ModalInferenceClient
        hub = ControlPlaneV3(slm_client=ModalInferenceClient(app_name=deployed_app))
    uvicorn.run(create_app(hub, catalog=catalog), host='127.0.0.1', port=args.port, access_log=False)


if __name__ == '__main__':
    main()
