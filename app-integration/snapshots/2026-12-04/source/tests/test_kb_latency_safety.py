"""Real disposable PG17: aggregation cannot bypass fresh delivery checks."""
import json
import pytest
from test_kb_member_population_scope import scoped_case,review,worker,public_vault,public_member
from test_kb_member_completion import body
from poppy_postgres17 import postgres17
from skin_engine.kb_preview import member_rounds as rounds,member_http

pytestmark=pytest.mark.usefixtures('postgres17')

@pytest.fixture
def endpoint(scoped_case):
    from test_app_public_member_composition import TOKEN
    from test_app_public_dispatch import handlers,event
    from test_app_public_runtime_context import issue
    h,b,model,_,p,start=scoped_case
    runtime=issue(h.environment)
    routes=handlers(lambda *_: (_ for _ in ()).throw(AssertionError('Unexpected path')))
    routes.update(member_http.compose_kb_member_routes(context=runtime,
        client_factory=lambda name:h.kms if name=='kms' else h.rds,bridge=b,model=model))
    app=member_http.KbMemberCandidateDispatcher(context=runtime,routes=routes)
    def request(channel,payload,token=TOKEN,accept=None):
        e=event('POST','/api/v1/app/kb/'+channel,json.dumps({'version':'poppy-kb-member-v1',**payload}))
        e['headers']={'content-type':'application/json','authorization':'Bearer '+token}
        if accept:e['headers']['Accept']=accept
        return app.dispatch(e)
    return h,b,p,start,request


def test_overview_is_same_data_with_one_authorized_request(endpoint):
    h,b,p,start,request=endpoint
    expected={'draft':body(request('read',{'command':'draft'})),
              'active':body(request('read',{'command':'active'}))}
    actual=request('read',{'command':'overview'})
    assert body(actual)==expected
    assert actual['headers']['Cache-Control']=='no-store'
    assert request('read',{'command':'overview'},token='X'*43)['statusCode']==401
    assert request('read',{'command':'overview','unknown':True})['statusCode']==400
    p['context']['population']='adult'
    turn=body(start(p))
    overview=body(request('read',{'command':'overview'}))
    assert overview['draft']==expected['draft']
    assert overview['active']['records'][0]['operation_ref']==turn['operation_ref']
    compact=body(request('read',{'command':'overview'},accept='application/json; active=pending-saves'))
    assert compact['active']['records']==[] and compact['draft']==overview['draft']


def test_overview_rejects_portfolio_changed_before_delivery(endpoint,monkeypatch):
    h,b,_,_,request=endpoint
    original=member_http._overview_release_snapshot;calls=[]
    def changed(domain,answer,portfolio):
        # A privileged observer bypasses the advisory contract. The fresh
        # release SELECT must still reject its committed revision change.
        h.db.execute('UPDATE service.app_routine_portfolio SET revision=revision+1')
        calls.append(1)
        return original(domain,answer,portfolio)
    monkeypatch.setattr(member_http,'_overview_release_snapshot',changed)
    assert request('read',{'command':'overview'})['statusCode']!=200
    assert len(calls)==1


def test_overview_rejects_expired_active_receipt(endpoint,monkeypatch):
    h,_,p,start,request=endpoint
    p['context']['population']='adult';body(start(p))
    original=rounds.active_in_transaction
    def expired(ctx):
        answer=original(ctx)
        # Separate synthetic observer expires the receipt before release.
        h.db.execute("UPDATE care_sensitive.app_history_record SET state='PENDING_DELETE',delete_after=clock_timestamp()")
        return answer
    monkeypatch.setattr(rounds,'active_in_transaction',expired)
    assert request('read',{'command':'overview'})['statusCode']!=200


def test_fused_delivery_rejects_different_latest_view(endpoint,monkeypatch):
    _,_,p,start,_=endpoint;p['context']['population']='adult'
    original=rounds._view
    def newer(*args,**kw):
        view=original(*args,**kw)
        return {**view,'step':view.get('step',0)+1}
    monkeypatch.setattr(rounds,'_view',newer)
    assert start(p)['statusCode']==409


