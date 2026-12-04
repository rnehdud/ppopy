"""Bind the staged iPhone bundle only to a verified successful auth33 receipt."""
import hashlib
import importlib.util
import json
from pathlib import Path
import plistlib

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'build/context-reuse-release-20261127'


def finish():
    spec = importlib.util.spec_from_file_location('context_release_operation', OUT / 'fixed/operation.py')
    operation = importlib.util.module_from_spec(spec); spec.loader.exec_module(operation)
    read = lambda name: json.loads((OUT / name).read_bytes())
    plan, approval = read('fixed/plan.json'), read('fixed/approval.json')
    receipt_raw = (OUT / 'server-receipt.json').read_bytes()
    receipt = json.loads(receipt_raw)
    base = (ROOT / 'build/owner-review-refresh-20261120/sealed-auth32.zip').read_bytes()
    raw, _, _, go = operation.seal(base, (OUT / 'closed-candidate.zip').read_bytes(), plan, approval)
    expected = dict(status='PUBLIC_CONTEXT_REUSE_AUTH33_REGISTERED', phase='complete',
                    API_switched=True, outcome_unknown=False, changes=6, direct_probes=4,
                    HTTP_calls=4, DB_calls=0, schema_commits=0, member_calls=0, model_calls=0,
                    provider_calls=0, research_enabled=False, GO=go, source_sha256=operation.sha(raw),
                    plan_sha256=operation.sha(operation.encode(plan)),
                    approval_sha256=operation.sha(operation.encode(approval)),
                    auth_version_arn=plan['auth_version_arn'], source_manifest_sha256=plan['source_manifest_sha256'])
    if any(type(receipt.get(k)) is not type(v) or receipt[k] != v for k, v in expected.items()):
        raise ValueError('Exact successful live deployment receipt required')
    app = OUT / 'app-client/App.app'
    original_path = ROOT / 'build/home-uv-window-20261121/device/App.app/poppy-public-runtime.json'
    original_raw = original_path.read_bytes()
    if (app / 'poppy-public-runtime.json').read_bytes() != original_raw:
        raise ValueError('Exact last-installed native resource required')
    resource = json.loads(original_raw)
    binding = resource['transport']['binding']
    # The last installed build still named auth31; auth32 was a compatible
    # server-only allowance rotation. Match the installed resource itself,
    # rather than assuming native/server versions were advanced together.
    if (binding['auth_version_arn'] != plan['prior_version_arn'].removesuffix(':32') + ':31'
            or binding['api_id'] != 'example-api' or binding['api_stage'] != '$default'
            or binding['origin'] != 'https://api.example.invalid'
            or resource['research_enabled'] is not False):
        raise ValueError('Original native transport required')
    binding.update(auth_version_arn=plan['auth_version_arn'], server_source_manifest_sha256=plan['source_manifest_sha256'],
                   binding_receipt_sha256=hashlib.sha256(receipt_raw).hexdigest())
    resource_raw = operation.encode(resource)
    info = plistlib.loads((app / 'Info.plist').read_bytes())
    info['PoppyPublicRuntimeResourceSHA256'] = operation.sha(resource_raw)
    (app / 'poppy-public-runtime.json').write_bytes(resource_raw)
    (app / 'Info.plist').write_bytes(plistlib.dumps(info))
    (OUT / 'sealed-auth33.zip').write_bytes(raw)
    (OUT / 'app-binding.json').write_bytes(operation.encode({**binding, 'resource_sha256':operation.sha(resource_raw)}))
    print('Successful auth33 receipt and unchanged native transport matched. Signing/install remain separate.')


if __name__ == '__main__':
    finish()
