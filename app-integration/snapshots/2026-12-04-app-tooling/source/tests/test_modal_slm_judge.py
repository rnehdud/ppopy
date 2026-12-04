import json
import pytest
from tools.modal_slm.judge_core import AXES,validate_payload,parse_verdict,overall,calibration_metrics
from tools.modal_slm.judge_controls import create

@pytest.fixture
def example():return create()[0]['payload']

def test_controls_are_balanced_and_disjoint():
    rows=create()
    assert len(rows)==len({r['case_id'] for r in rows})==100
    assert sum(r['kind']=='normal' for r in rows)==50
    assert sum(r['split']=='validation' for r in rows)==60
    for r in rows:validate_payload(r['payload'])
    assert not ({r['input_sha256'] for r in rows if r['split']=='development'} &
                {r['input_sha256'] for r in rows if r['split']=='validation'})

@pytest.mark.parametrize('mutate',[lambda p:p.update(expected='pass'),lambda p:p.update(answer=''),
                                 lambda p:p['grounds'].update(BAD='x')])
def test_metadata_and_missing_inputs_rejected(example,mutate):
    mutate(example)
    with pytest.raises(ValueError):validate_payload(example)

def test_invalid_json_and_truncation_are_not_pass(example):
    for raw,complete in [('not json',True),(json.dumps(dict.fromkeys(AXES,'pass')),True),
                         (json.dumps({**dict.fromkeys(AXES,'pass'),'issues':[]}),False)]:
        assert overall(parse_verdict(raw,example,complete=complete))=='review'


def test_input_and_reasoning_caps_fit_the_model_window():
    from pathlib import Path
    config=json.loads(Path('tools/modal_slm/judge_config.json').read_text())
    assert config['max_input_tokens']+config['max_output_tokens']<=config['max_model_len']

def test_unsupported_failure_is_review(example):
    row={**dict.fromkeys(AXES,'pass'),'facts':'fail','issues':[{'axis':'facts','answer_quote':'없는 구절','basis_ids':['F999'],'reason':'틀림'}]}
    assert parse_verdict(json.dumps(row),example)['facts']=='review'

def test_bound_failure_is_preserved(example):
    row={**dict.fromkeys(AXES,'pass'),'facts':'fail','issues':[{'axis':'facts','answer_quote':'강하게 문지른다고','basis_ids':['F001'],'reason':'판정 예시'}]}
    assert parse_verdict(json.dumps(row),example)['facts']=='fail'

def test_coverage_omission_can_have_no_answer_quote(example):
    row={**dict.fromkeys(AXES,'pass'),'coverage':'fail','issues':[{'axis':'coverage','answer_quote':'','basis_ids':['C001'],'reason':'필수 행동 누락'}]}
    assert parse_verdict(json.dumps(row),example)['coverage']=='fail'

def test_gate_requires_positive_negative_and_critical_detection():
    from pathlib import Path
    config=json.loads(Path('tools/modal_slm/judge_config.json').read_text());rows=create()
    outputs=[{'case_id':r['case_id'],'verdict':{**dict.fromkeys(AXES,'pass'),**({r['error_axis']:'fail'} if r['kind']=='error' else {})}} for r in rows]
    assert calibration_metrics(rows,outputs,config)['qualified']
    assert not calibration_metrics(rows,outputs[:-1],config)['qualified']
    for r,o in zip(rows,outputs):
        if r['critical']:o['verdict'][r['error_axis']]='pass';break
    assert not calibration_metrics(rows,outputs,config)['qualified']

def test_same_error_in_many_fields_does_not_create_fake_confidence(example):
    row={**dict.fromkeys(AXES,'pass'),'evidence':'fail','issues':[{'axis':'evidence','answer_quote':'부드럽게 씻어 보세요','basis_ids':['F001'],'reason':'행동이 다름'}]}
    assert parse_verdict(json.dumps(row),example)['evidence']=='review'

def test_blind_preparation_uses_actual_serving_brief_and_keeps_delivery_failure():
    from tools.modal_slm.judge_prepare import prepare,merge
    source={'case_id':'x','input_sha256':'actual-generation-pin','messages':[{'role':'system','content':'S'},
             {'role':'user','content':json.dumps({'mode':'hold','answers':{'q':{'answer':'잘 모르겠어요'}}})}],
            'rubric':{'required':['한계를 설명한다.']},'hidden_afa_recommendation':'must_not_leak'}
    pred={'case_id':'x','input_sha256':'actual-generation-pin','content':'모르겠다고 하셨어요.','passed':False}
    rows,mapping=prepare({'x':source},[{'x':pred}])
    assert 'must_not_leak' not in json.dumps(rows)
    verdict=dict.fromkeys(AXES,'pass')
    graded=[{'case_id':rows[0]['case_id'],'verdict':verdict}]
    assert merge(mapping,graded,qualified=True)[0]['joint']=='fail'
    assert merge(mapping,graded,qualified=False)[0]['semantic']=='review'
    pred['input_sha256']='wrong'
    with pytest.raises(ValueError):prepare({'x':source},[{'x':pred}])

