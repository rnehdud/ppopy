"""Finite state restrictions and owned-product plans, using existing use records.

No catalog scan, inferred culprit, response distribution or substitution search.
Product role evidence and plan feasibility are separate from efficacy evidence.
"""
from functools import lru_cache
from ..config_loader import load
from ..canonical_catalog import load as load_catalog
from ..kb_preview.app_bridge import digest
from .v5_policy import Target
from .breakout import SAFETY


def config():
    return load('afa_v5_state_plans')


@lru_cache(maxsize=1)
def catalog_roles():
    # Like the reviewed policy config, this projection belongs to the immutable
    # runtime package. It never reads the old offline role-import file.
    return {'roles': {pid: row['schedule_role'] for pid, row in load_catalog()['records'].items()
                      if row['schedule_role'] is not None}}


def role_registry():
    registry = catalog_roles()
    ids = config().get('reviewed_role_ids')
    if ids is None:
        return registry
    # New global entries must neither approve themselves nor disable every
    # unchanged reviewed product. Missing/changed members still fail the exact
    # original subset hash; no default entry or silent version replacement.
    return {'roles': {key: registry['roles'][key] for key in ids if key in registry['roles']}}


def value(answers, key):
    item = answers.get(key, {})
    return item.get('value') if item.get('state') == 'known' else item.get('state')


def reviewed_role(product, *, registry_valid=None):
    registry = role_registry()
    entry = registry['roles'].get(product['id'])
    if not entry:
        return 'UNSUPPORTED' if product['id'] in catalog_roles()['roles'] else None
    if registry_valid is None:
        registry_valid = digest(registry) == config()['role_registry_sha256']
    if (not registry_valid or entry.get('version') != product.get('version')
            or not entry.get('source') or product.get('formula_status', 'usable') not in config()['role_formula_states']):
        return 'UNSUPPORTED'
    return entry['role'] if entry['role'] in config()['restricted_roles'] else None


def action(key, card, text, scope=None, evidence=()):
    return dict(id=key, card=card, text=text, target=scope, fields={}, evidence=list(evidence))


