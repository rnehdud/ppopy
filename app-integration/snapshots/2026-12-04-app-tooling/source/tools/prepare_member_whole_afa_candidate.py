"""Prepare a member AFA candidate from the receipted auth25 package. No AWS clients."""
from pathlib import Path
import base64
import copy
import json
import re
from io import BytesIO
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED

from tools.consumer_recovery_rollout import ARN, GATE, MANIFEST, encode, sha

ROOT=Path(__file__).resolve().parents[1]
OLD=ROOT/'build/catalog-enrichment-startup-20261116'
BASE=ROOT/'build/full-ingredient-20261117/app-client/actual-sealed-server.zip'
EXECUTOR=ROOT/'build/session-photo-repair-20261116/fixed'
FOLDER='skin_engine/kb_preview/'
COMPAT=FOLDER+'evaluation_compatibility.json'
CHANGED=[FOLDER+n+'.py' for n in ('member_rounds','member_http','member_completion','member_result')]
ADDED=[FOLDER+'member_afa.py',FOLDER+'member_context.py',FOLDER+'member_summary.py',*['skin_engine/dev_afa/'+n+'.py' for n in ('__init__','decision','whole','contrast','policy')],
       *['skin_engine/config/'+n+'.json' for n in ('dev_cleansing_afa','dev_routine_afa','dev_whole_routine_afa','member_context_reuse')]]


def prepare(out):
    base=BASE.read_bytes()
    receipt=json.loads((OLD/'server-receipt.json').read_bytes())
    if receipt['source_sha256']!=sha(base) or receipt['outcome_unknown'] or not receipt['API_switched']:
        raise ValueError('Exact deployed auth25 required')
    with ZipFile(BytesIO(base)) as old:
        gate=json.loads(old.read(GATE))
        if gate['deployment']['function_arn']!=ARN+':25':raise ValueError('Expected auth25')
        manifest=json.loads(old.read(MANIFEST))
        if set(old.namelist())!=set(manifest['files'])|{MANIFEST,GATE} or any(sha(old.read(k))!=h for k,h in manifest['files'].items()):
            raise ValueError('Original source inventory mismatch')
        if set(ADDED)&set(old.namelist()):raise ValueError('Existing source overlap')
        changes={n:(ROOT/n).read_bytes() for n in CHANGED+ADDED}
        compat=json.loads(old.read(COMPAT))
        current={k:sha(old.read(FOLDER+k)) for k in compat['baseline_runtime_files_sha256']}
        if current==compat['candidate_runtime_files_sha256']:raise ValueError('Unexpected historical equivalence')
        compat.update(baseline_runtime_files_sha256=current,evaluation_fingerprint=sha(encode(current)),
                      candidate_runtime_files_sha256={k:sha(changes[FOLDER+k]) if FOLDER+k in changes else v for k,v in current.items()})
        changes[COMPAT]=encode(compat)
        manifest['files'].update({k:sha(v) for k,v in changes.items()})
        gate.update(selected=False,public_enabled=False,deployment=None,internal_worker=None,owner_go_receipt_sha256=None)
        changes[GATE]=encode(gate)
        packed,delta=BytesIO(),BytesIO()
        with ZipFile(packed,'w') as new,ZipFile(delta,'w') as patch:
            for info in old.infolist():
                n=info.filename
                new.writestr(copy.copy(info),encode(manifest) if n==MANIFEST else changes.get(n,old.read(n)))
                if n in changes:patch.writestr(copy.copy(info),changes[n])
            for n in ADDED:
                info=ZipInfo(n,(2026,11,17,0,0,0))
                for z in (new,patch):z.writestr(copy.copy(info),changes[n])
    parent=json.loads((EXECUTOR/'plan.json').read_bytes())
    files={}
    for n in ('run.py','operation.py'):
        raw=(EXECUTOR/n).read_bytes()
        if sha(raw)!=parent['executor_files_sha256'][n]:raise ValueError('Executor drift')
        s=re.sub(r'(?<![0-9])(?:23|24)(?![0-9])',lambda m:str(int(m[0])+2),raw.decode())
        files[n]=s.replace('SESSION_PHOTO_REPAIR','MEMBER_WHOLE_AFA').encode()
    baseline=json.loads((OLD/'fixed-v2/baseline.json').read_bytes())
    baseline['version25']=baseline.pop('version24')
    baseline['version25'].update(Version='25',FunctionArn=ARN+':25',CodeSize=len(base),CodeSha256=base64.b64encode(bytes.fromhex(sha(base))).decode())
    baseline['auth25_policy']=baseline.pop('auth24_policy')
    baseline['auth25_policy']['Statement'][0].update(Resource=ARN+':25',Sid='PoppyKBAuth25HttpGateway')
    baseline['auth25_async']=baseline.pop('auth24_async')
    baseline['integration']['IntegrationUri']=ARN+':25'
    files.update({'baseline.json':encode(baseline),'delta.zip':delta.getvalue()})
    plan={**parent,'kind':'PUBLIC_MEMBER_WHOLE_AFA_AUTH26','base_sha256':sha(base),'base_bytes':len(base),
          'closed_candidate_sha256':sha(packed.getvalue()),'delta_sha256':sha(delta.getvalue()),'source_manifest_sha256':sha(encode(manifest)),
          'baseline_sha256':sha(encode(baseline)),'changed_modules':CHANGED+[COMPAT],'added_modules':ADDED,
          'prior_version_arn':ARN+':25','auth_version_arn':ARN+':26','executor_files_sha256':{n:sha(v) for n,v in files.items()}}
    files['plan.json']=encode(plan)
    out.mkdir(parents=True,exist_ok=False)
    for n,raw in files.items():(out/n).write_bytes(raw)
    (out/'closed-candidate.zip').write_bytes(packed.getvalue())
    with ZipFile(out/'operation.zip','w',ZIP_DEFLATED) as z:
        for n,raw in files.items():z.writestr(n,raw)
    print('plan',sha(files['plan.json']),'ZIP',sha((out/'operation.zip').read_bytes()))


if __name__=='__main__':
    import argparse
    args=argparse.ArgumentParser()
    args.add_argument('output',type=Path)
    prepare(args.parse_args().output)
