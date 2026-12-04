"""Fixed packet runner. --validate is offline; --execute consumes approval once."""
import base64
import copy
import hashlib
import json
import re
import ssl
import sys
import time
from http.client import HTTPSConnection
from io import BytesIO
from pathlib import Path
from urllib.parse import urlsplit
from zipfile import ZipFile

sys.dont_write_bytecode=True
root=Path(__file__).resolve().parent
encode=lambda v:json.dumps(v,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False).encode()
sha=lambda b:hashlib.sha256(b).hexdigest()

def reconstruct(base,plan):
    if sha(base)!=plan['base_sha256']:raise ValueError('Exact auth51 source required')
    delta=(root/'delta.zip').read_bytes()
    if sha(delta)!=plan['delta_sha256']:raise ValueError('Delta mismatch')
    with ZipFile(BytesIO(base)) as old,ZipFile(BytesIO(delta)) as patch:
        expected=['skin_engine/app_cli_google_login.py','skin_engine/app_cli_entry.py','skin_engine/config/app_cli_browser_login.json']
        gate='skin_engine/config/app_public_runtime_review.json';manifest_name='public-source-manifest.json'
        if set(patch.namelist())!=set(expected)|{gate} or len(patch.namelist())!=4:raise ValueError('Exact new files required')
        manifest=json.loads(old.read(manifest_name))
        manifest['files'].update({n:sha(patch.read(n)) for n in expected})
        if sha(encode(manifest))!=plan['source_manifest_sha256']:raise ValueError('Manifest mismatch')
        out=BytesIO()
        with ZipFile(out,'w') as target:
            for info in old.infolist():
                raw=encode(manifest) if info.filename==manifest_name else patch.read(gate) if info.filename==gate else old.read(info.filename)
                target.writestr(copy.copy(info),raw)
            for name in expected:target.writestr(copy.copy(patch.getinfo(name)),patch.read(name))
    value=out.getvalue()
    if sha(value)!=plan['candidate_sha256']:raise ValueError('Reconstructed candidate mismatch')
    return value

def main():
    plan=json.loads((root/'plan.json').read_bytes())
    expected=sys.argv[sys.argv.index('--plan-sha256')+1]
    if sha(encode(plan))!=expected:raise SystemExit('PLAN_MISMATCH_SDK0')
    for name,pin in plan['executor_files_sha256'].items():
        path=root/name
        if path.is_symlink() or not path.is_file() or sha(path.read_bytes())!=pin:raise SystemExit('EXECUTOR_MISMATCH_SDK0')
    if sha(encode(json.loads((root/'baseline.json').read_bytes())))!=plan['baseline_sha256']:raise SystemExit('BASELINE_MISMATCH_SDK0')
    from poppy_cli_release import Operation,ARN,seal,ROUTES
    if '--validate' in sys.argv:
        base=Path(sys.argv[sys.argv.index('--base-source')+1]).read_bytes()
        candidate=reconstruct(base,plan)
        print(json.dumps({'status':'OFFLINE_RECONSTRUCTION_VALID','SDK_calls':0,'candidate_sha256':sha(candidate)}))
        return
    if '--execute' not in sys.argv:raise SystemExit('EXPLICIT_MODE_REQUIRED_SDK0')
    approval=json.loads((root/'approval.json').read_bytes())
    if (approval.get('kind')!='POPPY_CLI_AUTH52_APPROVAL' or approval.get('decision')!='APPROVED'
            or approval.get('plan_sha256')!=expected
            or not re.fullmatch(r'(?:call_[a-zA-Z0-9]{16,64}|user_message_sha256:[a-f0-9]{64})',str(approval.get('human_message_reference','')))):
        raise SystemExit('FRESH_APPROVAL_REQUIRED_SDK0')
    import boto3
    from botocore.config import Config
    config=Config(retries={'total_max_attempts':1},connect_timeout=10,read_timeout=30)
    clients={n:boto3.client(n,region_name='ap-northeast-2',config=config,
        endpoint_url='https://'+host+'.ap-northeast-2.amazonaws.com')
        for n,host in [('sts','sts'),('lambda','lambda'),('apigatewayv2','apigateway')]}
    marker=Path.home()/('.poppy-cli-auth52-'+expected+'.started')
    with marker.open('xb') as target:target.write(encode(approval))
    started=time.monotonic()
    receipt={'status':'STOPPED','phase':'source_fetch','SDK_calls':0,'changes':0,'outcome_unknown':False}
    try:
        receipt['SDK_calls']=1
        reply=clients['lambda'].get_function(FunctionName=ARN,Qualifier='51')
        if reply['Configuration']['CodeSha256']!=base64.b64encode(bytes.fromhex(plan['base_sha256'])).decode():raise ValueError('auth51 source changed')
        url=urlsplit(reply['Code']['Location'])
        if (url.scheme!='https' or url.username or url.password or url.port not in (None,443)
                or not url.hostname.endswith('.amazonaws.com')):raise ValueError('AWS source location required')
        conn=HTTPSConnection(url.hostname,timeout=30,context=ssl.create_default_context())
        try:
            conn.request('GET',url.path+'?'+url.query);response=conn.getresponse()
            if response.status!=200:raise ValueError('Source download rejected')
            base=response.read(plan['base_bytes']+1)
        finally:conn.close()
        candidate=reconstruct(base,plan)
        def http(route):
            if route not in ROUTES:raise ValueError('Exact anonymous CLI probe required')
            method,path=route.split(' ',1)
            connection=HTTPSConnection('example-api.execute-api.ap-northeast-2.amazonaws.com',timeout=30,context=ssl.create_default_context())
            try:
                connection.request(method,path,headers={'Accept':'application/json'})
                response=connection.getresponse();return response.status,response.read(8193)
            finally:connection.close()
        op=Operation(clients,base,candidate,plan,approval,json.loads((root/'baseline.json').read_bytes()),http=http)
        op.start=started;op.r['SDK_calls']=1
        receipt=op.perform()
    except Exception:receipt.update(outcome_unknown=True,reason='BOOTSTRAP_OR_SOURCE_STOPPED')
    finally:
        raw=encode(receipt);(root/'receipt.json').write_bytes(raw)
        print('POPPY_CLI_RECEIPT_SHA256='+sha(raw))
        print('POPPY_CLI_RECEIPT '+json.dumps({k:receipt[k] for k in ('status','phase','SDK_calls','changes','outcome_unknown')},sort_keys=True))
        for client in clients.values():client.close()

if __name__=='__main__':main()
