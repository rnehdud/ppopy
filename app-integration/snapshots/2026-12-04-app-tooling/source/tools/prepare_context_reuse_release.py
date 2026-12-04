"""Prepare auth32 -> auth33 from the receipted deployed source. No AWS calls."""
from copy import copy, deepcopy
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED
import base64
import hashlib
import json
import re

ROOT = Path(__file__).resolve().parents[1]
BASE_DIR = ROOT / 'build/owner-review-refresh-20261120'
PARENT = ROOT / 'build/member-release-candidate-20261119/fixed'
GATE = 'skin_engine/config/app_public_runtime_review.json'
MANIFEST = 'public-source-manifest.json'
FILES = [
    'skin_engine/kb_preview/' + name + '.py' for name in
    ('member_context', 'member_afa', 'member_rounds', 'member_completion', 'member_result', 'member_http')
] + [
    'skin_engine/config/member_context_reuse.json',
    'skin_engine/dev_afa/whole.py', 'skin_engine/dev_afa/breakout.py',
    'skin_engine/dev_afa/sun_removal.py',
    'skin_engine/config/sunscreen_removal_review.json',
    'skin_engine/config/sunscreen_removal_labels.json',
]
AUTHORIZATION = '공개 서버와 아이폰에도 반영해줘. 실제 앱에서 점검을 저장한 뒤 다시 시작했을 때 이전 맥락이 이어지고, 같은 질문을 반복하지 않으면서 바뀐 답을 수정할 수 있는지 확인해줘.'


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()


def sha(value):
    return hashlib.sha256(value).hexdigest()


def read(path):
    return json.loads(path.read_bytes())


def rotate(source):
    source = re.sub(r'(auth|version|AUTH|:|PoppyKBAuth)(30|31)(?!\d)',
                    lambda m: m[1] + str(int(m[2]) + 2), source)
    source = re.sub(r"(['\"])(30|31)\1", lambda m: m[1] + str(int(m[2]) + 2) + m[1], source)
    return (source.replace('range(1,31)', 'range(1,33)').replace('NOT_31', 'NOT_33')
            .replace('MEMBER_RELEASE', 'CONTEXT_REUSE').replace('ppopy-member-release-', 'ppopy-context-reuse-'))


def prepare(out):
    out = Path(out)
    out.mkdir(parents=True, exist_ok=False)
    fixed = out / 'fixed'; fixed.mkdir()
    base = (BASE_DIR / 'sealed-auth32.zip').read_bytes()
    receipt = read(BASE_DIR / 'server-receipt.json')
    if not receipt['API_switched'] or receipt['outcome_unknown'] or receipt['source_sha256'] != sha(base):
        raise ValueError('Receipted deployed source required')
    with ZipFile(BytesIO(base)) as old:
        manifest = json.loads(old.read(MANIFEST)); gate = json.loads(old.read(GATE))
        if (set(old.namelist()) != set(manifest['files']) | {GATE, MANIFEST}
                or any(sha(old.read(n)) != h for n, h in manifest['files'].items())
                or gate['deployment']['function_arn'] != receipt['auth_version_arn']):
            raise ValueError('Original inventory mismatch')
        changes = {name: (ROOT / name).read_bytes() for name in FILES}
        changed = sorted(set(changes) & set(old.namelist()))
        added = sorted(set(changes) - set(old.namelist()))
        manifest['files'].update({n: sha(v) for n, v in changes.items()})
        closed = deepcopy(gate)
        closed.update(selected=False, public_enabled=False, deployment=None)
        changes[GATE] = encode(closed)
        candidate, delta = BytesIO(), BytesIO()
        with ZipFile(candidate, 'w') as new, ZipFile(delta, 'w') as patch:
            for info in old.infolist():
                name = info.filename
                new.writestr(copy(info), encode(manifest) if name == MANIFEST else changes.get(name, old.read(name)))
                if name in changes:
                    patch.writestr(copy(info), changes[name])
            for name in added:
                info = ZipInfo(name, (2026, 11, 27, 0, 0, 0))
                for archive in (new, patch):
                    archive.writestr(copy(info), changes[name])
        allowance = json.loads(old.read('skin_engine/config/app_owner_review_allowance.json'))
    prior = read(PARENT / 'plan.json')
    baseline = read(BASE_DIR / 'fixed/baseline.json')
    arn = receipt['auth_version_arn']; new_arn = arn.removesuffix(':32') + ':33'
    version = baseline.pop('version31')
    version.update(Version='32', FunctionArn=arn, CodeSize=len(base),
                   CodeSha256=base64.b64encode(bytes.fromhex(sha(base))).decode())
    baseline['version32'] = version
    baseline['auth32_policy'] = baseline.pop('auth31_policy')
    baseline['auth32_policy']['Statement'][0].update(Sid='PoppyKBAuth32HttpGateway', Resource=arn)
    baseline['auth32_async'] = baseline.pop('auth31_async')
    baseline['auth32_async']['FunctionArn'] = arn
    baseline['integration']['IntegrationUri'] = arn
    files = {'baseline.json': encode(baseline), 'delta.zip': delta.getvalue()}
    for name in ('run.py', 'operation.py'):
        raw = (PARENT / name).read_bytes()
        if sha(raw) != prior['executor_files_sha256'][name]:
            raise ValueError('Reviewed executor changed')
        files[name] = rotate(raw.decode()).encode()
    plan = {**prior, 'kind': 'PUBLIC_CONTEXT_REUSE_AUTH33', 'base_bytes': len(base),
            'base_sha256': sha(base), 'closed_candidate_sha256': sha(candidate.getvalue()),
            'delta_sha256': sha(delta.getvalue()), 'changed_modules': changed, 'added_modules': added,
            'source_manifest_sha256': sha(encode(manifest)), 'baseline_sha256': sha(encode(baseline)),
            'prior_receipt_sha256': sha((BASE_DIR / 'server-receipt.json').read_bytes()),
            'prior_version_arn': arn, 'auth_version_arn': new_arn,
            'review_allowance_sha256': sha(encode(allowance)),
            'executor_files_sha256': {n: sha(v) for n, v in files.items()}}
    files['plan.json'] = encode(plan)
    approval = dict(kind='CONTEXT_REUSE_AUTH33_APPROVAL', decision='APPROVED',
                    plan_sha256=sha(files['plan.json']),
                    human_message_reference='user_message_sha256:' + sha(AUTHORIZATION.encode()),
                    scope='Existing public server and iPhone context reuse update and app verification')
    files['approval.json'] = encode(approval)
    for name, raw in files.items():
        (fixed / name).write_bytes(raw)
    (out / 'closed-candidate.zip').write_bytes(candidate.getvalue())
    with ZipFile(fixed / 'ppopy-context-reuse-auth33-20261127.zip', 'w', ZIP_DEFLATED) as archive:
        for name, raw in files.items():
            archive.writestr(ZipInfo(name, (2026, 11, 27, 0, 0, 0)), raw, compress_type=ZIP_DEFLATED)
    proof = dict(base_sha256=sha(base), candidate_sha256=sha(candidate.getvalue()),
                 plan_sha256=sha(files['plan.json']), changed=changed, added=added,
                 live_precheck_required=True, SDK_calls=0, deployed=False,
                 owner_review_allowance_unchanged=True, research_enabled=False)
    (out / 'preparation.json').write_bytes(encode(proof))
    return proof


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser(); parser.add_argument('output', type=Path)
    print(json.dumps(prepare(parser.parse_args().output), ensure_ascii=False, indent=2))
