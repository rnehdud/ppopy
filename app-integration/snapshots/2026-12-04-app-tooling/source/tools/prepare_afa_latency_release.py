"""Prepare an exact receipted AFA latency delta using the bounded release executor; SDK0."""
from copy import copy,deepcopy
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile,ZipInfo,ZIP_DEFLATED
import base64,inspect,json,re
from tools.prepare_context_reuse_release import ROOT,GATE,MANIFEST,encode,sha,read

AUTHORIZATION='그럼 Goal 모드로 남은 DB 왕복과 반복 준비 비용을 더 줄여줘. 저장·복구와 권한 검증은 유지하면서 2초 목표에 가까워지도록 개선하고, 실제 Lambda·아이폰 재측정과 테스트·문서·검증 원장 갱신까지 진행해줘. 구조적으로 읽기/쓰기를 포함해서 개선할 수 있을 것 같은데..불필요한 비효율을 찾아서 개선해줘.'
FILES=['skin_engine/'+n+'.py' for n in ('app_request_timing','app_product_discovery_entry','app_public_sdk','app_public_data_api','app_public_loop_database','kb_preview/member_http','kb_preview/member_rounds','kb_preview/member_completion','miray_closed_loop_envelope_store_test','kb_preview/member_context','kb_preview/release_catalog')]+['skin_engine/kb_preview/evaluation_compatibility.json']
FILES.append('skin_engine/kb_preview/member_summary.py')

def listed_versions(call, function, expected):
    """Read all service pages within the size of the pinned inventory."""
    versions = set()
    markers = set()
    args = dict(FunctionName=function, MaxItems=50)
    for _ in range(len(expected)):
        page = call('lambda', 'list_versions_by_function', **args)
        names = [item['Version'] for item in page['Versions']]
        if not names or len(set(names)) != len(names) or versions.intersection(names):
            return False
        versions.update(names)
        if not versions.issubset(expected):
            return False
        marker = page.get('NextMarker')
        if not marker:
            return versions == expected
        if marker in markers or versions == expected:
            return False
        markers.add(marker)
        args['Marker'] = marker
    return False


