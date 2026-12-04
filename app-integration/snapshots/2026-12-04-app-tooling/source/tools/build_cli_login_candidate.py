"""Build an OFF CLI candidate from the exact deployed auth51 archive.

Only three new files are accepted. Existing runtime files and policy values are
preserved byte-for-byte, except the package manifest and closed admission gate.
This tool performs no AWS calls and does not manufacture deployment approval.
"""
import copy
import hashlib
import json
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile,ZipInfo,ZIP_DEFLATED

ROOT=Path(__file__).resolve().parents[1]
BASE=ROOT/'build/member-catalog-pair-release-20261202/auth51b/sealed-auth51.zip'
BASE_SHA='6ec6a863f8edd2af3d16f8faa30bc2a61008f3e8b7fbce57629e744c2404f0a5'
ADDITIONS=('skin_engine/app_cli_google_login.py','skin_engine/app_cli_entry.py',
           'skin_engine/config/app_cli_browser_login.json')
GATE='skin_engine/config/app_public_runtime_review.json'
MANIFEST='public-source-manifest.json'

def encode(value):return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False).encode()
def sha(raw):return hashlib.sha256(raw).hexdigest()

def build(output):
    raw=BASE.read_bytes()
    if sha(raw)!=BASE_SHA:raise ValueError('Exact deployed auth51 source required')
    output=Path(output);output.mkdir(parents=True,exist_ok=True)
    additions={name:(ROOT/name).read_bytes() for name in ADDITIONS}
    p=json.loads(additions[ADDITIONS[-1]])
    if p['runtime_enabled'] is not False:raise ValueError('Workspace CLI policy must remain OFF')
    p['runtime_enabled']=True
    additions[ADDITIONS[-1]]=encode(p)
    out=BytesIO()
    with ZipFile(BytesIO(raw)) as old,ZipFile(out,'w') as new:
        if any(name in old.namelist() for name in additions):raise ValueError('Addition collides with deployed source')
        manifest=json.loads(old.read(MANIFEST))
        if any(sha(old.read(name))!=pin for name,pin in manifest['files'].items()):raise ValueError('Base manifest mismatch')
        manifest['files'].update({name:sha(value) for name,value in additions.items()})
        gate=json.loads(old.read(GATE))
        if not gate['selected'] or not gate['public_enabled'] or gate['research_enabled'] is not False:
            raise ValueError('Unexpected base admission')
        if not gate['deployment']['function_arn'].endswith(':51'):raise ValueError('Unexpected base function version')
        gate.update(selected=False,public_enabled=False,deployment=None)
        for info in old.infolist():
            value=encode(manifest) if info.filename==MANIFEST else encode(gate) if info.filename==GATE else old.read(info.filename)
            new.writestr(copy.copy(info),value)
        for name,value in additions.items():
            info=ZipInfo(name,(2026,12,2,0,0,0));info.compress_type=ZIP_DEFLATED;info.external_attr=0o100644<<16
            new.writestr(info,value)
    candidate=out.getvalue()
    (output/'closed-candidate.zip').write_bytes(candidate)
    note={'kind':'POPPY_CLI_LOGIN_CLOSED_CANDIDATE','base_sha256':BASE_SHA,'candidate_sha256':sha(candidate),
        'added_files':{k:sha(v) for k,v in additions.items()},'source_manifest_sha256':sha(encode(manifest)),
        'existing_business_files_changed':[],'database_schema_changes':0,'runtime_admission':'OFF',
        'required_handler':'skin_engine.app_cli_entry.auth_handler','existing_routes_target':'preserve current version',
        'new_routes':['POST /api/v1/app/auth/cli/google','GET /api/v1/app/auth/cli/session'],
        'aws_calls':0,'actual_google_login_verified':False,'actual_aws_member_flow_verified':False}
    (output/'candidate.json').write_bytes(encode(note)+b'\n')
    return note

if __name__=='__main__':
    import argparse
    parser=argparse.ArgumentParser();parser.add_argument('--output',type=Path,required=True)
    print(json.dumps(build(parser.parse_args().output),ensure_ascii=False,indent=2))
