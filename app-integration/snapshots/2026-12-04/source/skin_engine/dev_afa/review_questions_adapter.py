"""Split safety facts for v14 without changing the pinned v10 implementation."""
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from . import v5_adapter as legacy
from .v5_policy import advance, snapshot_record, policy_config
from ..kb_preview.member_review_questions import pair, combined, question, POLICY


def contract(env, policy):
    result = legacy.contract(env, policy)
    result['question_clarity'] = sha256(Path(__file__).read_bytes()).hexdigest() if env.get('precaution_care') else '7ffcfa8b1102cade8d3b86033fdff29f82399bf601086d34e849b7871d5d1bd2'
    result['question_clarity_policy'] = legacy.digest(POLICY)
    if env.get('precaution_care'):
        from ..kb_preview.precaution_care import contract as care_contract
        result['precaution_care'] = care_contract()
    return result


def snapshot(env, answers, *, policy=None, versions=None, include_plan=True):
    if env.get('blocked_prior_instructions'):
        current = policy or policy_config()
        return legacy.Snapshot({}, {'prior-instruction': legacy.Target(
            'prior-instruction', (), 'DEFERRED', reason='previous_instruction_not_reinterpreted',
            **current['guard_defaults'])}, withheld=[POLICY['hold']], versions=versions or contract(env, current))
    from ..kb_preview.precaution_care import concern_question
    concern = concern_question(env)
    if concern:
        return legacy.Snapshot({concern['id']:legacy.Question(concern['id'],concern['text'],concern['choices'],1,source='precaution_concern')},
            {'care-concern':legacy.Target('care-concern',(concern['id'],),'UNRESOLVED',tier=0)},versions=versions or contract(env,policy or policy_config()))
    guards = {base['target'] + '|' + judge.guard: base['target'] for judge, base in env['groups']}
    guards.update(safety=None, memory_safety=None)
    projected = {k:v for k,v in answers.items() if not any(k.endswith(f) for f in POLICY['fields'])}
    keys_by_guard = {guard: pair(guard) for guard in guards}
    if env.get('memory_risk_keys'):
        keys_by_guard['memory_safety'] = env['memory_risk_keys']
    for guard in guards:
        fact = combined(answers, keys_by_guard[guard], env.get('review_day'))
        if fact:
            projected[guard] = fact
    from ..kb_preview.precaution_care import filtered_environment
    view = legacy.snapshot(filtered_environment(env), projected, policy=policy, versions=versions, include_plan=include_plan)
    replacements = {}
    for guard, scope in guards.items():
        old = view.questions.pop(guard, None)
        if old is None:
            continue
        keys = keys_by_guard[guard]
        replacements[guard] = tuple(k for k in keys if k not in answers)
        for key in keys:
            scope = key.split('|')[0] if '|' in key else scope
            q = question(key, scope)
            # The second fact is needed only after discomfort is ruled out.
            eligible = old.eligible and key not in answers and all(k in answers for k in keys[:keys.index(key)])
            view.questions[key] = replace(old, id=key, text=q['text'], choices=q['choices'], eligible=eligible)
    def expand(keys):
        return tuple(dict.fromkeys(k for old in keys for k in replacements.get(old, (old,))))
    view.targets = {key: replace(t, questions=expand(t.questions)) for key,t in view.targets.items()}
    view.comparisons = tuple(replace(c, questions=expand(c.questions)) for c in view.comparisons)
    return view


def select(env, answers, *, policy=None, budget=None, stopped=False, prior_omissions=(), versions=None):
    view = snapshot(env, answers, policy=policy, versions=versions)
    if not view.plan:
        view.plan = {'status':'NEEDS_INFO', 'assignments':[], 'presentation':[], 'editable_actions':[],
                     'execution_observation':'NOT_COLLECTED'}
    result = advance(view, policy=policy, budget=budget, stopped=stopped, prior_omissions=prior_omissions)
    result['snapshot'] = snapshot_record(view)
    result['snapshot']['scope_contract'] = (policy or policy_config())['coverage']
    return result
