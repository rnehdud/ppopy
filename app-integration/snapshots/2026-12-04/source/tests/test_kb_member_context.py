"""Two real member operations, encrypted storage and bounded reuse in disposable PG."""
import json
from copy import deepcopy
from datetime import date, timedelta
from uuid import uuid4
import pytest

from test_kb_member_rounds import round_case, review, worker, public_member, public_vault, body
from skin_engine.kb_preview import member_rounds as rounds, member_context as memory, member_completion
from skin_engine.app_quota_operation import _issue_server_quota_operation_context


def answer(invoke, turn, key, value):
    return body(invoke(rounds.answer, dict(command='answer', operation_ref=turn['operation_ref'],
               step=turn['step'], path=key, value=value)))


def first(case, value='strong', safety='ordinary', save=True):
    h, invoke, payload, _ = case
    payload.update(command='start_afa',context={'goal':'review','discomfort':'none','concern':'friction'})
    turn = body(invoke(rounds.start, payload))
    key = turn['display']['questions'][0]['path']
    assert key.endswith('|method.friction'), turn
    turn = answer(invoke, turn, key, value)
    while turn['display']['questions']:
        q, = turn['display']['questions']
        assert q['path'].endswith(('|context.ordinary_cleansing', '|method.drying')), q
        turn = answer(invoke, turn, q['path'], safety if q['path'].endswith('|context.ordinary_cleansing') else 'skipped')
    assert not turn['display']['questions'], turn
    if save:
        body(h.round_finish(dict(operation_ref=turn['operation_ref'],step=turn['step'])))
    return turn, key


def restart(case, **changes):
    _, invoke, payload, _ = case
    return body(invoke(rounds.start, dict(payload, request_id=str(uuid4()), **changes)))


def test_saved_habit_skips_duplicate_and_correction_changes_guidance(round_case):
    h, invoke, _, model = round_case
    old, key = first(round_case)
    new = restart(round_case)
    assert new['display']['reused_context']
    q, = new['display']['questions']
    assert q['path'] != key and q['path'].endswith('|context.ordinary_cleansing')
    new = answer(invoke, new, q['path'], 'ordinary')
    assert any(a['action_id']=='reduce_rubbing' for a in new['display']['behavior_guidance']['actions'])
    fixed = answer(invoke, new, key, 'gentle')
    assert not any(a['action_id']=='reduce_rubbing' for a in fixed['display']['behavior_guidance']['actions'])
    assert fixed['display']['questions'][0]['path'].endswith('|method.drying')
    assert model.calls == 0
    # Reopening the old result preserves its exact historical content.
    saved = body(h.work(read=True,inspect=lambda w,a:member_completion.read(w,**a,
        operation=_issue_server_quota_operation_context(old['operation_ref'],'routine_review'))))
    assert saved['result'] == old['display']


def test_review_without_purpose_or_concern_acquires_and_reuses_habit(round_case):
    h, invoke, payload, _ = round_case
    payload.update(command='start_afa', context={'goal':'review','discomfort':'unknown','concern':'unknown'})
    turn = body(invoke(rounds.start, payload))
    habits = []
    for _ in range(5):
        if not turn['display']['questions']:
            break
        q, = turn['display']['questions']
        assert q['path'] not in ('context.concern', 'context.goal')
        if q['path'].endswith('|method.friction'):
            habits.append(q['path'])
        turn = answer(invoke, turn, q['path'], 'unknown')
    assert habits
    assert not turn['display']['questions']
    body(h.round_finish(dict(operation_ref=turn['operation_ref'],step=turn['step'])))
    current = restart(round_case)
    assert current['display']['reused_context']
    assert all(q['path'] not in habits for q in current['display']['questions'])


@pytest.mark.parametrize('value', ['unknown','skipped','declined'])
def test_nonanswer_does_not_resurrect_or_repeat(round_case, value):
    first(round_case, value)
    new = restart(round_case)
    assert new['display']['reused_context']
    assert all(not q['path'].endswith('|method.friction') for q in new['display']['questions'])
    assert not any(a['action_id']=='reduce_rubbing' for a in new['display']['behavior_guidance']['actions'])