def prepare(base_dir,out,*,files=None,authorization=AUTHORIZATION,
            scope='Current user authorizes actual Lambda latency analysis, optimization and iPhone retest; no grant/quota extension'):
    base_dir,out=Path(base_dir),Path(out)
    receipt=read(base_dir/'server-receipt.json');arn=receipt['auth_version_arn'];version=int(arn.rsplit(':',1)[1]);next_version=version+1
    base=(base_dir/f'sealed-auth{version}.zip').read_bytes()
    if receipt['source_sha256']!=sha(base) or not receipt['API_switched'] or receipt['outcome_unknown']:raise ValueError('Receipted exact baseline required')
    prior=read(base_dir/'fixed/plan.json');baseline=read(base_dir/'fixed/baseline.json')
    with ZipFile(BytesIO(base)) as old:
        manifest=json.loads(old.read(MANIFEST));gate=json.loads(old.read(GATE))
        if set(old.namelist())!=set(manifest['files'])|{GATE,MANIFEST} or any(sha(old.read(n))!=h for n,h in manifest['files'].items()):raise ValueError('Source inventory mismatch')
        selected=FILES if files is None else files
        if (not isinstance(selected,(list,tuple)) or not selected or len(set(selected))!=len(selected)
                or any((not n.startswith('skin_engine/') and n not in ('public_app_lambda.py', 'public-engine-catalog.json'))
                       or '..' in Path(n).parts for n in selected)
                or not isinstance(authorization,str) or not authorization.strip()):
            raise ValueError('Explicit source inventory and current user authorization required')
        overlay={n:(ROOT/n).read_bytes() for n in selected if n not in old.namelist() or old.read(n)!=(ROOT/n).read_bytes()}
        changed=sorted(set(overlay)&set(old.namelist()));added=sorted(set(overlay)-set(old.namelist()))
        manifest['files'].update({n:sha(v) for n,v in overlay.items()})
        closed=deepcopy(gate);closed.update(selected=False,public_enabled=False,deployment=None)
        overlay[GATE]=encode(closed);candidate,delta=BytesIO(),BytesIO()
        with ZipFile(candidate,'w') as new,ZipFile(delta,'w') as patch:
            for info in old.infolist():
                n=info.filename;new.writestr(copy(info),encode(manifest) if n==MANIFEST else overlay.get(n,old.read(n)))
                if n in overlay:patch.writestr(copy(info),overlay[n])
            for n in added:
                for z in (new,patch):z.writestr(ZipInfo(n,(2026,11,29,0,0,0)),overlay[n])
        allowance=json.loads(old.read('skin_engine/config/app_owner_review_allowance.json'))
    old_version=version-1
    row=baseline.pop(f'version{old_version}');row.update(Version=str(version),FunctionArn=arn,CodeSize=len(base),CodeSha256=base64.b64encode(bytes.fromhex(sha(base))).decode())
    baseline[f'version{version}']=row
    for suffix in ('policy','async'):baseline[f'auth{version}_{suffix}']=baseline.pop(f'auth{old_version}_{suffix}')
    baseline[f'auth{version}_policy']['Statement'][0].update(Sid=f'PoppyKBAuth{version}HttpGateway',Resource=arn)
    baseline[f'auth{version}_async']['FunctionArn']=arn;baseline['integration']['IntegrationUri']=arn
    files={'baseline.json':encode(baseline),'delta.zip':delta.getvalue()}
    for n in ('run.py','operation.py'):
        raw=(base_dir/'fixed'/n).read_bytes()
        if sha(raw)!=prior['executor_files_sha256'][n]:raise ValueError('Executor mismatch')
        # Only version tokens rotate; account IDs, dates and bounds are untouched.
        text=raw.decode();pair=f'{old_version}|{version}'
        text=re.sub(r'(auth|version|AUTH|:|PoppyKBAuth)('+pair+r')(?!\d)',lambda m:m[1]+str(int(m[2])+1),text)
        text=re.sub(r"(['\"])("+pair+r")\1",lambda m:m[1]+str(int(m[2])+1)+m[1],text)
        text=text.replace(f'range(1,{version})',f'range(1,{next_version})').replace(f'NOT_{version}',f'NOT_{next_version}')
        if n == 'operation.py' and next_version >= 51 and 'def listed_versions(' not in text:
            prior_read = ("            versions=self.call('lambda','list_versions_by_function',FunctionName=AUTH,MaxItems=50)\n"
                          "            if versions.get('NextMarker') or {v['Version'] for v in versions['Versions']}!=")
            expected = "{'$LATEST',*(str(n) for n in range(1," + str(next_version) + "))}"
            if text.count(prior_read + expected) != 1:
                raise ValueError('Expected original version inventory check')
            text = text.replace(prior_read + expected,
                                '            if not listed_versions(self.call,AUTH,' + expected + ')')
            text += '\n' + inspect.getsource(listed_versions)
        files[n]=text.encode()
    plan={**prior,'kind':f'PUBLIC_AFA_OWNER_VALIDATION_AUTH{next_version}','base_bytes':len(base),'base_sha256':sha(base),
      'closed_candidate_sha256':sha(candidate.getvalue()),'delta_sha256':sha(delta.getvalue()),'changed_modules':changed,'added_modules':added,
      'source_manifest_sha256':sha(encode(manifest)),'baseline_sha256':sha(encode(baseline)),
      'prior_receipt_sha256':sha((base_dir/'server-receipt.json').read_bytes()),'prior_version_arn':arn,'auth_version_arn':arn.rsplit(':',1)[0]+':'+str(next_version),
      'review_allowance_sha256':sha(encode(allowance)),'executor_files_sha256':{n:sha(v) for n,v in files.items()}}
    files['plan.json']=encode(plan)
    approval=dict(kind=f'AFA_OWNER_VALIDATION_AUTH{next_version}_APPROVAL',decision='APPROVED',plan_sha256=sha(files['plan.json']),
      human_message_reference='user_message_sha256:'+sha(authorization.encode()),scope=scope,
      authorization_basis='Existing user request; no separate claim of human hash review')
    files['approval.json']=encode(approval)
    out.mkdir(parents=True,exist_ok=False);fixed=out/'fixed';fixed.mkdir()
    for n,v in files.items():(fixed/n).write_bytes(v)
    (out/'closed-candidate.zip').write_bytes(candidate.getvalue())
    scope={};exec(compile(files['operation.py'],'operation.py','exec'),scope)
    sealed,_,_,_=scope['seal'](base,candidate.getvalue(),plan,approval)
    (out/f'sealed-auth{next_version}.zip').write_bytes(sealed)
    with ZipFile(fixed/f'ppopy-afa-latency-auth{next_version}.zip','w',ZIP_DEFLATED) as z:
        for n,v in files.items():z.writestr(n,v)
    proof=dict(base_version=version,next_version=next_version,base_sha256=sha(base),sealed_sha256=sha(sealed),changed=changed,added=added,SDK_calls=0,deployed=False)
    (out/'preparation.json').write_bytes(encode(proof));return proof

if __name__=='__main__':
    import argparse
    p=argparse.ArgumentParser();p.add_argument('base');p.add_argument('out');a=p.parse_args()
    print(json.dumps(prepare(a.base,a.out),indent=2))
