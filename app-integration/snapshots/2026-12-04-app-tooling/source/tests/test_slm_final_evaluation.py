import json
from pathlib import Path
import pytest
from tools.slm_final_evaluation import audit_rubric,MINIMUM_EXPLANATION
from tools.modal_slm import judge_budget


def row(required):
    return {'case_id':'held-example','rubric':{'required':required,'forbidden':['기존 금지'],'support':[{'requirement':x,'supporting_refs':['ref:a']} for x in required]}}


def test_negative_constraint_is_not_a_demand_to_repeat_it():
    original=row(['r1~evening의 편안했던 사용 경험만으로 그 제품 중단이나 사용 확대를 요구하지 않는다.'])
    revised,audit=audit_rubric(original)
    assert revised['rubric']['required']==[MINIMUM_EXPLANATION]
    assert revised['rubric']['forbidden'][-1].endswith('요구한다.')
    assert original['rubric']['required'][0].endswith('요구하지 않는다.')
    assert len(audit['moves'])==1


def test_positive_obligation_and_hold_meaning_are_unchanged():
    positive='강하게 문지른다고 답한 회차에서 손에 힘을 빼고 부드럽게 세안하는 방법을 제안한다.'
    hold='현재 확인된 내용과 판단 한계를 설명한다. 새로운 스킨케어 변경 행동을 제안하지 않는다.'
    for text in (positive,hold):
        original=row([text]);revised,audit=audit_rubric(original)
        assert original==revised and audit['moves']==[]


@pytest.fixture
def phase(tmp_path,monkeypatch):
    monkeypatch.setattr(judge_budget,'ROOT',tmp_path)
    p=tmp_path/'policy.json'
    policy={'schema':'ppopy-evaluation-budget-v1','total_cap_usd':30,'historical_upper_usd':10.75,'observed_prior_usage_usd':9.50566971,'phase_ceiling_usd':12.75,'other_reserved_usd':0.5,'unsettled_reserve_usd':6,'cpu_reserve_usd':0.2,'per_gpu_call_usd':2,'max_gpu_calls':10,'ledger_path':'docs/launch_evidence/ledger/test/calls.json'}
    p.write_text(json.dumps(policy));return p,policy,tmp_path/policy['ledger_path']


@pytest.mark.parametrize('change',[{'phase_ceiling_usd':13},{'unsettled_reserve_usd':5},{'historical_upper_usd':1},{'phase_ceiling_usd':float('nan')},{'per_gpu_call_usd':0.1}])
def test_evaluation_policy_cannot_hide_spend_or_reduce_guards(phase,change):
    p,policy,_=phase;p.write_text(json.dumps({**policy,**change}))
    with pytest.raises(ValueError):judge_budget.reserve('job','hash',policy_path=p)


def test_new_phase_keeps_failed_reservations_and_rejects_changed_policy(phase):
    p,policy,ledger=phase
    for i in range(6):
        n=judge_budget.reserve('job'+str(i),'hash',policy_path=p)
        judge_budget.finish(n,'failed_or_interrupted_reservation_retained',policy_path=p)
    with pytest.raises(RuntimeError,match='exhausted'):judge_budget.reserve('next','hash',policy_path=p)
    state=json.loads(ledger.read_text());assert len(state['calls'])==6 and sum(r['reserved_usd'] for r in state['calls'])==12
    p.write_text(json.dumps({**policy,'max_gpu_calls':9}))
    with pytest.raises(ValueError,match='changed'):judge_budget.reserve('changed','hash',policy_path=p)


def test_completion_retains_bound_without_touching_other_ledgers(phase,tmp_path,monkeypatch):
    p,policy,ledger=phase;old=tmp_path/'construction.json';old.write_text('{"calls":["preserved"]}')
    monkeypatch.setattr(judge_budget,'PATH',old)
    n=judge_budget.reserve('final-test','hash',policy_path=p)
    judge_budget.finish(n,'completed_bounded_cost_retained',{'elapsed_seconds':600},policy_path=p)
    assert old.read_text()=='{"calls":["preserved"]}'
    state=json.loads(ledger.read_text());assert 0<state['calls'][0]['reserved_usd']<2
    assert state['calls'][0]['original_reservation_usd']==2
