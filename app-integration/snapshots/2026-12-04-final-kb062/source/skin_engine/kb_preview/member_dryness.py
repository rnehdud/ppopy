"""One reported face episode per review, using the already prepared routine."""
from functools import lru_cache
from hashlib import sha256
from itertools import combinations
from pathlib import Path

from ..config_loader import load
from ..dev_afa.v5_plan import build_plan
from ..dev_afa.v5_policy import Comparison, Question, Snapshot, Target, advance, snapshot_record
from ..dev_afa.v5_state_plans import reviewed_role
from .app_bridge import digest
from .behavior_guidance_v1 import policy as behavior_policy
from .member_review_questions import POLICY as SAFETY, pair as guard_keys
from .postwash_catalog import _base_review, evaluate_catalog_episode
from .engine import RUNTIME

POLICY = load('member_dryness_episode')
PHASE = 'skin.dryness_episode'
PERIODS = POLICY['periods']
NONANSWERS = POLICY['nonanswers']
WASH = {
    'towel': ('method.drying', 'rubbing_strongly', 'pat_dry'),
    'rub': ('method.friction', 'strong', 'reduce_rubbing'),
    'hot': ('method.water_temperature', 'hot', 'reduce_hot_water'),
    'delay': ('moisturizing.after_wash_delay', 'until_completely_dry', 'moisturize_before_dry'),
}


@lru_cache(maxsize=1)
def binding():
    return digest([sha256(Path(__file__).read_bytes()).hexdigest(), POLICY, behavior_policy(), RUNTIME,
                   load('cleanser_formulation_review'), sha256(Path(__file__).with_name('postwash_catalog.py').read_bytes()).hexdigest(),
                   load('member_catalog_pair_review'), load('afa_v5_state_plans'), SAFETY])


@lru_cache(maxsize=1)
def rules():
    kb = behavior_policy()
    return {r['id']: r for r in [*kb['actions'], *kb.get('use_actions', [])]}


def value(answers, key):
    fact = answers.get(key, {})
    return fact.get('value') if fact.get('state') == 'known' else fact.get('state')


def context(env, doc, bridge):
    """Keep same-period candidates; the phase/product answer establishes exposure."""
    from .member_product_facts import selected
    catalog = selected(doc)
    periods = {p: {} for p in PERIODS}
    for uid, (use, product) in env['plan_uses'].items():
        if use['site'] != 'face' or (product.get('kind') == 'actual_public_label' and use.get('label_match') != 'yes'):
            continue
        facts = catalog.get(product['id'], {})
        roles = set(facts.get('care_roles', ())) if facts.get('formula_verified') else set()
        if 'bha_exfoliating' in roles:
            roles.add('salicylic_exfoliating')
        periods[use['session']][uid] = (use, product, facts, roles)
    observed = {}
    for _, base in env['groups']:
        for field, fact in base['facts'].items():
            if fact.get('source') == 'user_report':
                observed[base['target'] + '|' + field] = fact
    return dict(periods=periods, observed=observed, water=doc.get('morning_water_only') is True,
                pairs=bridge.engine.legacy.kb['combination_policy']['pairs'])


def leave_on(row):
    _, product, facts, _ = row
    return (product.get('category') not in ('sunscreen', 'cleanser') and
            (product.get('category') in ('toner', 'serum', 'cream', 'moisturizer', 'lotion')
             or bool({'moisturizer', 'hydrating_toner'} & set(product['roles'])) or bool(facts.get('care_roles'))))


def active_kind(row):
    roles = row[3]
    if not leave_on(row):
        return None
    if 'retinoid' in roles:
        return 'retinoid'
    if roles & {'aha_exfoliating', 'bha_exfoliating', 'pha_exfoliating', 'lha_exfoliating'}:
        return 'exfoliant'
    return None


def pair_card(left, right, rules):
    if (left[1]['id'] == right[1]['id'] or left[0].get('co_use') == 'no'
            or right[0].get('co_use') == 'no' or not left[3] or not right[3]):
        return None
    return next((r['card_id'] for r in rules if
                 (r['left'] in left[3] and r['right'] in right[3]) or
                 (r['right'] in left[3] and r['left'] in right[3])), None)


