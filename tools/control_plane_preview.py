"""Serve the separate no-Recommendation-Plan UI with the team API and an additive purpose-start adapter."""
from __future__ import annotations

import argparse
from pathlib import Path
import sys
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

ROOT = Path(__file__).resolve().parents[1]
AGENT_ROOT = ROOT / 'courses/ai-applications/experiments/cos-agent'
sys.path.insert(0, str(AGENT_ROOT))


class PurposeStart(BaseModel):
    model_config = ConfigDict(extra='forbid')
    request_id: str = Field(min_length=1, max_length=120)
    goal: Literal['review', 'comfort', 'combination', 'detail']
    deployment_context: Literal['synthetic_test'] = 'synthetic_test'


def create_app(hub=None):
    from beauty_agent.control_plane_api import create_control_plane_app, build_hub_from_env
    from beauty_agent.v3_contracts import RuntimeTurnRequestV3, RuntimeTurnResponseV3
    from fastapi.responses import JSONResponse
    from fastapi.staticfiles import StaticFiles

    runtime_hub = hub if hub is not None else build_hub_from_env()
    from tools.control_plane_review import ReviewHub
    runtime_hub = ReviewHub(runtime_hub)
    app = create_control_plane_app(runtime_hub)

    @app.post('/preview/start', response_model=RuntimeTurnResponseV3)
    async def start_with_purpose(payload: PurposeStart):
        # Additive adapter against pinned 96eb610: don't inject an unsupported
        # field into RuntimeTurnRequestV3 or treat the purpose as a skin fact.
        if runtime_hub.get_session_snapshot(payload.request_id) is not None:
            return JSONResponse(status_code=409, content={'error': {'code': 'session_exists'}})
        session = runtime_hub._get_or_create_session(payload.request_id)
        session.doc = session.bridge.edit(session.doc, {'context.goal': payload.goal})
        return await runtime_hub.handle_turn(RuntimeTurnRequestV3(request_id=payload.request_id))

    # Existing /v3/turns and its request/response models remain unchanged.
    app.mount('/', StaticFiles(directory=ROOT / 'app-preview', html=True), name='preview')
    return app


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=int, default=4188)
    parser.add_argument('--fixture', type=Path, help='Synthetic routine fixture (server-owned)')
    args = parser.parse_args()
    import os
    if args.fixture:
        os.environ['PPOPY_AFA_FIXTURE'] = str(args.fixture.resolve(strict=True))
    import uvicorn
    uvicorn.run(create_app(), host='127.0.0.1', port=args.port, access_log=False)


if __name__ == '__main__':
    main()
