"""Actual catalog/KB relations with nonpersonal, explicit user observations."""
from copy import deepcopy
from datetime import datetime, timezone
import json

import pytest

from skin_engine.dev_afa import v5_adapter, v5_policy, v5_state_plans
from skin_engine.dev_afa.decision import observation
from skin_engine.kb_preview import member_afa
from skin_engine.kb_preview.app_bridge import AppBridge, digest
from skin_engine.member_sheet_catalog import connect

RETINOL = 'SHEET-SKINCARE-CRM-0004-81152ec8faf1642f'
MOISTURIZERS = ['official-lead-celimax-52', 'SHEET-SKINCARE-CRM-0026-9ffeca51611015be']
PAIR = 'r1~morning+r2~morning'
TARGET = 'owned-moisturizer-plan:' + PAIR
QUESTION = 'plan_single:' + PAIR
FOLLOW = 'plan_feasible:' + PAIR


@pytest.fixture(scope='module')
def bridge():
    return connect(AppBridge())


def document(bridge, ids, *, discomfort='none', concern='none'):
    items = [dict(id=pid, name=bridge.engine.catalog[pid]['name'], frequency='7') for pid in ids]
    draft = bridge.from_portfolio({'revision':1, 'portfolio': {'version':'1.2.0', 'products':items,
        'periods':{'am':ids,'pm':[]}}}, date_key='2026-11-29')
    doc = bridge.confirm(draft)
    changes = {'context.discomfort':discomfort,'context.concern':concern,'context.goal':'review'}
    for i in range(1,len(ids)+1):
        changes.update({f'uses.r{i}~morning.{f}':v for f,v in {'mode':'sequential','co_use':'yes','instruction':'none'}.items()})
    doc = bridge.edit(doc, changes)
    doc['app_observations'] = {f'r{i}~morning':{k:observation(v,0,at='2026-11-29') for k,v in {
        'skin.dryness':'none','moisturizing.comfort':'comfortable','moisturizing.after_wash_delay':'while_slightly_damp',
        'dose.proxy_amount':'according_to_label'}.items()} for i in range(1,len(ids)+1)}
    doc.update(catalog_sha256=digest(bridge.engine.catalog), product_versions={pid:bridge.engine.catalog[pid]['version'] for pid in ids})
    member_afa.begin(doc, datetime(2026,11,29,2,tzinfo=timezone.utc), concern, policy_version=member_afa.ADAPTIVE_VERSION)
    return doc


def snap(bridge, doc, **bank):
    env = member_afa._environment(bridge, doc)
    answers = {k:observation(v,i,at='2026-11-29') for i,(k,v) in enumerate(bank.items(),1)}
    return v5_adapter.snapshot(env, answers)


def pair_bank(**extra):
    return {**{f'r{i}~morning|context.ordinary_moisturizer':'ordinary' for i in (1,2)}, **extra}


def test_Q08_state_pause_without_new_product_or_culprit(bridge):
    doc = document(bridge, [RETINOL, MOISTURIZERS[0]], discomfort='current')
    s = snap(bridge, doc, safety='ordinary', **{'state.face':'irritated','state_use:r1~morning':'yes'})
    assert s.targets['state-pause:r1~morning'].status == 'APPLICABLE'
    paused = [a for a in s.actions if a['id']=='pause_state_additional_care']
    assert [a['target'] for a in paused] == ['r1~morning']
    assert any(a['id']=='state_basic_functions' for a in s.actions)
    assert not any(a['target']=='r1~morning' and a['id'].startswith('keep') for a in s.actions)
    assert not any('breakout_product' in k for k in s.questions)
    assert not any(q.eligible and q.scope=='r1~morning' for q in s.questions.values())


@pytest.mark.parametrize('state', ['none','bumps_only'])
def test_Q09_bumps_alone_do_not_stop_functional_or_niacinamide_cream(bridge,state):
    s = snap(bridge, document(bridge,[RETINOL,MOISTURIZERS[0]],discomfort='current'), safety='ordinary', **{'state.face':state})
    assert not any(a['id']=='pause_state_additional_care' for a in s.actions)
    assert s.targets['state-face'].status == 'INAPPLICABLE'