@pytest.mark.parametrize("source_version",[8,9,10,11])
def test_actual_previous_turn_survives_transport_upgrade(endpoint,monkeypatch,tmp_path,source_version):
    from pathlib import Path
    from test_kb_member_rounds import FirstQuestion
    from zipfile import ZipFile
    from skin_engine.kb_preview import member_completion as completion
    from skin_engine.kb_preview.release_catalog import PopulationScopedReleaseBridge,evaluation_identity
    from skin_engine.kb_preview.app_bridge import digest
    source=Path({8:'build/ppopy_kb_latency_20261111/actual-auth8-source.zip',
                 9:'build/ppopy_kb_read_snapshot_20261111/actual-auth9-source.zip',
                 10:'build/ppopy_kb_read_release_20261111/actual-auth10-source.zip',
                 11:'build/kb-write-latency/fixed/closed-candidate.zip'}[source_version])
    if not source.is_file():pytest.fail('exact receipted source required for upgrade proof')
    h,bridge,p,_,request=endpoint
    # Freeze the receipted pre-behavior engine for old admissions. Requiring
    # today's source to equal an old checkpoint incorrectly prevents any policy
    # upgrade. The new side must reproduce the full old digest, not rewrite it.
    from skin_engine.kb_preview.release_catalog import RUNTIME_MODULES,RUNTIME_POLICIES
    from hashlib import sha256
    checkpoint=json.loads(Path('docs/launch_evidence/ledger/P3-A05-owned-routine-review-20261112/source-checkpoint.json').read_text())
    folder=Path('skin_engine/kb_preview')
    names=[n+'.py' for n in RUNTIME_MODULES]+[n+'.json' for n in RUNTIME_POLICIES if n!='evaluation_compatibility']
    pins={n:checkpoint['source_files'][str(folder/n)] for n in names}
    historical=Path('build/answer-search-auth18-app-20261113/actual-sealed-server.zip')
    assert sha256(historical.read_bytes()).hexdigest()=='0a9b20edd2918ddf5bd3e232ecab2cccd4a22a6f3d6c1e845fb8c50bbb3d2a3a'
    with ZipFile(historical) as frozen:
        assert all(sha256(frozen.read(str(folder/n))).hexdigest()==pins[n]
                   for n in names if n!='lambda_entry.py')
        # lambda_entry alone is generated during sealing, not an evaluation rule.
        assert sha256((folder/'lambda_entry.py').read_bytes()).hexdigest()==pins['lambda_entry.py']
        frozen_questions=frozen.read(str(folder/'question_policy.py'))
        frozen_snapshot=frozen.read(str(folder/'member_result.py'))
    class PriorBoundary(PopulationScopedReleaseBridge):
        def implementation_fingerprint(self):
            return evaluation_identity(pins,folder/'evaluation_compatibility.json')
    prior_bridge=PriorBoundary.__new__(PriorBoundary)
    prior_bridge.__dict__.update(bridge.__dict__)
    assert prior_bridge.implementation_fingerprint()==evaluation_identity(pins,folder/'evaluation_compatibility.json')
    p['context']['population']='adult'
    # Execute the previous actual HTTP/round/completion implementations against
    # the same disposable DB, then resume its immutable turn with new code.
    with ZipFile(source) as archive,monkeypatch.context() as old:
        from skin_engine.kb_preview import question_policy,member_result
        for module,data,name in ((question_policy,frozen_questions,'prepare'),(member_result,frozen_snapshot,'snapshot')):
            namespace=dict(module.__dict__)
            exec(compile(data,module.__file__,'exec'),namespace)
            old.setattr(module,name,namespace[name])
        if source_version==11:
            from hashlib import sha256
            receipt=json.loads(Path('docs/launch_evidence/ledger/P3-A05-kb-write-snapshot-actual-20261112/receipt.json').read_text())
            # Only the gate differs between this closed package and the actual
            # deployed auth11. Verify the entire receipted source-file manifest.
            manifest=archive.read('public-source-manifest.json')
            assert sha256(manifest).hexdigest()==receipt['source_manifest_sha256']
            assert all(sha256(archive.read(n)).hexdigest()==pin for n,pin in json.loads(manifest)['files'].items())
        for module in (completion,rounds,member_http):
            path='skin_engine/kb_preview/'+module.__name__.rsplit('.',1)[1]+'.py'
            namespace=dict(module.__dict__)
            exec(compile(archive.read(path),module.__file__,'exec'),namespace)
            for name,value in namespace.items():
                if getattr(value,'__globals__',None) is namespace or (isinstance(value,type) and value.__module__==module.__name__):
                    old.setattr(module,name,value)
        # A new old-code route closure is required, rather than invoking the
        # already assembled current endpoint closure.
        from test_app_public_member_composition import TOKEN
        from test_app_public_dispatch import handlers,event
        from test_app_public_runtime_context import issue
        runtime=issue(h.environment)
        routes=handlers(lambda *_:None)
        routes.update(member_http.compose_kb_member_routes(context=runtime,
            client_factory=lambda name:h.kms if name=='kms' else h.rds,bridge=prior_bridge,model=FirstQuestion()))
        app=member_http.KbMemberCandidateDispatcher(context=runtime,routes=routes)
        e=event('POST','/api/v1/app/kb/intake',json.dumps({'version':'poppy-kb-member-v1',**p}))
        e['headers']={'content-type':'application/json','authorization':'Bearer '+TOKEN}
        started=body(app.dispatch(e))
    resumed=body(request('read',dict(command='session',operation_ref=started['operation_ref'])))
    assert resumed==started
    q=resumed['display']['questions'][0]
    answered=body(request('intake',dict(command='answer',operation_ref=resumed['operation_ref'],step=resumed['step'],path=q['path'],value='skipped')))
    saved=body(request('intake',dict(command='finish',operation_ref=answered['operation_ref'],step=answered['step'])))
    assert saved['status']=='completed'
    assert body(request('read',dict(command='read',operation_ref=started['operation_ref'])))==saved
    # Future unreviewed edits cannot silently reuse this compatibility alias.
    policy=json.loads((folder/'evaluation_compatibility.json').read_bytes())
    changed={**policy['candidate_runtime_files_sha256'],'question_policy.py':'0'*64}
    assert evaluation_identity(changed,Path('skin_engine/kb_preview/evaluation_compatibility.json'))==digest(changed)
    assert digest(changed)!=policy['evaluation_fingerprint']
    # A policy claiming a changed question engine is equivalent is rejected.
    forged={**policy,'candidate_runtime_files_sha256':changed}
    policy_path=tmp_path/'forged-equivalence.json';policy_path.write_text(json.dumps(forged))
    with pytest.raises(ValueError):evaluation_identity(changed,policy_path)
    policy=json.loads((folder/'evaluation_compatibility.json').read_bytes())
    changed={**policy['candidate_runtime_files_sha256'],'member_http.py':'0'*64}
    assert evaluation_identity(changed,Path('skin_engine/kb_preview/evaluation_compatibility.json'))==digest(changed)


