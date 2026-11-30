"""Serve the separate no-Recommendation-Plan UI with the unchanged team API."""
from __future__ import annotations

import argparse
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
AGENT_ROOT = ROOT / 'courses/ai-applications/experiments/cos-agent'
sys.path.insert(0, str(AGENT_ROOT))


def create_app(hub=None):
    from beauty_agent.control_plane_api import create_control_plane_app
    from fastapi.staticfiles import StaticFiles

    app = create_control_plane_app(hub)
    # Mount after the existing API routes. Same origin; no new CORS or API contract.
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
