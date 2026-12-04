"""Fixed origin-reader metadata with temporary SET context, always rolled back."""
import json,hashlib,re,time
from pathlib import Path
from datetime import datetime,timezone
SOURCE='arn:aws:rds:ap-northeast-2:000000000000:cluster:skinanalysis-test-p3-a04-databasecluster-cgec99oqar1t'
TARGET='arn:aws:rds:ap-northeast-2:000000000000:cluster:skinanalysis-restore-withdrawal-20261014'
CREDENTIAL='arn:aws:secretsmanager:ap-northeast-2:000000000000:secret:rds!cluster-effe5eb1-00a2-43aa-a9c6-2a7b07fc4ccb-mAtOWD'
FN_SHA='e99d8ac48d6dfc4f3756444973916b7a78c34805502f69e052b1bc8428d2d8d3'
ROLES={'source':'miray_app_withdrawal_source_origin_reader','restore':'miray_app_withdrawal_target_origin_reader'}

def encoded(v):return (json.dumps(v,sort_keys=True,separators=(',',':'))+'\n').encode()
def sha(v):return hashlib.sha256(v).hexdigest()
def require(v):
    if not v:raise ValueError('origin reader metadata context guard failed')


def baseline_sql(role):
    require(role in ROLES.values())
    return f"""SELECT json_build_object('actor',current_user,'session_role',session_user,'database',current_database(),
 'primary',NOT pg_catalog.pg_is_in_recovery(),
 'function_sha256',(SELECT encode(sha256(convert_to(prosrc,'UTF8')),'hex') FROM pg_proc WHERE oid='service.app_withdrawal_database_origin()'::regprocedure),
 'function_owner',(SELECT r.rolname FROM pg_proc f JOIN pg_roles r ON r.oid=f.proowner WHERE f.oid='service.app_withdrawal_database_origin()'::regprocedure),
 'function_definer',(SELECT prosecdef FROM pg_proc WHERE oid='service.app_withdrawal_database_origin()'::regprocedure),
 'function_language',(SELECT l.lanname FROM pg_proc f JOIN pg_language l ON l.oid=f.prolang WHERE f.oid='service.app_withdrawal_database_origin()'::regprocedure),
 'function_config',(SELECT proconfig FROM pg_proc WHERE oid='service.app_withdrawal_database_origin()'::regprocedure),
 'role_restricted',(SELECT NOT rolcanlogin AND NOT rolinherit AND NOT rolsuper AND NOT rolcreatedb AND NOT rolcreaterole AND NOT rolreplication AND NOT rolbypassrls FROM pg_roles WHERE rolname='{role}'),
 'admin_authority',pg_has_role(current_user,'{role}','MEMBER WITH ADMIN OPTION'),
 'set_absent',NOT pg_has_role(current_user,'{role}','SET'),
 'usage_absent',NOT pg_has_role(current_user,'{role}','USAGE'),
 'explicit_self_membership_absent',NOT EXISTS(SELECT 1 FROM pg_auth_members a WHERE a.roleid=(SELECT oid FROM pg_roles WHERE rolname='{role}') AND a.member=(SELECT oid FROM pg_roles WHERE rolname=current_user) AND a.grantor=a.member),
 'memberships',COALESCE((SELECT json_agg(json_build_object('grantor',grantor,'admin',admin_option,'inherit',inherit_option,'set',set_option) ORDER BY grantor) FROM pg_auth_members WHERE roleid=(SELECT oid FROM pg_roles WHERE rolname='{role}') AND member=(SELECT oid FROM pg_roles WHERE rolname=current_user)),'[]'::json)
 )::text AS metadata;"""


def parse(response,key='metadata'):
    require(type(response.get('formattedRecords')) is str and len(response['formattedRecords'])<8192);rows=json.loads(response['formattedRecords']);require(type(rows) is list and len(rows)==1 and set(rows[0])=={key});return json.loads(rows[0][key])


