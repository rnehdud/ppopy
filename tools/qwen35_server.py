"""Single resident MLX model, bounded authenticated OpenAI-compatible text endpoint.

Loopback only. Use SSH forwarding for remote development; never expose the raw
development service. Request/response text is not written to service logs.
"""
from __future__ import annotations

import argparse
import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
import hmac
import hashlib
import json
import math
import os
from pathlib import Path
import threading
import time
from typing import Literal

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, ConfigDict, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

ROOT = Path(__file__).resolve().parents[1]
POLICY = json.loads((ROOT / 'skin_engine/config/qwen35_slm.json').read_text())


class Message(BaseModel):
    model_config = ConfigDict(extra='forbid')
    role: Literal['system', 'user']
    content: str = Field(min_length=1, max_length=60000)


class Completion(BaseModel):
    model_config = ConfigDict(extra='forbid')
    model: str
    messages: list[Message] = Field(min_length=2, max_length=2)
    stream: Literal[False] = False
    temperature: float = Field(default=0, ge=0, le=1)
    max_tokens: int = Field(default=POLICY['max_tokens'], ge=1, le=2048)


class MLXModel:
    """All Metal work occurs on one worker; no request queue or cross-user KV reuse."""
    def __init__(self, adapter=None, adapter_sha256=None):
        from huggingface_hub import snapshot_download
        from mlx_lm import load
        path = snapshot_download(POLICY['model'], revision=POLICY['revision'], local_files_only=True)
        start = time.monotonic()
        self.adapter_sha256 = None
        if adapter is not None:
            with (adapter / 'adapters.safetensors').open('rb') as f:
                self.adapter_sha256 = hashlib.file_digest(f, 'sha256').hexdigest()
            if self.adapter_sha256 != adapter_sha256:
                raise ValueError('Adapter hash mismatch')
        self.model, self.tokenizer = load(path, adapter_path=adapter)
        self.load_seconds = time.monotonic() - start
        self.calls = 0
        self.last_metrics = None

    def generate(self, payload, cancelled, deadline):
        import mlx.core as mx
        from mlx_lm import stream_generate
        from mlx_lm.sample_utils import make_sampler
        started = time.monotonic()
        prompt = self.tokenizer.apply_chat_template(payload['messages'], tokenize=False,
            add_generation_prompt=True, enable_thinking=False)
        tokens = self.tokenizer.encode(prompt, add_special_tokens=False)
        if len(tokens) > POLICY['max_input_tokens']:
            raise ValueError('input_token_limit')
        mx.random.seed(POLICY['seed'])
        self.calls += 1
        first, last, content = None, None, ''
        stream = stream_generate(self.model, self.tokenizer, tokens,
            max_tokens=min(payload['max_tokens'], POLICY['max_tokens']),
            sampler=make_sampler(temp=payload['temperature']))
        try:
            for part in stream:
                last = part
                if first is None:
                    first = time.monotonic() - started
                if cancelled.is_set() or time.monotonic() >= deadline:
                    raise TimeoutError('generation_deadline')
                content += part.text
        finally:
            stream.close()
            # Payload-free diagnostics, also for interrupted generations. These
            # are only available through the authenticated local health route.
            self.last_metrics = {'prompt_tokens': len(tokens),
                'generation_tokens': last.generation_tokens if last else None,
                'ttft_seconds': first, 'total_seconds': time.monotonic() - started,
                'finish_reason': last.finish_reason if last else None,
                'cancelled': cancelled.is_set() or time.monotonic() >= deadline,
                'process_peak_memory_gb': last.peak_memory if last else None}
        if last is None:
            raise ValueError('empty_generation')
        return {'model': POLICY['model'], 'model_revision': POLICY['revision'],
            'adapter_revision': self.adapter_sha256,
            'choices': [{'index': 0, 'message': {'role': 'assistant', 'content': content},
                         'finish_reason': last.finish_reason}],
            'usage': {'prompt_tokens': len(tokens), 'completion_tokens': last.generation_tokens,
                      'total_tokens': len(tokens) + last.generation_tokens},
            'timing': {'ttft_seconds': first, 'generation_seconds': time.monotonic() - started,
                       'peak_memory_gb': last.peak_memory}, 'thinking_enabled': False}