class Episode:
    def __init__(self, env, answers, versions):
        self.env = env
        self.answers = answers
        self.data = env['dryness_episode']
        self.view = Snapshot({}, {}, versions=versions or {})
        self.refs = {PHASE: PHASE}

    def ask(self, key, text, choices, card, scope=None):
        options = {**choices, **NONANSWERS}
        self.view.questions[key] = Question(key, text, options, 1, scope, (card,), source=POLICY['version'])
        self.view.targets[key] = Target(key, (key,), scope=scope, evidence=(card,))
        self.view.comparisons = (Comparison('compare:' + key, key, (key,), 'NONE',
                                             basis='finite conditional guidance', version=POLICY['version']),)

    def halt(self, text, *, safety=False):
        self.view.withheld.append(text)
        self.view.targets['dryness-unresolved'] = Target('dryness-unresolved', status='DEFERRED')
        if safety:
            self.view.global_safety_rule = 'existing_worsening_or_individual_instruction'

    def action(self, action, card, text, scope=None, extra_sources=()):
        sources = self.env['cards'][card]['evidence']['source_ids']
        self.view.actions.append(dict(id=action, card=card, text=text, target=scope,
                                      fields=dict(self.refs), evidence=[*sources, *extra_sources]))

    def existing_action(self, action, period, scope=None):
        rule = rules()[action]
        self.action(action, rule['card'], PERIODS[period] + '에는 ' + rule['text'], scope)

    def postwash(self, facts, product=None):
        # The reported wash episode and the safety gate above establish scope.
        # A registered product becomes exposure only after an explicit answer.
        episode = dict(scope=dict(confirmed_current_face_episode=True,
                                   safety_disposition='ordinary_confirmed', population_scope='adult_face'),
                       facts={'skin.dryness_pattern': {'reported_phases': ['after_wash_before_leave_on']}, **facts},
                       product_ref={k: product[k] for k in ('id', 'version')} if product else {})
        products = {product['id']: product} if product else {}
        return evaluate_catalog_episode(episode, products=products)

    def wash_action(self, action, period, scope=None):
        if action == 'moisturize_before_dry':
            self.existing_action(action, period, scope)
            return
        # Translate the established app vocabulary without conflating rubbing
        # during washing with towel drying, or using time to infer either.
        field, trigger, _ = next(row for row in WASH.values() if row[2] == action)
        trigger = 'rub_with_towel' if action == 'pat_dry' else trigger
        if action in self.postwash({field: trigger})['actions']:
            self.existing_action(action, period, scope)

    def run(self):
        env = self.env
        if env['exceptions'] or env['blocked']:
            self.halt(POLICY['hold'], safety=True)
            return
        if any(value(self.data['observed'], key) in ('persistent_pain', 'persistent_stinging', 'severe_persistent')
               for key in self.data['observed']):
            self.halt(POLICY['hold'], safety=True)
            return
        if env['context'].get('discomfort') != 'none':
            key = guard_keys('safety')[0]
            safe = value(self.answers, key)
            if safe is None:
                self.ask(key, SAFETY['global_questions'][SAFETY['fields'][0]], SAFETY['choices'], 'B-G07')
                return
            if safe != 'ordinary':
                self.halt(POLICY['hold'], safety=safe == 'exception')
                return
            self.refs[key] = key
        phases = {}
        delayed = {}
        for period, rows in self.data['periods'].items():
            if rows or (period == 'morning' and self.data['water']):
                phases[period + '_wash'] = PERIODS[period] + ' 세안 후, 제품을 바르기 전'
            if any(leave_on(row) for row in rows.values()):
                phases[period + '_care'] = PERIODS[period] + '에 제품을 바르던 중이나 바른 뒤'
            delayed.update({uid: period for uid, row in rows.items() if active_kind(row)})
        if delayed:
            phases['later'] = POLICY['later_phase']
        phase = value(self.answers, PHASE)
        if not phases or (phase is not None and phase not in phases):
            self.halt(POLICY['uncertain'])
        elif phase is None:
            self.ask(PHASE, POLICY['phase'], {**phases, 'other': POLICY['other_phase']}, 'B-C02')
        elif phase == 'later':
            key = 'routine.dryness_preceding_product'
            uid = value(self.answers, key)
            if uid is None:
                options = {k: self.env['names'][k] for k in delayed}
                self.product_question(key, POLICY['later_product'], options)
            elif uid in delayed:
                self.refs[key] = key
                period = delayed[uid]
                self.application(period, self.data['periods'][period], uid)
            else:
                self.halt(POLICY['uncertain'])
        else:
            period, stage = phase.split('_')
            rows = self.data['periods'][period]
            if stage == 'wash':
                self.wash(period, rows)
            else:
                self.care(period, rows)

    def wash(self, period, rows):
        # A period-wide answer about the towel never asserts which cleanser was used.
        key = 'method.' + period + '.wash_method'
        choices = {}
        for choice, (field, trigger, action) in WASH.items():
            role = 'moisturizer' if choice == 'delay' else 'cleanser'
            uses = [uid for uid, (_, p, _, _) in rows.items() if role in p['roles']]
            if choice == 'delay' and (not uses or any(rows[u][1].get('facts', {}).get(
                    'product.instructions', {}).get('value') == 'apply_to_dry_skin' for u in uses)):
                continue
            if len(uses) == 1:
                ref = uses[0] + '|' + field
                answer = value(self.answers, ref)
                if answer is None:
                    answer = value(self.data['observed'], ref)
                if answer == trigger:
                    self.refs[ref] = ref
                    self.wash_action(action, period, uses[0])
                if answer is not None and answer != 'stale':
                    continue
            choices[choice] = POLICY['wash_choices'][choice]
        if self.view.actions:
            return
        answer = value(self.answers, key)
        if choices and answer is None:
            self.ask(key, POLICY['wash'], {**choices, 'gentle': POLICY['wash_choices']['gentle']}, 'B-C02')
        elif answer in choices:
            self.refs[key] = key
            self.wash_action(WASH[answer][2], period)
        elif answer in NONANSWERS:
            self.halt(POLICY['uncertain'])
        else:
            self.cleanser_contact(period, rows)

    def cleanser_contact(self, period, rows):
        seed, _ = _base_review()
        contract = seed['dryness_concern_contract']
        reviewed = contract['product_context']['reviewed_formulations']
        candidates = {uid: p for uid, (_, p, _, _) in rows.items() if 'cleanser' in p['roles']
                      and p.get('version') and reviewed.get(p['id'], {}).get('version') == p['version']}
        if not candidates:
            self.view.withheld.append(POLICY['unchanged'])
            return
        spec = POLICY['postwash']
        key = 'routine.' + period + '.postwash_cleanser'
        uid = value(self.answers, key)
        if uid is None:
            self.ask(key, spec['product_question'], {**{k: p['name'] for k, p in candidates.items()},
                                                   'unused': spec['no_product']}, 'B-C03')
            return
        if uid not in candidates:
            self.halt(POLICY['uncertain'])
            return
        self.refs[key] = key
        product = candidates[uid]
        facts = {}
        field = contract['contact_duration']['behavior_field']
        contact_key = uid + '|' + field
        contact = value(self.answers, contact_key)
        if contact is None:
            self.ask(contact_key, contract['contact_duration']['question'], spec['contact_choices'], 'B-C03', uid)
            return
        if contact not in ('spread_then_rinse', 'prolonged_rubbing', 'intentional_wait'):
            self.halt(POLICY['uncertain'])
            return
        facts[field] = contact
        self.refs[contact_key] = contact_key
        result = self.postwash(facts, product)
        if 'gently_spread_then_rinse' in result['actions']:
            self.action('gently_spread_then_rinse', 'B-C03', self.env['cards']['B-C03']['recommendation']['on_known_difference'], uid)
            return
        friction_key = uid + '|method.friction'
        friction = value(self.answers, friction_key)
        if friction is None:
            friction = value(self.data['observed'], friction_key)
        if friction is None or friction == 'stale':
            question = next(q for q in contract['candidate_questions'] if q['id'] == 'wash_friction')
            self.ask(friction_key, question['question'], spec['friction_choices'], 'B-C02', uid)
            return
        if friction not in spec['friction_choices']:
            self.halt(POLICY['uncertain'])
            return
        self.refs[friction_key] = friction_key
        facts['method.friction'] = friction
        if 'reduce_rubbing' in self.postwash(facts, product)['actions']:
            self.existing_action('reduce_rubbing', period, uid)
            return
        recurrence_key = uid + '|skin.same_cleanser_recurrence'
        recurrence = value(self.answers, recurrence_key)
        if recurrence is None:
            self.ask(recurrence_key, spec['recurrence_question'], spec['recurrence_choices'], 'B-C04', uid)
            return
        if recurrence != 'reported_repeatedly':
            self.halt(POLICY['uncertain'] if recurrence in NONANSWERS else POLICY['unchanged'])
            return
        self.refs[recurrence_key] = recurrence_key
        facts['skin.dryness_pattern'] = dict(reported_phases=[contract['after_wash_phase']], same_cleanser_recurrence=recurrence)
        choice_key = uid + '|constraints.decision_context'
        choice = value(self.answers, choice_key)
        if choice is None:
            question = next(q for q in contract['candidate_questions'] if q['id'] == 'compare_cleanser')
            if 'constraints.decision_context' in self.postwash(facts, product)['candidate_fields']:
                self.ask(choice_key, question['question'], spec['comparison_choices'], 'B-C04', uid)
            return
        self.refs[choice_key] = choice_key
        facts['constraints.decision_context'] = choice
        result = self.postwash(facts, product)
        if 'offer_gentle_cleanser_comparison' in result['actions']:
            self.action('offer_gentle_cleanser_comparison', 'B-C04',
                        result.get('comparison_explanation') or spec['comparison_text'], uid)
        else:
            self.view.withheld.append(POLICY['unchanged'])

    def care(self, period, rows):
        key = 'routine.' + period + '.dryness_product'
        options = {uid: row[1]['name'] for uid, row in rows.items() if leave_on(row)}
        uid = value(self.answers, key)
        if uid is None:
            self.product_question(key, POLICY['product'], options)
            return
        if uid == 'sequence':
            self.refs[key] = key
            self.sequence(period, {k:rows[k] for k in options})
            return
        if uid not in options:
            self.halt(POLICY['uncertain'])
            return
        self.refs[key] = key
        self.application(period, rows, uid)

    def product_question(self, key, text, options):
        if len(options) == 1:
            uid, name = next(iter(options.items()))
            self.ask(key, POLICY['single_product'].format(name=name), {uid: POLICY['used'], 'unused': POLICY['unused']}, 'B-G07')
        else:
            self.ask(key, text, {**options, 'sequence': POLICY['sequence'], 'other': POLICY['other_product']}, 'B-G07')

    def sequence(self, period, rows):
        # No individual attribution is possible. One reviewed, answerable pair
        # can still change guidance without asking the member to select a culprit.
        pairs = ((left, right, card) for left, right in combinations(rows, 2)
                 if (card := pair_card(rows[left], rows[right], self.data['pairs'])))
        match = next(pairs, None)
        if not match or next(pairs, None):
            self.halt(POLICY['uncertain'])
            return
        left, right, card = match
        key = 'routine.' + period + '.layered_pair'
        result = value(self.answers, key)
        if result is None:
            text = POLICY['sequence_pair'].format(left=rows[left][1]['name'], right=rows[right][1]['name'])
            self.ask(key, text, {'yes':'겹쳐 발랐어요', 'no':POLICY['no_pair']}, card)
        elif result == 'yes':
            self.refs[key] = key
            self.action('avoid_confirmed_layering', card, load('member_catalog_pair_review')['checks'][card], left + ',' + right)
        else:
            self.halt(POLICY['uncertain'])

    def application(self, period, rows, uid):
        use, product, facts, roles = rows[uid]
        kind = active_kind(rows[uid])
        response = uid + '|skin.dryness_application_response'
        state = value(self.answers, response)
        if state is None:
            choices = dict(POLICY['response_choices'])
            if kind:
                choices = {**POLICY['active_choices'], **{k:v for k,v in choices.items() if k != 'tight'}}
            exact = POLICY['affected_site_formulae'].get(product['id'], {})
            if (exact.get('version') == product.get('version') and exact.get('care_role') in roles
                    or reviewed_role(product) in load('afa_v5_state_plans')['restricted_roles']):
                choices['affected_site'] = POLICY['affected_site']
            self.ask(response, POLICY['active_response' if kind else 'response'], choices, 'B-G07', uid)
            return
        self.refs[response] = response
        if state in ('worsening', 'individual'):
            self.halt(POLICY['hold'], safety=True)
            return
        if state == 'affected_site':
            self.action('pause_state_additional_care', 'B-G07', load('afa_v5_state_plans')['copy']['pause'], uid)
            return
        if state in ('irritated', 'uncomfortable', 'repeated_tight'):
            copy = POLICY['action_text']
            text = copy['pause_uncomfortable_cosmetic'] if state == 'irritated' else copy['pause_dryness']
            self.action('pause_uncomfortable_cosmetic', 'B-G07', text, uid)
            if facts.get('fragrance_present') is True:
                self.action('prefer_fragrance_free_next', 'B-G01', POLICY['action_text']['prefer_fragrance_free_next'], uid)
            return
        if kind and state in ('started', 'increased'):
            text = POLICY['active_copy'][kind] + ' ' + POLICY['active_copy'][state]
            self.action('review_active_dryness_' + state, 'B-G02', text, uid, (POLICY['active_sources'][kind],))
        elif state not in ('tight', 'comfortable'):
            self.halt(POLICY['uncertain'])
            return
        if state == 'tight' and ('hydrating_toner' in product['roles'] or product.get('category') == 'toner' and not roles) and not product.get('application_instruction'):
            if 'hydrating_toner' in product['roles'] and use.get('action') == 'wipe' and use.get('friction') in ('strong', 'repeated'):
                self.existing_action('reduce_repeated_wiping', period, uid)
                return
            if use.get('action') not in ('spread', 'attach', 'rinse') and use.get('friction') not in ('gentle', 'light'):
                wipe = uid + '|method.toner_application'
                mode = value(self.answers, wipe)
                if mode is None:
                    self.ask(wipe, POLICY['wipe'], POLICY['wipe_choices'], 'B-G05', uid)
                    return
                if mode == 'repeated':
                    self.refs[wipe] = wipe
                    self.existing_action('reduce_repeated_wiping', period, uid)
                    return
                if mode in NONANSWERS:
                    self.halt(POLICY['uncertain'])
                    return
        matches = {other: card for other, row in rows.items() if (card := pair_card(rows[uid], row, self.data['pairs']))}
        if matches:
            pair_key = uid + '|routine.layered_with'
            other = value(self.answers, pair_key)
            if other is None:
                labels = {ref: rows[ref][1]['name'] for ref in matches}
                self.ask(pair_key, POLICY['pair'], {**labels, 'none': POLICY['no_pair']}, next(iter(matches.values())), uid)
                return
            if other in matches:
                self.refs[pair_key] = pair_key
                card = matches[other]
                self.action('avoid_confirmed_layering', card, load('member_catalog_pair_review')['checks'][card], uid + ',' + other)
                return
            if other in NONANSWERS:
                self.halt(POLICY['uncertain'])
                return
        if state == 'comfortable':
            self.action('keep_comfortable_product', 'B-G07', POLICY['action_text']['keep_comfortable_product'], uid)
        elif kind and state == 'tight':
            self.action('review_active_dryness_tight', 'B-G02',
                        POLICY['active_copy'][kind] + ' ' + POLICY['active_copy'][state], uid,
                        (POLICY['active_sources'][kind],))
        elif not self.view.actions:
            self.view.withheld.append(POLICY['unchanged'])


