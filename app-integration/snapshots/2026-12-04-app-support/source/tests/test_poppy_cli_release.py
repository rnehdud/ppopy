"""Local archive integrity and simulated AWS execution. No live AWS calls."""
import copy
import json
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from zipfile import ZipFile

import pytest

from tools import poppy_cli_release as release

ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/'build/cli-login-release-20261202'

@pytest.fixture(scope='module')
def packet():
    base=(ROOT/'build/member-catalog-pair-release-20261202/auth51b/sealed-auth51.zip').read_bytes()
    candidate=(OUT/'closed-candidate.zip').read_bytes()
    plan=json.loads((OUT/'plan.json').read_bytes());baseline=json.loads((OUT/'baseline.json').read_bytes())
    # A test-only approval lives in memory; it is never saved as owner evidence.
    approval=dict(kind='POPPY_CLI_AUTH52_APPROVAL',decision='APPROVED',
        plan_sha256=release.sha(release.encode(plan)),human_message_reference='user_message_sha256:'+'0'*64)
    return base,candidate,plan,approval,baseline

def test_archive_seal_preserves_every_existing_business_file(packet):
    base,candidate,plan,approval,_=packet
    raw,env,oldenv,go=release.seal(base,candidate,plan,approval)
    with ZipFile(BytesIO(base)) as old,ZipFile(BytesIO(raw)) as new:
        assert set(new.namelist())-set(old.namelist())==release.ADDITIONS
        for name in old.namelist():
            if name not in (release.GATE,release.MANIFEST):assert old.read(name)==new.read(name),name
        assert json.loads(new.read(release.GATE))['deployment']['function_arn']==release.ARN+':52'
    assert env['APP_PUBLIC_GO_RECEIPT_SHA256']==release.sha(release.encode(go))
    assert env['APP_PUBLIC_SOURCE_MANIFEST_SHA256']!=oldenv['APP_PUBLIC_SOURCE_MANIFEST_SHA256']

@pytest.mark.parametrize('change',['missing','old_reference','plan','source'])
def test_no_approval_or_changed_packet_fails_before_sdk(packet,change):
    base,candidate,plan,approval,_=packet;plan=copy.deepcopy(plan);approval=copy.deepcopy(approval)
    if change=='missing':approval={}
    if change=='old_reference':approval['kind']='AFA_OWNER_VALIDATION_AUTH51_APPROVAL'
    if change=='plan':plan['routes'].append('GET /unreviewed')
    if change=='source':candidate+=b'tampered'
    with pytest.raises(ValueError):release.seal(base,candidate,plan,approval)

