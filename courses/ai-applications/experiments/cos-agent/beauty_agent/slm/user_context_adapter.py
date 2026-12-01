"""Read-only projection of authenticated development transcripts, not an AFA parser.

No inference of ObservationSlot values, execution, symptom subjects or clinical
outcomes. The caller supplies the username obtained by existing authentication.
"""
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json

from .context_contract import ContextSLMRequest
from .openai_compat_client import OpenAICompatSLMClient
from .prompt_builder import build_messages
from .user_context_messages import build_user_context_messages


def _time(seconds):
    return datetime.fromtimestamp(seconds, timezone.utc).isoformat()


def _entries(checkpoint, allowed=None):
    entries = []
    for position, row in enumerate(checkpoint.get('doc', {}).get('rows', []), 1):
        product = checkpoint.get('catalog', {}).get(row.get('product_id'), {})
        if not product.get('id') or not product.get('version'):
            continue
        ref = f"catalog:{product['id']}@{product['version']}"
        if allowed is not None and ref not in allowed:
            continue
        entries.append(dict(product_ref=ref, row_id=row['id'], routine_use_id=None,
                            period=row.get('schedule'), position=position, body_site=None))
    return entries


def _choice_event(record, turn, prior_turns, checkpoint):
    selection = turn['input'].get('choice_selection')
    if not selection or selection['question_id'] == 'afa.stop':
        return None
    question_id, choice_id = selection['question_id'], selection['choice_id']
    question_text = label = None
    # Use recorded question/control wording; never regenerate it from the KB.
    questions = [q for prior in prior_turns for q in prior['response'].get('questions', [])]
    for question in reversed(questions):
        if question['id'] == question_id:
            question_text = question['text']
            label = next((c['label'] for c in question['choices'] if c['id'] == choice_id), None)
            break
    if label is None:
        for control in checkpoint.get('last_controls', []):
            if control['path'] == question_id:
                question_text, label = control.get('text'), control.get('labels', {}).get(choice_id)
                break
    target = question_id.split('|')[0] if '|' in question_id else None
    row_id = target.split('~')[0] if target else None
    entry = next((e for e in _entries(checkpoint) if e['row_id'] == row_id), None)
    return dict(event_id=f"{record['id']}:choice:{turn['revision']}", recorded_at=_time(turn['at']),
                occurred_at=None, event_type='user_choice_recorded', source='authenticated_development_transcript',
                source_text=label, scope=dict(product_ref=entry['product_ref'] if entry else None,
                    routine_use_id=target, body_site=None, subject='unspecified'),
                payload=dict(question_id=question_id, question_text=question_text,
                    variable_id=question_id.split('|')[-1], choice_id=choice_id,
                    raw_choice_selection=deepcopy(selection)))


