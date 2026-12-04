"""Bounded auth19 to auth20 existing-API behavior, search and latency rotation; no DB writes."""
import base64,copy,json,re,time,hashlib
from io import BytesIO
from zipfile import ZipFile
from pathlib import Path
AUTH='skinanalysis-public-poppy-auth'
ARN='arn:aws:lambda:ap-northeast-2:000000000000:function:'+AUTH
API='example-api';INTEGRATION='lzk5gwn'
GATE='skin_engine/config/app_public_runtime_review.json';MANIFEST='public-source-manifest.json'
def encode(v):return json.dumps(v,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False).encode()
def sha(v):return hashlib.sha256(v).hexdigest()
class Stop(Exception):pass

def seal(base,candidate,plan,approval):
    if (approval.get('kind')!='CONSUMER_RECOVERY_AUTH20_APPROVAL' or approval.get('decision')!='APPROVED'
            or approval.get('plan_sha256')!=sha(encode(plan))
            or not re.fullmatch(r'(?:call_[a-z0-9]{16,64}|user_message_sha256:[a-f0-9]{64})',str(approval.get('human_message_reference','')))):
        raise ValueError('Exact current approval required SDK0')
    if (plan['kind']!='PUBLIC_CONSUMER_RECOVERY_AUTH20' or plan['research_enabled'] is not False
            or plan['prior_version_arn']!=ARN+':19' or plan['auth_version_arn']!=ARN+':20'
            or sha(base)!=plan['base_sha256'] or sha(candidate)!=plan['closed_candidate_sha256']):
        raise ValueError('Exact new source required SDK0')
    with ZipFile(BytesIO(base)) as old,ZipFile(BytesIO(candidate)) as new:
        names=old.namelist();nn=new.namelist();changes=set(plan['changed_modules']);adds=set(plan['added_modules'])
        if len(names)!=len(set(names)) or len(nn)!=len(set(nn)) or set(nn)!=set(names)|adds or adds&set(names):
            raise ValueError('Exact source inventory required')
        if any(old.read(n)!=new.read(n) for n in names if n not in changes|{GATE,MANIFEST}):raise ValueError('Unexpected source delta')
        manifest=json.loads(new.read(MANIFEST));g=json.loads(old.read(GATE));closed=json.loads(new.read(GATE))
        if (sha(new.read(MANIFEST))!=plan['source_manifest_sha256'] or set(manifest['files'])!=set(nn)-{GATE,MANIFEST}
                or any(sha(new.read(n))!=h for n,h in manifest['files'].items())
                or g['deployment']['function_arn']!=ARN+':19' or not g['selected'] or not g['public_enabled']
                or g['research_enabled'] is not False or closed['selected'] is not False or closed['public_enabled'] is not False
                or closed['deployment'] is not None or closed['research_enabled'] is not False):raise ValueError('Manifest or gate mismatch')
        go=dict(kind='CONSUMER_RECOVERY_AUTH20_GO',prior_GO_sha256=g['owner_go_receipt_sha256'],
            prior_source_sha256=sha(base),plan_sha256=sha(encode(plan)),approval_sha256=sha(encode(approval)),
            human_message_reference=approval['human_message_reference'],function_arn=ARN+':20',
            source_manifest_sha256=plan['source_manifest_sha256'],research_enabled=False,model_calls=0)
        active=copy.deepcopy(g);active['deployment'].update(function_arn=ARN+':20',source_manifest_sha256=plan['source_manifest_sha256'])
        active['owner_go_receipt_sha256']=sha(encode(go));out=BytesIO()
        with ZipFile(out,'w') as z:
            for info in new.infolist():z.writestr(copy.copy(info),encode(active) if info.filename==GATE else new.read(info.filename))
    def env(g):
        return dict(SKINANALYSIS_ENVIRONMENT='production',APP_PUBLIC_RUNTIME_ENABLED='true',PUBLIC_PILOT_ENABLED='true',
            APP_AUTH_TEST_ENABLED='false',APP_PURCHASE_OPEN='false',LOG_PAYLOADS_ALLOWED='false',APP_NEW_LOGIN_PAUSED='false',
            APP_MEMBER_INTAKE_PAUSED='false',APP_PUBLIC_SOURCE_MANIFEST_SHA256=g['deployment']['source_manifest_sha256'],
            APP_PUBLIC_DATABASE_ORIGIN_SHA256=g['deployment']['database_origin_sha256'],
            APP_PUBLIC_CREDENTIAL_POLICY_SHA256=g['deployment']['credential_policy_sha256'],
            APP_PUBLIC_NOTICE_PUBLICATION_SHA256=g['notice_publication_sha256'],APP_PUBLIC_GO_RECEIPT_SHA256=g['owner_go_receipt_sha256'])
    return out.getvalue(),env(active),env(g),go