class FakeAWS:
    def __init__(self,packet,fail_write=None):
        base,candidate,plan,approval,self.baseline=packet
        raw,env,oldenv,_=release.seal(base,candidate,plan,approval)
        self.latest=dict(Runtime='python3.12',Architectures=['arm64'],Role=f'arn:aws:iam::{release.ACCOUNT}:role/{release.AUTH}',
            Timeout=180,MemorySize=512,Handler=release.OLD_HANDLER,Version='$LATEST',CodeSha256=release.code_sha(base),
            Environment={'Variables':oldenv},RevisionId=self.baseline['latest_revision'],State='Active',LastUpdateStatus='Successful',
            LoggingConfig=self.baseline['logging'])
        self.old={**copy.deepcopy(self.latest),'Version':'51'};self.new=None
        self.route_rows=copy.deepcopy(self.baseline['routes']);self.integrations={'lzk5gwn':copy.deepcopy(self.baseline['integration'])}
        self.permissions=[];self.calls=[];self.writes=[];self.fail_write=fail_write
        self.clients={s:SimpleNamespace(**{method:self.wrap(s,method) for method in methods}) for s,methods in {
            'sts':['get_caller_identity'],
            'lambda':['get_function_configuration','list_versions_by_function','update_function_code','update_function_configuration',
                      'publish_version','put_function_event_invoke_config','get_function_event_invoke_config','invoke','add_permission','get_policy'],
            'apigatewayv2':['get_routes','get_integration','get_stage','create_integration','create_route']}.items()}

    def wrap(self,service,method):
        def call(**kw):
            self.calls.append((service,method,kw))
            write=method in ('update_function_code','update_function_configuration','publish_version',
                'put_function_event_invoke_config','add_permission','create_integration','create_route')
            if write:
                self.writes.append(method)
                if len(self.writes)==self.fail_write:raise TimeoutError('simulated unknown outcome')
            result=self.handle(method,kw)
            result['ResponseMetadata']={'HTTPStatusCode':201 if method in ('publish_version','add_permission','create_integration','create_route') else 200}
            return result
        return call

    def handle(self,m,k):
        if m=='get_caller_identity':return {'Account':release.ACCOUNT}
        if m=='get_function_configuration':return copy.deepcopy(self.latest if k['Qualifier']=='$LATEST' else self.old if k['Qualifier']=='51' else self.new)
        if m=='list_versions_by_function':
            if k.get('Marker'):return {'Versions':[{'Version':'50'},{'Version':'51'}]}
            return {'Versions':[{'Version':'$LATEST'},*({'Version':str(i)} for i in range(1,50))],'NextMarker':'page2'}
        if m=='get_routes':return {'Items':copy.deepcopy(self.route_rows)}
        if m=='get_integration':return copy.deepcopy(self.integrations[k['IntegrationId']])
        if m=='get_stage':return copy.deepcopy(self.baseline['stage'])
        if m=='update_function_code':
            assert k['RevisionId']==self.latest['RevisionId']
            self.latest.update(CodeSha256=release.code_sha(k['ZipFile']),RevisionId='new-code-revision')
            return copy.deepcopy(self.latest)
        if m=='update_function_configuration':
            assert k['RevisionId']==self.latest['RevisionId']
            self.latest.update(Handler=k['Handler'],Environment=k['Environment'],RevisionId='new-config-revision')
            return copy.deepcopy(self.latest)
        if m=='publish_version':
            assert k['RevisionId']==self.latest['RevisionId'] and k['CodeSha256']==self.latest['CodeSha256']
            self.new={**copy.deepcopy(self.latest),'Version':'52'};return copy.deepcopy(self.new)
        if m=='put_function_event_invoke_config':return {}
        if m=='get_function_event_invoke_config':return {'MaximumRetryAttempts':0,'DestinationConfig':{}}
        if m=='invoke':
            return dict(ExecutedVersion='52',StatusCode=200,Payload=BytesIO(release.encode({'statusCode':401,'body':'{"code":"session_required"}'})))
        if m=='add_permission':
            self.permissions.append(dict(Sid=k['StatementId'],Effect='Allow',Principal={'Service':k['Principal']},
                Action=k['Action'],Resource=release.ARN+':52',Condition={'StringEquals':{'AWS:SourceAccount':k['SourceAccount']},'ArnLike':{'AWS:SourceArn':k['SourceArn']}}))
            return {}
        if m=='get_policy':return {'Policy':json.dumps({'Statement':self.permissions})}
        if m=='create_integration':
            row={key:value for key,value in k.items() if key!='ApiId'};row['IntegrationId']='cli52'
            self.integrations['cli52']=row;return copy.deepcopy(row)
        if m=='create_route':
            row={key:value for key,value in k.items() if key!='ApiId'};row['RouteId']='new'+str(len(self.route_rows))
            self.route_rows.append(row);return copy.deepcopy(row)
        raise AssertionError(m)

def operation(packet,fake):
    return release.Operation(fake.clients,*packet,clock=lambda:0,sleep=lambda _:None,http=lambda route:(401,b'{"code":"session_required"}'))

def test_success_only_adds_two_routes_and_exact_permissions(packet):
    fake=FakeAWS(packet);op=operation(packet,fake);receipt=op.perform()
    assert receipt['status']=='CLI_AUTH52_ROUTES_REGISTERED',receipt
    assert len(fake.writes)==9 and len(fake.route_rows)==31
    assert fake.route_rows[:29]==packet[-1]['routes']
    assert fake.integrations['lzk5gwn']['IntegrationUri']==release.ARN+':51'
    assert all('*' not in s['Condition']['ArnLike']['AWS:SourceArn'] for s in fake.permissions)
    assert all(s['Resource']==release.ARN+':52' for s in fake.permissions)
    with pytest.raises(release.Stop,match='NO_REPLAY'):op.perform()

@pytest.mark.parametrize('fail_write',range(1,10))
def test_unknown_write_stops_without_retry_or_rollback(packet,fail_write):
    fake=FakeAWS(packet,fail_write=fail_write);op=operation(packet,fake);receipt=op.perform()
    assert receipt['status']=='STOPPED' and receipt['outcome_unknown'] is True
    assert len(fake.writes)==fail_write
    assert all(method not in ('update_integration','delete_route','remove_permission') for _,method,_ in fake.calls)
    with pytest.raises(release.Stop):op.perform()

@pytest.mark.parametrize('change',['revision','routes','logging','code'])
def test_live_baseline_drift_stops_before_writes(packet,change):
    fake=FakeAWS(packet)
    if change=='revision':fake.latest['RevisionId']='someone-else-deployed'
    if change=='routes':fake.route_rows[0]['Target']='integrations/other'
    if change=='logging':fake.latest['LoggingConfig']={}
    if change=='code':fake.latest['CodeSha256']='other'
    assert operation(packet,fake).perform()['status']=='STOPPED'
    assert fake.writes==[]