def snapshot(env, answers, *, policy=None, versions=None, include_plan=True):
    # Existing memory and eye gates retain their original questions and semantics.
    from .member_review_questions import combined
    if (env.get('blocked_prior_instructions') or env.get('memory_risks') and
            value({'guard': combined(answers, env['memory_risk_keys'], env['review_day']) or {}}, 'guard') != 'ordinary'):
        from ..dev_afa.review_questions_adapter import snapshot as prior_snapshot
        return prior_snapshot(env, answers, policy=policy, versions=versions, include_plan=include_plan)
    episode = Episode(env, answers, versions)
    episode.run()
    view = episode.view
    if include_plan:
        labels = {str(a['target']) + ':' + a['id']: a for a in view.actions}
        registry = {k: {'burden': {'source': 'UNKNOWN', 'dimensions': {}, 'horizon': 'current_review'}} for k in labels}
        bundles = [dict(id=k, satisfies_intents=[k], all_of_actions=[k], applicability='APPLICABLE',
                        review_ref=a['card'], reviewed_default=True) for k, a in labels.items()]
        plan = build_plan(list(labels), bundles, registry, placements=env.get('plan_constraints'))
        plan['editable_actions'] = [{'action_key': k, 'text': a['text']} for k, a in labels.items()]
        plan['presentation'] = [{**a, 'text': labels[a['action_key']]['text'], 'selected': True} for a in plan['assignments']]
        view.plan = plan
    return view


def select(env, answers, *, policy=None, budget=None, stopped=False, prior_omissions=(), versions=None):
    view = snapshot(env, answers, policy=policy, versions=versions)
    if not view.plan:
        view.plan = dict(status='NEEDS_INFO', assignments=[], presentation=[], editable_actions=[])
    result = advance(view, policy=policy, budget=budget, stopped=stopped, prior_omissions=prior_omissions)
    result['snapshot'] = snapshot_record(view)
    result['snapshot']['scope_contract'] = POLICY['version']
    return result