def test_unsaved_answers_are_not_memory(round_case):
    first(round_case, save=False)
    new = restart(round_case)
    assert not new['display']['reused_context']
    assert new['display']['questions'][0]['path'].endswith('|method.friction')


def test_changed_scope_reasks_only_affected_habit(round_case):
    first(round_case)
    new = restart(round_case, edits={'rows.r1.schedule':'evening'})
    assert not new['display']['reused_context']
    assert new['display']['questions'][0]['path']=='r1~evening|method.friction'


def test_past_safety_is_reconfirmed_and_unknown_holds(round_case):
    _, invoke, _, _ = round_case
    first(round_case, safety='exception')
    new = restart(round_case)
    assert new['display']['questions'][0]['path']=='memory_safety'
    new = answer(invoke,new,'memory_safety','unknown')
    assert not new['display']['questions']
    assert not new['display']['behavior_guidance']['actions']
    new = answer(invoke,new,'memory_safety','ordinary')
    assert not new['display']['questions']
    assert any(a['action_id']=='reduce_rubbing' for a in new['display']['behavior_guidance']['actions'])


def test_expired_source_not_loaded_and_invalidates_inflight(round_case):
    h, invoke, _, _ = round_case
    old, _ = first(round_case)
    new = restart(round_case)
    # Expire only the original admission, not the new operation.
    def expire(ctx, _):
        b = member_completion._admission(ctx,_issue_server_quota_operation_context(old['operation_ref'],'routine_review'))
        return {'ref':b.record_ref}
    ref=body(h.run(expire))['ref']
    h.db.execute("UPDATE care_sensitive.app_history_record SET state='PENDING_DELETE',delete_after=clock_timestamp() WHERE record_ref=%s",(ref,))
    q=new['display']['questions'][0]
    assert invoke(rounds.answer,dict(command='answer',operation_ref=new['operation_ref'],step=new['step'],path=q['path'],value='ordinary'))['statusCode'] != 200
    clean=restart(round_case)
    assert not clean['display']['reused_context']
    assert clean['display']['questions'][0]['path'].endswith('|method.friction')


def test_reuse_time_is_not_refreshed_and_ttl_reasks(round_case,monkeypatch):
    h, invoke, payload, _ = round_case
    first(round_case)
    original = memory.POLICY
    monkeypatch.setattr(memory,'POLICY',{**original,'habit_valid_days':0})
    new=restart(round_case)
    assert not new['display']['reused_context']
    assert new['display']['questions'][0]['path'].endswith('|method.friction')


def test_stable_identity_not_row_number_and_specific_dependencies():
    doc={'rows':[dict(id='r1',product_id='a',schedule='morning',site='face',frequency='regular')], 'product_versions':{'a':'v1'}}
    target=memory.scope(doc,'r1~morning|method.friction')
    renamed=deepcopy(doc);renamed['rows'][0]['id']='r8';renamed['rows'][0]['order']=3
    assert memory.remap(renamed,target)=='r8~morning|method.friction'
    for field,value in [('product_id','b'),('site','body'),('frequency','occasional')]:
        changed=deepcopy(doc);changed['rows'][0][field]=value
        assert memory.remap(changed,target) is None
    changed=deepcopy(doc);changed['product_versions']['a']='v2'
    assert memory.remap(changed,target) is None


def test_latest_correction_supersedes_old_known_answer_across_three_reviews(round_case):
    h, invoke, _, _ = round_case
    old, key = first(round_case)
    second = restart(round_case)
    second = answer(invoke,second,key,'unknown')
    while second['display']['questions']:
        q=second['display']['questions'][0]
        second=answer(invoke,second,q['path'],'skipped')
    body(h.round_finish(dict(operation_ref=second['operation_ref'],step=second['step'])))
    third=restart(round_case)
    assert all(q['path'] != key for q in third['display']['questions'])
    assert not any(a['action_id']=='reduce_rubbing' for a in third['display']['behavior_guidance']['actions'])
    assert any(q['path']==key and q['current']=='unknown' for q in third['answer_controls'])


