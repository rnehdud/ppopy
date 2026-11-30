"""Purpose-scoped preview over the team's unchanged v5 rank/stop algorithm.

Existing habits use the KB action projection; catalog care uses a separately versioned local policy.
An unasked instruction is never recorded as 'none' or 'ordinary'.
"""
from copy import copy, deepcopy
from dataclasses import replace
from hashlib import sha256
from itertools import combinations
import json
from pathlib import Path

from tools.control_plane_care import gate, add_care, CARE_VERSION, CARE
from skin_engine.dev_afa import v5_adapter as legacy
from skin_engine.dev_afa.v5_policy import Question, Target, Snapshot, advance, snapshot_record
from skin_engine.kb_preview.behavior_guidance_v1 import project, policy as action_policy

PROFILE = json.loads((Path(__file__).resolve().parents[1] / 'skin_engine/config/team_preview_review.json').read_text())
DISCOMFORT = 'context.product_discomfort'
NONANSWERS = {'unknown', 'skipped', 'declined', 'not_applicable', 'conflicting'}


def value(answers, key):
    fact = answers.get(key, {})
    return fact.get('value') if fact.get('state') == 'known' else fact.get('state')


class PurposeAdapter:
    def __init__(self, bridge):
        self.bridge = bridge

    def prepare(self, env, doc):
        goal = env['context']['goal']
        if goal not in PROFILE['purposes']:
            raise ValueError('Explicit supported review purpose required')
        groups = []
        for original, base in env['groups']:
            judge = copy(original)
            judge.guard = DISCOMFORT
            judge.questions = deepcopy(original.questions)
            judge.questions['context'] = {**judge.questions['context'], 'field':DISCOMFORT,
                **PROFILE['questions']['product_discomfort']}
            judge.versions = {**judge.versions, 'preview_guard': PROFILE['guard_semantics']['product']}
            groups.append((judge, base))
        pairs = {}
        rows = env['plan_uses']
        for left, right in combinations(rows, 2):
            lu, lp = rows[left]
            ru, rp = rows[right]
            if (lu['session'] == ru['session'] and lu['site'] == ru['site'] == 'face'
                    and lp['id'] != rp['id']
                    and all(not set(p['roles']) & {'cleanser','makeup_remover','mask'} for p in (lp,rp))):
                pairs[left + ',' + right] = (left, right)
        names = dict(env['names'])
        names.update({key:' / '.join(names[uid] for uid in ids) for key,ids in pairs.items()})
        return {**env, 'groups':groups, 'names':names, 'preview_pairs':pairs, 'preview_doc':doc, 'preview_goal':goal}

    def contract(self, env, policy):
        return {**legacy.contract(env, policy), 'preview_purpose':env['preview_goal'],
                'preview_adapter':sha256(Path(__file__).read_bytes()).hexdigest(),
                'catalog_care':CARE_VERSION, 'catalog_care_policy':sha256(json.dumps(CARE,sort_keys=True).encode()).hexdigest(),
                'catalog_care_hash':sha256(Path(__file__).with_name('control_plane_care.py').read_bytes()).hexdigest()}

    def snapshot(self, env, answers, *, policy, versions, include_plan=True):
        gate_view, gate_pending = gate(env, answers, versions, PROFILE['questions']['global_safety'])
        if gate_pending:
            return gate_view
        goal = env['preview_goal']
        topics = PROFILE['purposes'][goal]['topics']
        groups = [(j,b) for j,b in env['groups'] if j.topic in topics]
        focus = value(answers, 'preview.comfort_focus')
        pair = value(answers, 'preview.pair_focus')
        selected_pair = env['preview_pairs'].get(pair, ())
        if goal == 'comfort':
            groups = [(j,b) for j,b in groups if b['target'] == focus]
        # Existing global safety/state gates run even for a narrower purpose.
        scoped = {**env, 'groups':groups,
                  'removal_suns':env['removal_suns'] if goal == 'detail' else {}}
        view = legacy.snapshot(scoped, answers, policy=policy, versions=versions, include_plan=include_plan)
        if gate_view is not None:
            view.questions.update(gate_view.questions)
            view.targets.update(gate_view.targets)
        if 'safety' in view.questions:
            view.questions['safety'] = replace(view.questions['safety'], **PROFILE['questions']['global_safety'])
        if env.get('memory_risks'):
            return Snapshot({}, {'remembered-risk':Target('remembered-risk',status='DEFERRED')},
                withheld=[env['memory_safety_hold']], versions=versions)
        if (view.global_safety_rule or ('safety' in view.questions and value(answers,'safety') != 'ordinary')):
            return view

        def ask(key, spec, scope=None, *, tier=1):
            current = value(answers, key)
            view.questions[key] = Question(key, spec['text'], spec['choices'], spec.get('cost',1), scope,
                eligible=key not in answers, source='preview:' + PROFILE['version'])
            view.targets['preview:' + key] = Target('preview:' + key, (key,) if current is None else (),
                'UNRESOLVED' if current is None else 'DEFERRED' if current in NONANSWERS else 'APPLICABLE', tier=tier)
            return current

        nonanswers = {'unknown':'잘 모르겠어요','skipped':'건너뛰기'}
        if goal == 'comfort':
            ask('preview.comfort_focus', {**PROFILE['questions']['comfort_focus'],
                'choices':{**{uid:env['names'][uid] for uid in env['plan_uses']}, **nonanswers}}, tier=0)
            if focus not in env['plan_uses']:
                view.withheld = ['살펴볼 제품을 아직 고르지 않아 제품별 사용 변경은 판단하지 않았어요.']
                return view
        if goal == 'combination':
            # No general per-product habit targets for a combination-only check.
            view.targets.pop('routine-scope', None)
            if not env['preview_pairs']:
                view.withheld.append('같은 회차에 함께 바르는 것으로 확인할 두 제품이 목록에 없어요. 조합 전체가 적절하다는 뜻은 아니에요.')
                return view
            ask('preview.pair_focus', {**PROFILE['questions']['pair_focus'],
                'choices':{**{key:env['names'][key] for key in env['preview_pairs']}, **nonanswers}}, tier=0)
            if not selected_pair:
                view.withheld.append('확인할 두 제품을 고르지 않아 함께 바르는 방법은 판단하지 않았어요.')
                return view

        selected = set(selected_pair) if goal == 'combination' else {focus} if goal == 'comfort' else set(env['plan_uses']) if env['preview_doc'].get('preview_catalog') else {b['target'] for _,b in groups}
        guarded = {}
        for uid in selected:
            bases = [base for _,base in env['groups'] if base['target'] == uid]
            known_hold = uid in env['exceptions'] or uid in env['blocked'] or any(b.get('hold') for b in bases)
            if known_hold:
                guarded[uid] = False
                view.withheld.append(env['names'][uid] + ': 등록된 불편·개별 지시 또는 사용 조건이 있어 일반적인 사용 변경을 보류해요.')
                continue
            answer = ask(uid + '|' + DISCOMFORT, PROFILE['questions']['product_discomfort'], uid, tier=0)
            guarded[uid] = answer == 'ordinary'
            if answer == 'exception':
                view.withheld.append(env['names'][uid] + ': 불편을 느낀다고 답해 일반적인 사용 변경을 보류해요. 불편이 계속되거나 심해지면 상담을 받아 주세요.')

        add_care(env, answers, view, guarded, selected, ask, DISCOMFORT)

        # This copy contains only exact reported observations. It is never saved
        # as the routine, and no instruction/label-compliance answer is inserted.
        reported = deepcopy(env['preview_doc'])
        for key, fact in answers.items():
            if '|' not in key:
                continue
            uid, field = key.split('|',1)
            if uid in selected and field in self.bridge.app_policy['fields']:
                reported.setdefault('app_observations',{}).setdefault(uid,{})[field] = deepcopy(fact)
        extra_cards = set()
        for uid in sorted(selected):
            if not guarded.get(uid):
                continue
            roles = env['plan_uses'][uid][1]['roles']
            fields = []
            if goal == 'detail' and 'cleanser' in roles:
                fields.append('method.water_temperature')
                gentle = next(r for r in action_policy()['actions'] if r['id']=='keep_gentle_cleanse')
                if all(value(answers,uid+'|'+field) in values for field,values in gentle['when'].items() if field!='method.tools'):
                    fields.append('method.tools')
                extra_cards.update(('B-C01','B-C02'))
            if goal in ('detail','comfort') and 'moisturizer' in roles:
                fields.append('skin.dryness')
                if value(answers,uid+'|skin.dryness') == 'none':
                    fields.append('moisturizing.comfort')
                extra_cards.add('B-M02')
            for field in fields:
                text, choices = self.bridge.app_policy['fields'][field]
                ask(uid+'|'+field, {'text':text,'choices':{**choices,**nonanswers}}, uid)

        if goal == 'combination' and all(guarded.get(uid) for uid in selected_pair):
            mode = ask('preview.pair_mode', PROFILE['questions']['pair_mode'], pair)
            if mode in ('sequential','palm_mix','container_mix'):
                changes = {}
                for uid in selected_pair:
                    changes['uses.'+uid+'.mode'] = mode
                    if mode != 'sequential':
                        changes['uses.'+uid+'.mix_group'] = 'preview-explicit-pair'
                    else:
                        flow = ask(uid+'|application.flow', PROFILE['questions']['flow'], uid)
                        if flow is not None:
                            changes['uses.'+uid+'.flow'] = flow
                reported = self.bridge.edit(reported, changes)
                extra_cards.update(('B-I02','B-G04'))
            elif mode == 'separate':
                view.withheld.append('선택한 두 제품은 같은 회차에 함께 쓰지 않는다고 답해 병용 안내를 적용하지 않았어요.')

        if extra_cards:
            evaluated = self.bridge.evaluate(reported)
            for item in project(evaluated):
                if not set(item['card_ids']) & extra_cards or not all(guarded.get(uid) for uid in item['use_ids']):
                    continue
                view.actions.append({'id':item['action_id'], 'target':','.join(item['use_ids']),
                    'card':item['card_ids'][0], 'text':item['action'], 'evidence':item['source_ids'],
                    'fields':{o['field']:o['reference'] for o in item['observations']}})
        if goal == 'combination':
            combined = {}
            for action in view.actions:
                key = (action['id'], action['text'])
                if key not in combined:
                    combined[key] = {**action, 'target':action.get('target'), 'fields':{}}
                entry = combined[key]
                scopes = [s for target in (entry['target'],action.get('target')) for s in (target or '').split(',') if s]
                entry['target'] = ','.join(dict.fromkeys(scopes)) or None
                entry['fields'].update({str(action.get('target'))+'|'+field:ref for field,ref in action.get('fields',{}).items()})
            view.actions = list(combined.values())
        precaution_scopes={a.get('target') for a in view.actions if a['id']=='prefer_fragrance_free'}
        view.actions=[a for a in view.actions if not (a['id'].startswith('keep') and a.get('target') in precaution_scopes)]
        view.actions = list({(a.get('target'),a['id']):a for a in view.actions}.values())
        view.withheld = list(dict.fromkeys(view.withheld))
        return view

    def select(self, env, answers, *, policy, budget, stopped=False, prior_omissions=(), versions=None):
        view = self.snapshot(env, answers, policy=policy, versions=versions)
        view.plan.setdefault('editable_actions', [])
        result = advance(view, policy=policy, budget=budget, stopped=stopped,
                         prior_omissions=prior_omissions)
        result['snapshot'] = snapshot_record(view)
        result['snapshot']['scope_contract'] = policy['coverage']
        return result
