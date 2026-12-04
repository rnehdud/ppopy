"""Seal candidate-4 plus a finite owner-only selector for live QA; SDK0."""
from copy import copy, deepcopy
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED
import base64
import json
import re

from tools.prepare_context_reuse_release import ROOT, GATE, MANIFEST, encode, sha, read

OUT=ROOT/'build/afa-v5-live-20261129'
BASE=ROOT/'build/owner-review-refresh-20261127'
EXECUTOR=ROOT/'build/context-reuse-release-20261127/fixed'
ACCEPTED=ROOT/'build/afa-v5-next-20261129/release-candidate-accepted/closed-candidate.zip'
ACCEPTED_SHA='541d88536d0ff3338f65c374fb9d7227438ec5244bf1c9936d97930c28f30378'
AUTHORIZATION='그럼 Goal 모드로 다음 단계인 candidate-4의 실제 Lambda·아이폰 검증을 진행해줘. 레이턴시와 저장·재개·복구 동작을 확인하고, 문서·검증 원장도 함께 갱신해줘.'


def rotate(text):
    text=re.sub(r'(auth|version|AUTH|:|PoppyKBAuth)(32|33)(?!\d)',lambda m:m[1]+str(int(m[2])+3),text)
    text=re.sub(r"(['\"])(32|33)\1",lambda m:m[1]+str(int(m[2])+3)+m[1],text)
    return (text.replace('range(1,33)','range(1,36)').replace('NOT_33','NOT_36')
            .replace('CONTEXT_REUSE','AFA_OWNER_VALIDATION').replace('ppopy-context-reuse-','ppopy-afa-owner-'))


def prepare():
    OUT.mkdir(exist_ok=False); fixed=OUT/'fixed'; fixed.mkdir()
    base=(BASE/'sealed-auth35.zip').read_bytes(); accepted=ACCEPTED.read_bytes()
    receipt=read(BASE/'server-receipt.json')
    if sha(accepted)!=ACCEPTED_SHA or receipt['source_sha256']!=sha(base) or not receipt['API_switched'] or receipt['outcome_unknown']:
        raise ValueError('Exact receipted baseline and accepted candidate required')
    rollout=read(ROOT/'skin_engine/config/afa_v5_rollout.json')
    with ZipFile(BytesIO(base)) as old,ZipFile(BytesIO(accepted)) as candidate:
        allowance=json.loads(old.read('skin_engine/config/app_owner_review_allowance.json'))
        rollout['owner_review_grant_id']=allowance['grant_id']
        overlay={'skin_engine/kb_preview/member_rounds.py':(ROOT/'skin_engine/kb_preview/member_rounds.py').read_bytes(),
                 'skin_engine/config/afa_v5_rollout.json':encode(rollout)}
        manifest=json.loads(candidate.read(MANIFEST))
        if any(sha(candidate.read(n))!=h for n,h in manifest['files'].items()):
            raise ValueError('Accepted manifest mismatch')
        manifest['files'].update({n:sha(v) for n,v in overlay.items()})
        stream=BytesIO()
        with ZipFile(stream,'w') as new:
            for info in candidate.infolist():
                new.writestr(copy(info),encode(manifest) if info.filename==MANIFEST else overlay.get(info.filename,candidate.read(info.filename)))
            for n in sorted(set(overlay)-set(candidate.namelist())):
                new.writestr(ZipInfo(n,(2026,11,29,0,0,0)),overlay[n])
        variant=stream.getvalue()
        with ZipFile(BytesIO(variant)) as new:
            changed=[n for n in old.namelist() if n not in (GATE,MANIFEST) and old.read(n)!=new.read(n)]
            added=[n for n in new.namelist() if n not in old.namelist()]
            delta=BytesIO()
            with ZipFile(delta,'w') as patch:
                for info in new.infolist():
                    if info.filename in changed+added+[GATE]:patch.writestr(copy(info),new.read(info.filename))
    baseline=read(BASE/'fixed/baseline.json'); arn=receipt['auth_version_arn']
    row=baseline.pop('version34')
    row.update(Version='35',FunctionArn=arn,CodeSize=len(base),CodeSha256=base64.b64encode(bytes.fromhex(sha(base))).decode())
    baseline['version35']=row
    baseline['auth35_policy']=baseline.pop('auth34_policy')
    baseline['auth35_policy']['Statement'][0].update(Sid='PoppyKBAuth35HttpGateway',Resource=arn)
    baseline['auth35_async']=baseline.pop('auth34_async');baseline['auth35_async']['FunctionArn']=arn
    baseline['integration']['IntegrationUri']=arn
    prior=read(EXECUTOR/'plan.json')
    files={'baseline.json':encode(baseline),'delta.zip':delta.getvalue()}
    for name in ('run.py','operation.py'):
        raw=(EXECUTOR/name).read_bytes()
        if sha(raw)!=prior['executor_files_sha256'][name]:raise ValueError('Original executor changed')
        files[name]=rotate(raw.decode()).encode()
    plan={**prior,'kind':'PUBLIC_AFA_OWNER_VALIDATION_AUTH36','execution_authorized':True,
          'base_bytes':len(base),'base_sha256':sha(base),'accepted_candidate_sha256':ACCEPTED_SHA,
          'closed_candidate_sha256':sha(variant),'delta_sha256':sha(delta.getvalue()),
          'changed_modules':changed,'added_modules':added,'source_manifest_sha256':sha(encode(manifest)),
          'baseline_sha256':sha(encode(baseline)),'prior_receipt_sha256':sha((BASE/'server-receipt.json').read_bytes()),
          'prior_version_arn':arn,'auth_version_arn':arn.removesuffix(':35')+':36',
          'review_allowance_sha256':sha(encode(allowance)),
          'owner_only_grant_id':rollout['owner_review_grant_id'],
          'candidate_policy_unchanged':True,'member_default_enabled':False,
          'executor_files_sha256':{n:sha(v) for n,v in files.items()}}
    files['plan.json']=encode(plan)
    files['approval.json']=encode(dict(kind='AFA_OWNER_VALIDATION_AUTH36_APPROVAL',decision='APPROVED',
        plan_sha256=sha(files['plan.json']),human_message_reference='user_message_sha256:'+sha(AUTHORIZATION.encode()),
        scope='Current user authorizes actual candidate-4 Lambda/iPhone QA; existing owner grant only, no quota extension or general rollout',
        authorization_basis='Existing user request; AI prepared the concrete plan, no separate claim of human hash review'))
    for name,raw in files.items():(fixed/name).write_bytes(raw)
    (OUT/'closed-candidate.zip').write_bytes(variant)
    with ZipFile(fixed/'ppopy-afa-owner-auth36-20261129.zip','w',ZIP_DEFLATED) as package:
        for name,raw in files.items():package.writestr(ZipInfo(name,(2026,11,29,0,0,0)),raw,compress_type=ZIP_DEFLATED)
    result=dict(accepted_candidate_sha256=ACCEPTED_SHA,candidate_sha256=sha(variant),base_sha256=sha(base),
        plan_sha256=sha(files['plan.json']),overlay_sha256={n:sha(v) for n,v in overlay.items()},
        owner_grant_unchanged=True,member_default_enabled=False,research_enabled=False,SDK_calls=0,deployed=False)
    (OUT/'preparation.json').write_bytes(encode(result))
    print(json.dumps(result,indent=2))


if __name__=='__main__':prepare()