@pytest.mark.parametrize('answer, status', [('no','INAPPLICABLE'),('individual','DEFERRED'),('unknown','DEFERRED'),('skipped','DEFERRED')])
def test_Q10_affected_site_instruction_and_nonanswer(bridge,answer,status):
    s=snap(bridge,document(bridge,[RETINOL],discomfort='current'),safety='ordinary',**{'state.face':'broken','state_use:r1~morning':answer})
    assert s.targets['state-pause:r1~morning'].status==status
    assert not any(a['id']=='pause_state_additional_care' for a in s.actions)
    assert not s.questions['state_use:r1~morning'].eligible


def test_Q10_known_individual_instruction_never_overridden(bridge):
    doc=document(bridge,[RETINOL],discomfort='current')
    doc=bridge.edit(doc,{'uses.r1~morning.instruction':'individual_plan'})
    s=snap(bridge,doc,safety='ordinary',**{'state.face':'irritated','state_use:r1~morning':'yes'})
    assert s.targets['state-pause:r1~morning'].status=='DEFERRED'
    assert not any(a['id']=='pause_state_additional_care' for a in s.actions)


def test_state_unknown_missing_role_and_wrong_version_are_local(bridge):
    doc=document(bridge,[RETINOL,MOISTURIZERS[0]],discomfort='current')
    doc=bridge.edit(doc,{'uses.r2~morning.discomfort':'none'})
    doc['app_observations']['r2~morning'].pop('skin.dryness')
    env=member_afa._environment(bridge,doc)
    env['plan_uses']['r1~morning'][1]['version']='changed'
    s=v5_adapter.snapshot(env,{'safety':observation('ordinary',1),'state.face':observation('broken',2)})
    assert s.targets['state-pause:r1~morning'].status=='UNSUPPORTED'
    assert any(q.eligible and q.scope=='r2~morning' for q in s.questions.values())
    unknown=snap(bridge,doc,safety='ordinary',**{'state.face':'unknown'})
    assert unknown.targets['state-face'].status=='DEFERRED'
    assert not unknown.questions['state.face'].eligible


def test_global_severity_stops_before_general_changes(bridge):
    s=snap(bridge,document(bridge,[RETINOL],discomfort='current'),safety='worsening')
    out=v5_policy.advance(s)
    assert not out['decisions'] and out['control']=='STOP'
    assert out['judgment']['status']!='COMPLETE'


def test_real_optional_G0_G1_and_material_cost(bridge):
    s=snap(bridge,document(bridge,MOISTURIZERS),**pair_bank())
    t=s.targets[TARGET]
    assert t.obligation=='OPTIONAL' and t.valid_complete_plan
    assert sum(s.questions[q].cost for q in t.questions)==6  # finite current + potential followup
    assert t.kind=='PLAN_CHOICE' and s.plan['status']=='READY'
    g0=v5_policy.advance(s,rank='P0',gate='G0')
    g1=v5_policy.advance(s,rank='P0',gate='G1')
    assert TARGET in g0['acquisition']['optional_omissions']
    assert TARGET not in g1['acquisition']['optional_omissions']
    assert g1['question']['id']==QUESTION
    assert v5_policy.advance(s,rank='P1',gate='G1')['question']['id']==QUESTION
    assert g1['judgment']['status']=='COMPLETE' and not g1['acquisition']['all_target_resolved']


@pytest.mark.parametrize('answer', ['first','second'])
def test_complete_plan_selects_one_and_does_not_display_both_options(bridge,answer):
    s=snap(bridge,document(bridge,MOISTURIZERS),**pair_bank(**{QUESTION:answer}))
    assert TARGET+':one:'+answer in s.plan['selected_bundle_refs']
    assert TARGET+':two' not in s.plan['selected_bundle_refs']
    assert any(a['id']=='simplify_owned_moisturizer_pair' for a in s.actions)
    assert not any(a['id']=='keep_owned_moisturizer_pair' for a in s.actions)
    omitted='r2~morning' if answer=='first' else 'r1~morning'
    assert not any(a['target']==omitted and a['id'].startswith('keep') for a in s.actions)
    assert not any(a['action_key'].startswith(omitted+':keep') for a in s.plan['assignments'])
    assert s.targets[TARGET].status=='APPLICABLE'
    assert not any(c.target==TARGET for c in s.comparisons)


