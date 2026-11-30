"""Same routine, different purposes; actual questions and supported outcomes."""
from test_preview import create_app, ControlPlaneV3, TestClient, ROOT, RecordingGenerator
import json
import pytest


def run(goal, overrides=None, setup=None):
    generator = RecordingGenerator()
    hub = ControlPlaneV3(slm_client=generator)
    if setup:
        start = hub._afa_start
        def modified(fixture):
            bridge, doc = start(fixture)
            return bridge, setup(bridge, doc)
        hub._afa_start = modified
    client = TestClient(create_app(hub))
    turn = client.post('/preview/start',json={'request_id':'goal-test','goal':goal})
    traces, questions = [], []
    answers = {'preview.comfort_focus':'r2~morning','preview.pair_focus':'r2~morning,r3~morning',
        'preview.pair_mode':'sequential','application.flow':'none','method.water_temperature':'hot',
        'method.tools':'hands','skin.dryness':'none','moisturizing.comfort':'comfortable',
        'method.friction':'strong','method.drying':'rubbing_strongly',
        'moisturizing.after_wash_delay':'prompt_while_slightly_damp', **(overrides or {})}
    for _ in range(60):
        assert turn.status_code == 200, turn.text
        body = turn.json()
        traces.append(body)
        if body['status'] != 'awaiting_user':
            session = hub._sessions['goal-test']
            assert not any('instructions' in key for key,_ in session.doc['afa_review']['history'])
            assert 'context.product_instructions' not in generator.requests[-1]['confirmed_observations']
            return questions, body, session, traces
        q = body['questions'][0]
        questions.append(q)
        assert '안내받' not in q['text'] and '지시' not in q['text']
        assert 'context.product_instructions' not in q['id']
        assert 'dose.proxy_amount' not in q['id'] and 'sun.reapplication' not in q['id']
        assert not any('표시 사용법' in c['label'] for c in q['choices'])
        ids = {c['id'] for c in q['choices']}
        chosen = answers.get(q['id'], answers.get(q['id'].split('|')[-1], 'ordinary' if 'ordinary' in ids else 'unknown'))
        assert chosen in ids, (q['id'],chosen,ids)
        turn = client.post('/v3/turns',json={'request_id':'goal-test','choice_selection':{
            'turn_index':q['turn_index'],'question_id':q['id'],'choice_id':chosen}})
    pytest.fail('purpose flow did not finish')


def test_same_routine_has_distinct_goal_question_sets_and_scoped_results():
    runs = {goal:run(goal) for goal in ('review','comfort','combination','detail')}
    ids = {goal:{q['id'] for q in result[0]} for goal,result in runs.items()}
    assert len({frozenset(keys) for keys in ids.values()}) == 4
    assert 'r1~evening|method.water_temperature' not in ids['review']
    assert 'r1~evening|method.water_temperature' in ids['detail']
    assert 'r1~evening|method.tools' not in ids['detail']  # Would not change the strong-rubbing result.
    assert all(key.startswith('r2~morning|') or key=='preview.comfort_focus' for key in ids['comfort'])
    assert not any('method.friction' in key or 'after_wash' in key for key in ids['combination'])
    assert 'preview.pair_mode' in ids['combination']
    assert 'r2~morning|application.flow' in ids['combination']
    assert '강하게 문지르는 힘을 줄여' in runs['review'][1]['message']
    assert '지금의 사용 방식으로 이어가도' in runs['comfort'][1]['message']
    assert '고르게 바르는 방식' in runs['combination'][1]['message']
    assert '뜨겁' in runs['detail'][1]['message']
    for goal, result in runs.items():
        assert result[2].doc['afa_review']['contract']['preview_purpose']==goal
        (ROOT/'outputs/control-plane-compatible'/f'purpose-{goal}.json').write_text(json.dumps(result[3],ensure_ascii=False,indent=2)+'\n')


@pytest.mark.parametrize('mode', ['sequential','palm_mix','container_mix','separate','unknown'])
def test_combination_answer_changes_guidance_without_inventing_actual_couse(mode):
    questions, body, session, _ = run('combination', {'preview.pair_mode':mode})
    text = body['message']
    if mode in ('palm_mix','container_mix'):
        assert text.count('미리 섞지 않고') == 1
        assert '예시 보습제 · 아침 / 예시 선크림 · 아침:' in text
        assert not any('application.flow' in q['id'] for q in questions)
    elif mode == 'sequential':
        assert '고르게 바르는 방식' in text
        assert '미리 섞지 않고' not in text
    else:
        assert '고르게 바르는 방식' not in text and '미리 섞지 않고' not in text
    # Analysis copy only. Registered routine is not silently changed.
    assert all('mode' not in use for use in session.bridge.evaluate(session.doc)['engine_input']['uses'])


def test_known_instruction_stays_blocking_without_asking_or_overwriting_it():
    def setup(bridge, doc):
        return bridge.edit(doc, {'uses.r1~evening.instruction':'individual_plan'})
    questions, body, session, _ = run('review', setup=setup)
    assert '강하게 문지르는 힘을 줄여' not in body['message']
    assert '등록된 불편·개별 지시' in body['message']
    use = next(u for u in session.bridge.evaluate(session.doc)['engine_input']['uses'] if u['id']=='r1~evening')
    assert use['instruction']=='individual_plan'


def test_discomfort_and_unknown_do_not_become_permission_to_continue():
    for answer in ('exception','unknown','skipped'):
        qs, body, _, _ = run('comfort', {'r2~morning|context.product_discomfort':answer})
        assert not any(q['id'].endswith('|moisturizing.comfort') for q in qs)
        assert '지금의 사용 방식으로 이어가도' not in body['message']


def test_global_worsening_blocks_all_goals_before_narrow_selection():
    def setup(bridge, doc):
        return bridge.edit(doc, {'context.discomfort':'current'})
    for goal in ('review','comfort','combination','detail'):
        qs, body, session, _ = run(goal, {'safety':'worsening'}, setup=setup)
        assert [q['id'] for q in qs] == ['safety']
        assert session.last_afa_result['stop_trigger']=='GLOBAL_SAFETY_STOP'
        assert '강하게 문지르는 힘을 줄여' not in body['message']


def test_unknown_focus_does_not_fall_back_to_reviewing_every_product():
    for goal, key in [('comfort','preview.comfort_focus'),('combination','preview.pair_focus')]:
        qs, body, _, _ = run(goal, {key:'unknown'})
        assert len(qs)==1 and body['status']=='held'


def test_detail_asks_tool_only_when_it_can_establish_gentle_cleansing():
    qs, body, _, _ = run('detail', {'method.friction':'gentle','method.drying':'pat_gently'})
    assert any(q['id']=='r1~evening|method.tools' for q in qs)
    assert '손으로 부드럽게 세안하고' in body['message']
