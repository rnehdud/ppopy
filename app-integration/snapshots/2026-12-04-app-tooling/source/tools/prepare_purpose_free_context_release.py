"""Prepare a bounded auth33 -> auth34 correction from its actual receipt; SDK0."""
from copy import copy, deepcopy
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED
import base64
import json
import re
from tools.prepare_context_reuse_release import ROOT, GATE, MANIFEST, encode, sha, read, AUTHORIZATION

PRIOR = ROOT / 'build/context-reuse-release-20261127'
OUT = ROOT / 'build/context-reuse-purpose-free-release-20261127'
FILES = ['skin_engine/kb_preview/member_afa.py', 'skin_engine/dev_afa/whole.py']


def rotate(text):
    text = re.sub(r'(auth|version|AUTH|:|PoppyKBAuth)(32|33)(?!\d)',
                  lambda m: m[1] + str(int(m[2]) + 1), text)
    text = re.sub(r"(['\"])(32|33)\1", lambda m: m[1] + str(int(m[2]) + 1) + m[1], text)
    return text.replace('range(1,33)', 'range(1,34)').replace('NOT_33', 'NOT_34')


def prepare():
    OUT.mkdir(exist_ok=False); fixed = OUT / 'fixed'; fixed.mkdir()
    base = (PRIOR / 'sealed-auth33.zip').read_bytes()
    receipt = read(PRIOR / 'server-receipt.json')
    assert receipt['API_switched'] and not receipt['outcome_unknown'] and receipt['source_sha256'] == sha(base)
    with ZipFile(BytesIO(base)) as old:
        manifest = json.loads(old.read(MANIFEST)); gate = json.loads(old.read(GATE))
        assert set(old.namelist()) == set(manifest['files']) | {GATE, MANIFEST}
        assert all(sha(old.read(n)) == h for n,h in manifest['files'].items())
        assert gate['deployment']['function_arn'] == receipt['auth_version_arn']
        changes = {name:(ROOT/name).read_bytes() for name in FILES}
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
    arn = receipt['auth_version_arn']; new_arn = arn.removesuffix(':33') + ':34'
    version = baseline.pop('version32')
    version.update(Version='33',FunctionArn=arn,CodeSize=len(base),CodeSha256=base64.b64encode(bytes.fromhex(sha(base))).decode())
    baseline['version33'] = version
    baseline['auth33_policy'] = baseline.pop('auth32_policy')
    baseline['auth33_policy']['Statement'][0].update(Sid='PoppyKBAuth33HttpGateway',Resource=arn)
    baseline['auth33_async'] = baseline.pop('auth32_async'); baseline['auth33_async']['FunctionArn'] = arn
    baseline['integration']['IntegrationUri'] = arn
    files = {'baseline.json':encode(baseline),'delta.zip':delta.getvalue()}
    for name in ('run.py','operation.py'):
        raw = (PRIOR/'fixed'/name).read_bytes()
        assert sha(raw) == prior['executor_files_sha256'][name]
        files[name] = rotate(raw.decode()).encode()
    plan = {**prior,'kind':'PUBLIC_CONTEXT_REUSE_AUTH34','base_bytes':len(base),
            'base_sha256':sha(base),'closed_candidate_sha256':sha(candidate.getvalue()),
            'delta_sha256':sha(delta.getvalue()),'changed_modules':FILES,'added_modules':[],
            'source_manifest_sha256':sha(encode(manifest)),'baseline_sha256':sha(encode(baseline)),
            'prior_receipt_sha256':sha((PRIOR/'server-receipt.json').read_bytes()),
            'prior_version_arn':arn,'auth_version_arn':new_arn,
            'review_allowance_sha256':sha(encode(allowance)),
            'executor_files_sha256':{n:sha(v) for n,v in files.items()}}
    files['plan.json'] = encode(plan)
    files['approval.json'] = encode(dict(kind='CONTEXT_REUSE_AUTH34_APPROVAL',decision='APPROVED',
        plan_sha256=sha(files['plan.json']), human_message_reference='user_message_sha256:'+sha(AUTHORIZATION.encode()),
        scope='Authorized server/iPhone correction: remove purpose/concern selection and evaluate unselected routine areas'))
    for name,raw in files.items(): (fixed/name).write_bytes(raw)
    (OUT/'closed-candidate.zip').write_bytes(candidate.getvalue())
    with ZipFile(fixed/'ppopy-context-reuse-auth34-20261127.zip','w',ZIP_DEFLATED) as package:
        for name,raw in files.items(): package.writestr(ZipInfo(name,(2026,11,27,0,0,0)),raw,compress_type=ZIP_DEFLATED)
    proof = dict(base_sha256=sha(base),candidate_sha256=sha(candidate.getvalue()),
                 plan_sha256=sha(files['plan.json']),changed=FILES,added=[],SDK_calls=0,
                 owner_review_allowance_unchanged=True,research_enabled=False,deployed=False)
    (OUT/'preparation.json').write_bytes(encode(proof))
    print(json.dumps(proof,indent=2))


if __name__ == '__main__': prepare()
