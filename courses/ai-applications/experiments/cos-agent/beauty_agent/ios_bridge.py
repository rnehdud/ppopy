"""Pure iOS field-context factual projection; no Plan, policy, DB, clock or model calls.

The original overlay is an immutable input contract, not imported executable code.
Product verification must come from the server's catalog, never from the caller.
"""
from copy import deepcopy
from datetime import datetime
from typing import Any

from .contracts import ObservationSlot
from .slm.prompt_builder import enrich_user_context_with_days_ago

FORBIDDEN_FIELDS = frozenset({
    'recommendation', 'afa_plan', 'cards', 'judgment', 'execution', 'relations',
    'behavior_guidance', 'kb_judgments', 'recommendation_plan',
})
FACT_PREFIXES = ('context.', 'skin.', 'method.', 'cleansing.', 'sun.', 'application.',
                 'dose.', 'preview.', 'product.', 'environment.', 'weather.',
                 'moisturizing.', 'storage.', 'eye.', 'symptom.', 'exposure.',
                 'lifestyle.', 'makeup.', 'shaving.', 'hand.', 'tool.', 'person.')


def strip_decisions(value: Any) -> Any:
    """Defense in depth for nested JSON values, not just top-level Plan fields."""
    if isinstance(value, dict):
        return {k: strip_decisions(v) for k, v in value.items() if k not in FORBIDDEN_FIELDS}
    if isinstance(value, list):
        return [strip_decisions(v) for v in value]
    return deepcopy(value)


