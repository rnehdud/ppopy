"""Exact pre-optimization transport must retain its stored questions/results."""
from copy import copy
from hashlib import sha256
from pathlib import Path
from zipfile import ZipFile
import inspect
import json
import pytest
from test_kb_atomic_code_policy import local_endpoint, scoped_case, postgres17
from test_kb_member_population_scope import review, worker, public_vault, public_member
from test_kb_member_completion import body
from skin_engine.kb_preview import member_rounds, member_completion, member_http, member_afa
from skin_engine.kb_preview.release_catalog import evaluation_identity, RUNTIME_MODULES, RUNTIME_POLICIES

ARCHIVE=Path('docs/launch_evidence/ledger/P3-A05-member-db-optimization-20261201/previous-transport.zip')
POLICY=Path('skin_engine/kb_preview/evaluation_compatibility.json')


def test_storage_alias_is_exact_and_rejects_rule_changes(tmp_path):
    policy=json.loads(POLICY.read_bytes());entry=policy['storage_transport_replay']
    names=[n+'.py' for n in RUNTIME_MODULES]+[n+'.json' for n in RUNTIME_POLICIES if n!='evaluation_compatibility']
    current={n:sha256((POLICY.parent/n).read_bytes()).hexdigest() for n in names}
    assert current==entry['candidate_runtime_files_sha256']
    assert evaluation_identity(current,POLICY)==evaluation_identity(entry['baseline_runtime_files_sha256'],POLICY)
    changed={**current,'member_rounds.py':'0'*64}
    assert evaluation_identity(changed,POLICY)!=evaluation_identity(current,POLICY)
    entry['candidate_runtime_files_sha256']['rules.json']='0'*64
    path=tmp_path/'invalid.json';path.write_text(json.dumps(policy))
    with pytest.raises(ValueError,match='cannot change evaluation rules'):evaluation_identity(current,path)


@pytest.mark.usefixtures('postgres17')
@pytest.mark.parametrize('completed',[False,True])
def test_previous_workspace_round_survives(local_endpoint,monkeypatch,completed):
    from test_app_public_member_composition import TOKEN
    from test_app_public_dispatch import handlers,event
    from test_app_public_runtime_context import issue
    from skin_engine.kb_preview.dialogue import CodePolicyChoice
    h,bridge,p,request=local_endpoint
    p.update(command='start_afa',context=dict(goal='review',discomfort='none',concern='none',population='adult'))
    with ZipFile(ARCHIVE) as archive,monkeypatch.context() as old:
        pins=json.loads(archive.read('runtime-pins.json'))
        previous=copy(bridge);previous._runtime_fingerprint=evaluation_identity(pins,POLICY)
        for module in (member_completion,member_rounds,member_http):
            path=module.__name__.replace('.','/')+'.py';raw=archive.read(path)
            assert sha256(raw).hexdigest()==pins[Path(path).name]
            namespace=dict(vars(module));exec(compile(raw,path,'exec'),namespace)
            if module is member_rounds:namespace['_new_afa_version']=lambda ctx:member_afa.ADAPTIVE_VERSION
            for name,value in namespace.items():
                if getattr(inspect.unwrap(value),'__globals__',None) is namespace or (isinstance(value,type) and value.__module__==module.__name__):
                    old.setattr(module,name,value)
        runtime=issue(h.environment)
        app=member_http.KbMemberCandidateDispatcher(context=runtime,routes={**handlers(lambda *_:None),
            **member_http.compose_kb_member_routes(context=runtime,client_factory=lambda n:h.kms if n=='kms' else h.rds,
                                                 bridge=previous,model=CodePolicyChoice())})
        def prior(channel,payload):
            e=event('POST','/api/v1/app/kb/'+channel,json.dumps(dict(version='poppy-kb-member-v1',**payload)))
            e['headers']={'content-type':'application/json','authorization':'Bearer '+TOKEN}
            return body(app.dispatch(e))
        turn=prior('intake',p);op=turn['operation_ref']
        q=turn['display']['questions'][0]
        turn=prior('intake',dict(command='answer',operation_ref=op,step=turn['step'],path=q['path'],value='unknown'))
        if completed:saved=prior('intake',dict(command='finish',operation_ref=op,step=turn['step']))
    resumed=body(request('read',dict(command='session',operation_ref=op)))
    assert resumed['display']==turn['display'] and resumed['step']==turn['step']
    if not completed:saved=body(request('intake',dict(command='finish',operation_ref=op,step=turn['step'])))
    assert body(request('read',dict(command='read',operation_ref=op)))==saved
    assert body(request('read',dict(command='list_summaries')))['records'][0]['summary']==saved['result']['review_summary']
