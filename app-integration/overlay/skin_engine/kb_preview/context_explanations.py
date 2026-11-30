"""Versioned expanded explanation input. Legacy v1/v2 serializers stay intact."""
import time
from urllib.error import URLError

from ..config_loader import load
from .app_bridge import canonical, digest
from . import recommendation_slots as slots
from .recommendation_explanations import assemble, ProviderFailure, ExplanationContractError

SYSTEM = slots.SYSTEM + '''
context에는 현재 루틴 설정, 사용자 관찰, 출처·시점, 미확인 사항, 종료 상태와 실행 제약이 있습니다.
루틴 설정·제안·선택한 계획을 실제 수행한 사실로 바꾸지 마세요. unknown은 부정 답이 아닙니다.
facts의 observed_at이 없으면 시점을 추정하지 마세요. 종료 후 추가 질문을 만들지 마세요.
context는 항목의 조건을 설명하기 위한 맥락이며 새 행동·주장을 허용하지 않습니다.'''


def envelopes(plan, *, now=None, timeout=None, context_hash=None):
    import secrets
    cfg, policy = load('afa_context'), slots.policy()
    content = load('recommendation_explanation_content')
    size = content['batch_size']
    if type(size) is not int or not 1 <= size <= 2:
        raise ExplanationContractError('One or two explanation units per call')
    deadline = (time.monotonic() if now is None else now) + (policy['timeout_seconds'] if timeout is None else timeout)
    context_hash = context_hash or digest(plan)
    ready, rejected = [], {}
    for unit in plan['units']:
        block = slots.content_for(unit) if unit['mapping_status'] == 'CONNECTED' else None
        if not block or block['extra_explanation'] != 'USEFUL':
            rejected[unit['unit_id']] = block['extra_explanation'] if block else 'CONTENT_GAP'
        else:
            ready.append((unit, block))
    result = []
    for start in range(0, min(len(ready), policy['max_units']), size):
        items, bindings = [], {}
        for index, (unit, block) in enumerate(ready[start:min(start+size, policy['max_units'])], 1):
            slot = 'U' + str(index)
            items.append({'slot': slot, 'core': {k: unit[k] for k in
                ('core_text','target','decision_status','execution_stage','execution_binding','conditions','exceptions','relations')},
                'facts': list(unit['facts']), 'allowed_claims': block['claims'],
                'known_unknowns': block['known_unknowns'], 'evidence_kind': block['evidence_kind'],
                'max_chars': policy['max_text_chars']})
            bindings[slot] = {'unit_id':unit['unit_id'], 'fact_ids':list(unit['facts']),
                             'evidence_ids':list(block['evidence_versions']), 'content_sha256':digest(block)}
        packet = {'contract':cfg['explanation_contract'], 'prompt_version':cfg['prompt_version'],
                  'context':plan['context'], 'items':items}
        encoded = canonical(packet)
        if len(encoded.encode()) > cfg['max_request_bytes']:
            rejected.update({s['unit_id']:'CONTEXT_INPUT_LIMIT' for s in bindings.values()})
        else:
            result.append(slots.Envelope(secrets.token_hex(16),plan['plan_id'],plan['plan_revision'],
                                        context_hash,encoded,canonical(bindings),deadline))
    rejected.update({u['unit_id']:'UNIT_LIMIT' for u,_ in ready[policy['max_units']:]})
    return result, rejected


def generate(plan, provider, *, development=False):
    baseline = assemble(plan)
    stats = {'calls': 0, 'candidate_valid_units': 0, 'displayed_generated_units': 0, 'elapsed_ms': 0}
    if not development and not slots.policy()['generation_enabled']:
        return baseline, stats, None
    if provider is None or provider.identity.get('contract') != load('afa_context')['explanation_contract']:
        stats['reason'] = 'CONTEXT_PROVIDER_REQUIRED'
        return baseline, stats, None
    context_hash = digest(plan)
    requests, rejected = envelopes(plan, context_hash=context_hash)
    started = time.monotonic()
    candidates, raw = {}, []
    for request in requests:
        if time.monotonic() >= request.deadline:
            rejected.update({s['unit_id']: 'SESSION_DEADLINE' for s in request.slots.values()})
            continue
        stats['calls'] += 1
        try:
            response = provider(request)
            good, bad = slots.validate_response(response, request, plan=plan, context_sha256=context_hash)
            candidates.update(good)
            rejected.update(bad)
            raw.append(response.raw)
        except (ProviderFailure, TimeoutError, URLError, ExplanationContractError):
            rejected.update({s['unit_id']: 'PROVIDER_OR_CONTRACT_FAILURE' for s in request.slots.values()})
    view = assemble(plan, candidates, identity=provider.identity, rejected=rejected)
    stats.update(candidate_valid_units=len(candidates),
                 displayed_generated_units=sum(e['status'] == 'GENERATED' for e in view['explanations']),
                 elapsed_ms=round((time.monotonic()-started)*1000, 3), rejected=rejected)
    return view, stats, raw


class ContextHTTPProvider:
    """Bounded single HTTP attempt; shared deadline includes prior batches."""
    def __init__(self, endpoint, model, *, revision, api_key=None):
        from urllib.parse import urlparse
        url = urlparse(endpoint)
        if url.username or url.password or url.scheme != 'https' and not (
                url.scheme == 'http' and url.hostname in ('localhost', '127.0.0.1')):
            raise ValueError('HTTPS or explicit localhost required')
        if not url.hostname:
            raise ValueError('Provider hostname required')
        self.endpoint, self.model, self.key = endpoint, model, api_key
        self.identity = {'model': model, 'revision': revision, 'adapter': None,
                         'contract': load('afa_context')['explanation_contract'],
                         'prompt_version': load('afa_context')['prompt_version']}

    def __call__(self, request):
        import json
        import urllib.request
        cfg, p = load('afa_context'), slots.policy()
        if not isinstance(request, slots.Envelope) or request.packet.get('contract') != cfg['explanation_contract']:
            raise ProviderFailure('Explicit context envelope required')
        if len(request.packet_json.encode()) > cfg['max_request_bytes']:
            raise ProviderFailure('Context input limit')
        remaining = request.deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError('Session deadline')
        body = canonical({'model': self.model, 'temperature': 0, 'stream': False,
                          'max_tokens': p['max_output_tokens'], 'messages': [
                              {'role': 'system', 'content': SYSTEM},
                              {'role': 'user', 'content': request.packet_json}]}).encode()
        headers = {'Content-Type': 'application/json'}
        if self.key:
            headers['Authorization'] = 'Bearer ' + self.key
        class NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, *args, **kwargs):
                return None
        try:
            opener = urllib.request.build_opener(NoRedirect())
            with opener.open(urllib.request.Request(self.endpoint, data=body, headers=headers),
                             timeout=min(remaining, p['timeout_seconds'])) as response:
                raw = response.read(p['max_response_bytes'] + 1)
            if len(raw) > p['max_response_bytes']:
                raise ProviderFailure('Response limit')
            payload = json.loads(raw)
            choice = payload['choices'][0]
            if choice.get('finish_reason') != 'stop' or not isinstance(choice['message']['content'], str):
                raise ProviderFailure('Incomplete context response')
            return slots.receipt(request, choice['message']['content'])
        except (OSError, ValueError, KeyError, TypeError, IndexError) as error:
            raise ProviderFailure('Context transport failed') from error