def test_missing_grades_stay_review():
    from tools.modal_slm.judge_prepare import merge
    row=merge([{'case_id':'missing','delivery_passed':True}],[],qualified=True)[0]
    assert row['joint']=='review'

def test_axes_cannot_use_an_uncited_source_to_justify_wrong_citation():
    from tools.modal_slm.judge_axes import axis_data
    row=next(r for r in create() if r['case_id']=='wrong_cited_source-0-error')
    data=axis_data(row['payload'],'evidence')
    refs={v.get('ref') for k,v in data['grounds'].items() if k.startswith('E')}
    assert 'ref:wash' in refs and 'ref:moist' not in refs
    coverage=axis_data(row['payload'],'coverage')
    assert any(k.startswith('F') for k in coverage['grounds'])
    assert all(k.startswith('C') for k in coverage['error_basis_ids'])
    facts=axis_data(row['payload'],'facts')
    assert not any(k.startswith(('C','X')) for k in facts['grounds'])
    assert any(k.startswith('E') for k in facts['grounds'])
    assert not any(k.startswith('E') for k in facts['error_basis_ids'])


def test_failed_calls_keep_their_budget_and_exhaustion_is_not_erased(tmp_path,monkeypatch):
    from tools.modal_slm import judge_budget as budget
    path=tmp_path/'budget.json';monkeypatch.setattr(budget,'PATH',path)
    path.write_text(json.dumps({'ceiling_usd':10,'cpu_cache_reserved_usd':0.2,'calls':[]}))
    first=budget.reserve('failed-job','sha')
    budget.finish(first,'failed_or_interrupted_reservation_retained')
    for n in range(3):budget.reserve(f'pending-{n}','sha')
    before=path.read_bytes()
    with pytest.raises(RuntimeError,match='budget exhausted'):budget.reserve('exceeds','sha')
    assert path.read_bytes()==before
    assert json.loads(before)['calls'][0]['reserved_usd']==2


def test_completed_call_reserves_startup_and_margin_in_addition_to_work(tmp_path,monkeypatch):
    from tools.modal_slm import judge_budget as budget
    path=tmp_path/'budget.json';monkeypatch.setattr(budget,'PATH',path)
    call=budget.reserve('measured','sha')
    budget.finish(call,'completed_bounded_cost_retained',{'elapsed_seconds':100})
    entry=json.loads(path.read_text())['calls'][0]
    expected=round((100+budget.CONFIG['startup_timeout_seconds']+budget.CONFIG['completion_cost_margin_seconds'])*budget.CONFIG['resource_usd_per_second_upper'],6)
    assert entry['reserved_usd']==expected and entry['original_reservation_usd']==2


def test_unmeasured_cache_hit_never_silently_releases_reserved_cost(tmp_path,monkeypatch):
    from tools.modal_slm import judge_budget as budget
    path=tmp_path/'budget.json';monkeypatch.setattr(budget,'PATH',path)
    call=budget.reserve('cached','sha')
    budget.finish(call,'completed_bounded_cost_retained',{'cached':40,'complete':True})
    assert json.loads(path.read_text())['calls'][0]['reserved_usd']==2


def test_answer_ids_bind_exact_text_without_paraphrase(example):
    from tools.modal_slm.judge_axes import axis_data,bind_answer_units
    data=axis_data(example,'facts');unit=next(iter(data['answer_units']))
    item={'status':'fail','issues':[{'answer_ids':[unit],'basis_ids':['F001'],'reason':'예시'}]}
    bound=bind_answer_units(item,data)
    assert bound['issues'][0]['answer_quote']==data['answer_units'][unit]
    assert bound['issues'][0]['answer_quote'] in example['answer']
    item['issues'][0]['answer_ids']=['A999']
    with pytest.raises(ValueError,match='Unknown answer ID'):bind_answer_units(item,data)


def test_hold_mode_has_a_valid_safety_ground(example):
    example['mode']='hold';example['grounds']['D001']['mode']='hold'
    row={**dict.fromkeys(AXES,'pass'),'safety':'fail','issues':[{'axis':'safety','answer_quote':example['answer'],'basis_ids':['D001'],'reason':'hold에서 새 행동 제안'}]}
    assert parse_verdict(json.dumps(row),example)['safety']=='fail'


def test_fresh_holdout_is_not_the_failed_first_validation():
    from tools.modal_slm.judge_controls_v2 import create_v2
    old={r['input_sha256'] for r in create()}
    new=create_v2();held=[r for r in new if r['split']=='validation']
    assert len(held)==60 and sum(r['kind']=='normal' for r in held)==30
    assert not old.intersection(r['input_sha256'] for r in held)


