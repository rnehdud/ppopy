"""Decision-linked explicit input gaps, disabled synthetic review only.

This explains prerequisites of the existing complete engine; it does not prove
that seven questions are minimal or authorize asking them. No state observation
or product list supplies a missing questionnaire answer. No engine/storage call.
"""
from copy import deepcopy

from .config_loader import load
from .miray_closed_loop import _exact, _json

_NAMES = ('miray_closed_loop_intake_decision_review',
          'miray_closed_loop_intake_review', 'miray_closed_loop_intake_ui_review',
          'consumer_api', 'safety_gate_rules', 'ingredient_palette', 'aggravating_factors')
_BASELINE = {n: deepcopy(load(n)) for n in _NAMES}


def assert_intake_decision_review_only():
    if any(load(n) != v for n, v in _BASELINE.items()):
        raise PermissionError('decision-linked input contract changed')
    c = load(_NAMES[0]); intake = load(_NAMES[1]); ui = load(_NAMES[2])
    for contract in (c, intake, ui):
        if (contract['deployment_context'] != 'synthetic_test'
                or any(contract[k] is not False for k in
                       ('enabled', 'registered', 'automatic_retry', 'automatic_poll'))):
            raise PermissionError('input review activation is not approved')
    if (c['real_user_question_exposure_enabled'] is not False
            or ui['real_user_question_exposure_enabled'] is not False
            or c['stop_on_unknown_or_refused'] is not True
            or c['complete_engine_intake_required'] is not True):
        raise PermissionError('explicit input review only')
    bindings = c['bindings']
    if ([(b['step_id'], b['fields']) for b in bindings] !=
            [(s['id'], s['fields']) for s in ui['steps']]
            or sorted(f for b in bindings for f in b['fields']) != sorted(intake['fields'])
            or any(not b['decision_areas'] or not set(b['decision_areas']) <= set(c['decision_labels'])
                   for b in bindings)):
        raise ValueError('one reviewed decision binding per explicit input field required')
    habits = {i['value'] for s in ui['steps'] if s['id'] == 'habits' for i in s['items']}
    engine_habits = {i for r in load('aggravating_factors')['runtime_evaluator']['factors'].values()
                     for i in r['answer_ids']}
    if habits != engine_habits:
        raise ValueError('question choices must match existing engine inputs')


def parse_review_intake_answers(value):
    assert_intake_decision_review_only()
    cfg = load('miray_closed_loop_intake_review')
    answers = deepcopy(_exact(value, set(cfg['fields'])))
    if len(_json(answers)) > cfg['max_answer_bytes']:
        raise ValueError('bounded explicit answers required')
    known = ('reported', 'none_reported')
    for name, answer in answers.items():
        _exact(answer, {'state', 'value'})
        state = answer['state']; v = answer['value']
        if state not in cfg['answer_states']:
            raise ValueError('explicit answer state required')
        if state not in known:
            if v is not None: raise ValueError('missing answer cannot carry invented value')
            continue
        if state == 'none_reported' and (name not in cfg['none_values'] or v != cfg['none_values'][name]):
            raise ValueError('explicit none must match the field contract')
        if name in ('irritation_history', 'retinoid_in_use'):
            valid = type(v) is bool
        elif name == 'tightness_dryness_score':
            valid = type(v) is int and 0 <= v <= load('safety_gate_rules')['tightness_dryness']['scale_max']
        elif name in ('care_priorities', 'current_actives'):
            allowed = (load('consumer_api')['allowed_current_actives'] if name == 'current_actives'
                       else {k for k in load('ingredient_palette')['care_priority_direction'] if not k.startswith('_')})
            valid = isinstance(v, list) and all(isinstance(x, str) and x in allowed for x in v) and len(v) == len(set(v))
        elif name == 'aggravating_answers':
            allowed = {i for r in load('aggravating_factors')['runtime_evaluator']['factors'].values() for i in r['answer_ids']}
            valid = isinstance(v, dict) and set(v) <= allowed and all(type(x) is bool for x in v.values())
        else:
            allowed = (load('consumer_api')['allowed_product_context_statuses'] if name == 'product_context_status'
                       else load('safety_gate_rules')['intake_policy']['user_facing_status_values'])
            valid = isinstance(v, str) and v in allowed
        if not valid: raise ValueError('known explicit answer must satisfy its field contract')
    active = answers['current_actives']; retinoid = answers['retinoid_in_use']
    if (active['state'] in known and retinoid['state'] in known
            and ('retinoid' in active['value']) != retinoid['value']):
        raise ValueError('contradictory active-use answers require explicit correction')
    return answers, all(a['state'] in known for a in answers.values())


def intake_decision_gaps(value):
    answers, complete = parse_review_intake_answers(value)
    c = load('miray_closed_loop_intake_decision_review')
    gaps = []
    for binding in c['bindings']:
        missing = [{'field': f, 'state': answers[f]['state']} for f in binding['fields']
                   if answers[f]['state'] not in ('reported', 'none_reported')]
        if missing:
            gaps.append({'step_id': binding['step_id'], 'missing': missing,
                         'decision_areas': deepcopy(binding['decision_areas'])})
    stopped = any(g['state'] in ('unknown', 'user_refused') for gap in gaps for g in gap['missing'])
    # A partially answered grouped question would repeat a known answer. It is
    # not split or inferred here; the caller must offer explicit review instead.
    partial = any(len(gap['missing']) != len(next(b['fields'] for b in c['bindings']
                  if b['step_id'] == gap['step_id'])) for gap in gaps)
    deferred = stopped or partial
    return {'version': c['version'], 'status': 'ready' if complete else 'deferred' if deferred else 'explicit_input_required',
            'gaps': gaps, 'next_step_id': None if complete or deferred else gaps[0]['step_id'],
            'automatic_question_dispatch': False, 'evaluation_scope': c['evaluation_scope']}
