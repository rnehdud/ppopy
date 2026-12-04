"""Receipted auth36 v9/v10 rounds must survive the latency-only transport changes."""
from copy import copy
from hashlib import sha256
from io import BytesIO
import json,os,inspect
from pathlib import Path
from zipfile import ZipFile
import pytest
from test_kb_atomic_code_policy import local_endpoint,scoped_case,postgres17
from test_kb_member_population_scope import review,worker,public_vault,public_member
from test_kb_member_completion import body
from skin_engine.kb_preview import member_rounds as rounds,member_http,member_completion
from skin_engine.kb_preview.release_catalog import RUNTIME_MODULES,RUNTIME_POLICIES,evaluation_identity

def runtime_pins(archive):
    names=[n+'.py' for n in RUNTIME_MODULES]+[n+'.json' for n in RUNTIME_POLICIES if n!='evaluation_compatibility']
    return {n:sha256(archive.read('skin_engine/kb_preview/'+n)).hexdigest() for n in names}

def test_transport_alias_matches_exact_sealed_candidate_and_rejects_rule_edits(tmp_path):
    with ZipFile('build/afa-v5-live-20261129/sealed-auth36.zip') as old, ZipFile(os.environ.get('AFA_UPGRADE_CANDIDATE','build/afa-latency-20261129/auth38b/sealed-auth38.zip')) as new:
        before,after=runtime_pins(old),runtime_pins(new)
        policy=json.loads(new.read('skin_engine/kb_preview/evaluation_compatibility.json'))
    path=tmp_path/'equivalence.json';path.write_text(json.dumps(policy))
    assert evaluation_identity(after,path)==evaluation_identity(before,path)
    changed=dict(after);changed['member_http.py']='0'*64
    assert evaluation_identity(changed,path)!=evaluation_identity(before,path)
    policy['transport_replay']['candidate_runtime_files_sha256']['rules.json']='0'*64
    path.write_text(json.dumps(policy))
    with pytest.raises(ValueError,match='cannot change evaluation rules'):
        evaluation_identity(after,path)

@pytest.mark.usefixtures('postgres17')
@pytest.mark.parametrize('version',['member-whole-afa-v9','member-whole-afa-v10'])
@pytest.mark.parametrize('completed',[False,True])
@pytest.mark.parametrize('source_version',[36,38,39])
def test_receipted_stored_round_survives(local_endpoint,monkeypatch,tmp_path,version,completed,source_version):
    from test_app_public_member_composition import TOKEN
    from test_app_public_dispatch import handlers,event
    from test_app_public_runtime_context import issue
    from skin_engine.kb_preview.dialogue import CodePolicyChoice
    h,bridge,p,current=local_endpoint
    # The workspace contains independent, undeployed KB edits. This fixture
    # binds only the exact candidate's attested identity; the same regression
    # is also executed with every sealed candidate source file overlaid in an
    # isolated test tree, so workspace edits cannot pass as deployed code.
    with ZipFile(os.environ.get('AFA_UPGRADE_CANDIDATE','build/afa-latency-20261129/auth38b/sealed-auth38.zip')) as candidate:
        candidate_policy=tmp_path/'candidate-equivalence.json'
        candidate_policy.write_bytes(candidate.read('skin_engine/kb_preview/evaluation_compatibility.json'))
        bridge._runtime_fingerprint=evaluation_identity(runtime_pins(candidate),candidate_policy)
    source,pin={36:('build/afa-v5-live-20261129/sealed-auth36.zip','7acd76fcb8ed264545811a90e67d04433df79262642507554201b4b32703000b'),
                38:('build/afa-latency-20261129/auth38c/sealed-auth38.zip','27ef118402f387cc068d4eb9b4425f246f2db432bb2233bbf79a043ea38292e9'),
                39:('build/afa-latency-structural-20261129/auth39/sealed-auth39.zip','330122d2c84dd8ebf7379966846e20ab1eb7058d0c109c3a81538200b9016aac')}[source_version]
    raw=Path(source).read_bytes()
    assert sha256(raw).hexdigest()==pin
    p.update(command='start_afa',context={'goal':'review','discomfort':'none','concern':'friction','population':'adult'})
    with ZipFile(BytesIO(raw)) as archive,monkeypatch.context() as old:
        folder='skin_engine/kb_preview/'
        names=[n+'.py' for n in RUNTIME_MODULES]+[n+'.json' for n in RUNTIME_POLICIES if n!='evaluation_compatibility']
        pins={n:sha256(archive.read(folder+n)).hexdigest() for n in names}
        policy=tmp_path/'old-equivalence.json';policy.write_bytes(archive.read(folder+'evaluation_compatibility.json'))
        previous=copy(bridge);previous._runtime_fingerprint=evaluation_identity(pins,policy)
        for module in (member_completion,rounds,member_http):
            namespace=dict(vars(module));path=module.__name__.replace('.','/')+'.py'
            exec(compile(archive.read(path),path,'exec'),namespace)
            if module is rounds:
                # Local fixture selects the same version as the original finite
                # owner selector; it does not alter deployed grant or policy.
                namespace['_new_afa_version']=lambda ctx:version
            for name,value in namespace.items():
                if getattr(inspect.unwrap(value),'__globals__',None) is namespace or (isinstance(value,type) and value.__module__==module.__name__):
                    old.setattr(module,name,value)
        runtime=issue(h.environment)
        app=member_http.KbMemberCandidateDispatcher(context=runtime,routes={**handlers(lambda *_:None),
            **member_http.compose_kb_member_routes(context=runtime,client_factory=lambda name:h.kms if name=='kms' else h.rds,
                bridge=previous,model=CodePolicyChoice())})
        def request(channel,payload):
            e=event('POST','/api/v1/app/kb/'+channel,json.dumps({'version':'poppy-kb-member-v1',**payload}))
            e['headers']={'content-type':'application/json','authorization':'Bearer '+TOKEN}
            return body(app.dispatch(e))
        turn=request('intake',p);operation=turn['operation_ref']
        assert turn['display']['policy']==version
        if completed:
            for _ in range(8):
                if not turn['display']['questions']:break
                q=turn['display']['questions'][0]
                turn=request('intake',dict(command='answer',operation_ref=operation,step=turn['step'],path=q['path'],value='unknown'))
            assert not turn['display']['questions']
            saved=request('intake',dict(command='finish',operation_ref=operation,step=turn['step']))
    resumed=body(current('read',dict(command='session',operation_ref=operation)))
    assert resumed.get('display')==turn['display'] and resumed.get('step')==turn['step'], resumed
    if completed:
        assert body(current('read',dict(command='read',operation_ref=operation)))==saved
        assert body(current('intake',dict(command='finish',operation_ref=operation,step=turn['step'])))==saved
    else:
        for _ in range(8):
            if not resumed['display']['questions']:break
            q=resumed['display']['questions'][0]
            resumed=body(current('intake',dict(command='answer',operation_ref=operation,step=resumed['step'],path=q['path'],value='unknown')))
        saved=body(current('intake',dict(command='finish',operation_ref=operation,step=resumed['step'])))
        assert saved['result']==resumed['display']
        assert body(current('read',dict(command='read',operation_ref=operation)))==saved