@pytest.mark.parametrize('answer,status', [('neither','APPLICABLE'),('other_purpose','APPLICABLE'),('unknown','DEFERRED'),('skipped','DEFERRED')])
def test_no_savings_or_nonanswer_keeps_complete_base_without_reasking(bridge,answer,status):
    s=snap(bridge,document(bridge,MOISTURIZERS),**pair_bank(**{QUESTION:answer}))
    assert s.targets[TARGET].status==status and s.plan['status']=='READY'
    assert TARGET+':two' in s.plan['selected_bundle_refs']
    assert not s.questions[QUESTION].eligible and not s.questions[FOLLOW].eligible
    assert not any(c.target==TARGET for c in s.comparisons)


def test_invalid_base_promotes_to_required_and_revokes_old_omission(bridge):
    s=snap(bridge,document(bridge,MOISTURIZERS),**pair_bank(**{QUESTION:'unavailable'}))
    t=s.targets[TARGET]
    assert t.obligation=='REQUIRED' and not t.valid_complete_plan
    assert TARGET+':two' not in s.plan['selected_bundle_refs']
    out=v5_policy.advance(s,gate='G1',prior_omissions=(TARGET,))
    assert out['question']['id']==FOLLOW and not out['acquisition']['optional_omissions']
    no=snap(bridge,document(bridge,MOISTURIZERS),**pair_bank(**{QUESTION:'unavailable',FOLLOW:'neither'}))
    assert no.targets[TARGET].status=='DEFERRED' and no.plan['status']!='READY'
    yes=snap(bridge,document(bridge,MOISTURIZERS),**pair_bank(**{QUESTION:'unavailable',FOLLOW:'second'}))
    assert yes.targets[TARGET].status=='APPLICABLE' and TARGET+':one:second' in yes.plan['selected_bundle_refs']


@pytest.mark.parametrize('change', ['unknown_co_use','not_sequential','dryness','individual','active_product'])
def test_incomplete_or_noncomparable_base_never_creates_optional_question(bridge,change):
    doc=document(bridge,MOISTURIZERS if change!='active_product' else [RETINOL,MOISTURIZERS[0]])
    bank=pair_bank()
    if change=='unknown_co_use':doc=bridge.edit(doc,{'uses.r1~morning.co_use':'unknown'})
    if change=='not_sequential':doc=bridge.edit(doc,{'uses.r1~morning.mode':'palm_mix'})
    if change=='dryness':bank['r1~morning|skin.dryness']='persistent'
    if change=='individual':doc=bridge.edit(doc,{'uses.r1~morning.instruction':'individual_plan'})
    s=snap(bridge,doc,**bank)
    assert s.targets[TARGET].status=='INAPPLICABLE'
    assert QUESTION not in s.questions
    assert TARGET not in v5_policy.advance(s,prior_omissions=(TARGET,))['acquisition']['optional_omissions']


def test_member_replay_correction_retracts_plan_without_cost_refund(bridge):
    doc=document(bridge,MOISTURIZERS)
    seen=[]
    for _ in range(20):
        result=member_afa.assess(bridge,doc);doc=result['input']
        if not result['questions']:break
        q=result['questions'][0];seen.append(q['path'])
        val='first' if q['path']==QUESTION else 'ordinary' if 'ordinary' in q['options'] else 'unknown'
        doc=member_afa.edit(bridge,doc,q['path'],val)
    assert QUESTION in seen
    before=member_afa.assess(bridge,doc)
    display=json.loads(before['afa_display'])
    paired=next(a for a in display['behavior_guidance']['actions'] if a['action_id']=='simplify_owned_moisturizer_pair')
    assert paired['use_ids']==['r1~morning','r2~morning']
    assert before['afa_display']==member_afa.assess(bridge,before['input'])['afa_display']
    doc=member_afa.edit(bridge,before['input'],QUESTION,'unknown')
    after=json.loads(member_afa.assess(bridge,doc)['afa_display'])
    assert not any(a['action_id']=='simplify_owned_moisturizer_pair' for a in after['behavior_guidance']['actions'])
    assert after['afa_v5']['question_accounting']['offered_burden']>=display['afa_v5']['question_accounting']['offered_burden']


def test_new_roles_and_relations_are_pinned_and_only_one_evaluation_prepares_context(bridge,monkeypatch):
    doc=document(bridge,MOISTURIZERS)
    calls=[]; original=bridge.evaluate
    monkeypatch.setattr(bridge,'evaluate',lambda d:(calls.append(1),original(d))[1])
    env=member_afa._environment(bridge,doc)
    assert calls==[1] and len(env['plan_uses'])==2
    result=member_afa.assess(bridge,doc)
    cfg=deepcopy(v5_state_plans.config());cfg['pair']['two_steps']={'recurring_steps':'HIGH'}
    monkeypatch.setattr(v5_state_plans,'config',lambda:cfg)
    with pytest.raises(ValueError,match='Pinned AFA'):
        member_afa.assess(bridge,result['input'])


