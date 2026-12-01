"""Weather-free experimental user-context boundary; legacy SLMRequest is unchanged."""
from datetime import datetime
import json
from typing import Literal

from pydantic import Field, JsonValue, model_validator

from beauty_agent.v3_contracts import SLMRequest


class ContextSLMRequest(SLMRequest):
    context_contract_version: Literal['slm-context-v5-preview'] = 'slm-context-v5-preview'
    user_context: dict[str, JsonValue]
    kb_card_context: list[dict[str, JsonValue]] = Field(default_factory=list)

    @model_validator(mode='after')
    def context_integrity(self):
        if self.mode not in {'solution', 'hold'}:
            raise ValueError('Context experiment supports solution/hold only')
        for key in self.confirmed_observations:
            if key.startswith('weather.') or key in {
                'environment.weather', 'environment.forecast', 'environment.future_uv_index',
                'environment.temperature_c', 'environment.humidity_percent',
            }:
                raise ValueError('Weather fields are excluded from this context pipeline')
        context = self.user_context
        as_of = datetime.fromisoformat(str(context['context_as_of']))
        if as_of.tzinfo is None:
            raise ValueError('context_as_of requires timezone')
        events = context.get('relevant_history', [])
        indexed = {e['event_id']: e for e in events}
        if len(indexed) != len(events):
            raise ValueError('duplicate event id')
        for event in events:
            when = datetime.fromisoformat(event['recorded_at'])
            if when.tzinfo is None or when > as_of:
                raise ValueError('future/naive history timestamp')
            for key in ('supersedes_event_id', 'previous_event_id'):
                target = event.get(key)
                if target and target not in indexed:
                    raise ValueError('broken event relation')
        data = self.model_dump(mode='json')
        for scope in context.get('observation_scopes', []):
            value = data
            for key in scope['observation_ref'].lstrip('/').split('/'):
                value = value[int(key)] if isinstance(value, list) else value[key]
            event = indexed[scope['source_event_id']]
            if value['state'] != event['payload']['state'] or value['value'] != event['payload']['value']:
                raise ValueError('current observation/source event mismatch')
            if any(event['scope'].get(k) != scope.get(k) for k in ('product_ref', 'routine_use_id')):
                raise ValueError('observation scope mismatch')
        for card in self.kb_card_context:
            if 'recommendation' in card.get('card_content', {}):
                raise ValueError('KB recommendation must not enter model context')
        return self


def context_user_json(request: ContextSLMRequest) -> str:
    """Do not transport HTTP limits to the model; whitelist the new version explicitly."""
    fields = {'context_contract_version', 'mode', 'confirmed_observations', 'product_evidence',
              'rag_chunks', 'allowed_evidence_refs', 'distractor_refs',
              'user_context', 'kb_card_context'}
    if request.reference_question is not None:
        fields.add('reference_question')
    payload = request.model_dump(mode='json', include=fields)
    for event in payload['user_context'].get('relevant_history', []):
        # Server execution diagnostics are not user action times. Full records
        # remain in SQLite/receipts; only this model projection omits them.
        event.pop('executed_at', None)
        event.get('payload', {}).pop('raw_output_file', None)
    # Put current facts and retrieved evidence after untrusted past outputs and
    # policy descriptions. Same data/fields, no fabricated observation or label.
    order = ['context_contract_version','mode','user_context','kb_card_context',
             'product_evidence','confirmed_observations','rag_chunks','allowed_evidence_refs','distractor_refs','reference_question']
    return json.dumps({key:payload[key] for key in order if key in payload}, ensure_ascii=False, separators=(',', ':'))
