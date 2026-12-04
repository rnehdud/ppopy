"""Read-only prerequisite check. No recommendation, question schedule or write.

Mirror only the existing engine's observation/previous-episode abstention gates.
Passing this check still requires the entire explicit intake and complete engine.
Discomfort types never supply the six uncollected context answers. The retained
followup is immutable; unknown/refused/unasked are neither edited nor re-asked.
"""
from copy import deepcopy
import json
from pathlib import Path

from .config_loader import load
from .miray_closed_loop_intake_decision_review import assert_intake_decision_review_only
from .miray_skin_state import validate_skin_state
from .app_routine_portfolio import validate_portfolio
from .product_entry import validate_observation, observation_requires_abstention
from tools.miray_closed_loop_engine_review import _previous_decision_deferral

_NAMES = ('miray_closed_loop_next_precheck_review', 'miray_skin_state',
          'product_entry_flow', 'miray_closed_loop')
_BASELINE = {name: deepcopy(load(name)) for name in _NAMES}


def assert_next_precheck_review_only():
    assert_intake_decision_review_only()
    for name, value in _BASELINE.items():
        disk = json.loads((Path(__file__).parent / 'config' / (name+'.json')).read_text())
        if load(name) != value or disk != value:
            raise PermissionError('next precheck review contract changed')
    c = load(_NAMES[0])
    if (c['deployment_context'] != 'synthetic_test'
            or any(c[k] is not False for k in ('enabled', 'registered', 'automatic_retry',
                'automatic_poll', 'real_user_question_exposure_enabled',
                'precheck_creates_decision', 'automatic_question_dispatch', 'raw_state_exposure_enabled'))
            or c['full_intake_still_required'] is not True):
        raise PermissionError('next precheck activation is not approved')


def next_input_precheck(episode, snapshot):
    """Categorical prerequisite only, from an already authorized fixed snapshot."""
    assert_next_precheck_review_only()
    if snapshot['kind'] != 'snapshot' or episode['next_state'] != snapshot:
        raise ValueError('exact linked followup snapshot required')
    state = validate_skin_state(snapshot['payload']['observation'])
    validate_portfolio(snapshot['payload']['portfolio'])
    reason = _previous_decision_deferral(episode)
    c = load(_NAMES[0])
    for field in c['core_fields_in_engine_order']:
        if reason is None and state[field] in c['missing_core_values']:
            reason = field+':'+state[field]
            break
    if reason is None:
        flow = load('product_entry_flow')
        products = snapshot['payload']['portfolio']['products']
        discomfort = {'reported': 'yes', 'none_reported': 'no'}[state['discomfort_presence']]
        observation = {'version': flow['version'], 'products': [
            {'product_id': p['id'], 'days_per_week': int(p['frequency'])
             if p['frequency'] in {str(n) for n in flow['frequency_days']} else p['frequency']}
            for p in products], 'discomfort': discomfort,
            'details': {'timing': 'not_asked', 'ongoing': 'not_asked'} if discomfort == 'yes' else None}
        validate_observation(observation, [p['id'] for p in products])
        if observation_requires_abstention(observation):
            reason = 'decision_abstained'
    if reason is not None and reason not in c['allowed_reasons']:
        raise ValueError('unreviewed abstention reason')
    assert_next_precheck_review_only()
    return {'status': 'local_abstention' if reason else 'full_intake_required',
            'reason': reason, 'automatic_question_dispatch': False}