def test_state_correction_prunes_only_dependent_answers_and_preserves_incurred_cost(bridge):
    doc=document(bridge,[RETINOL],discomfort='current')
    for key,val in [('safety','ordinary'),('state.face','irritated'),('state_use:r1~morning','yes')]:
        result=member_afa.assess(bridge,doc)
        assert result['questions'][0]['path']==key
        doc=member_afa.edit(bridge,result['input'],key,val)
    result=member_afa.assess(bridge,doc);before=json.loads(result['afa_display'])
    assert any(a['action_id']=='pause_state_additional_care' for a in before['behavior_guidance']['actions'])
    corrected=member_afa.edit(bridge,result['input'],'state.face','bumps_only')
    after=member_afa.assess(bridge,corrected);display=json.loads(after['afa_display'])
    assert not any(k.startswith('state_use:') for k,v in after['input']['afa_review']['history'])
    assert not any(a['action_id']=='pause_state_additional_care' for a in display['behavior_guidance']['actions'])
    assert display['afa_v5']['question_accounting']['offered_burden']==before['afa_v5']['question_accounting']['offered_burden']
    current=member_afa.edit(bridge,after['input'],'context.discomfort','none')
    assert current['context_confirmation']['discomfort']=='none'
    assert member_afa._environment(bridge,current)['context']['discomfort']=='none'


def test_state_other_body_site_is_not_face_and_no_unreviewed_role_inference(bridge):
    doc=document(bridge,[RETINOL],discomfort='current')
    doc=bridge.edit(doc,{'rows.r1.site':'body'})
    s=snap(bridge,doc,safety='ordinary',**{'state.face':'irritated'})
    assert 'state-pause:r1~morning' not in s.targets
    assert not any(a['id']=='pause_state_additional_care' for a in s.actions)
    product=deepcopy(bridge.engine.catalog[MOISTURIZERS[0]])
    product['name']='레티놀 기능성 고함량 테스트 이름'
    assert v5_state_plans.reviewed_role(product) is None


def test_bundle_contains_real_AND_applications_and_negative_answer_removes_material(bridge):
    doc=document(bridge,MOISTURIZERS)
    base=snap(bridge,doc,**pair_bank())
    assert {a['action_key'] for a in base.plan['assignments']}=={'owned_moisturize:r1~morning','owned_moisturize:r2~morning'}
    single=snap(bridge,doc,**pair_bank(**{QUESTION:'first'}))
    assert {a['action_key'] for a in single.plan['assignments']}=={'owned_moisturize:r1~morning'}
    required=snap(bridge,doc,**pair_bank(**{QUESTION:'unavailable'}))
    assert all(c.materiality=='NONE' for c in required.comparisons if c.target==TARGET)


def test_optional_protection_never_overrides_stop_or_budget(bridge):
    s=snap(bridge,document(bridge,MOISTURIZERS),**pair_bank())
    stop=v5_policy.advance(s,stopped=True)
    limited=v5_policy.advance(s,budget=v5_policy.Budget(0,0))
    assert stop['question'] is None and limited['question'] is None
    assert not stop['acquisition']['all_target_resolved']
    assert s.targets[TARGET].valid_complete_plan


@pytest.mark.parametrize('answer,status', [('none','DEFERRED'),('unlisted','DEFERRED'),('unknown','DEFERRED'),('skipped','DEFERRED')])
def test_pausing_retinol_cream_never_silently_removes_required_moisture(bridge,answer,status):
    s=snap(bridge,document(bridge,[RETINOL,MOISTURIZERS[0]],discomfort='current'),safety='ordinary',
        **{'state.face':'irritated','state_use:r1~morning':'yes','state_moisturizer':answer})
    assert s.targets['state-moisture-continuity'].status==status
    assert s.targets['state-moisture-continuity'].obligation=='REQUIRED'
    assert not s.questions['state_moisturizer'].eligible
    assert not v5_policy.advance(s)['acquisition']['all_required_resolved']