def state_review(env, answers, question, targets, actions, withheld, policy, versions):
    """Return (global gate pending, global stop, suppressed use IDs).

    Shared safety precedes general changes. State-dependent application checks
    remain local; a paused product cannot also receive a keep/apply instruction.
    """
    cfg = config()
    role_valid = versions['state_roles'] == cfg['role_registry_sha256']
    active = env['context'].get('discomfort') == 'current' or env['context'].get('concern') == 'recent_breakout'
    if not active:
        return False, None, set()
    safety = value(answers, 'safety')
    if safety != 'ordinary':
        question('safety', {'text': SAFETY, 'choices': {'ordinary':'둘 다 없어요', 'individual':'따로 받은 진료 지시가 있어요',
            'worsening':'통증이 심하거나 계속 심해져요', 'unknown':'잘 모르겠어요', 'skipped':'건너뛰기'}}, 'safety', cards=('B-G07',))
        targets['state-safety'] = Target('state-safety', ('safety',) if safety is None else (),
            'UNRESOLVED' if safety is None else 'DEFERRED', **policy['guard_defaults'])
        withheld.append('통증이 심하거나 불편이 계속 심해지면 피부과에 상담해 주세요. 따로 받은 지시가 있다면 그 지시를 먼저 따르고, 제품 조정은 보류할게요.')
        return True, 'existing_worsening_safety_rule' if safety == 'worsening' else None, set()
    state = value(answers, 'state.face')
    question('state.face', cfg['questions']['state'], 'state', cards=('B-G07',))
    status = 'UNRESOLVED' if state is None else 'APPLICABLE' if state in cfg['state_values'] else 'INAPPLICABLE' if state in ('none','bumps_only') else 'DEFERRED'
    targets['state-face'] = Target('state-face', ('state.face',) if state is None else (), status,
                                  reason='observed_face_condition_not_diagnosis', **policy['guard_defaults'])
    if state in cfg['state_values']:
        actions.append(action('state_basic_functions', 'B-G07', cfg['copy']['basic'], evidence=(cfg['sources']['simple_care'],)))
        if not role_valid:
            targets['state-role-registry'] = Target('state-role-registry', status='UNSUPPORTED',
                reason='reviewed_role_registry_contract_changed', **policy['guard_defaults'])
    suppressed = set()
    for uid, (use, product) in env.get('plan_uses', {}).items():
        role = reviewed_role(product, registry_valid=role_valid)
        if role and product.get('kind') == 'actual_public_label' and use.get('label_match') != 'yes':
            role = 'UNSUPPORTED'
        # Ordinary cream/functional labeling is never a reason to pause. Unknown
        # extra-care products retain a local coverage gap, not a fabricated role.
        extra = role or product.get('category') in ('serum','toner') or set(product.get('roles', ())) & {'ascorbic_acid_care','retinoid','aha_exfoliating','bha_exfoliating'} or (not role_valid and 'moisturizer' in product.get('roles', ()))
        if not extra or state in ('none','bumps_only') or use.get('site') not in ('face','unknown'):
            continue
        tid = 'state-pause:' + uid
        if state not in cfg['state_values']:
            targets[tid] = Target(tid, status='DEFERRED', reason='current_state_unconfirmed', scope=uid, **policy['guard_defaults'])
            suppressed.add(uid)
            continue
        if not role or role == 'UNSUPPORTED':
            targets[tid] = Target(tid, status='UNSUPPORTED', reason='exact_product_role_evidence_missing_or_changed', scope=uid, **policy['guard_defaults'])
            withheld.append(env['names'].get(uid,uid) + '의 현재 상태별 사용 조정은 제품 근거가 부족해 보류해요.')
            suppressed.add(uid)
            continue
        key = 'state_use:' + uid
        applies = value(answers, key)
        explicit_instruction = use.get('instruction') in ('individual_plan','conflicting') or uid in env.get('exceptions', ())
        if explicit_instruction:
            applies = 'individual'
        else:
            question(key, cfg['questions']['state_use'], 'state_use', uid, ('B-G07',))
        status = 'UNRESOLVED' if applies is None else 'APPLICABLE' if applies == 'yes' else 'INAPPLICABLE' if applies == 'no' else 'DEFERRED'
        targets[tid] = Target(tid, (key,) if applies is None else (), status, scope=uid,
            reason='reviewed_role_and_actual_affected_site', evidence=('B-G07', role_registry()['roles'][product['id']]['source']), **policy['guard_defaults'])
        if applies != 'no':
            suppressed.add(uid)
        if applies == 'yes':
            actions.append(action('pause_state_additional_care', 'B-G07', cfg['copy']['pause'], uid,
                                  (role_registry()['roles'][product['id']]['source'], cfg['sources']['retinol' if role == '레티놀' else 'exfoliation'])))
        elif applies is not None and applies != 'no':
            withheld.append(env['names'].get(uid,uid) + '의 적용 부위 또는 개별 지시가 확인되지 않아 제품별 조정을 보류해요.')
    paused_moisturizer = any(a['id'] == 'pause_state_additional_care' and
        'moisturizer' in env['plan_uses'][a['target']][1].get('roles', ()) for a in actions)
    if paused_moisturizer:
        candidates = {uid: (use, product) for uid, (use, product) in env['plan_uses'].items()
            if uid not in suppressed and use.get('site') == 'face' and 'moisturizer' in product.get('roles', ())
            and not reviewed_role(product, registry_valid=role_valid) and use.get('instruction') not in ('individual_plan','conflicting')
            and use.get('discomfort') != 'current' and uid not in env.get('pending_uses', ())}
        known = any(use.get('discomfort') == 'none' for use, _ in candidates.values())
        answer = value(answers, 'state_moisturizer')
        if not known and candidates:
            question('state_moisturizer', {'text':cfg['questions']['moisture_continuity']['text'],
                'choices':{**{uid:env['names'][uid] for uid in candidates}, **cfg['questions']['moisture_continuity']['choices']}},
                'state_moisturizer', cards=('B-G07','B-M03'))
        resolved = known or answer in candidates
        targets['state-moisture-continuity'] = Target('state-moisture-continuity',
            ('state_moisturizer',) if candidates and not resolved and answer is None else (),
            'UNSUPPORTED' if not candidates else 'APPLICABLE' if resolved else 'UNRESOLVED' if answer is None else 'DEFERRED',
            reason='preserve_needed_moisture_without_assuming_a_bland_replacement', **policy['decision_defaults'])
        if not resolved:
            withheld.append('일시 중단할 제품이 보습 역할도 하고 있어요. 대신 지금 편안하게 쓸 수 있는 보습 제품이 확인되지 않아 보습 계획은 아직 미완료예요.')
    return False, None, suppressed