def project_user_context(core, records, current_record, pending_request, current_checkpoint, *,
                         as_of, max_events=40, max_history_bytes=12000, include_previous_displays=True):
    """Append-only projection: never derive or update any of the six core fields."""
    if max_events < 1 or max_history_bytes < 128:
        raise ValueError('Positive history budget required')
    allowed = {f"catalog:{p['product_id']}@{p['version']}" for p in core.product_evidence
               if p.get('product_id') and p.get('version')}
    current = deepcopy(current_record)
    current['checkpoint'] = current_checkpoint
    pending = dict(revision=current.get('revision', 0) + 1, at=as_of,
                   input=pending_request.model_dump(mode='json'), response={})
    current['turns'] = [*current.get('turns', []), pending]
    sources = [r for r in records if r['id'] != current['id']] + [current]
    events = []
    for record in sources:
        checkpoint = record.get('checkpoint', {})
        same_review = record['id'] == current['id']
        related = _entries(checkpoint, allowed)
        if not same_review and not related:
            continue
        previous_by_question = {}
        prior = []
        for turn in record.get('turns', []):
            if turn['at'] > as_of:
                continue
            event = _choice_event(record, turn, prior, checkpoint)
            if event and (same_review or event['scope']['product_ref'] in allowed):
                question = event['payload']['question_id']
                previous = previous_by_question.get(question)
                if previous:
                    event['previous_event_id'] = previous
                    event['event_type'] = 'answer_replaced_reason_unspecified'
                previous_by_question[question] = event['event_id']
                events.append(event)
            # Only a past displayed result, never a performed/approved routine.
            response = turn.get('response', {})
            all_refs = {e['product_ref'] for e in _entries(checkpoint)}
            if (include_previous_displays and response.get('status') in {'completed', 'held'} and response.get('message')
                    and (same_review or all_refs <= allowed)):
                events.append(dict(event_id=f"{record['id']}:display:{turn['revision']}",
                    recorded_at=_time(turn['at']), occurred_at=None,
                    event_type='recommendation_presented', source='past_team_display_not_user_fact_or_evidence',
                    source_text=response['message'], scope=dict(product_refs=[e['product_ref'] for e in related]),
                    payload=dict(execution_state='unknown', approval_state='unknown',
                                 displayed_status=response['status'])))
            prior.append(turn)
    events.sort(key=lambda e: (e['recorded_at'], e['event_id']))
    by_id = {event['event_id']: event for event in events}
    selected = {}
    def chain(event):
        group = {event['event_id']: event}
        while event.get('previous_event_id') in by_id:
            event = by_id[event['previous_event_id']]
            if event['event_id'] in group:
                raise ValueError('Cyclic source event relation')
            group[event['event_id']] = event
        return group
    for event in reversed(events):
        candidate = {**selected, **chain(event)}
        size = len(json.dumps(list(candidate.values()), ensure_ascii=False).encode('utf-8'))
        if len(candidate) <= max_events and size <= max_history_bytes:
            selected = candidate
    history = sorted(selected.values(), key=lambda e: (e['recorded_at'], e['event_id']))
    return dict(schema_version='authenticated-user-context-v1', data_kind='synthetic_test',
        context_as_of=_time(as_of), current_routine=dict(selection_basis='user_selected_not_actual_execution',
            entries=_entries(current_checkpoint, allowed)),
        observation_scopes=[], changes=[], relevant_history=history,
        history_selection=dict(coverage='selected_not_full_history', is_complete=False,
            truncated=len(history) < len(events), selected_event_ids=[e['event_id'] for e in history],
            relation_closure_complete=True, omitted_history_does_not_mean_no_history=True,
            max_events=max_events, max_history_bytes=max_history_bytes,
            previous_display_policy='included_as_past_display' if include_previous_displays else 'excluded_capture_only_no_teacher_leakage',
            selection_policy_version='authenticated-owner-exact-product-version-v1',
            observation_link_policy='no_inferred_ObservationSlot_mapping',
            answer_replacement_reason='unspecified_unless_explicitly_recorded'))


class UserContextGenerator:
    """Retain the team's HTTP client, response parsing, limits and fallback."""
    def __init__(self, delegate, provider, *, token_counter=None, max_prompt_tokens=7168):
        if not isinstance(delegate, OpenAICompatSLMClient):
            raise ValueError('Context opt-in requires the existing OpenAI-Compatible client')
        self.delegate, self.provider = delegate, provider
        if max_prompt_tokens < 1:
            raise ValueError('Positive prompt token budget required')
        self.token_counter, self.max_prompt_tokens = token_counter, max_prompt_tokens
        self.last_user_context_trace = None

    async def generate(self, core):
        original = core.model_dump(mode='json')
        context = self.provider(core)
        extended = ContextSLMRequest.model_validate({**original, 'user_context': context})
        messages = build_user_context_messages(extended)
        before = json.loads(build_messages(core)[1]['content'])
        after = json.loads(messages[1]['content'])
        if {key: value for key, value in after.items() if key != 'user_context'} != before:
            raise ValueError('Context projection changed the existing model input')
        prompt_tokens = self.token_counter(messages) if self.token_counter is not None else None
        if prompt_tokens is not None and prompt_tokens > self.max_prompt_tokens:
            # Never silently truncate the team's current facts or source evidence.
            raise ValueError('context_token_budget_exceeded; original facts were not truncated')
        self.last_user_context_trace = dict(injected=True, input_fields=list(after),
            core_fields_unchanged=True, model_input=after, messages=messages,
            prompt_tokens=prompt_tokens, prompt_token_limit=self.max_prompt_tokens,
            token_budget_checked=prompt_tokens is not None,
            history_event_count=len(context['relevant_history']),
            input_sha256=hashlib.sha256(messages[1]['content'].encode()).hexdigest())
        result = await self.delegate.with_message_builder(lambda request: messages).generate(core)
        assert core.model_dump(mode='json') == original
        return result
