"""Project a verified, completed member review onto the team's SLMRequest wire."""
from collections import Counter

from .app_bridge import digest


# Source fields in the immutable member-catalog-facts-v1 capture. Never join
# against today's catalog while reading a result made with an older formula.
PRODUCT_FIELDS = ('name', 'category', 'formula_version', 'formula_verified',
                  'care_roles', 'labels', 'fragrance_present', 'niacinamide_percent',
                  'vitamin_c_labeled', 'vitamin_c_percent', 'labeled_functions', 'removal_evidence')
NONANSWERS = {'skip': 'declined', 'skipped': 'declined', 'declined': 'declined',
              'user_refused': 'declined', 'user_does_not_remember': 'unknown',
              'unknown': 'unknown', 'not_asked': 'not_asked',
              'conflicting': 'conflicting', 'not_applicable': 'not_applicable'}


def _observations(facts, scopes, controls):
    details = {}
    for key, fact in facts.items():
        field, scope = fact['field'], fact['scope']
        if (fact.get('source') != 'user_report' or
                field.startswith(('product.', 'afa.', 'plan.', 'plan_single:', 'plan_feasible:'))):
            continue
        if key != (scope + '|' + field if scope else field) or (scope and scope not in scopes):
            raise ValueError('Original answer scope required')
        reused = fact.get('reused') is True
        if not reused and fact.get('reference') != key:
            # Projected defaults and inferred body sites are not answers.
            continue
        raw, state = fact['value'], fact['state']
        if state == 'known' and isinstance(raw, str):
            state = NONANSWERS.get(raw, state)
        state = NONANSWERS.get(state, state)
        if state not in {'known', 'unknown', 'not_asked', 'declined', 'conflicting', 'not_applicable'}:
            raise ValueError('Unsupported observation state')
        if state == 'known' and raw is None:
            raise ValueError('Confirmed observation requires its original value')
        details[key] = dict(variable_id=field, scope=scope, raw_value=raw, state=state,
                            source='user_report', observed_at=fact.get('observed_at'),
                            validity=fact.get('validity'),
                            reference='previous_review_answer' if reused else 'current_review_answer')
        control = controls.get(key)
        if control and control['current'] == raw and isinstance(raw, str) and raw in control['labels']:
            details[key]['question'] = control['text'].rsplit(' · ', 1)[-1]
            details[key]['answer_label'] = control['labels'][raw]
    counts = Counter(d['variable_id'] for d in details.values())
    slots = {}
    for key, detail in details.items():
        field, state = detail['variable_id'], detail['state']
        slots[key if counts[field] > 1 else field] = dict(
            variable_id=field, state=state, source='user_report', confirmed_by_user=True,
            value=detail['raw_value'] if state == 'known' else None)
    return slots, details