def test_flattening_preserves_original_date_and_source_until_explicit_correction():
    source={'operation_ref':'sha256:'+'a'*64}
    target=dict(product_id='a',product_version='v1',period='morning',site='face',frequency='regular',field='method.friction')
    item=dict(scope=target,value='strong',confirmed_at='2026-11-01',source=source)
    doc={'rows':[dict(id='r8',product_id='a',schedule='morning',site='face',frequency='regular')],
         'product_versions':{'a':'v1'},'context':{'discomfort':'none'},
         'afa_review':{'day':'2026-11-27','history':[],'memory':{'version':memory.VERSION,'items':[item],'risks':[]}}}
    current={'operation_ref':'sha256:'+'b'*64}
    assert memory.entries(doc,current)[0]==[item]
    doc['afa_review']['corrections']={'r8~morning|method.friction':'gentle'}
    values,_=memory.entries(doc,current)
    assert values==[dict(scope=target,value='gentle',confirmed_at='2026-11-27',source=current)]


def test_source_deadline_caps_new_root_and_result(round_case):
    h, invoke, _, _ = round_case
    old, _ = first(round_case)
    def source_ref(ctx,_):
        return {'ref':member_completion._admission(ctx,_issue_server_quota_operation_context(old['operation_ref'],'routine_review')).record_ref}
    ref=body(h.run(source_ref))['ref']
    # A shortened live source deadline must not become a new full lifetime.
    h.db.execute("UPDATE care_sensitive.app_history_record SET state='PENDING_DELETE',delete_after=clock_timestamp()+interval '1 day' WHERE record_ref=%s",(ref,))
    deadline=h.db.execute('SELECT delete_after FROM care_sensitive.app_history_record WHERE record_ref=%s',(ref,)).fetchone()['delete_after']
    new=restart(round_case)
    q=new['display']['questions'][0];new=answer(invoke,new,q['path'],'ordinary')
    body(h.round_finish(dict(operation_ref=new['operation_ref'],step=new['step'])))
    def refs(ctx,_):
        op=_issue_server_quota_operation_context(new['operation_ref'],'routine_review')
        from skin_engine.kb_preview import member_result
        return {'refs':[rounds._binding(ctx,op).record_ref,member_completion._admission(ctx,op).record_ref,member_result.binding(ctx,op).record_ref]}
    refs=body(h.run(refs))['refs']
    dates=h.db.execute('SELECT delete_after FROM care_sensitive.app_history_record WHERE record_ref=ANY(%s)',(refs,)).fetchall()
    assert len(dates)==3 and all(r['delete_after']==deadline for r in dates)


def test_correction_keeps_independent_explicit_habit(round_case):
    h, invoke, payload, _ = round_case
    payload.update(command='start_afa',context={'goal':'review','discomfort':'none','concern':'friction'})
    turn=body(invoke(rounds.start,payload))
    friction=turn['display']['questions'][0]['path']
    turn=answer(invoke,turn,friction,'gentle')
    drying=turn['display']['questions'][0]
    assert drying['path'].endswith('|method.drying')
    # A nonanswer is also an explicit independent answer to preserve.
    turn=answer(invoke,turn,drying['path'],'skipped')
    while turn['display']['questions']:
        turn=answer(invoke,turn,turn['display']['questions'][0]['path'],'ordinary')
    turn=answer(invoke,turn,friction,'strong')
    assert any(c['path']==drying['path'] and c['current']=='skipped' for c in turn['answer_controls'])
    assert all(q['path']!=drying['path'] for q in turn['display']['questions'])


def test_unoffered_habit_cannot_be_injected(round_case):
    _,invoke,payload,_=round_case
    payload.update(command='start_afa',context={'goal':'review','discomfort':'none','concern':'friction'})
    turn=body(invoke(rounds.start,payload))
    assert invoke(rounds.answer,dict(command='answer',operation_ref=turn['operation_ref'],
        step=turn['step'],path='r1~morning|method.drying',value='skipped'))['statusCode'] != 200


