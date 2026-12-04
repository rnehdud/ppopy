"""Verify the successful auth34 receipt, then stage the already-tested UI build."""
import hashlib
import importlib.util
import json
import plistlib
import shutil
from tools.prepare_purpose_free_context_release import PRIOR, OUT


def finish():
    spec = importlib.util.spec_from_file_location('purpose_free_operation',OUT/'fixed/operation.py')
    op = importlib.util.module_from_spec(spec); spec.loader.exec_module(op)
    read = lambda name: json.loads((OUT/name).read_bytes())
    plan, approval = read('fixed/plan.json'),read('fixed/approval.json')
    receipt_raw = (OUT/'server-receipt.json').read_bytes(); receipt = json.loads(receipt_raw)
    raw,_,_,go = op.seal((PRIOR/'sealed-auth33.zip').read_bytes(),(OUT/'closed-candidate.zip').read_bytes(),plan,approval)
    expected = dict(status='PUBLIC_CONTEXT_REUSE_AUTH34_REGISTERED',phase='complete',API_switched=True,
        outcome_unknown=False,changes=6,direct_probes=4,HTTP_calls=4,DB_calls=0,schema_commits=0,
        member_calls=0,model_calls=0,provider_calls=0,research_enabled=False,GO=go,
        source_sha256=op.sha(raw),plan_sha256=op.sha(op.encode(plan)),
        approval_sha256=op.sha(op.encode(approval)),auth_version_arn=plan['auth_version_arn'],
        source_manifest_sha256=plan['source_manifest_sha256'])
    assert all(type(receipt.get(k)) is type(v) and receipt[k]==v for k,v in expected.items())
    base = PRIOR/'app-client/App-purpose-free.app'; app = OUT/'App.app'
    assert not app.exists()
    resource = json.loads((base/'poppy-public-runtime.json').read_bytes())
    binding = resource['transport']['binding']
    assert binding['auth_version_arn'] == plan['prior_version_arn']
    assert resource['research_enabled'] is False
    shutil.copytree(base,app)
    binding.update(auth_version_arn=plan['auth_version_arn'],server_source_manifest_sha256=plan['source_manifest_sha256'],
                   binding_receipt_sha256=hashlib.sha256(receipt_raw).hexdigest())
    resource_raw = op.encode(resource); info = plistlib.loads((app/'Info.plist').read_bytes())
    info.update(CFBundleVersion='7',PoppyPublicRuntimeResourceSHA256=op.sha(resource_raw))
    (app/'poppy-public-runtime.json').write_bytes(resource_raw)
    (app/'Info.plist').write_bytes(plistlib.dumps(info))
    (OUT/'sealed-auth34.zip').write_bytes(raw)
    (OUT/'app-binding.json').write_bytes(op.encode({**binding,'resource_sha256':op.sha(resource_raw),'build':'7'}))
    assert (app/'App').read_bytes()==(base/'App').read_bytes()
    assert all(p.read_bytes()==(app/'public'/p.relative_to(base/'public')).read_bytes() for p in (base/'public').rglob('*') if p.is_file())
    print('Verified auth34 receipt, staged build 7 with identical tested web assets and native code; signing/install remain.')


if __name__ == '__main__': finish()