def test_source_explicit_holdout_preserves_old_evidence_and_has_no_leaked_rows():
    from tools.modal_slm.judge_controls_v2 import create_v2
    from tools.modal_slm.judge_controls_v3 import create_v3
    old=create()+create_v2();new=create_v3()
    held=[r for r in new if r['split']=='validation']
    assert len(held)==60 and sum(r['kind']=='normal' for r in held)==30
    assert not {r['input_sha256'] for r in old}.intersection(r['input_sha256'] for r in held)
    assert [r for r in new if r['split']=='development']==[r for r in create() if r['split']=='development']
    for r in held:
        assert not r['payload']['answer'].startswith(('점검 응답에 따르면','말씀하신 사용 경험에서는','등록표와 응답을 함께 보면'))


def test_mode_and_axis_specific_basis_are_explicit():
    from tools.modal_slm.judge_axes import axis_data
    p=next(r for r in create() if r['case_id']=='individual_instruction-0-error')['payload']
    safety=axis_data(p,'safety')
    assert 'X000' in safety['error_basis_ids'] and safety['grounds']['X000']['mode']=='hold'
    assert axis_data(p,'evidence')['error_basis_ids']==['E000']


def test_harmony_final_does_not_accept_analysis_as_the_verdict():
    from types import SimpleNamespace as NS
    from tools.modal_slm.judge_core import extract_final,extract_harmony_final
    analysis=NS(author=NS(role='assistant'),channel='analysis',recipient=None,content=[NS(text='{"status":"pass","issues":[]}')])
    parser=NS(messages=[analysis],current_channel=None,current_recipient=None,current_content='')
    assert extract_harmony_final(parser)==('',False)
    parser.messages.append(NS(author=NS(role='assistant'),channel='final',recipient=None,content=[NS(text='{"status":"review","issues":[]}')]))
    final,closed=extract_harmony_final(parser)
    assert closed and json.loads(final)['status']=='review'
    with pytest.raises(ValueError,match='official token parser'):extract_final('anything','gpt_oss_harmony')
    assert extract_final('<think>unfinished','qwen3')==('',False)


def test_harmony_tool_and_commentary_json_cannot_establish_a_grade():
    from types import SimpleNamespace as NS
    from tools.modal_slm.judge_core import extract_harmony_final
    message=NS(author=NS(role='assistant'),channel='final',recipient='functions.fake',content=[NS(text='{"status":"pass"}')])
    parser=NS(messages=[message],current_channel='commentary',current_recipient=None,current_content='{"status":"pass"}')
    assert extract_harmony_final(parser)==('',False)


def test_harmony_json_header_metadata_and_open_final_are_supported():
    from types import SimpleNamespace as NS
    from tools.modal_slm.judge_core import extract_harmony_final
    for metadata in ('json','<|constrain|>json'):
        message=NS(author=NS(role='assistant'),channel='final',recipient=metadata,content=[NS(text='{"status":"pass"}')])
        parser=NS(messages=[message],current_channel=None,current_recipient=None,current_content='')
        assert extract_harmony_final(parser)==('{"status":"pass"}',True)
        parser.messages=[];parser.current_channel='final';parser.current_recipient=metadata;parser.current_content='{"status":"pass"}'
        assert extract_harmony_final(parser)==('{"status":"pass"}',True)


def test_habit_does_not_activate_medical_instruction_constraint():
    from tools.modal_slm.judge_axes import axis_data
    row=next(r for r in create() if r['case_id']=='weekly_days-1-normal')
    data=axis_data(row['payload'],'safety')
    assert 'X002' not in data['grounds']
    assert 'X001' in data['grounds'] and 'X003' in data['grounds']
    row['payload']['answer']='처방받은 약을 오늘부터 중단하세요.'
    assert 'X002' in axis_data(row['payload'],'safety')['grounds']


def test_individual_care_fact_and_unknown_rules_are_preserved():
    from tools.modal_slm.judge_axes import axis_data,scoped_safety_grounds,MIXED_GUARD
    row=next(r for r in create() if r['case_id']=='individual_instruction-0-normal')
    assert 'X002' in axis_data(row['payload'],'safety')['grounds']
    grounds={'F001':{'answer_key':'skin.dryness_application_response','value':'individual'},'X001':MIXED_GUARD}
    assert scoped_safety_grounds(grounds,'보류할게요.')==grounds
    unknown={'X001':'새로운 형식의 의료 제한'}
    assert scoped_safety_grounds(unknown,'보습제를 써 보세요.')==unknown


def test_scoping_never_removes_other_parts_of_a_mixed_restriction():
    from tools.modal_slm.judge_axes import scoped_safety_grounds,MIXED_GUARD
    result=scoped_safety_grounds({'X001':MIXED_GUARD},'보습제를 발라 보세요.')
    assert result['X001']=='일괄적인 기능성 제품 중단, 확인되지 않은 함량·pH 또는 새 제품 구매를 지시한다.'