@pytest.mark.parametrize('value,days,reuse', [('strong',1,True),('strong',29,True),('strong',30,False),
                                          ('unknown',6,True),('unknown',7,False)])
def test_next_day_and_confirmation_deadline(round_case,monkeypatch,value,days,reuse):
    from skin_engine.kb_preview import member_afa
    old,key=first(round_case,value)
    original_begin=member_afa.begin
    def later(doc,now,concern,**options):
        original_begin(doc,now+timedelta(days=days),concern,**options)
    # Advance the review day independently of physical retention; both
    # deadlines have separate contracts and must not be conflated.
    monkeypatch.setattr(member_afa,'begin',later)
    new=restart(round_case)
    assert bool(new['display']['reused_context']) is reuse
    repeated=any(q['path']==key for q in new['display']['questions'])
    assert repeated is not reuse
    if reuse:
        _,invoke,_,_=round_case
        if value=='strong':
            q=new['display']['questions'][0]
            new=answer(invoke,new,q['path'],'ordinary')
            assert any(a['action_id']=='reduce_rubbing' for a in new['display']['behavior_guidance']['actions'])


def test_source_expiring_between_http_read_and_release_blocks_result(round_case,tmp_path,monkeypatch):
    from test_app_public_member_composition import TOKEN
    from test_app_public_dispatch import handlers,event
    from test_app_public_runtime_context import issue
    from skin_engine.kb_preview import member_http
    from skin_engine.kb_preview.release_catalog import ReleaseCatalogBridge
    h,invoke,_,model=round_case
    old,_=first(round_case)
    new=restart(round_case)
    new=answer(invoke,new,new['display']['questions'][0]['path'],'ordinary')
    body(h.round_finish(dict(operation_ref=new['operation_ref'],step=new['step'])))
    def ref(ctx,_):
        return {'ref':member_completion._admission(ctx,_issue_server_quota_operation_context(old['operation_ref'],'routine_review')).record_ref}
    source=body(h.run(ref))['ref']
    context=issue(h.environment)
    routes=handlers(lambda *_:None)
    routes.update(member_http.compose_kb_member_routes(context=context,
        client_factory=lambda name:h.kms if name=='kms' else h.rds,
        bridge=ReleaseCatalogBridge(tmp_path/'held.zip'),model=model))
    app=member_http.KbMemberCandidateDispatcher(context=context,routes=routes)
    projection=member_http.response_view
    changed=[]
    def expire(value):
        # Projection follows the initial protected read and precedes the fresh
        # release authorization. _response now receives an empty envelope to
        # avoid serializing the full result twice; it is no longer a data hook.
        if value.get('result',{}).get('context_sources'):
            h.db.execute("UPDATE care_sensitive.app_history_record SET state='PENDING_DELETE',delete_after=clock_timestamp() WHERE record_ref=%s",(source,))
            changed.append(True)
        return projection(value)
    monkeypatch.setattr(member_http,'response_view',expire)
    e=event('POST','/api/v1/app/kb/read',json.dumps(dict(version='poppy-kb-member-v1',command='read',operation_ref=new['operation_ref'])))
    e['headers']={'content-type':'application/json','authorization':'Bearer '+TOKEN}
    result=app.dispatch(e)
    assert changed==[True] and result['statusCode']!=200, result
    assert 'reused_context' not in result['body']


@pytest.fixture(autouse=True)
def historical_v9_path(monkeypatch):
    """These assertions protect stored v9 behavior; v11/v12 have separate tests."""
    from skin_engine.kb_preview import member_afa
    original=member_afa.begin
    def pinned(doc, now, concern, **options):
        options['policy_version']=options.get('policy_version') or member_afa.VERSION
        return original(doc, now, concern, **options)
    monkeypatch.setattr(member_afa,'begin',pinned)