def pair_plans(env, answers, facts_by_use, question, targets, comparison, versions, *, eligibility=None, actions=(), policy=None):
    """A complete two-owned-moisturizer baseline vs historically sufficient one.

    Never collect prerequisites solely to manufacture an OPTIONAL comparison.
    Both actual co-use and ordinary, non-dry current experience must already be
    known. A reported infeasible baseline promotes the plan need to REQUIRED.
    """
    cfg, rows = config(), env.get('plan_uses', {})
    eligibility = eligibility or {}
    constraints = env.get("plan_constraints", {})
    spec = cfg['pair']
    role_valid = versions['state_roles'] == cfg['role_registry_sha256']
    periods = {}
    for uid, (use, product) in rows.items():
        if 'moisturizer' in product.get('roles', ()) and 'sunscreen' not in product.get('roles', ()):
            periods.setdefault(use['session'], []).append(uid)
    intents, bundles, registry, messages, replaced = [], [], {}, {}, set()
    for period, ids in periods.items():
        if not spec['minimum_products'] <= len(ids) <= spec['maximum_products']:
            continue
        ids.sort()
        tid = 'owned-moisturizer-plan:' + '+'.join(ids)
        key, follow = 'plan_single:' + '+'.join(ids), 'plan_feasible:' + '+'.join(ids)
        def known(uid, field):
            return value(facts_by_use.get(uid, {}), field)
        scoped = role_valid and env['context'].get('discomfort') == 'none' and env['context'].get('concern') != 'recent_breakout'
        scoped &= all(uid not in env.get('pending_uses', ()) and uid not in env.get('blocked', ()) and uid not in env.get('exceptions', ())
            and rows[uid][0].get('site') == 'face' and rows[uid][0].get('mode') == spec['sequential_mode']
            and rows[uid][0].get('co_use') == 'yes' and rows[uid][0].get('discomfort') == 'none'
            and rows[uid][0].get('instruction') == 'none' and not reviewed_role(rows[uid][1], registry_valid=role_valid)
            and rows[uid][1].get('kind') in ('actual_preserved_label','public_catalog_record','actual_public_label')
            and (rows[uid][1].get('kind') != 'actual_public_label' or rows[uid][0].get('label_match') == 'yes')
            and known(uid, 'moisturizing.comfort') == 'comfortable'
            and known(uid, 'skin.dryness') == spec['baseline_dryness'] for uid in ids)
        # Existing judges own exceptions; both B-M01 and B-M02 must permit the
        # exact current use. An unknown guard is not a complete baseline.
        gates = [g for uid in ids for g in eligibility.get(uid, ())]
        guards = tuple(sorted({uid + '|' + g['guard'] for uid in ids for g in eligibility.get(uid, ())
                               if g['value'] in (None, 'stale') and not g['hold']}))
        eligible = bool(gates) and all(g['value'] == 'ordinary' and not g['hold'] for g in gates)
        if scoped and not eligible:
            if policy:
                for guard in guards:
                    targets.setdefault(guard, Target(guard, (guard,), **policy['guard_defaults']))
            targets[tid] = Target(tid, guards, 'UNRESOLVED' if guards else 'DEFERRED', kind=spec['kind'],
                obligation='REQUIRED', tier=1, weight=spec['weight'], reason='baseline_exception_unconfirmed')
            continue
        # Stable IDs invalidate old omissions explicitly after a corrected fact.
        if not scoped:
            targets[tid] = Target(tid, status='INAPPLICABLE', kind=spec['kind'], obligation='OPTIONAL', tier=spec['tier'], weight=spec['weight'], reason='complete_comparable_baseline_not_established')
            continue
        first = value(answers, key)
        keys = ['owned_moisturize:' + uid for uid in ids]
        blocked = {k for k in keys if constraints.get(k, {}).get('placement') in ('BLOCKED','DECLINED')}
        required = first == 'unavailable' or bool(blocked)
        replaced_here = {(uid, aid) for uid in ids for aid in spec['replaced_actions']}
        forced = {k for a in actions if (a.get('target'), a['id']) not in replaced_here for k in a.get('execution_keys', ())}
        base_union = set(keys) | forced
        savings = {choice: len(base_union) > len({k} | forced) for choice, k in zip(('first','second'), keys)}
        answer = value(answers, follow) if required else first
        if required and first in ('first','second') and keys[('first','second').index(first)] not in blocked:
            answer = first
        labels = '첫 번째: ' + rows[ids[0]][1]['name'] + ' / 두 번째: ' + rows[ids[1]][1]['name']
        question(key, {**cfg['questions']['single'], 'text': cfg['questions']['single']['text'] + '\n' + labels}, 'plan_single', ids[0], ('B-M03',), eligible=not required and any(savings.values()))
        question(follow, {**cfg['questions']['feasible'], 'text': cfg['questions']['feasible']['text'] + '\n' + labels}, 'plan_feasible', ids[0], ('B-M03',), eligible=required and answer is None)
        deps = (follow,) if required and answer is None else (key, follow) if first is None and not required and any(savings.values()) else ()
        status = 'UNRESOLVED' if answer is None else 'APPLICABLE' if answer in ('first','second','neither','other_purpose','never') and not (required and answer == 'neither') else 'DEFERRED'
        if not required and not any(savings.values()):
            status = 'INAPPLICABLE'
        targets[tid] = Target(tid, deps, status, kind=spec['kind'], obligation='REQUIRED' if required else spec['obligation'], tier=1 if required else spec['tier'], weight=spec['weight'],
            valid_complete_plan=not required, omission_scope_verified=True,
            paths=((follow,),) if required and deps else ((key,), (key,follow)) if deps else (),
            paths_exhaustive=True, evidence=('B-M03',), reason='baseline_infeasible' if required else 'complete_owned_two_step_baseline')
        if deps:
            witness = next((choice for choice in ('first','second') if savings[choice]), 'first')
            witness_key = keys[('first','second').index(witness)]
            comparison(tid, (follow,) if required else (key,), 'NONE' if required else spec['materiality'], basis=cfg['version'] + (': two single-product alternatives; no reviewed burden difference' if required else ': confirmed two recurring applications vs one, conditional on reported adequacy and feasibility'),
                       outcomes=({'execution':sorted(base_union),'conditions':{key:'neither'}}, {'execution':sorted({witness_key} | forced),'conditions':{key:witness}}) if not required else
                       ({'execution':'first_owned_step','conditions':{follow:'first'}}, {'execution':'second_owned_step','conditions':{follow:'second'}}))
        intents.append(tid)
        two = tid + ':two'
        def burden(dims):
            return {'source':spec['burden_source'], 'version':cfg['version'], 'horizon':spec['horizon'],
                    'dimensions':dims, 'unknown_dimensions':spec['unknown_dimensions']}
        for uid, aid in zip(ids, keys):
            registry[aid] = {'burden':burden(spec['one_step']), 'product_id':rows[uid][1]['id'],
                             'product_version':rows[uid][1]['version'], 'scope':uid}
        # A complete AND baseline contains both concrete applications; each OR
        # alternative contains one. Reuse exact execution keys, not copy text.
        bundles.append({'id':two, 'satisfies_intents':[tid], 'all_of_actions':keys,
            'applicability':'INAPPLICABLE' if required else 'APPLICABLE', 'review_ref':'B-M03@' + cfg['version'],
            'reviewed_default':True, 'burden':burden(spec['two_steps'])})
        keep = {'never':'keep_never','neither':'keep_insufficient','other_purpose':'keep_other_purpose'}.get(first, 'keep_pair')
        messages[two] = action('keep_owned_moisturizer_pair', 'B-M03', cfg['copy'][keep], ','.join(ids),
                               ('D01',cfg['sources']['simple_care']))
        # Preserve the reviewed timing guidance for the applications retained
        # in each alternative, without resurrecting a removed application.
        timing = {a['target']: a['text'] for a in actions if a['id'] == 'keep_prompt_moisturizing'}
        for text in dict.fromkeys(timing[uid] for uid in ids if uid in timing):
            messages[two]['text'] += ' ' + text
        replaced.update(replaced_here)
        for choice, uid, aid in zip(('first','second'), ids, keys):
            bid = tid + ':one:' + choice
            messages[bid] = action('simplify_owned_moisturizer_pair', 'B-M03', cfg['copy']['single'].format(name=rows[uid][1]['name']),
                                   ','.join(ids), ('D01',cfg['sources']['simple_care']))
            if uid in timing:
                messages[bid]['text'] += ' ' + timing[uid]
            applicability = 'APPLICABLE' if answer == choice and aid not in blocked and (required or savings[choice]) else 'INAPPLICABLE' if answer in ('first','second','neither','other_purpose','never') else 'UNRESOLVED'
            bundles.append({'id':bid, 'satisfies_intents':[tid], 'all_of_actions':[aid], 'applicability':applicability,
                'review_ref':'B-M03@' + cfg['version'], 'reviewed_default':False, 'burden':burden(spec['one_step'] if savings[choice] else spec['two_steps'])})
    return intents, bundles, registry, messages, replaced