def test_server_visible_edit_contract_for_local_preview(endpoint):
    from pathlib import Path
    h,b,p,_,request=endpoint
    base=body(request('read',{'command':'draft'}))
    rid=base['rows'][0]['id']
    cases=[{'morning_water_only':True},
           {f'rows.{rid}.schedule':'evening'},
           {f'rows.{rid}.frequency':'occasional',f'rows.{rid}.site':'neck'},
           {f'period_orders.{rid}.morning':2},
           {'morning_water_only':False,f'rows.{rid}.schedule':'both',f'period_orders.{rid}.evening':1},
           {f'rows.{rid}.order':2}]
    fields=('id','product_id','temporary_name','stage_label','schedule','frequency','site','order','period_orders')
    def visible(d):return dict(morning_water_only=d['morning_water_only'],rows=[{k:r[k] for k in fields if k in r} for r in d['rows']])
    outputs=[]
    for edits in cases:
        result=body(request('intake',dict(command='preview',portfolio_revision=base['portfolio_revision'],portfolio_hash=base['portfolio_fingerprint'],catalog_hash=base['catalog_sha256'],edits=edits)))
        outputs.append(dict(edits=edits,expected=visible(result)))
    Path('build/ppopy_kb_latency_20261111/draft-parity.json').write_text(json.dumps(dict(kind='synthetic_server_draft_contract',draft=base,cases=outputs),ensure_ascii=False))


def test_save_delivery_mismatch_rolls_back_before_commit(endpoint,monkeypatch):
    # Delivery proof is now inside the atomic save. Mismatched acknowledged bytes
    # cannot commit a result; an explicit retry can save the unchanged turn.
    h,_,p,_,request=endpoint
    p['context']['population']='adult'
    turn=body(request('intake',p))
    op=turn['operation_ref']
    for _ in range(8):
        if not turn['display']['questions']:break
        q=turn['display']['questions'][0]
        turn=body(request('intake',dict(command='answer',operation_ref=op,step=turn['step'],path=q['path'],value='skipped')))
    assert not turn['display']['questions']
    with monkeypatch.context() as m:
        from skin_engine.miray_closed_loop_envelope_store_test import _Transaction
        original=_Transaction.written_bytes
        def mismatched(ctx,binding):
            value=original(ctx,binding)
            return b'{}' if value is not None and binding.scope=='routine_result' else value
        m.setattr(_Transaction,'written_bytes',mismatched)
        assert request('intake',dict(command='finish',operation_ref=op,step=turn['step']))['statusCode']!=200
    assert body(request('read',dict(command='read',operation_ref=op)))['status']=='not_started'
    assert h.db.execute("SELECT count(*) AS n FROM care_sensitive.app_loop_envelope_record WHERE scope='routine_result'").fetchone()['n']==0
    assert body(request('intake',dict(command='finish',operation_ref=op,step=turn['step'])))['status']=='completed'
    assert body(request('read',dict(command='read',operation_ref=op)))['status']=='completed'
    assert h.db.execute("SELECT count(*) AS n FROM care_sensitive.app_loop_envelope_record WHERE scope='routine_result'").fetchone()['n']==2