def create_app(*, api_key, backend_factory=MLXModel):
    if not api_key or len(api_key) < 32:
        raise ValueError('Provide a development API key of at least 32 characters')
    executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix='ppopy-mlx')
    busy = asyncio.Lock()
    backend = None

    @asynccontextmanager
    async def lifespan(app):
        nonlocal backend
        backend = await asyncio.get_running_loop().run_in_executor(executor, backend_factory)
        app.state.backend = backend
        yield
        executor.shutdown(wait=True, cancel_futures=True)

    app = FastAPI(title='Ppopy local Qwen text inference', lifespan=lifespan)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=['127.0.0.1', 'localhost', '[::1]'])

    @app.middleware('http')
    async def boundary(request, call_next):
        auth = request.headers.get('Authorization', '')
        if not hmac.compare_digest(auth, 'Bearer ' + api_key):
            return JSONResponse(status_code=401, content={'error': 'unauthorized'})
        if request.headers.get('origin') is not None:
            return JSONResponse(status_code=403, content={'error': 'server_to_server_only'})
        data = bytearray()
        async for chunk in request.stream():
            data.extend(chunk)
            if len(data) > 131072:
                return JSONResponse(status_code=413, content={'error': 'request_size_limit'})
        request._body = bytes(data)
        response = await call_next(request)
        response.headers['Cache-Control'] = 'no-store'
        return response

    @app.exception_handler(RequestValidationError)
    async def invalid(request, exc):
        return JSONResponse(status_code=422, content={'error': 'invalid_request'})

    @app.get('/health')
    async def health():
        return {'ready': backend is not None, 'model': POLICY['model'], 'revision': POLICY['revision'],
                'adapter_revision': getattr(backend, 'adapter_sha256', None),
                'actual_generations': backend.calls if backend else 0,
                'last_generation': getattr(backend, 'last_metrics', None),
                'production_enabled': False, 'busy': busy.locked(), 'thinking_enabled': False}

    @app.post('/v1/chat/completions')
    async def completion(payload: Completion, request: Request):
        if (payload.model != POLICY['model'] or not math.isfinite(payload.temperature)
                or [m.role for m in payload.messages] != ['system', 'user']):
            return JSONResponse(status_code=422, content={'error': 'unsupported_request'})
        if busy.locked():
            return JSONResponse(status_code=429, content={'error': 'model_busy'})
        try:
            caller_ms = int(request.headers.get('X-Ppopy-Timeout-Ms', int(POLICY['timeout_seconds'] * 1000)))
            if not 1 <= caller_ms <= 60000:
                raise ValueError
        except ValueError:
            return JSONResponse(status_code=422, content={'error': 'invalid_timeout'})
        async with busy:
            cancelled = threading.Event()
            # Return before the caller's own timeout. Disconnect notification is
            # not guaranteed through every proxy/middleware; never rely on it alone.
            deadline = time.monotonic() + max(.01, min(POLICY['timeout_seconds'], caller_ms / 1000) - .25)
            task = asyncio.get_running_loop().run_in_executor(
                executor, backend.generate, payload.model_dump(), cancelled, deadline)
            try:
                # Polling also cancels inference after caller timeout/disconnect.
                while not task.done():
                    await asyncio.wait({task}, timeout=.1)
                    if await request.is_disconnected() or time.monotonic() >= deadline:
                        cancelled.set()
                result = await task
                if cancelled.is_set():
                    return JSONResponse(status_code=504, content={'error': 'generation_cancelled'})
                return result
            except asyncio.CancelledError:
                cancelled.set()
                # Retain the busy lease until Metal actually stops. Cancellation
                # of an HTTP coroutine alone does not stop its worker thread.
                try:
                    await asyncio.shield(task)
                except (TimeoutError, ValueError):
                    pass
                raise
            except TimeoutError:
                return JSONResponse(status_code=504, content={'error': 'generation_deadline'})
            except ValueError:
                return JSONResponse(status_code=422, content={'error': 'input_or_generation_invalid'})
            finally:
                cancelled.set()

    return app


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=int, default=4192)
    parser.add_argument('--key-env', default='PPOPY_SLM_API_KEY')
    parser.add_argument('--adapter', type=Path)
    parser.add_argument('--adapter-sha256')
    args = parser.parse_args()
    import uvicorn
    if bool(args.adapter) != bool(args.adapter_sha256):
        parser.error('Provide both adapter and its frozen SHA-256')
    factory = lambda: MLXModel(args.adapter, args.adapter_sha256)
    uvicorn.run(create_app(api_key=os.environ.get(args.key_env), backend_factory=factory), host='127.0.0.1', port=args.port,
                access_log=False)


if __name__ == '__main__':
    main()
