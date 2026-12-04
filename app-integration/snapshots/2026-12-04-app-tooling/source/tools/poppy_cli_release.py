"""Fixed auth51 -> auth52 CLI-only release; execution requires a fresh approval.

No old route, IAM role, database grant, schema, quota or notice is edited.
The runner must configure SDK retries=0 and keep a persistent one-use marker.
"""
import base64
import copy
import hashlib
import json
import re
import time
from io import BytesIO
from zipfile import ZipFile

ACCOUNT='000000000000'
API='example-api'
AUTH='skinanalysis-public-poppy-auth'
ARN=f'arn:aws:lambda:ap-northeast-2:{ACCOUNT}:function:{AUTH}'
OLD_HANDLER='skin_engine.app_product_discovery_entry.auth_handler'
HANDLER='skin_engine.app_cli_entry.auth_handler'
GATE='skin_engine/config/app_public_runtime_review.json'
MANIFEST='public-source-manifest.json'
ADDITIONS={'skin_engine/app_cli_google_login.py','skin_engine/app_cli_entry.py',
           'skin_engine/config/app_cli_browser_login.json'}
ROUTES=('POST /api/v1/app/auth/cli/google','GET /api/v1/app/auth/cli/session')
BASE_SHA='6ec6a863f8edd2af3d16f8faa30bc2a61008f3e8b7fbce57629e744c2404f0a5'

def encode(v):return json.dumps(v,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False).encode()
def sha(v):return hashlib.sha256(v).hexdigest()
def code_sha(v):return base64.b64encode(bytes.fromhex(sha(v))).decode()

def environment(g):
    return dict(SKINANALYSIS_ENVIRONMENT='production',APP_PUBLIC_RUNTIME_ENABLED='true',PUBLIC_PILOT_ENABLED='true',
        APP_AUTH_TEST_ENABLED='false',APP_PURCHASE_OPEN='false',LOG_PAYLOADS_ALLOWED='false',APP_NEW_LOGIN_PAUSED='false',
        APP_MEMBER_INTAKE_PAUSED='false',APP_PUBLIC_SOURCE_MANIFEST_SHA256=g['deployment']['source_manifest_sha256'],
        APP_PUBLIC_DATABASE_ORIGIN_SHA256=g['deployment']['database_origin_sha256'],
        APP_PUBLIC_CREDENTIAL_POLICY_SHA256=g['deployment']['credential_policy_sha256'],
        APP_PUBLIC_NOTICE_PUBLICATION_SHA256=g['notice_publication_sha256'],APP_PUBLIC_GO_RECEIPT_SHA256=g['owner_go_receipt_sha256'])

def seal(base,candidate,plan,approval):
    if (approval.get('kind')!='POPPY_CLI_AUTH52_APPROVAL' or approval.get('decision')!='APPROVED'
            or approval.get('plan_sha256')!=sha(encode(plan))
            or not re.fullmatch(r'(?:call_[a-zA-Z0-9]{16,64}|user_message_sha256:[a-f0-9]{64})',str(approval.get('human_message_reference','')))):
        raise ValueError('Fresh exact human approval required')
    if (plan.get('kind')!='POPPY_CLI_AUTH52_PLAN' or plan.get('base_sha256')!=BASE_SHA
            or sha(base)!=BASE_SHA or sha(candidate)!=plan.get('candidate_sha256')
            or plan.get('routes')!=list(ROUTES) or plan.get('handler')!=HANDLER
            or plan.get('version_arn')!=ARN+':52' or plan.get('existing_routes_version')!=51):
        raise ValueError('Fixed reviewed CLI source and routes required')
    with ZipFile(BytesIO(base)) as old,ZipFile(BytesIO(candidate)) as new:
        names=old.namelist();newnames=new.namelist()
        if len(names)!=len(set(names)) or len(newnames)!=len(set(newnames)) or set(newnames)!=set(names)|ADDITIONS or set(names)&ADDITIONS:
            raise ValueError('Exact package inventory required')
        if any(old.read(n)!=new.read(n) for n in names if n not in {GATE,MANIFEST}):
            raise ValueError('Existing business files must remain identical')
        manifest=json.loads(new.read(MANIFEST));closed=json.loads(new.read(GATE));prior=json.loads(old.read(GATE))
        if (sha(new.read(MANIFEST))!=plan['source_manifest_sha256']
                or set(manifest['files'])!=set(newnames)-{GATE,MANIFEST}
                or any(sha(new.read(n))!=h for n,h in manifest['files'].items())
                or prior['deployment']['function_arn']!=ARN+':51'
                or prior['selected'] is not True or prior['public_enabled'] is not True or prior['research_enabled'] is not False):
            raise ValueError('Exact source manifest and prior admission required')
        expected=copy.deepcopy(prior);expected.update(selected=False,public_enabled=False,deployment=None)
        if closed!=expected:raise ValueError('Closed candidate changed policy')
        go=dict(kind='POPPY_CLI_AUTH52_GO',prior_GO_sha256=prior['owner_go_receipt_sha256'],
            plan_sha256=sha(encode(plan)),approval_sha256=sha(encode(approval)),
            human_message_reference=approval['human_message_reference'],function_arn=ARN+':52',
            source_manifest_sha256=plan['source_manifest_sha256'],research_enabled=False)
        active=copy.deepcopy(prior)
        active['deployment'].update(function_arn=ARN+':52',source_manifest_sha256=plan['source_manifest_sha256'])
        active['owner_go_receipt_sha256']=sha(encode(go));out=BytesIO()
        with ZipFile(out,'w') as target:
            for info in new.infolist():target.writestr(copy.copy(info),encode(active) if info.filename==GATE else new.read(info.filename))
    return out.getvalue(),environment(active),environment(prior),go