def capture(db,purpose,output,*,source_identity_hash,expected_oid,wait=time.sleep):
    require(purpose in ROLES and re.fullmatch('[0-9a-f]{64}',source_identity_hash));output=Path(output);require(not output.exists());output.mkdir(parents=True);role=ROLES[purpose];resource=SOURCE if purpose=='source' else TARGET;database='skinanalysis' if purpose=='source' else 'skinanalysis_withdrawal_restore_20261014';args=dict(resourceArn=resource,secretArn=CREDENTIAL,database=database)
    state=dict(kind='ACTUAL_ORIGIN_READER_TEMPORARY_CONTEXT_CAPTURE',purpose=purpose,sdk_calls=0,begin_resume_used=False,temporary_membership_attempted=False,permanent_membership_changed=False,rollback_ack=False,origin_observed=False,baseline_restored=False,COMMIT_calls=0,member_rows_read=False,started_at=datetime.now(timezone.utc).isoformat());tx=None
    def save():(output/'attempt.json').write_bytes(encoded(state))
    def call(name,**kw):require(state['sdk_calls']<15);state['phase']=name;state['sdk_calls']+=1;save();return getattr(db,name)(**kw)
    def sql(q,formatted=False):
        require(type(q) is str and len(q)<=65536);kw={**args,'transactionId':tx,'sql':q,'continueAfterTimeout':False}
        if formatted:kw['formatRecordsAs']='JSON'
        return call('execute_statement',**kw)
    def begin():
        nonlocal tx
        r=call('begin_transaction',**args);require(type(r.get('transactionId')) is str and 0<len(r['transactionId'])<=192);tx=r['transactionId']
    def rollback():
        nonlocal tx
        current=tx;tx=None;state['rollback_attempted']=True;save();r=call('rollback_transaction',resourceArn=resource,secretArn=CREDENTIAL,transactionId=current);require(r.get('ResponseMetadata',{}).get('HTTPStatusCode')==200 and r.get('transactionStatus','').lower()=='rollback complete');state['rollback_ack']=True;save()
    save()
    try:
        try:begin()
        except Exception as e:
            if state['sdk_calls']!=1 or getattr(e,'response',{}).get('Error',{}).get('Code')!='DatabaseResumingException':raise
            state['begin_resume_used']=True;save();wait(60);begin()
        sql('SET LOCAL search_path=pg_catalog');sql("SET LOCAL statement_timeout='15s'")
        baseline=parse(sql(baseline_sql(role),True));require(baseline['actor']==baseline['session_role']=='skinadmin' and baseline['database']==database and baseline['primary'] is True and baseline['function_sha256']==FN_SHA and baseline['function_owner']=='miray_app_withdrawal_origin_owner' and baseline['function_definer'] is True and baseline['function_language']=='sql' and baseline['function_config']==['search_path=pg_catalog'])
        require(all(baseline[k] is True for k in ['role_restricted','admin_authority','set_absent','usage_absent','explicit_self_membership_absent']));(output/'baseline.json').write_bytes(encoded(baseline))
        state['temporary_membership_attempted']=True;save();sql(f'GRANT {role} TO skinadmin WITH ADMIN FALSE, INHERIT FALSE, SET TRUE GRANTED BY skinadmin');sql(f'SET LOCAL ROLE {role}')
        query="SELECT json_build_object('cluster_identifier',o.cluster_identifier,'database_oid',o.database_oid,'in_recovery',o.in_recovery,'reader_role',current_user)::text AS metadata FROM service.app_withdrawal_database_origin() o"
        v=parse(sql(query,True));require(set(v)=={'cluster_identifier','database_oid','in_recovery','reader_role'} and v['reader_role']==role and v['in_recovery'] is False and type(v['database_oid']) is int and v['database_oid']==expected_oid and type(v['cluster_identifier']) is str and re.fullmatch('[1-9][0-9]*',v['cluster_identifier']) and int(v['cluster_identifier'])<2**64 and sha(v['cluster_identifier'].encode())==source_identity_hash);(output/'origin.json').write_bytes(encoded(v));state['origin_observed']=True;save()
        sql('RESET ROLE');sql(f'REVOKE {role} FROM skinadmin GRANTED BY skinadmin RESTRICT');after=parse(sql(baseline_sql(role),True));require(after==baseline);state['baseline_restored']=True;save();rollback();state['outcome']='ORIGIN_READER_AND_FN_PROFILE_VERIFIED_TEMP_CONTEXT_ROLLED_BACK'
    except Exception as e:
        state['failure_phase']=state['phase'];state['failure_kind']=type(e).__name__;code=getattr(e,'response',{}).get('Error',{}).get('Code');state['safe_error_code']=code if code in {'DatabaseResumingException','AccessDeniedException','DatabaseErrorException','BadRequestException','TransactionNotFoundException'} else 'UNCLASSIFIED'
        if tx is not None:
            try:rollback()
            except Exception:state['rollback_unknown']=True
        state['outcome']='HELD_NO_GRANT_OR_QUERY_REPLAY'
    finally:state['ended_at']=datetime.now(timezone.utc).isoformat();save()
    return state