class Operation:
    def __init__(self,clients,base,candidate,plan,approval,baseline,*,http,clock=time.monotonic,sleep=time.sleep):
        self.raw,self.env,self.oldenv,self.go=seal(base,candidate,plan,approval)
        if sha(encode(baseline))!=plan['baseline_sha256']:raise ValueError('Exact baseline required')
        with ZipFile(BytesIO(candidate)) as package:
            review=json.loads(package.read('skin_engine/config/app_owner_review_allowance.json'))
        with ZipFile(BytesIO(base)) as previous:
            old_review=json.loads(previous.read('skin_engine/config/app_owner_review_allowance.json'))
        if (review!=old_review or review.get('enabled') is not True or review.get('max_units')!=30
                or sha(encode(review))!=plan['review_allowance_sha256']):
            raise ValueError('Original finite owner allowance must remain unchanged SDK0')
        from datetime import datetime,timedelta
        start=datetime.fromisoformat(review['starts_at'].replace('Z','+00:00'))
        end=datetime.fromisoformat(review['expires_at'].replace('Z','+00:00'))
        if not start<end<=start+timedelta(days=7):raise ValueError('Finite nonrenewing window required SDK0')
        self.baseline=baseline;self.plan=plan;self.clients=clients;self.http=http;self.clock=clock;self.sleep=sleep
        self.start=clock();self.done=False;self._terminal=False
        self.oldcode=base64.b64encode(bytes.fromhex(sha(base))).decode();self.code=base64.b64encode(bytes.fromhex(sha(self.raw))).decode()
        self.r=dict(kind='PUBLIC_CONSUMER_RECOVERY_RECEIPT',status='STOPPED',phase='precheck',SDK_calls=0,changes=0,
            direct_probes=0,HTTP_calls=0,source_HTTP_calls=0,outcome_unknown=False,API_switched=False,
            DB_calls=0,member_calls=0,model_calls=0,provider_calls=0,research_enabled=False,
            plan_sha256=sha(encode(plan)),approval_sha256=sha(encode(approval)),source_sha256=sha(self.raw),
            source_manifest_sha256=plan['source_manifest_sha256'],GO=self.go)

    def call(self,s,n,write=False,**kw):
     if self._terminal or self.r['outcome_unknown'] or self.r['SDK_calls']>=80 or self.clock()-self.start>=1200:raise Stop('OPERATION_BOUND_OR_UNKNOWN')
     if write and self.r['changes']>=6:raise Stop('CHANGE_BOUND')
     self.r['SDK_calls']+=1
     try:r=getattr(self.clients[s],n)(**kw)
     except Exception as e:
      meta=getattr(e,'response',{});status=meta.get('ResponseMetadata',{}).get('HTTPStatusCode')
      self.r['outcome_unknown']=not(type(status) is int and 400<=status<500)
      raise Stop('SDK_REJECTED' if not self.r['outcome_unknown'] else 'SDK_OUTCOME_UNKNOWN') from None
     if type(r) is not dict or r.get('ResponseMetadata',{}).get('HTTPStatusCode')!={'publish_version':201,'add_permission':201}.get(n,200):
      self.r['outcome_unknown']=True;raise Stop('SDK_ACK_UNKNOWN')
     if write:self.r['changes']+=1
     return r

    def ready(self,version,code,env):
     previous=None
     for _ in range(15):
      row=self.call('lambda','get_function_configuration',FunctionName=AUTH,Qualifier=version)
      if row.get('State')=='Active' and row.get('LastUpdateStatus')=='Successful':
       rev=self.config(row,version,code,env)
       if previous==rev:return rev
       previous=rev
      elif row.get('State')=='Failed' or row.get('LastUpdateStatus')=='Failed':raise Stop('LAMBDA_UPDATE_FAILED')
      else:previous=None
      self.sleep(2)
     raise Stop('LAMBDA_READY_BOUND')

    def config(self,row,version,code,env):
        expected={k:v for k,v in self.baseline['version19'].items() if k not in
            ('FunctionArn','Version','CodeSha256','RevisionId','CodeSize','environment_sha256','environment_keys')}
        expected.update(Version=version,CodeSha256=code)
        if (any(row.get(k)!=v for k,v in expected.items()) or row.get('FunctionArn') not in (ARN,ARN+':'+version)
                or row.get('Environment',{}).get('Variables')!=env or not row.get('RevisionId')
                or row.get('Layers') not in (None,[]) or row.get('FileSystemConfigs') not in (None,[])
                or row.get('VpcConfig',{}).get('VpcId') not in (None,'')
                or row.get('DeadLetterConfig',{}).get('TargetArn') not in (None,'')
                or row.get('KMSKeyArn') not in (None,'')):
            raise Stop('EXACT_AUTH_CONFIG_REQUIRED')
        return row['RevisionId']

    def permission(self,statement,version):
        expected=copy.deepcopy(self.baseline['auth19_policy']['Statement'][0])
        expected.update(Resource=ARN+':'+version,Sid='PoppyKBAuth'+version+'HttpGateway')
        if statement!=expected:raise Stop('EXACT_EXISTING_API_PERMISSION_REQUIRED')

    def routes(self):
        r=self.call('apigatewayv2','get_routes',ApiId=API,MaxResults='100')
        project=lambda v:{k:v[k] for k in ('RouteId','RouteKey','Target','AuthorizationType') if k in v}
        rows=sorted([project(v) for v in r.get('Items',[])],key=lambda v:v['RouteKey'])
        if r.get('NextToken') or rows!=self.baseline['routes']:raise Stop('ORIGINAL_28_ROUTES_REQUIRED')

    def direct(self,path):
        if self.r['direct_probes']>=3:raise Stop('DIRECT_PROBE_BOUND')
        code='session_required' if path.endswith('auth/session') else 'member_session_required'
        method='GET' if code=='session_required' else 'POST'
        event=dict(version='2.0',requestContext={'http':{'method':method}},rawPath=path,headers={},rawQueryString='',body=None,isBase64Encoded=False)
        self.r['direct_probes']+=1
        reply=self.call('lambda','invoke',FunctionName=AUTH,Qualifier='20',InvocationType='RequestResponse',LogType='None',Payload=encode(event))
        stream=reply.get('Payload')
        if stream is None:self.r['outcome_unknown']=True;raise Stop('DIRECT_PAYLOAD_MISSING')
        try:
            try:raw=stream.read(8203)
            finally:stream.close()
        except Exception:self.r['outcome_unknown']=True;raise Stop('DIRECT_PAYLOAD_UNKNOWN') from None
        if reply.get('FunctionError') or reply.get('StatusCode')!=200 or reply.get('ExecutedVersion')!='20' or len(raw)>8202:
            raise Stop('DIRECT_VERSION_OR_FUNCTION_FAILED')
        try:result=json.loads(raw);body=json.loads(result['body'])
        except Exception:raise Stop('DIRECT_JSON_INVALID') from None
        if result.get('statusCode')!=401 or body!={'code':code}:raise Stop('DIRECT_401_REQUIRED')

    def perform(self):
        if self.done:raise Stop('NO_REPLAY')
        self.done=True
        try:
            if self.call('sts','get_caller_identity').get('Account')!='000000000000':raise Stop('ACCOUNT_MISMATCH')
            revision=self.config(self.call('lambda','get_function_configuration',FunctionName=AUTH,Qualifier='$LATEST'),'$LATEST',self.oldcode,self.oldenv)
            self.config(self.call('lambda','get_function_configuration',FunctionName=AUTH,Qualifier='19'),'19',self.oldcode,self.oldenv)
            if json.loads(self.call('lambda','get_policy',FunctionName=AUTH,Qualifier='19')['Policy'])!=self.baseline['auth19_policy']:
                raise Stop('ORIGINAL_AUTH19_POLICY_REQUIRED')
            retry6=self.call('lambda','get_function_event_invoke_config',FunctionName=AUTH,Qualifier='19')
            if {k:retry6[k] for k in self.baseline['auth19_async'] if k in retry6}!=self.baseline['auth19_async']:
                raise Stop('ORIGINAL_AUTH19_ASYNC_REQUIRED')
            versions=self.call('lambda','list_versions_by_function',FunctionName=AUTH,MaxItems=50)
            if versions.get('NextMarker') or {v['Version'] for v in versions['Versions']}!={'$LATEST',*(str(n) for n in range(1,20))}:raise Stop('NEXT_VERSION_NOT_20')
            integration=self.call('apigatewayv2','get_integration',ApiId=API,IntegrationId=INTEGRATION)
            if {k:integration[k] for k in self.baseline['integration'] if k in integration}!=self.baseline['integration']:raise Stop('ORIGINAL_AUTH19_INTEGRATION_REQUIRED')
            self.routes()
            stage=self.call('apigatewayv2','get_stage',ApiId=API,StageName='$default')
            if stage.get('AutoDeploy') is not True or any(stage.get(k)!=v for k,v in self.baseline['stage'].items() if k!='DeploymentId'):raise Stop('ORIGINAL_LOGGED_STAGE_REQUIRED')
            self.r['phase']='update_code'
            reply=self.call('lambda','update_function_code',True,FunctionName=AUTH,ZipFile=self.raw,Publish=False,RevisionId=revision)
            if reply.get('CodeSha256')!=self.code:self.r['outcome_unknown']=True;raise Stop('CODE_ACK_UNKNOWN')
            revision=self.ready('$LATEST',self.code,self.oldenv)
            self.r['phase']='update_environment'
            self.call('lambda','update_function_configuration',True,FunctionName=AUTH,Environment={'Variables':self.env},RevisionId=revision)
            revision=self.ready('$LATEST',self.code,self.env)
            reply=self.call('lambda','publish_version',True,FunctionName=AUTH,CodeSha256=self.code,RevisionId=revision)
            if (reply.get('FunctionArn'),reply.get('Version'),reply.get('CodeSha256'))!=(ARN+':20','20',self.code):
                self.r['outcome_unknown']=True;raise Stop('VERSION_ACK_UNKNOWN')
            self.ready('20',self.code,self.env)
            self.call('lambda','put_function_event_invoke_config',True,FunctionName=AUTH,Qualifier='20',MaximumRetryAttempts=0)
            retry=self.call('lambda','get_function_event_invoke_config',FunctionName=AUTH,Qualifier='20')
            if retry.get('MaximumRetryAttempts')!=0 or any(retry.get('DestinationConfig',{}).values()):raise Stop('ASYNC_RETRY_ZERO_REQUIRED')
            self.r['phase']='permit_existing_api'
            reply=self.call('lambda','add_permission',True,FunctionName=AUTH,Qualifier='20',StatementId='PoppyKBAuth20HttpGateway',
                Action='lambda:InvokeFunction',Principal='apigateway.amazonaws.com',SourceAccount='000000000000',
                SourceArn='arn:aws:execute-api:ap-northeast-2:000000000000:example-api/*/*')
            self.permission(json.loads(reply['Statement']),'20')
            policy=json.loads(self.call('lambda','get_policy',FunctionName=AUTH,Qualifier='20')['Policy'])
            if len(policy.get('Statement',[]))!=1:raise Stop('ONE_EXISTING_API_STATEMENT_REQUIRED')
            self.permission(policy['Statement'][0],'20')
            self.r['phase']='anonymous_direct_probes'
            paths=('/api/v1/app/auth/session','/api/v1/app/kb/read','/api/v1/app/kb/intake')
            for path in paths:self.direct(path)
            self.r['phase']='switch_existing_integration'
            reply=self.call('apigatewayv2','update_integration',True,ApiId=API,IntegrationId=INTEGRATION,IntegrationUri=ARN+':20')
            if reply.get('IntegrationUri')!=ARN+':20':self.r['outcome_unknown']=True;raise Stop('INTEGRATION_ACK_UNKNOWN')
            if self.call('apigatewayv2','get_integration',ApiId=API,IntegrationId=INTEGRATION).get('IntegrationUri')!=ARN+':20':raise Stop('INTEGRATION_READBACK_MISMATCH')
            self.r['API_switched']=True
            self.config(self.call('lambda','get_function_configuration',FunctionName=AUTH,Qualifier='19'),'19',self.oldcode,self.oldenv)
            self.routes()
            for path in paths:
                self.r['HTTP_calls']+=1
                status,body=self.http(path)
                expected='session_required' if path.endswith('auth/session') else 'member_session_required'
                if status!=401 or type(body) is not bytes or len(body)>8202 or json.loads(body)!={'code':expected}:raise Stop('HTTP_401_REQUIRED')
            self.r.update(status='PUBLIC_CONSUMER_RECOVERY_AUTH20_REGISTERED',phase='complete',auth_version_arn=ARN+':20')
        except Stop as error:self.r['reason']=str(error)
        except Exception:self.r['outcome_unknown']=True;self.r['reason']='UNEXPECTED_LOCAL_OR_HTTP_RESULT'
        self._terminal=True
        return self.r
