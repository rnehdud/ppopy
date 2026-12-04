"""Loopback inference for a signed-in Mac companion. No member credentials or logs of reviews."""
import argparse
import asyncio
import base64
import hashlib
import hmac
import json
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
import re
import socket

import httpx
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from beauty_agent.guardrail.hard_guardrail import HardSafetyGuardrail
from beauty_agent.rag.handoff import prepare_rag_input
from beauty_agent.rag.runtime import DATA, open_retriever
from beauty_agent.slm.openai_compat_client import OpenAICompatSLMClient
from beauty_agent.v3_contracts import SLMRequest

MODEL_ENDPOINT = 'http://127.0.0.1:4192'
MAX_REQUEST = 262144
RESULT_SCHEMA = 'poppy-member-slm-result-v1'


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()


def secret(path):
    if not path.is_file() or path.stat().st_mode & 0o077:
        raise ValueError('Expected a private credential file')
    return path.read_bytes()


class Inference:
    def __init__(self, model_key, signing_key, index):
        self.model_key = model_key
        self.signing_key = signing_key
        self.index = index
        self.retriever = None

    async def generate(self, operation, packet):
        if not isinstance(operation, str) or not re.fullmatch(r'sha256:[0-9a-f]{64}', operation):
            raise ValueError('Invalid review identifier')
        request = SLMRequest.model_validate(packet)
        if (request.mode not in ('solution', 'hold') or request.context is None
                or request.context.contract != 'confirmed-context-v1'
                or request.rag_chunks or request.distractor_refs):
            raise ValueError('Expected an original member review')
        if request.mode == 'solution':
            if self.retriever is None:
                self.retriever = open_retriever(DATA / 'qwen_preview.json', self.index)
            request = prepare_rag_input(request, self.retriever, top_k=3).request
            if request is None:
                return {'status': 'no_grounded_output'}
        async with httpx.AsyncClient(trust_env=False, timeout=5) as transport:
            health = await transport.get(MODEL_ENDPOINT + '/health', headers={'Authorization': 'Bearer ' + self.model_key})
            health.raise_for_status()
            model = health.json()['model']
        client = OpenAICompatSLMClient(MODEL_ENDPOINT, model, api_key=self.model_key,
            prompt_profile='qwen35-routine-v4', max_tokens=1024,
            transport=httpx.AsyncHTTPTransport(trust_env=False))
        answer = await client.generate(request.model_copy(update={'timeout_seconds': 60}))
        guard = HardSafetyGuardrail(strict_evidence=True).validate(request, answer)
        if not guard.passed or guard.safe_response.fallback_used or guard.safe_response.provider != 'openai_compat':
            return {'status': 'no_grounded_output'}
        content = guard.safe_response.content.strip()
        if not 1 <= len(content) <= 4000:
            return {'status': 'no_grounded_output'}
        result = dict(schema=RESULT_SCHEMA, operation_ref=operation, request_sha256=hashlib.sha256(canonical(packet)).hexdigest(),
                      model=model, mode=request.mode, text=content)
        signature = base64.b64encode(self.signing_key.sign(canonical(result))).decode()
        return {'status':'generated', 'result':result, 'signature':signature}


def handler(inference, pairing_secret):
    class Handler(BaseHTTPRequestHandler):
        def setup(self):
            super().setup()
            self.connection.settimeout(75)

        def log_message(self, *unused):
            pass

        def do_POST(self):
            if self.path != '/review' or self.headers.get('Host') != f'127.0.0.1:{self.server.server_port}':
                return self.reply(404, {'status':'not_found'})
            if not hmac.compare_digest(self.headers.get('Authorization', '').encode(), b'Bearer ' + pairing_secret):
                return self.reply(403, {'status':'unauthorized'})
            try:
                size = int(self.headers.get('Content-Length', '0'))
                if self.headers.get('Content-Type') != 'application/json' or not 0 < size <= MAX_REQUEST:
                    raise ValueError('Invalid request size')
                job = json.loads(self.rfile.read(size))
                if set(job) != {'operation_ref', 'request'}:
                    raise ValueError('Invalid fields')
                outcome = asyncio.run(inference.generate(job['operation_ref'], job['request']))
            except (TypeError, ValueError, KeyError, RecursionError, socket.timeout):
                return self.reply(400, {'status':'invalid_request'})
            except Exception:
                return self.reply(503, {'status':'model_unavailable'})
            self.reply(200, outcome)

        def reply(self, code, obj):
            data = canonical(obj)
            self.send_response(code)
            self.send_header('Content-Type', 'application/json; charset=utf-8')
            self.send_header('Cache-Control', 'no-store')
            self.send_header('Content-Length', str(len(data)))
            self.end_headers()
            self.wfile.write(data)
    return Handler


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for field in ('provider-key', 'signing-key', 'pairing-key', 'rag-index'):
        parser.add_argument('--' + field, type=Path, required=True)
    parser.add_argument('--port', type=int, default=4193)
    options = parser.parse_args()
    pairing_key = secret(options.pairing_key).strip()
    if not re.fullmatch(rb'[0-9a-f]{64}', pairing_key):
        raise ValueError('A random local pairing key is required')
    inference = Inference(secret(options.provider_key).decode().strip(),
                          Ed25519PrivateKey.from_private_bytes(secret(options.signing_key)), options.rag_index)
    with HTTPServer(('127.0.0.1', options.port), handler(inference, pairing_key)) as server:
        server.serve_forever()


if __name__ == '__main__':
    main()
