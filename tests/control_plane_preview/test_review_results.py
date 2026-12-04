"""Counterfactual review usefulness and preserved uncertainty, not model quality."""
import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tools.control_plane_preview import create_app, AGENT_ROOT
from tools.control_plane_review import PROFILE, review_message
from beauty_agent.control_plane import ControlPlaneV3
from beauty_agent.v3_contracts import RuntimeTurnResponseV3, TurnTrace
from fastapi.testclient import TestClient
import pytest


def replay(answers, fixture=None):
    hub = ControlPlaneV3(fixture_path=fixture)
    client = TestClient(create_app(hub))
    r = client.post('/preview/start', json={'request_id':'result-test', 'goal':'review'})
    questions = []
    for _ in range(80):
        assert r.status_code == 200, r.text
        body = r.json()
        if body['status'] != 'awaiting_user':
            return body, hub._sessions['result-test'], questions
        q = body['questions'][0]
        questions.append(q)
        field = q['id'].split('|')[-1]
        assert field not in PROFILE['excluded_question_templates']
        assert not any('표시 사용법' in c['label'] for c in q['choices'])
        ids = {c['id'] for c in q['choices']}
        value = answers(q, field, ids)
        assert value in ids
        r = client.post('/v3/turns', json={'request_id':'result-test', 'choice_selection':{
            'turn_index':q['turn_index'], 'question_id':q['id'], 'choice_id':value}})
    pytest.fail('flow failed to terminate')


def default_answer(q, field, ids):
    return 'ordinary' if 'ordinary' in ids else 'unknown'


@pytest.mark.parametrize('goal_values', [
    {'method.friction':'strong', 'method.drying':'rubbing_strongly'},
    {'method.friction':'gentle', 'method.drying':'pat_dry'},
])
def test_specific_answers_change_supported_actions_without_label_compliance_facts(goal_values):
    def answer(q, field, ids):
        if field in goal_values:
            # Use the actual registry ID for the gentle drying choice.
            value = goal_values[field]
            if value == 'pat_dry': value = next(c['id'] for c in q['choices'] if c['label']=='가볍게 눌러 닦아요')
            return value
        return default_answer(q, field, ids)
    body, session, qs = replay(answer)
    message = body['message']
    if goal_values['method.friction'] == 'strong':
        assert '예시 클렌저 · 저녁: 세안할 때 강하게 문지르는 힘을 줄여 보세요.' in message
        assert '물기를 닦을 때 비비는 대신 가볍게 눌러 닦아 보세요.' in message
    else:
        assert '강하게 문지르는 힘을 줄여 보세요.' not in message
        assert '물기를 닦을 때 비비는 대신 가볍게 눌러 닦아 보세요.' not in message
        assert '확인한 답변' in message
    assert '제품별 사용량과 덧바름 방법은 이번 점검에서 판단하지 않았어요.' in message
    assert '사용자가 확인한 루틴 정보는 확인된 범위까지만' not in message
    assert not any(key.split('|')[-1] in PROFILE['excluded_question_templates'] for key, _ in session.doc['afa_review']['history'])
    assert 'recommendation_plan' not in body


def test_unknown_guard_does_not_produce_a_cleanser_change():
    body, session, qs = replay(lambda q, field, ids: 'unknown' if q['id'].startswith('r1~') else default_answer(q, field, ids))
    assert '예시 클렌저 · 저녁: 세안할 때 강하게' not in body['message']
    assert '미상' in body['message'] or '잘 모르겠어요' in body['message']
    assert '아직 판단하지 못한 부분' in body['message']


def test_am_pm_answers_do_not_collapse_into_one_product_fact():
    fixture = AGENT_ROOT/'data/fixtures/virtual_users/virtual_user_02_moisturizing_dry.json'
    def answer(q, field, ids):
        if field=='method.friction': return 'strong' if '~morning|' in q['id'] else 'gentle'
        return default_answer(q, field, ids)
    body, session, qs = replay(answer, fixture)
    action_lines = [line for line in body['message'].splitlines() if '강하게 문지르는 힘을 줄여 보세요.' in line]
    assert action_lines and all('아침' in line for line in action_lines)
    assert not any('저녁' in line for line in action_lines)


def test_global_hold_never_displays_local_action_as_permission():
    session = SimpleNamespace(last_afa_result={'judgment':{'status':'PARTIAL'}, 'stop_trigger':'GLOBAL_SAFETY_STOP',
        'decisions':[{'id':'reduce_rubbing','target':None,'text':'unsafe local action'}], 'withheld':['안전 확인 필요']},
        doc={'rows':[], 'afa_review':{'history':[]}}, bridge=SimpleNamespace(engine=SimpleNamespace(catalog={})), last_controls=[])
    response = RuntimeTurnResponseV3(request_id='hold',status='held',message='기존 안전 안내',trace=TurnTrace(request_id='hold',turn_index=1,slm_fallback_used=True))
    message, refs = review_message(session, response)
    assert 'unsafe local action' not in message
    assert '기존 안전 안내' in message and '안전 확인 필요' in message
    assert refs == []


def test_pair_action_preserves_both_products_and_periods():
    from tools.control_plane_review import scoped_name
    assert scoped_name({'rows':[{'id':'r1','product_id':'a'},{'id':'r2','product_id':'b'}]},
        {'a':{'name':'예시 로션'},'b':{'name':'예시 크림'}}, 'r1~morning,r2~evening') == '예시 로션 · 아침 / 예시 크림 · 저녁'