def adapt_ios_context(payload: dict, *, catalog: dict | None = None) -> dict:
    """Accept plan.context, field_context, or the context object itself.

    Provenance/nonresponses stay in reports even where ObservationSlot has a narrower
    enum (skipped becomes unknown, never known). Fact IDs retain use/product scope.
    Draft/Turn decision and display fields are deliberately not forwarded.
    """
    if not isinstance(payload, dict):
        raise ValueError('field context must be an object')
    context = payload.get('field_context', payload.get('context', payload))
    if not isinstance(context, dict) or not isinstance(context.get('schema'), str):
        raise ValueError('field context schema required')
    if not isinstance(context.get('facts'), dict) or not isinstance(context.get('routine'), list):
        raise ValueError('field context facts and routine required')
    if len(context['facts']) > 500 or len(context['routine']) > 12:
        raise ValueError('field context exceeds preview limits')
    uses = context.get('uses', [])
    if not isinstance(uses, list):
        raise ValueError('field context uses must be an array')
    for use in uses:
        if not isinstance(use, dict):
            raise ValueError('invalid field context use')
        for key in ('id','product_id','session','site','temporary_name'):
            if key in use and use[key] is not None and not isinstance(use[key], str):
                raise ValueError('invalid use text field')
    as_of = payload.get('context_as_of', context.get('context_as_of'))
    if not isinstance(as_of, str) or not as_of.strip():
        raise ValueError('explicit context_as_of required; no inferred current date')
    datetime.fromisoformat(as_of.replace('Z', '+00:00'))
    selected, evidence = [], []
    for row in context['routine']:
        if not isinstance(row, dict) or not isinstance(row.get('product_id'), str):
            raise ValueError('invalid routine row')
        if not isinstance(row.get('row_id'), str) or not row['row_id']:
            raise ValueError('routine row_id required')
        for key in ('product_version','name','schedule','site'):
            if row.get(key) is not None and not isinstance(row[key],str):
                raise ValueError('invalid routine text field')
        if row.get('frequency') is not None and not isinstance(row['frequency'],dict):
            raise ValueError('frequency must preserve the field-context object')
        item = {k: strip_decisions(row[k]) for k in (
            'row_id', 'product_id', 'product_version', 'name', 'schedule', 'site',
            'frequency', 'period_orders', 'weekly_plan') if k in row}
        selected.append(item)
        product = (catalog or {}).get(row['product_id'], {})
        version = row.get('product_version')
        matched = bool(version and version == product.get('version'))
        evidence.append({
            'product_id': row['product_id'], 'version': version or 'unknown',
            'row_id':row['row_id'], 'schedule':row.get('schedule'), 'site':row.get('site'),
            'frequency':strip_decisions(row.get('frequency')),
            'name': product.get('name',row['product_id']) if matched else row.get('name') or row['product_id'],
            'status': 'verified' if matched and product.get('verified') is True else 'unknown',
            'role': product.get('role', 'unknown') if matched else 'unknown',
        })
    observations, current, previous = {}, [], []
    for fact_id, fact in context['facts'].items():
        if not isinstance(fact, dict) or not isinstance(fact_id, str):
            raise ValueError('invalid fact')
        field = fact.get('field', fact_id.split('|')[-1])
        if not isinstance(field,str):
            raise ValueError('fact field must be text')
        if field in FORBIDDEN_FIELDS or field.startswith(('afa.','plan.','kb.','recommendation.')):
            continue  # Controls/Plan constraints are not factual context.
        report = {k: strip_decisions(fact[k]) for k in (
            'value', 'state', 'observed_at', 'source', 'reference', 'nonresponse_reason',
            'reused', 'scope', 'field', 'validity') if k in fact}
        report.update(fact_id=fact_id, field=field, recorded_at=fact.get('observed_at'))
        (previous if fact.get('reused') is True else current).append(report)
        # Product attributes never masquerade as user/skin observations.
        supported = field in {'safety','actual_use','removal_method'} or field.startswith(FACT_PREFIXES)
        if not supported or field.startswith('product.') or fact.get('reused') is True:
            continue
        raw_state = fact.get('state', 'unknown')
        if not isinstance(raw_state,str):
            raise ValueError('fact state must be text')
        if raw_state == 'known' and isinstance(fact.get('value'), str) and fact['value'] in {'unknown','skipped','declined','conflicting'}:
            raise ValueError('known fact contains a nonresponse marker')
        state = raw_state if raw_state in {'known','unknown','not_asked','declined','conflicting','not_applicable'} else 'unknown'
        source = 'user_report' if fact.get('source') == 'user_report' else 'automated_extraction'
        observations[fact_id] = ObservationSlot(
            variable_id=field, state=state,
            value=strip_decisions(fact.get('value')),
            source=source,
            confirmed_by_user=source == 'user_report' and state == 'known',
        )
    user_context = {
        'context_as_of': as_of, 'schema': context['schema'],
        'portfolio_revision': strip_decisions(context.get('portfolio_revision')),
        'selected_routine': selected, 'current_reports': current, 'previous_reports': previous,
        'uses': [{k: strip_decisions(use[k]) for k in ('id','product_id','session','site','temporary_name') if k in use}
                 for use in uses],
    }
    draft=payload.get('draft')
    if isinstance(draft,dict):
        draft_revision=draft.get('portfolio_revision')
        if draft_revision is not None and draft_revision != context.get('portfolio_revision'):
            raise ValueError('Draft and field-context portfolio revisions differ')
        # Do not read Draft judgment/display/Plan; only correlate product/row identity.
        if 'rows' in draft:
            if not isinstance(draft['rows'], list):
                raise ValueError('Draft rows must be an array')
            for row in draft['rows']:
                if not isinstance(row, dict) or any(
                    not isinstance(row.get(key), str) or not row[key]
                    for key in ('id', 'product_id')
                ):
                    raise ValueError('invalid Draft row identity')
            draft_ids={(r['id'],r['product_id']) for r in draft['rows']}
            if (len(draft_ids) != len(draft['rows']) or
                    draft_ids != {(r['row_id'],r['product_id']) for r in selected}):
                raise ValueError('Draft and field-context routine identities differ')
    turn=payload.get('turn')
    if isinstance(turn,dict):
        user_context['ios_turn']={k:turn[k] for k in ('operation_ref','step','status')
                                  if isinstance(turn.get(k),(str,int)) and not isinstance(turn.get(k),bool)}
    user_context, _ = enrich_user_context_with_days_ago(user_context)
    return {'confirmed_observations': observations, 'product_evidence': evidence,
            'user_context': user_context}