class Stop(Exception):pass

class Operation:
    def __init__(self,clients,base,candidate,plan,approval,baseline,*,http,clock=time.monotonic,sleep=time.sleep):
        self.raw,self.env,self.oldenv,self.go=seal(base,candidate,plan,approval)
        if sha(encode(baseline))!=plan['baseline_sha256']:raise ValueError('Pinned baseline required')
        self.clients=clients;self.baseline=baseline;self.http=http;self.clock=clock;self.sleep=sleep
        self.start=clock();self.done=False;self.terminal=False;self.code=code_sha(self.raw);self.oldcode=code_sha(base)
        self.r=dict(kind='POPPY_CLI_AUTH52_RECEIPT',status='STOPPED',phase='precheck',SDK_calls=0,changes=0,
            outcome_unknown=False,new_route_ids=[],existing_routes_changed=False,DB_calls=0,provider_calls=0,
            direct_probes=0,HTTP_calls=0,source_sha256=sha(self.raw),plan_sha256=sha(encode(plan)),GO=self.go)

    def call(self,service,method,write=False,**kwargs):
        if self.terminal or self.r['outcome_unknown'] or self.r['SDK_calls']>=100 or self.clock()-self.start>=1200:
            raise Stop('CALL_BOUND_OR_UNKNOWN')
        if write and self.r['changes']>=9:raise Stop('CHANGE_BOUND')
        self.r['SDK_calls']+=1
        try:result=getattr(self.clients[service],method)(**kwargs)
        except Exception as error:
            status=getattr(error,'response',{}).get('ResponseMetadata',{}).get('HTTPStatusCode')
            self.r['outcome_unknown']=not(type(status)is int and 400<=status<500)
            raise Stop('SDK_REJECTED' if not self.r['outcome_unknown'] else 'SDK_OUTCOME_UNKNOWN') from None
        expected=201 if method in ('publish_version','add_permission','create_integration','create_route') else 200
        if not isinstance(result,dict) or result.get('ResponseMetadata',{}).get('HTTPStatusCode')!=expected:
            self.r['outcome_unknown']=True;raise Stop('SDK_ACK_UNKNOWN')
        if write:self.r['changes']+=1
        return result

    def config(self,row,version,code,env,handler):
        wanted=dict(Runtime='python3.12',Architectures=['arm64'],Role=f'arn:aws:iam::{ACCOUNT}:role/{AUTH}',
            Timeout=180,MemorySize=512,Handler=handler,Version=version,CodeSha256=code)
        if (any(row.get(k)!=v for k,v in wanted.items()) or row.get('Environment',{}).get('Variables')!=env
                or not row.get('RevisionId') or row.get('Layers') not in (None,[]) or row.get('FileSystemConfigs') not in (None,[])
                or row.get('VpcConfig',{}).get('VpcId') not in (None,'')
                or row.get('LoggingConfig')!=self.baseline['logging']):
            raise Stop('EXACT_LAMBDA_CONFIG_REQUIRED')
        return row['RevisionId']

    def ready(self,version,code,env,handler):
        previous=None
        for _ in range(15):
            row=self.call('lambda','get_function_configuration',FunctionName=AUTH,Qualifier=version)
            if row.get('State')=='Active' and row.get('LastUpdateStatus')=='Successful':
                revision=self.config(row,version,code,env,handler)
                if revision==previous:return revision
                previous=revision
            elif row.get('State')=='Failed' or row.get('LastUpdateStatus')=='Failed':raise Stop('LAMBDA_UPDATE_FAILED')
            self.sleep(2)
        raise Stop('LAMBDA_READINESS_BOUND')

    def routes(self,extra=None):
        row=self.call('apigatewayv2','get_routes',ApiId=API,MaxResults='100')
        project=lambda r:{k:r.get(k) for k in ('RouteId','RouteKey','Target','AuthorizationType')}
        actual=sorted([project(r) for r in row.get('Items',[])],key=lambda r:r['RouteKey'])
        expected=sorted(self.baseline['routes']+(extra or []),key=lambda r:r['RouteKey'])
        if row.get('NextToken') or actual!=expected:raise Stop('EXACT_ROUTES_REQUIRED')

    def old_integration(self):
        row=self.call('apigatewayv2','get_integration',ApiId=API,IntegrationId='lzk5gwn')
        if any(row.get(k)!=v for k,v in self.baseline['integration'].items()):raise Stop('EXISTING_INTEGRATION_CHANGED')

    def probe(self,route):
        method,path=route.split(' ',1)
        event=dict(version='2.0',requestContext={'http':{'method':method}},rawPath=path,headers={},rawQueryString='',body=None,isBase64Encoded=False)
        self.r['direct_probes']+=1
        row=self.call('lambda','invoke',FunctionName=AUTH,Qualifier='52',InvocationType='RequestResponse',LogType='None',Payload=encode(event))
        stream=row.get('Payload')
        if stream is None:raise Stop('PROBE_PAYLOAD_MISSING')
        try:raw=stream.read(8193)
        finally:stream.close()
        if row.get('FunctionError') or row.get('ExecutedVersion')!='52' or len(raw)>8192:raise Stop('PROBE_FUNCTION_FAILED')
        reply=json.loads(raw)
        if reply.get('statusCode')!=401 or json.loads(reply['body'])!={'code':'session_required'}:raise Stop('ANONYMOUS_401_REQUIRED')

    def perform(self):
        if self.done:raise Stop('NO_REPLAY')
        self.done=True
        try:
            if self.call('sts','get_caller_identity').get('Account')!=ACCOUNT:raise Stop('ACCOUNT_MISMATCH')
            revision=self.ready('$LATEST',self.oldcode,self.oldenv,OLD_HANDLER)
            if revision!=self.baseline['latest_revision']:raise Stop('LATEST_REVISION_CHANGED')
            self.ready('51',self.oldcode,self.oldenv,OLD_HANDLER)
            versions=[];marker=None
            for _ in range(3):
                args=dict(FunctionName=AUTH,MaxItems=50)
                if marker:args['Marker']=marker
                page=self.call('lambda','list_versions_by_function',**args)
                versions.extend(x['Version'] for x in page['Versions']);marker=page.get('NextMarker')
                if not marker:break
            if marker or len(versions)!=52 or set(versions)!={'$LATEST',*(str(n) for n in range(1,52))}:raise Stop('NEXT_VERSION_NOT_52')
            self.routes();self.old_integration()
            stage=self.call('apigatewayv2','get_stage',ApiId=API,StageName='$default')
            if any(stage.get(k)!=v for k,v in self.baseline['stage'].items()):raise Stop('STAGE_CHANGED')
            self.r['phase']='publish_cli_version'
            row=self.call('lambda','update_function_code',True,FunctionName=AUTH,ZipFile=self.raw,Publish=False,RevisionId=revision)
            if row.get('CodeSha256')!=self.code:self.r['outcome_unknown']=True;raise Stop('CODE_ACK_UNKNOWN')
            revision=self.ready('$LATEST',self.code,self.oldenv,OLD_HANDLER)
            self.call('lambda','update_function_configuration',True,FunctionName=AUTH,Handler=HANDLER,Environment={'Variables':self.env},RevisionId=revision)
            revision=self.ready('$LATEST',self.code,self.env,HANDLER)
            row=self.call('lambda','publish_version',True,FunctionName=AUTH,CodeSha256=self.code,RevisionId=revision)
            if (row.get('Version'),row.get('CodeSha256'))!=('52',self.code):self.r['outcome_unknown']=True;raise Stop('VERSION_ACK_UNKNOWN')
            self.ready('52',self.code,self.env,HANDLER)
            self.call('lambda','put_function_event_invoke_config',True,FunctionName=AUTH,Qualifier='52',MaximumRetryAttempts=0)
            retries=self.call('lambda','get_function_event_invoke_config',FunctionName=AUTH,Qualifier='52')
            if retries.get('MaximumRetryAttempts')!=0 or any(retries.get('DestinationConfig',{}).values()):raise Stop('ASYNC_RETRY_ZERO_REQUIRED')
            for route in ROUTES:self.probe(route)
            self.r['phase']='permit_two_cli_routes'
            for i,route in enumerate(ROUTES):
                method,path=route.split(' ',1)
                self.call('lambda','add_permission',True,FunctionName=AUTH,Qualifier='52',StatementId=f'PoppyCli52Route{i}',
                    Action='lambda:InvokeFunction',Principal='apigateway.amazonaws.com',SourceAccount=ACCOUNT,
                    SourceArn=f'arn:aws:execute-api:ap-northeast-2:{ACCOUNT}:{API}/$default/{method}{path}')
            permission=json.loads(self.call('lambda','get_policy',FunctionName=AUTH,Qualifier='52')['Policy'])
            expected_permissions=[]
            for i,route in enumerate(ROUTES):
                method,path=route.split(' ',1)
                expected_permissions.append(dict(Sid=f'PoppyCli52Route{i}',Effect='Allow',Principal={'Service':'apigateway.amazonaws.com'},
                    Action='lambda:InvokeFunction',Resource=ARN+':52',Condition={'StringEquals':{'AWS:SourceAccount':ACCOUNT},
                    'ArnLike':{'AWS:SourceArn':f'arn:aws:execute-api:ap-northeast-2:{ACCOUNT}:{API}/$default/{method}{path}'}}))
            if sorted(permission.get('Statement',[]),key=lambda x:x['Sid'])!=expected_permissions:raise Stop('EXACT_TWO_ROUTE_PERMISSIONS_REQUIRED')
            row=self.call('apigatewayv2','create_integration',True,ApiId=API,IntegrationType='AWS_PROXY',IntegrationUri=ARN+':52',
                IntegrationMethod='POST',PayloadFormatVersion='2.0',TimeoutInMillis=29000)
            integration=row.get('IntegrationId')
            if not isinstance(integration,str) or not re.fullmatch('[a-z0-9]+',integration):self.r['outcome_unknown']=True;raise Stop('INTEGRATION_ACK_UNKNOWN')
            readback=self.call('apigatewayv2','get_integration',ApiId=API,IntegrationId=integration)
            if any(readback.get(k)!=v for k,v in dict(IntegrationUri=ARN+':52',IntegrationType='AWS_PROXY',PayloadFormatVersion='2.0',TimeoutInMillis=29000).items()):raise Stop('CLI_INTEGRATION_READBACK_MISMATCH')
            self.r['integration_id']=integration;extra=[]
            self.routes();self.old_integration()
            self.r['phase']='create_cli_routes'
            for route in ROUTES:
                row=self.call('apigatewayv2','create_route',True,ApiId=API,RouteKey=route,AuthorizationType='NONE',Target='integrations/'+integration)
                expected=dict(RouteId=row.get('RouteId'),RouteKey=route,AuthorizationType='NONE',Target='integrations/'+integration)
                if not expected['RouteId'] or any(row.get(k)!=v for k,v in expected.items()):self.r['outcome_unknown']=True;raise Stop('ROUTE_ACK_UNKNOWN')
                self.r['new_route_ids'].append(expected['RouteId']);extra.append(expected)
            self.routes(extra);self.old_integration();self.ready('51',self.oldcode,self.oldenv,OLD_HANDLER)
            for route in ROUTES:
                self.r['HTTP_calls']+=1;status,body=self.http(route)
                if status!=401 or len(body)>8192 or json.loads(body)!={'code':'session_required'}:raise Stop('PUBLIC_ANONYMOUS_401_REQUIRED')
            self.r.update(status='CLI_AUTH52_ROUTES_REGISTERED',phase='complete')
        except Stop as error:self.r['reason']=str(error)
        except Exception:self.r['outcome_unknown']=True;self.r['reason']='UNEXPECTED_RESULT'
        self.terminal=True
        return self.r