def test_confirmed_comfortable_other_moisturizer_avoids_extra_question(bridge):
    doc=document(bridge,[RETINOL,MOISTURIZERS[0]],discomfort='current')
    doc=bridge.edit(doc,{'uses.r2~morning.discomfort':'none'})
    s=snap(bridge,doc,safety='ordinary',**{'state.face':'irritated','state_use:r1~morning':'yes'})
    assert s.targets['state-moisture-continuity'].status=='APPLICABLE'
    assert 'state_moisturizer' not in s.questions


def test_missing_replacement_keeps_gap_without_unanswerable_acquisition(bridge):
    s=snap(bridge,document(bridge,[RETINOL],discomfort='current'),safety='ordinary',
        **{'state.face':'irritated','state_use:r1~morning':'yes'})
    assert s.targets['state-moisture-continuity'].status=='UNSUPPORTED'
    assert 'state_moisturizer' not in s.questions


def test_missing_role_registry_is_support_gap_not_zero_risk(bridge,monkeypatch):
    monkeypatch.setattr(v5_state_plans,'role_registry',lambda:{'roles':{}})
    s=snap(bridge,document(bridge,[RETINOL],discomfort='current'),safety='ordinary',**{'state.face':'irritated'})
    assert s.targets['state-role-registry'].status=='UNSUPPORTED'
    assert not any(a['id']=='pause_state_additional_care' for a in s.actions)
    pair=snap(bridge,document(bridge,MOISTURIZERS),**pair_bank())
    assert pair.targets[TARGET].status=='INAPPLICABLE'

@pytest.mark.parametrize('answer', [None,'unknown','exception'])
def test_candidate4_unconfirmed_or_exception_guard_is_not_a_ready_optional_base(bridge,answer):
    bank=pair_bank()
    key='r1~morning|context.ordinary_moisturizer'
    if answer is None:bank.pop(key)
    else:bank[key]=answer
    s=snap(bridge,document(bridge,MOISTURIZERS),**bank)
    assert not s.targets[TARGET].valid_complete_plan
    assert s.targets[TARGET].obligation=='REQUIRED'
    assert s.plan['status']!='READY' and QUESTION not in s.questions
    assert not v5_policy.advance(s)['acquisition']['all_required_resolved']

@pytest.mark.parametrize('answer,phrase,status', [('never','단독 사용 경험이 없어','APPLICABLE'),('neither','부족했던 경험','APPLICABLE'),('unknown','충분한지는 확인되지','DEFERRED')])
def test_candidate4_previous_experience_is_not_an_invented_trial(bridge,answer,phrase,status):
    s=snap(bridge,document(bridge,MOISTURIZERS),**pair_bank(**{QUESTION:answer}))
    assert s.targets[TARGET].status==status
    assert phrase in next(a['text'] for a in s.actions if a['id']=='keep_owned_moisturizer_pair')
    assert not s.questions[QUESTION].eligible

@pytest.mark.parametrize('shared', [('r1~morning','r2~morning'),('r2~morning',),('r2~evening',)])
def test_candidate4_confirmed_independent_intent_and_exact_execution_union(bridge,monkeypatch,shared):
    env=member_afa._environment(bridge,document(bridge,MOISTURIZERS))
    judge=next(j for j,b in env['groups'] if b['target']=='r1~morning' and j.card=='B-M02')
    inspect=judge.inspect
    def extra(base):
        r=inspect(base)
        if base['target']=='r1~morning':
            r['decisions'].append({'id':'keep_separate_confirmed_intent','target':'r1~morning',
                'text':'별도 확인된 목적에 필요한 행동','fields':{},'evidence':[],
                'execution_keys':['owned_moisturize:'+uid for uid in shared]})
        return r
    monkeypatch.setattr(judge,'inspect',extra)
    bank={k:observation(v,0) for k,v in pair_bank().items()}
    pending=v5_adapter.snapshot(env,bank)
    if len(shared)==2:
        assert not any(c.target==TARGET and c.materiality=='MATERIAL' for c in pending.comparisons)
        assert not pending.questions[QUESTION].eligible
    picked=v5_adapter.snapshot(env,{**bank,QUESTION:observation('first',1)})
    assert any(a['id']=='keep_separate_confirmed_intent' for a in picked.actions)
    keys={a['action_key'] for a in picked.plan['assignments']}
    assert all('owned_moisturize:'+uid in keys for uid in shared)
    if 'r2~morning' in shared:
        assert TARGET+':one:first' not in picked.plan['selected_bundle_refs']
    else:
        assert TARGET+':one:first' in picked.plan['selected_bundle_refs']


