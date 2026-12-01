"""Opt-in user-context add-on over the unchanged team developer API and AFA."""
import argparse
import os
from pathlib import Path
import time

from tools.slm_dev_server import create_app as team_create_app
from tools.slm_dev_store import ROOT, POLICY, DevError
from beauty_agent.control_plane_api import build_hub_from_env
from beauty_agent.slm.user_context_adapter import UserContextGenerator, project_user_context
from beauty_agent.slm.openai_compat_client import OpenAICompatSLMClient


def context_factory(delegate, store, username, record, pending, checkpoint):
    if not isinstance(delegate, OpenAICompatSLMClient):
        raise DevError(503, 'context_requires_existing_openai_compatible_client')
    def provider(core):
        # username is server-authenticated; the caller cannot nominate another account.
        records, more = store.history(username, 20, 0)
        context = project_user_context(core, records, record, pending, checkpoint(), as_of=time.time())
        context['history_selection']['review_scan_limit'] = 20
        context['history_selection']['more_reviews_not_scanned'] = more is not None
        return context
    return UserContextGenerator(delegate, provider)


def create_app(directory=ROOT/'outputs/slm-user-context', *, hub_factory=build_hub_from_env):
    return team_create_app(directory, hub_factory=hub_factory, generation_context_factory=context_factory)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--directory', type=Path, default=ROOT/'outputs/slm-user-context')
    parser.add_argument('--port', type=int, default=4193)
    args = parser.parse_args()
    if not os.environ.get('PPOPY_SLM_BASE_URL', '').strip():
        parser.error('Set PPOPY_SLM_BASE_URL to your existing OpenAI-Compatible host; no host is started here.')
    import uvicorn
    uvicorn.run(create_app(args.directory), host=POLICY['host'], port=args.port, access_log=False)


if __name__ == '__main__':
    main()