def from_saved_result(result, answer_controls=()):
    """Takes the authenticated internal result, never a member-supplied document."""
    plan = result.get('recommendation_plan') or {}
    ctx = plan.get('context') or {}
    if ctx.get('schema') != 'poppy-context-v2' or plan.get('basis', {}).get('context_sha256') != digest(ctx):
        raise ValueError('Saved field context required')
    rows = ctx['routine']
    if len(rows) > 24 or len({row['row_id'] for row in rows}) != len(rows):
        raise ValueError('Distinct bounded routine rows required')
    routine, evidence = [], {}
    for row in rows:
        pid, version = row['product_id'], row['product_version']
        facts = row.get('catalog_facts')
        # Manual entries keep their routine position and schedule. They have
        # neither an entry in the frozen version map nor ingredient evidence.
        manual = (pid.startswith('TEMP-') and pid not in result['product_versions']
                  and version is None and facts is None)
        if not manual and (not version or result['product_versions'].get(pid) != version):
            raise ValueError('Saved routine product version required')
        catalog_id = pid if facts else None
        routine.append(dict(id=row['row_id'], product_id=catalog_id, product_version=version if facts else None,
                            schedule=row['schedule'], site=row['site'], period_orders=row['period_orders'],
                            frequency=row['frequency']['raw_value'], frequency_unit='days_per_week',
                            weekly_plan=row['weekly_plan']))
        if facts is None:
            continue
        if facts['version'] != version:
            raise ValueError('Saved catalog evidence version mismatch')
        product = {key: facts[key] for key in PRODUCT_FIELDS if key in facts}
        product.update(product_id=pid, version=version, evidence_ref='catalog:' + pid + '@' + version,
                       status='verified' if facts['formula_verified'] is True else 'unverified')
        if pid in evidence and evidence[pid] != product:
            raise ValueError('Conflicting evidence for one catalog product')
        evidence[pid] = product
    controls = {control['path']: control for control in answer_controls}
    slots, details = _observations(ctx['facts'], {use['id'] for use in ctx['uses']}, controls)
    profile = {}
    goal = controls.get('context.goal')
    if goal and goal['current'] in ('comfort', 'review', 'combination', 'detail'):
        profile['goal'] = goal['current']
    # The older result's "present"/"hold" and action list describe the KB baseline.
    # Admit a completed collection even when that baseline found nothing to change.
    termination = ctx['termination']
    ready = termination in {'ALL_TARGET_DECISIONS_RESOLVED', 'supported_action', 'basic_only',
                            'no_guidance_change', 'sun_removal'}
    if termination in {'NO_ELIGIBLE_ACQUISITION', 'OPTIONAL_LOW_VALUE'}:
        from ..config_loader import load
        neutral = {load('member_focused_questions')['no_change'], load('member_dryness_episode')['unchanged']}
        notes = ctx.get('unresolved', [])
        ready = bool(notes) and all(note in neutral for note in notes)
        # A completed partial review may present its confirmed scope while an
        # unrelated decision remains unresolved. Do not turn that collection
        # result into a global SLM hold; all safety/stop gates below still apply.
        ready = ready or (result['selection']['action'] == 'present'
                          and ctx['judgment']['status'] == 'PARTIAL')
    reported = any(f['state'] == 'known' and key not in ('context.concern', 'context.discomfort', 'routine.review_focus')
                   for key, f in details.items())
    unsafe = any(
        (f['variable_id'].endswith('context.product_discomfort') or f['variable_id'] == 'safety')
        and (f['state'] != 'known' or f['raw_value'] != 'ordinary')
        or f['raw_value'] in ('worsening', 'individual', 'specialist_instruction')
        for f in details.values()
    )
    hold = (not ready or not reported or unsafe or bool(result.get('questions'))
            or result['selection']['action'] == 'ask' or bool(plan.get('invalidated_scopes'))
            or ctx['judgment']['status'] in {'HOLD', 'SAFETY_HOLD', 'STOP_HOLD'})
    return dict(mode='hold' if hold else 'solution', confirmed_observations=slots,
                context=dict(contract='confirmed-context-v1', routine_configuration=routine,
                             scoped_answers=details, confirmed_profile=profile, stop_reason=ctx['termination'],
                             configuration_is_actual_execution=False),
                product_evidence=list(evidence.values()), rag_chunks=[], distractor_refs=[],
                allowed_evidence_refs=[p['evidence_ref'] for p in evidence.values() if p['status'] == 'verified'])


def for_member(domain, operation, answer):
    if answer['status'] != 'completed':
        return {'status': answer['status']}
    result = answer['result']
    if result.get('recommendation_plan', {}).get('context', {}).get('schema') != 'poppy-context-v2':
        return {'status': 'context_unavailable'}
    from . import member_rounds
    ctx = domain.original
    step = member_rounds._latest(ctx, operation)
    if step < 0:
        return {'status': 'context_unavailable'}
    turn = member_rounds._read(ctx, member_rounds._binding(ctx, operation, step))
    if turn['admitted']['result_digest'] != digest(result):
        raise ValueError('Original final answer controls required')
    return {'status': 'completed', 'request': from_saved_result(result, turn['answer_controls'])}
