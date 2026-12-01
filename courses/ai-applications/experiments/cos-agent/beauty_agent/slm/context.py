"""Scope-preserving opt-in facts projection; no AFA recommendations or Plan."""
from collections import defaultdict
from copy import deepcopy

from beauty_agent.contracts import ObservationSlot

NONANSWERS = {'unknown': 'unknown', 'skip': 'declined', 'skipped': 'declined',
              'declined': 'declined', 'user_refused': 'declined',
              'user_does_not_remember': 'unknown', 'not_applicable': 'not_applicable',
              'conflicting': 'conflicting'}


def project(session):
    doc = session.doc
    controls = {c['path']: c for c in session.last_controls}
    latest = {}
    for key, raw in doc.get('afa_review', {}).get('history', []):
        if not isinstance(key, str) or key.startswith(('afa.', 'plan.')):
            continue
        field = key.split('|')[-1]
        if field.startswith('product.'):
            continue
        latest[key] = raw
    observations, detail = {}, {}
    grouped = defaultdict(list)
    for key, raw in latest.items():
        field = key.split('|')[-1]
        scope = key.rsplit('|', 1)[0] if '|' in key else None
        state = NONANSWERS.get(raw, 'known') if isinstance(raw, str) else 'known'
        slot = ObservationSlot(variable_id=field, state=state, value=raw if state == 'known' else None,
                               source='user_report', confirmed_by_user=True)
        grouped[field].append((key, slot))
        control = controls.get(key, {})
        detail[key] = {'variable_id': field, 'scope': scope, 'raw_value': deepcopy(raw),
            'state': state, 'source': 'user_report', 'observed_at': None,
            'reference': 'current_review_answer', 'validity': 'current_review',
            'question': control.get('text'),
            'answer_label': control.get('labels', {}).get(raw) if isinstance(raw, str) else None}
    for field, entries in grouped.items():
        if len(entries) == 1:
            observations[field] = entries[0][1]
        else:
            # Multiple products/AM/PM remain separate even when their answers agree.
            observations.update(entries)
    for key, value in doc.get('app_observations', {}).items():
        if key not in grouped and not key.startswith(('product.', 'afa.', 'plan.')):
            state = NONANSWERS.get(value, 'known') if isinstance(value, str) else 'known'
            observations[key] = ObservationSlot(variable_id=key, state=state,
                value=deepcopy(value) if state == 'known' else None, source='user_report', confirmed_by_user=True)
    versions = doc.get('product_versions', {})
    routine = [{**{k: deepcopy(row.get(k)) for k in
                   ('id', 'product_id', 'schedule', 'site', 'order', 'frequency', 'confirmation')},
                'product_version': versions.get(row.get('product_id'))}
               for row in doc.get('rows', [])]
    result = session.last_afa_result or {}
    context = {'contract': 'confirmed-context-v1', 'routine_configuration': routine,
        'scoped_answers': detail, 'confirmed_profile': {k: deepcopy(v) for k, v in doc.get('context', {}).items()
            if doc.get('context_confirmation', {}).get(k) == v},
        'stop_reason': result.get('stop_trigger'),
        'configuration_is_actual_execution': False}
    return observations, context
