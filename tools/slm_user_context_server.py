"""Opt-in user-context add-on over the unchanged team developer API and AFA."""
import argparse
import os
from pathlib import Path
import time
from functools import partial

from tools.slm_dev_server import create_app as team_create_app
from tools.slm_dev_store import ROOT, POLICY, DevError
from beauty_agent.control_plane_api import build_hub_from_env
from beauty_agent.slm.user_context_adapter import UserContextGenerator, project_user_context
from beauty_agent.slm.openai_compat_client import OpenAICompatSLMClient


def context_factory(delegate, store, username, record, pending, checkpoint, *, record_clock=time.time,
                    clock_kind='server_wall_clock', max_events=40, max_history_bytes=12000,
                    include_previous_displays=True, token_counter=None, max_prompt_tokens=7168):
    if not isinstance(delegate, OpenAICompatSLMClient):
        raise DevError(503, 'context_requires_existing_openai_compatible_client')
    def provider(core):
        # username is server-authenticated; the caller cannot nominate another account.
        records, more = store.history(username, 20, 0)
        context = project_user_context(core, records, record, pending, checkpoint(), as_of=record_clock(),
            max_events=max_events,max_history_bytes=max_history_bytes,include_previous_displays=include_previous_displays)
        context['record_clock_kind']=clock_kind
        context['history_selection']['review_scan_limit'] = 20
        context['history_selection']['more_reviews_not_scanned'] = more is not None
        return context
    return UserContextGenerator(delegate, provider, token_counter=token_counter, max_prompt_tokens=max_prompt_tokens)


def create_app(directory=ROOT/'outputs/slm-user-context', *, hub_factory=build_hub_from_env,
               record_clock=time.time, clock_kind='server_wall_clock', max_events=40,
               max_history_bytes=12000, include_previous_displays=True,
               token_counter=None, max_prompt_tokens=7168):
    factory=partial(context_factory,record_clock=record_clock,clock_kind=clock_kind,
        max_events=max_events,max_history_bytes=max_history_bytes,include_previous_displays=include_previous_displays,
        token_counter=token_counter,max_prompt_tokens=max_prompt_tokens)
    return team_create_app(directory,hub_factory=hub_factory,generation_context_factory=factory,record_clock=record_clock)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--directory', type=Path, default=ROOT/'outputs/slm-user-context')
    parser.add_argument('--port', type=int, default=4193)
    parser.add_argument('--tokenizer-path', type=Path, help='이미 내려받은 Qwen3.5-9B 토크나이저 경로. 네트워크 다운로드 없음.')
    parser.add_argument('--max-prompt-tokens', type=int, default=7168)
    parser.add_argument('--max-history-events', type=int, default=12)
    parser.add_argument('--max-history-bytes', type=int, default=6000)
    args = parser.parse_args()
    if not os.environ.get('PPOPY_SLM_BASE_URL', '').strip():
        parser.error('Set PPOPY_SLM_BASE_URL to your existing OpenAI-Compatible host; no host is started here.')
    import uvicorn
    counter = None
    if args.tokenizer_path:
        from transformers import AutoTokenizer
        tokenizer = AutoTokenizer.from_pretrained(str(args.tokenizer_path), local_files_only=True)
        def counter(messages):
            text = tokenizer.apply_chat_template(messages, tokenize=False,
                add_generation_prompt=True, enable_thinking=False)
            return len(tokenizer(text, add_special_tokens=False)['input_ids'])
    uvicorn.run(create_app(args.directory, token_counter=counter,
        max_prompt_tokens=args.max_prompt_tokens, max_events=args.max_history_events,
        max_history_bytes=args.max_history_bytes), host=POLICY['host'], port=args.port, access_log=False)


if __name__ == '__main__':
    main()