def test_candidate4_execution_constraint_reassesses_without_refunding_or_duplicate_questions(bridge):
    doc=document(bridge,MOISTURIZERS)
    for _ in range(12):
        result=member_afa.assess(bridge,doc);doc=result['input']
        if not result['questions']:break
        q=result['questions'][0]
        doc=member_afa.edit(bridge,doc,q['path'],'first' if q['path']==QUESTION else 'ordinary')
    before=member_afa.assess(bridge,doc)
    cost=json.loads(before['afa_display'])['afa_v5']['question_accounting']['offered_burden']
    key='plan.constraint:owned_moisturize:r1~morning'
    doc=member_afa.edit(bridge,before['input'],key,'BLOCKED')
    blocked=member_afa.assess(bridge,doc)
    assert blocked['questions'][0]['path']==FOLLOW
    public=json.loads(blocked['afa_display'])['afa_v5']
    assert not public['acquisition']['all_required_resolved']
    assert public['execution_plan']['status']!='READY'
    assert any(x['placement']=='BLOCKED' and not x['selected'] for x in public['execution_plan']['presentation'])
    doc=member_afa.edit(bridge,blocked['input'],FOLLOW,'second')
    alternative=member_afa.assess(bridge,doc)
    assert TARGET+':one:second' in json.loads(alternative['afa_display'])['afa_v5']['execution_plan']['selected_bundle_refs']
    doc=member_afa.edit(bridge,alternative['input'],key,'NOW')
    restored=member_afa.assess(bridge,doc)
    assert not any(k==FOLLOW for k,v in restored['input']['afa_review']['history'])
    assert json.loads(restored['afa_display'])['afa_v5']['question_accounting']['offered_burden']>=cost
    assert restored['afa_display']==member_afa.assess(bridge,restored['input'])['afa_display']
    with pytest.raises(ValueError,match='not offered'):
        member_afa.edit(bridge,restored['input'],'plan.constraint:invented','NOW')


def test_candidate4_new_session_rank_rollback_never_rewrites_a_pinned_session(bridge,monkeypatch):
    from skin_engine.kb_preview import member_afa_v5
    doc=document(bridge,MOISTURIZERS)
    first=member_afa.assess(bridge,doc)
    config=deepcopy(v5_policy.policy_config());config['default_rank']='P0'
    monkeypatch.setattr(member_afa_v5,'policy_config',lambda:config)
    pinned=member_afa.assess(bridge,first['input'])
    assert pinned['afa_display']==first['afa_display']
    fresh=member_afa.assess(bridge,document(bridge,MOISTURIZERS))
    assert fresh['input']['afa_review']['policy_snapshot']['default_rank']=='P0'
    assert fresh['input']['afa_review']['policy_snapshot']['default_gate']=='G1'


def test_candidate4_history_validation_does_not_rebuild_discarded_execution_plans(bridge,monkeypatch):
    doc=document(bridge,MOISTURIZERS)
    for _ in range(6):
        r=member_afa.assess(bridge,doc);doc=r['input']
        if not r['questions']:break
        q=r['questions'][0]
        doc=member_afa.edit(bridge,doc,q['path'],'never' if q['path']==QUESTION else 'ordinary')
    original=v5_adapter.build_plan;calls=[]
    def counted(*args,**kwargs):
        calls.append(True);return original(*args,**kwargs)
    monkeypatch.setattr(v5_adapter,'build_plan',counted)
    r=member_afa.assess(bridge,doc)
    assert len(doc['afa_review']['history'])>=3 and len(calls)==1
    assert json.loads(r['afa_display'])['afa_v5']['execution_plan']['status']=='READY'


def test_candidate4_constraint_before_optional_answer_has_only_the_live_required_path(bridge):
    env=member_afa._environment(bridge,document(bridge,MOISTURIZERS))
    env['plan_constraints']={'owned_moisturize:r1~morning':{'placement':'BLOCKED','reason_ref':'user_report'}}
    s=v5_adapter.snapshot(env,{k:observation(v,0) for k,v in pair_bank().items()})
    assert s.targets[TARGET].questions==(FOLLOW,)
    assert s.targets[TARGET].paths==((FOLLOW,),)
    assert not s.questions[QUESTION].eligible
    r=v5_policy.advance(s,budget=v5_policy.Budget(1,s.questions[FOLLOW].cost))
    assert r['question']['id']==FOLLOW and not r['acquisition']['optional_omissions']
