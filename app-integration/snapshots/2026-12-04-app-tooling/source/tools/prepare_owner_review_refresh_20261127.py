"""Prepare a bounded auth34 -> auth35 correction from its actual receipt; SDK0."""
from copy import copy, deepcopy
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED
import base64
import json
import re
from tools.prepare_context_reuse_release import ROOT, GATE, MANIFEST, encode, sha, read, AUTHORIZATION

PRIOR = ROOT / 'build/context-reuse-purpose-free-release-20261127'
OUT = ROOT / 'build/owner-review-refresh-20261127'
FILES = ['skin_engine/config/app_owner_review_allowance.json']


def rotate(text):
    text = re.sub(r'(auth|version|AUTH|:|PoppyKBAuth)(33|34)(?!\d)',
                  lambda m: m[1] + str(int(m[2]) + 1), text)
    text = re.sub(r"(['\"])(33|34)\1", lambda m: m[1] + str(int(m[2]) + 1) + m[1], text)
    return text.replace('range(1,34)', 'range(1,35)').replace('NOT_34', 'NOT_35')


def prepare():
    OUT.mkdir(exist_ok=False); fixed = OUT / 'fixed'; fixed.mkdir()
    base = (PRIOR / 'sealed-auth34.zip').read_bytes()
    receipt = read(PRIOR / 'server-receipt.json')
    assert receipt['API_switched'] and not receipt['outcome_unknown'] and receipt['source_sha256'] == sha(base)
    with ZipFile(BytesIO(base)) as old:
        manifest = json.loads(old.read(MANIFEST)); gate = json.loads(old.read(GATE))
        assert set(old.namelist()) == set(manifest['files']) | {GATE, MANIFEST}
        assert all(sha(old.read(n)) == h for n,h in manifest['files'].items())
        assert gate['deployment']['function_arn'] == receipt['auth_version_arn']
        from datetime import datetime, timezone, timedelta
        grant_old = json.loads(old.read(FILES[0]))
        start = datetime.now(timezone.utc).replace(second=0, microsecond=0)
        assert datetime.fromisoformat(grant_old['expires_at'].replace('Z','+00:00')) <= start
        grant = {**grant_old, 'grant_id':'owner-ui-review-20261127-v1',
                 'starts_at':start.strftime('%Y-%m-%dT%H:%M:%SZ'),
                 'expires_at':(start+timedelta(days=7)).strftime('%Y-%m-%dT%H:%M:%SZ')}
        assert grant['enabled'] and grant['max_units']==30
        changes = {FILES[0]:encode(grant)}
        manifest['files'].update({n:sha(v) for n,v in changes.items()})
        closed = deepcopy(gate); closed.update(selected=False, public_enabled=False, deployment=None)
        changes[GATE] = encode(closed)
        candidate, delta = BytesIO(), BytesIO()
        with ZipFile(candidate,'w') as new, ZipFile(delta,'w') as patch:
            for info in old.infolist():
                name = info.filename
                new.writestr(copy(info), encode(manifest) if name == MANIFEST else changes.get(name,old.read(name)))
                if name in changes: patch.writestr(copy(info),changes[name])
        allowance = json.loads(old.read('skin_engine/config/app_owner_review_allowance.json'))
    prior = read(PRIOR/'fixed/plan.json'); baseline = read(PRIOR/'fixed/baseline.json')
    arn = receipt['auth_version_arn']; new_arn = arn.removesuffix(':34') + ':35'
    version = baseline.pop('version33')
    version.update(Version='34',FunctionArn=arn,CodeSize=len(base),CodeSha256=base64.b64encode(bytes.fromhex(sha(base))).decode())
    baseline['version34'] = version
    baseline['auth34_policy'] = baseline.pop('auth33_policy')
    baseline['auth34_policy']['Statement'][0].update(Sid='PoppyKBAuth34HttpGateway',Resource=arn)
    baseline['auth34_async'] = baseline.pop('auth33_async'); baseline['auth34_async']['FunctionArn'] = arn
    baseline['integration']['IntegrationUri'] = arn
    files = {'baseline.json':encode(baseline),'delta.zip':delta.getvalue()}
    for name in ('run.py','operation.py'):
        raw = (PRIOR/'fixed'/name).read_bytes()
        assert sha(raw) == prior['executor_files_sha256'][name]
        source = rotate(raw.decode())
        if name == 'operation.py':
            previous_check = source[source.index('        if (review!=old_review'):source.index('        self.baseline=')]
            approved = (ROOT/'build/owner-review-refresh-20261120/fixed/operation.py').read_text()
            replacement = approved[approved.index('        stable_keys='):approved.index('        self.baseline=')]
            source = source.replace(previous_check,replacement)
        files[name] = source.encode()
    plan = {**prior,'kind':'PUBLIC_CONTEXT_REUSE_AUTH35','base_bytes':len(base),
            'base_sha256':sha(base),'closed_candidate_sha256':sha(candidate.getvalue()),
            'delta_sha256':sha(delta.getvalue()),'changed_modules':FILES,'added_modules':[],
            'source_manifest_sha256':sha(encode(manifest)),'baseline_sha256':sha(encode(baseline)),
            'prior_receipt_sha256':sha((PRIOR/'server-receipt.json').read_bytes()),
            'prior_version_arn':arn,'auth_version_arn':new_arn,
            'old_review_allowance_sha256':sha(encode(grant_old)), 'review_allowance_sha256':sha(encode(grant)),
            'executor_files_sha256':{n:sha(v) for n,v in files.items()}}
    files['plan.json'] = encode(plan)
    files['approval.json'] = encode(dict(kind='CONTEXT_REUSE_AUTH35_APPROVAL',decision='APPROVED',
        plan_sha256=sha(files['plan.json']), human_message_reference='user_message_sha256:'+sha('루틴 점검 횟수를 다 써서 내가 테스트해볼 수가 없네. 루틴 점검 내가 직접 해볼 수 있게 저번처럼 횟수 추가해줘.'.encode()),
        scope='User requested another finite 30 routine review tests for the same owner account, using prior method'))
    for name,raw in files.items(): (fixed/name).write_bytes(raw)
    (OUT/'closed-candidate.zip').write_bytes(candidate.getvalue())
    with ZipFile(fixed/'ppopy-context-reuse-auth35-20261127.zip','w',ZIP_DEFLATED) as package:
        for name,raw in files.items(): package.writestr(ZipInfo(name,(2026,11,27,0,0,0)),raw,compress_type=ZIP_DEFLATED)
    proof = dict(base_sha256=sha(base),candidate_sha256=sha(candidate.getvalue()),
                 plan_sha256=sha(files['plan.json']),changed=FILES,added=[],SDK_calls=0,
                 same_owner_new_finite_30_unit_allowance=True,research_enabled=False,deployed=False)
    (OUT/'preparation.json').write_bytes(encode(proof))
    print(json.dumps(proof,indent=2))


if __name__ == '__main__': prepare()
