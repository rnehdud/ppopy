"""Opt-in candidate for authenticated KB reads. No gateway registration."""
import json
import re
import time
from zoneinfo import ZoneInfo
from contextlib import contextmanager

from ..app_auth_json import parse_auth_json
from ..app_identity import _ref
from ..app_public_dispatch import PublicAuthDispatcher, _routes, _identity
from ..app_public_loop_http import bind_public_review_authority, public_worker_for_request
from ..app_public_runtime_context import require_public_runtime_context
from ..app_quota_operation import _issue_server_quota_operation_context
from ..app_session_route import _response
from ..config_loader import load
from ..app_request_timing import span, timed_call
from . import member_rounds
from .member_afa_public import response_view
from ..app_routine_portfolio import PORTFOLIO_SQL_HASH
from .member_completion import _admission, _portfolio, _portfolio_snapshot, list_in_transaction, list_summaries_in_transaction, read_in_transaction
from .member_result import binding as result_binding
from .app_bridge import digest
from ..miray_closed_loop_envelope_store_test import _time


def _overview_release_snapshot(domain, answer, expected_portfolio):
    """Fresh release proof under the original transaction's held locks.

    The initial _portfolio has already acquired the account's advisory lock.
    Do not acquire that same lock again. Read the portfolio, quota status and
    protected descriptors together, without caching any authority or row.
    The store's final live() still rechecks clock, consent and all descriptors.
    Each SQL keeps the unchanged Data API origin/role probe.
    """
    ctx=domain.original
    expected=[]
    for item in answer['active']['records']:
        op=_issue_server_quota_operation_context(item['operation_ref'],'routine_review')
        expected.append(dict(operation_ref=op.operation_ref,record_ref=member_rounds._binding(ctx,op).record_ref))
    if len({r['operation_ref'] for r in expected})!=len(expected):
        raise PermissionError('Unique active reviews required')
    if expected:domain.live()  # Same fresh authority boundary as _status().
    rows=ctx.query(f'''WITH wanted AS MATERIALIZED (
        SELECT value->>'operation_ref' AS operation_ref,value->>'record_ref' AS record_ref
        FROM jsonb_array_elements(CAST(:wanted AS jsonb))
    ) SELECT 'portfolio' AS kind,to_jsonb(p)::text AS payload
        FROM (SELECT contract_version,revision,{PORTFOLIO_SQL_HASH} AS fingerprint FROM service.app_routine_portfolio
            WHERE account_ref=:account) p
    UNION ALL
    SELECT 'review' AS kind,jsonb_build_object('operation_ref',w.operation_ref,
        'quota',CASE WHEN q.operation_ref IS NULL THEN NULL ELSE jsonb_build_object(
            'account_ref',q.account_ref,'feature',q.feature,'status',q.status,
            'created_at',q.created_at::text,'settled_at',q.settled_at::text) END,
        'metadata',CASE WHEN r.record_ref IS NULL OR e.record_ref IS NULL THEN NULL ELSE jsonb_build_object(
            'record_ref',r.record_ref,'account_ref',r.account_ref,'consent_ref',r.consent_ref,'category',r.category,
            'first_collected_at',r.first_collected_at::text,'delete_after',r.delete_after::text,
            'state',r.state,'encryption_key_ref',r.encryption_key_ref,'scope',e.scope,'kind',e.kind,
            'binding_sha256',e.binding_sha256,'crypto_contract_sha256',e.crypto_contract_sha256,
            'store_contract_sha256',e.store_contract_sha256,'sealed_collected_at',e.sealed_collected_at::text,
            'sealed_delete_after',e.sealed_delete_after::text) END)::text AS payload
        FROM wanted w
        LEFT JOIN service.app_quota_usage q ON q.operation_ref=w.operation_ref
        LEFT JOIN care_sensitive.app_history_record r ON r.record_ref=w.record_ref
            AND r.account_ref=:account AND r.consent_ref=:consent
        LEFT JOIN care_sensitive.app_loop_envelope_record e ON e.record_ref=r.record_ref''',
        dict(account=ctx.account,consent=ctx.consent,wanted=json.dumps(expected)))
    if any(set(row)!={'kind','payload'} or row['kind'] not in ('portfolio','review') for row in rows):
        raise PermissionError('Exact overview proof required')
    current=[parse_auth_json(row['payload']) for row in rows if row['kind']=='portfolio']
    if current!=expected_portfolio:
        raise PermissionError('Member portfolio changed before delivery')
    reviews=[parse_auth_json(row['payload']) for row in rows if row['kind']=='review']
    expected_refs={r['operation_ref']:r['record_ref'] for r in expected}
    if len(reviews)!=len(expected) or {row['operation_ref'] for row in reviews}!=set(expected_refs):
        raise PermissionError('Exact active review set required')
    for row in reviews:
        quota=row['quota'];metadata=row['metadata']
        # Preserve the original reserved-status chronology and account checks.
        if (type(quota) is not dict or set(quota)!={'account_ref','feature','status','created_at','settled_at'}
                or quota['account_ref']!=ctx.account or quota['feature']!='routine_review'
                or quota['status']!='reserved' or quota['settled_at'] is not None
                or _time(quota['created_at'])>ctx.now):
            raise PermissionError('Active review changed before delivery')
        if type(metadata) is not dict or metadata['record_ref']!=expected_refs[row['operation_ref']]:
            raise PermissionError('Review expired before delivery')
        ctx.touched[metadata['record_ref']]=ctx._descriptor(metadata)


def _policy():
    p=load('kb_choice_member_candidate')
    route={'method':'POST','path':'/api/v1/app/kb/read','operation':'member_read'}
    if type(p['production_enabled']) is not bool or p['routes']!=[route,{'method':'POST','path':'/api/v1/app/kb/intake','operation':'member_intake'}] or p['version']!='poppy-kb-member-v1':
        raise PermissionError('Exact KB route contract required')
    return p


class KbMemberCandidateDispatcher(PublicAuthDispatcher):
    """Original member pauses and request lifetime with the explicit candidate contract."""
    @staticmethod
    def _route_contract():
        routes,identity=_routes()
        policy=_policy()
        for row in policy['routes']:
            key=(row['method'],row['path'])
            if key in routes:raise ValueError('KB route collides with existing member route')
            routes[key]=row['operation']
        return routes,_identity([identity,policy])


@contextmanager
def _member(context,client_factory,operation,token,*,locked_read_snapshot=False,member_resolver_factory=None):
    with public_worker_for_request(context,client_factory,operation,member_resolver_factory=member_resolver_factory) as (worker,verifier,sensitive):
        try:
            with span('auth'):
                participant=verifier.verify_for_member_login(token)
                bound={'participant':participant,'sensitive_consent':sensitive.verify(participant)}
        except (ValueError,PermissionError):
            yield None
            return
        if locked_read_snapshot:
            if operation._operation!='member_read':
                raise PermissionError('Read-only locked snapshot required')
            # The original store verifies the bearer again AFTER acquiring the
            # participant/account locks, checks consent/clock at every data
            # boundary and drops its lock-bound verifier before commit. Avoid
            # wrapping local constructor/policy gates in additional auth SQL.
            # The HTTP handler MUST still verify fresh authority after commit.
            yield worker,bound,verifier,sensitive
            return
        original_check=worker.domain.records.request_authority
        def guard():
            if original_check() is not True or verifier.verify_for_member_login(token).participant_id!=participant.participant_id:
                raise PermissionError('Original member request ended')
            return True
        # Structural constructor/policy checks do not need a DB bearer lookup.
        # Check the current bearer after taking the original participant/history locks, keep
        # live consent/clock/descriptor checks throughout, and verify again
        # after commit. No request-wide or time-based authority cache exists.
        worker=bind_public_review_authority(worker,verifier,guard,transaction_scoped=True)
        yield worker,bound,verifier,sensitive


def compose_kb_read_route(*,context,client_factory,bridge,member_resolver_factory=None,mirror_display=False):
    require_public_runtime_context(context,'member_read')
    policy=_policy()
    def handle(event,operation):
        if operation._operation!='member_read' or _policy()!=policy:
            raise PermissionError('Original KB read configuration required')
        headers=event.get('headers') or {}
        def header(name):
            return [v for k,v in headers.items() if k.lower()==name]
        auth=header('authorization')
        if len(auth)!=1 or not isinstance(auth[0],str) or not re.fullmatch(r'Bearer [A-Za-z0-9_-]{32,200}',auth[0]):
            return _response(401,{'code':'member_session_required'})
        raw=event.get('body')
        try:
            if header('content-type')!=['application/json'] or not isinstance(raw,str) or not 0<len(raw.encode())<=policy['max_request_bytes']:
                raise ValueError('Invalid KB read body')
            body=parse_auth_json(raw)
            if not isinstance(body,dict) or body.get('version')!=policy['version']:
                raise ValueError('Invalid KB read version')
            command=body['command']
            if mirror_display and (member_resolver_factory is None or command!='latest_summary'):
                raise ValueError('Mirror may only read its latest saved projection')
            if command=='slm_request' and load('member_slm_worker')['enabled'] is not True:
                raise ValueError('Member SLM worker disabled')
            needed={'version','command'}
            if command in ('list','list_summaries') and 'before' in body:
                needed.add('before')
                cursor=body['before']
                if not isinstance(cursor,dict) or set(cursor)!={'collected_at','record_ref'}:
                    raise ValueError('Invalid KB page token')
                _time(cursor['collected_at'])
                _ref(cursor['record_ref'],'record')
            elif command=='lookup_start':
                needed.add('request_id')
                review=member_rounds.review_for_request(body['request_id'])
            elif command in ('read','session','slm_request','agent_result'):
                needed.add('operation_ref')
                op=_issue_server_quota_operation_context(body['operation_ref'],'routine_review')
            if command not in ('draft','overview','list','list_summaries','latest_summary','read','session','active','lookup_start','slm_request','agent_result') or set(body)!=needed:
                raise ValueError('Invalid KB read command')
        except (ValueError,TypeError,KeyError,RecursionError):
            return _response(400,{'code':'invalid_kb_read'})
        token=auth[0][7:]
        with _member(context,client_factory,operation,token,locked_read_snapshot=command=='overview',
                     member_resolver_factory=member_resolver_factory) as verified:
            if verified is None:return _response(401,{'code':'member_session_required'})
            worker,bound,verifier,sensitive=verified
            participant=bound['participant']
            if command=='overview':
                def snapshot(domain):
                    ctx=domain.original
                    portfolio, stamp = _portfolio_snapshot(ctx)
                    answer=dict(draft=bridge.from_portfolio(portfolio,date_key=ctx.now.astimezone(ZoneInfo("Asia/Seoul")).date().isoformat()),
                                active=member_rounds.active_in_transaction(ctx, pending_saves_only=
                                    header('accept') == ['application/json; active=pending-saves']))
                    # Serialize and check the exact view while the original
                    # account/history/portfolio locks are still held.
                    response=_response(200,{})
                    response['body']=json.dumps(answer,ensure_ascii=False,separators=(',',':'),allow_nan=False)
                    if len(response['body'].encode())>policy['max_response_bytes']:
                        raise ValueError('KB read response exceeds transport limit')
                    _overview_release_snapshot(domain,answer,stamp)
                    # The already locked verifier checks its conservative
                    # monotonic deadline here without another SQL round trip.
                    if verifier.verify_for_member_login(token).participant_id!=participant.participant_id:
                        raise PermissionError('Original locked participant changed')
                    return response
                response=timed_call("read",worker._tx,bound,snapshot)
                # Fresh SQL after commit: neither a cached bearer nor the now
                # released row lock may authorize delivery to a rotated session.
                fresh=verifier.verify_for_member_login(token)
                if fresh.participant_id!=participant.participant_id:
                    raise PermissionError('Member changed before release')
                sensitive.verify(fresh);operation.check()
                return response
            def first_read(domain):
                ctx=domain.original
                resolved=None
                if command=='slm_request':
                    from ..app_owner_review_allowance import owner_review_access
                    if not owner_review_access(ctx.account,'routine_review',ctx.now):
                        raise PermissionError('Owner review window required')
                if command=='draft':value=bridge.from_portfolio(_portfolio(ctx),date_key=ctx.now.astimezone(ZoneInfo('Asia/Seoul')).date().isoformat())
                elif command=='active':value=member_rounds.active_in_transaction(ctx)
                elif command=='list':value=list_in_transaction(domain,body.get('before'))
                elif command=='latest_summary':value=list_summaries_in_transaction(domain,limit=1)
                elif command=='list_summaries':value=list_summaries_in_transaction(domain,body.get('before'))
                elif command in ('session','lookup_start'):
                    resolved=(member_rounds.completion.operation_for_review(ctx,review)
                              if command=='lookup_start' else op)
                    value=member_rounds._view(worker,domain,bridge,resolved)
                else:value=read_in_transaction(worker,domain,op)
                return (ctx.account,ctx.consent),value,resolved,dict(ctx.touched)
            def release(domain,answer,read_dependencies,op):
                ctx=domain.original
                if command=='draft':
                    visible=answer
                    envelope=_portfolio(ctx)
                    if (envelope['revision']!=visible['portfolio_revision'] or
                            digest(envelope['portfolio'])!=visible['portfolio_fingerprint']):
                        raise PermissionError('Member portfolio changed before delivery')
                if command!='draft':
                    refs=list(read_dependencies)
                    if command in ('list','list_summaries','latest_summary'):
                        for item in answer['records']:
                            item_op=_issue_server_quota_operation_context(item['operation_ref'],'routine_review')
                            refs.extend([item['record_ref'],_admission(ctx,item_op).record_ref])
                    elif command=='active':
                        for item in answer['records']:
                            item_op=_issue_server_quota_operation_context(item['operation_ref'],'routine_review')
                            if worker._status(domain,item_op)!='reserved':raise PermissionError('Active review changed')
                            refs.append(member_rounds._binding(ctx,item_op).record_ref)
                    elif command in ('session','lookup_start'):
                        if answer['status']!='not_started':
                            refs.append(member_rounds._binding(ctx,op).record_ref)
                            if answer['status'] not in ('completed','portfolio_changed','requires_new_draft','cancelled','save_pending'):
                                root=getattr(ctx,'_member_portfolio_root',None)
                                if root is None:root=member_rounds._root(ctx,op)
                                if not member_rounds._portfolio_current(ctx,root,already_locked=True):
                                    raise PermissionError('Member portfolio changed before delivery')
                            if answer['status']=='save_pending':
                                refs.append(_admission(ctx,op).record_ref)
                                if worker._status(domain,op)!='reserved':raise PermissionError('Save state changed')
                            if answer['status']=='selection_pending':
                                next_step=answer['pending_step']
                                if member_rounds._latest(ctx,op)!=next_step-1:
                                    raise PermissionError('Selection already completed')
                                refs.append(member_rounds._binding(ctx,op,next_step,selection=True).record_ref)
                            if answer.get('step') is not None:
                                if member_rounds._latest(ctx,op)!=answer['step']:
                                    raise PermissionError('Member answer changed before delivery')
                                refs.append(member_rounds._binding(ctx,op,answer['step']).record_ref)
                    elif answer['status']!='not_started':
                        refs.append(_admission(ctx,op).record_ref)
                        if answer['status']=='completed':refs.append(result_binding(ctx,op).record_ref)
                    # Final ctx.live() already validates all touched descriptors
                    # and pinned ciphertext hashes. Only discover extra refs
                    # that the first read did not touch (e.g. legacy list rows).
                    refs=sorted(set(refs)-set(ctx.touched))
                    if refs:
                        rows=ctx._metadata_many(refs)
                        if {r['record_ref'] for r in rows}!=set(refs):
                            raise PermissionError('Review expired before delivery')
                        for row in rows:
                            descriptor=ctx._descriptor(row)
                            if row['record_ref'] in read_dependencies and read_dependencies[row['record_ref']] != descriptor:
                                raise PermissionError('Context source changed before delivery')
                            ctx.touched[row['record_ref']]=descriptor
                fresh=verifier.verify_for_member_login(token)
                if fresh.participant_id!=participant.participant_id:
                    raise PermissionError('Member changed before release')
                sensitive.verify(fresh)
                operation.check()
            def held_read(domain):
                # Read, serialize and revalidate under the SAME original locks.
                # No commit/reauth/reopen gap or second decryption transaction.
                _,answer,resolved,dependencies=first_read(domain)
                read_op=resolved if resolved is not None else (
                    op if command in ('read','session','slm_request','agent_result') else None)
                if mirror_display:
                    from ..app_mirror_saved_display import in_transaction
                    public_answer=in_transaction(domain.original,answer)
                elif command=='agent_result':
                    from . import member_agent,member_agent_jobs
                    public_answer=(member_agent_jobs.read(domain.original,read_op)
                        if load('member_agent').get('async',{}).get('enabled') else
                        member_agent.view(member_agent.latest(domain.original,read_op)))
                elif command=='slm_request':
                    from .member_slm_request import for_member
                    from . import member_slm_result
                    if answer.get('status') == 'completed' and member_slm_result.read(domain.original, read_op) is not None:
                        public_answer={'status':'explanation_saved'}
                    else:
                        public_answer=for_member(domain,read_op,answer)
                else:
                    public_answer=response_view(answer)
                    if command=='read' and answer.get('status')=='completed' and load('member_agent').get('enabled') is True:
                        from ..app_owner_review_allowance import owner_review_access
                        if owner_review_access(domain.original.account,'routine_review',domain.original.now):
                            public_answer={**public_answer,'agent_available':True}
                    if command=='read' and answer.get('status')=='completed' and load('member_slm_worker').get('enabled') is True:
                        from ..app_owner_review_allowance import owner_review_access
                        from . import member_slm_result
                        if owner_review_access(domain.original.account,'routine_review',domain.original.now):
                            explanation=member_slm_result.read(domain.original,op)
                            if explanation is not None:
                                public_answer={**public_answer,'result':{**public_answer['result'],'model_guidance':explanation['text']}}
                response=_response(200,{})
                response['body']=json.dumps(public_answer,ensure_ascii=False,separators=(',',':'),allow_nan=False)
                if len(response['body'].encode())>policy['max_response_bytes']:
                    raise ValueError('KB read response exceeds transport limit')
                timed_call("release",release,domain,answer,dependencies,read_op)
                return response
            # _member's transaction-scoped guard still performs fresh bearer
            # verification after commit, once the held verifier is invalidated.
            return timed_call("read",worker._tx,bound,held_read)
    route=policy['routes'][0]
    return {(route['method'],route['path']):handle}


def settle_ended_reviews(execute,account,consent,event,tx):
    from ..app_account_postgres import _rows
    rows=_rows(execute("""SELECT service.end_kb_choice_reservations(:account,:consent,:event) AS ended""",
        dict(account=account,consent=consent,event=event),transaction_id=tx,formatted=True))
    if len(rows)!=1 or type(rows[0].get('ended')) is not int or rows[0]['ended']<0:
        raise ValueError('KB reservation settlement not confirmed')


def compose_candidate_app(*,context,client_factory,after_commit_wakeup,catalog,manifest,expected_manifest_digest,bridge,model,editorial_version=None):
    """Only a separately attested runtime may select this candidate composition."""
    from ..app_public_auth_composition import compose_public_auth_routes
    from .release_catalog import ReleaseCatalogBridge, PopulationScopedReleaseBridge, SignupScopedReleaseBridge
    if type(bridge) not in (ReleaseCatalogBridge, PopulationScopedReleaseBridge, SignupScopedReleaseBridge) or not bridge.matches_catalog(catalog):
        raise ValueError("The member KB must use the catalog offered by the app")
    if not callable(getattr(model,'generate_choice',None)):
        raise ValueError('An explicit finite-choice model is required')
    routes=compose_public_auth_routes(context=context,client_factory=client_factory,after_commit_wakeup=after_commit_wakeup,
        catalog=catalog,manifest=manifest,expected_manifest_digest=expected_manifest_digest,after_history_ended=settle_ended_reviews)
    routes.update(compose_kb_member_routes(context=context,client_factory=client_factory,bridge=bridge,model=model,
                                          editorial_version=editorial_version))
    return KbMemberCandidateDispatcher(context=context,routes=routes)


def compose_code_policy_candidate_app(**kwargs):
    """Closed member candidate using the approved policy, with no model transport."""
    from .dialogue import CodePolicyChoice
    return compose_candidate_app(**kwargs,model=CodePolicyChoice())


def compose_kb_member_routes(*,context,client_factory,bridge,model,editorial_version=None):
    # Server composition only: the request schema does not accept copy versions.
    if editorial_version is not None:
        from .member_editorial import validate_version
        validate_version(bridge,editorial_version)
    routes=compose_kb_read_route(context=context,client_factory=client_factory,bridge=bridge)
    policy=_policy()
    fields={
        'preview':{'portfolio_revision','portfolio_hash','catalog_hash','edits'},
        'start':{'request_id','portfolio_revision','portfolio_hash','catalog_hash','edits','context','confirmed'},
        'answer':{'operation_ref','step','path','value'},'finish':{'operation_ref','step'},
        'cancel':{'operation_ref'}, 'recover_start':{'operation_ref'}, 'recover_selection':{'operation_ref','step'}, 'change_intent':{'operation_ref','step'},'safety_answer':{'operation_ref','step','value'},
    }
    fields['start_afa']=fields['start']
    fields['backfill_summaries']={'before'}
    fields['save_slm_result']={'operation_ref','result','signature'}
    fields['agent_turn']={'operation_ref','expected_step','selection'}
    fields['agent_daily']={'operation_ref','expected_step'}
    fields['agent_daily_answer']={'operation_ref','expected_step','selection'}
    fields['agent_retry']={'operation_ref','expected_step'}
    fields['agent_execute']={'operation_ref','expected_step'}
    fields['agent_proposal']={'operation_ref','approved_changes'}
    fields['agent_approve']={'operation_ref','aws_handoff_payload'}
    def handle(event,operation):
        if operation._operation!='member_intake' or _policy()!=policy:
            raise PermissionError('Original KB intake configuration required')
        request_started=time.monotonic()
        hdr=event.get('headers') or {}
        auth=[v for k,v in hdr.items() if k.lower()=='authorization']
        if len(auth)!=1 or not isinstance(auth[0],str) or not re.fullmatch(r'Bearer [A-Za-z0-9_-]{32,200}',auth[0]):
            return _response(401,{'code':'member_session_required'})
        try:
            raw=event.get('body')
            if ([v for k,v in hdr.items() if k.lower()=='content-type']!=['application/json'] or
                    not isinstance(raw,str) or not 0<len(raw.encode())<=policy['max_intake_request_bytes']):
                raise ValueError('Invalid body')
            body=parse_auth_json(raw)
            if type(body) is not dict or body.get('version')!=policy['version']:
                raise ValueError('Invalid version')
            command=body['command']
            expected=fields.get(command,set())|{'version','command'}
            if command in ('preview','start','start_afa') and 'planning_date' in body:
                expected=expected|{'planning_date'}
                from datetime import date
                if type(body['planning_date']) is not str or date.fromisoformat(body['planning_date']).isoformat()!=body['planning_date']:raise ValueError('Invalid planning date')
            if command not in fields or set(body)!=expected:
                raise ValueError('Unexpected KB command fields')
            if command in ('preview','start','start_afa'):
                if ((command in ('start','start_afa') and body['confirmed'] is not True) or type(body['portfolio_revision']) is not int or
                        body['portfolio_revision']<0 or not all(isinstance(body[k],str) and re.fullmatch('[a-f0-9]{64}',body[k])
                        for k in ('catalog_hash','portfolio_hash'))):
                    raise ValueError('Visible draft confirmation required')
                if command in ('start','start_afa'):member_rounds.review_for_request(body['request_id'])
            elif command.startswith('agent_'):
                _ref(body['operation_ref'],'review')
                if load('member_agent').get('enabled') is not True:
                    raise ValueError('Member agent disabled')
                if command in ('agent_turn','agent_daily','agent_daily_answer','agent_retry','agent_execute') and (type(body['expected_step']) is not int or body['expected_step'] < -1):
                    raise ValueError('Agent revision required')
                if command=='agent_execute':
                    from .member_agent_jobs import execution
                    if execution.get() is None:
                        raise ValueError('Private worker command required')
            elif command=='save_slm_result':
                _ref(body['operation_ref'],'review')
                if load('member_slm_worker').get('enabled') is not True or not isinstance(body['signature'],str) or len(body['signature'])!=88:
                    raise ValueError('Signed model response required')
            elif command=='backfill_summaries':
                if body['before'] is not None and (type(body['before']) is not dict or set(body['before'])!={'collected_at','record_ref'}):
                    raise ValueError('Invalid migration cursor')
            else:
                _ref(body['operation_ref'],'review')
                if command not in ('recover_start','cancel') and (type(body['step']) is not int or not 0<=body['step']<2**31-1):
                    raise ValueError('Invalid step')
        except (KeyError,TypeError,ValueError,RecursionError):
            return _response(400,{'code':'invalid_kb_input'})
        with _member(context,client_factory,operation,auth[0][7:]) as verified:
            if verified is None:return _response(401,{'code':'member_session_required'})
            worker,bound,_,_=verified
            worker.domain.records.bind_first_intake_context()
            if command.startswith('agent_'):
                from . import member_agent,member_agent_approval,member_agent_jobs,member_agent_daily
                op=_issue_server_quota_operation_context(body['operation_ref'],'routine_review')
                try:
                    preflight = member_agent_daily.begin(worker,bound,op,bridge,body['expected_step']) if command=='agent_daily' else None
                    if preflight is not None:
                        result=preflight
                    elif command=='agent_daily_answer':
                        result=member_agent_daily.answer(worker,bound,op,bridge,body['expected_step'],body['selection'])
                    elif command=='agent_execute':
                        result=member_agent_jobs.execute(worker,bound,op,bridge,body['expected_step'])
                    elif command in ('agent_turn','agent_daily','agent_retry') and load('member_agent').get('async',{}).get('enabled'):
                        result,job_ref=member_agent_jobs.enqueue(worker,bound,op,bridge,body)
                        if job_ref is not None:
                            member_agent_jobs.wake(client_factory,context,auth[0][7:],op,body['expected_step'],job_ref)
                    elif command in ('agent_turn','agent_daily'):
                        result=member_agent.run(worker,bound,op,bridge,body['expected_step'],
                            body.get('selection'),daily=command=='agent_daily')
                    elif command=='agent_retry':
                        raise ValueError('Asynchronous jobs disabled')
                    elif command=='agent_proposal':
                        patch,_,_=worker._tx(bound,lambda domain:member_agent_approval.prepare(
                            worker,domain,op,bridge,changes=body['approved_changes']))
                        result={'status':'proposal','routine_diff':patch['changes'],
                                'aws_handoff_payload':patch,'saved':False}
                    else:
                        result=member_agent_approval.approve(worker,bound,op,bridge,body['aws_handoff_payload'])
                    response=_response(200,result)
                    if len(response['body'].encode())>policy['max_response_bytes']:
                        raise ValueError('Agent response exceeds transport limit')
                    return response
                except member_rounds.StaleReview:
                    return _response(409,{'code':'review_changed'})
                except member_agent.AgentUnavailable:
                    return _response(503,{'code':'agent_unavailable'})
                except (ValueError,KeyError,TypeError):
                    return _response(422,{'code':'invalid_agent_request'})
            prepared_response=None
            def validate_delivery(domain,result):
                # Issued only after an acknowledged immutable write in THIS
                # held transaction. Serialization still precedes commit; the
                # store checks all touched records and post-commit authority.
                from .app_bridge import canonical
                if canonical(result) in domain.original._delivery_views:
                    return True
                op=(_issue_server_quota_operation_context(result['operation_ref'],'routine_review')
                    if result.get('operation_ref') else _issue_server_quota_operation_context(body['operation_ref'],'routine_review')
                    if result.get('status')=='completed' else None)
                # Exact-view verification while the original account/history
                # locks are held; the store still verifies authority after commit.
                if result.get('operation_ref'):
                    latest=member_rounds._view(worker,domain,bridge,op,expected_view=result)
                    if latest!=result:
                        return False
                elif result.get('status')=='completed':
                    if read_in_transaction(worker,domain,op)!=result:
                        return False
                if command=='preview':
                    envelope=_portfolio(domain.original)
                    if envelope['revision']!=result['portfolio_revision'] or digest(envelope['portfolio'])!=result['portfolio_fingerprint']:
                        raise member_rounds.StaleReview('현재 루틴이 바뀌었어요.')
                # _view already checks the portfolio for every unfinished view
                # under this same transaction; do not decrypt/re-read it twice.
                return True
            def prepare_delivery(domain,result):
                nonlocal prepared_response
                if not domain.original.open or domain.original.store is not worker.domain.records:
                    raise PermissionError('Original held delivery transaction required')
                if timed_call("release",validate_delivery,domain,result) is not True:
                    raise member_rounds.StaleReview('점검 상태가 바뀌었어요.')
                response=_response(200,{})
                public_result=response_view(result)
                if result.get('status')=='completed' and load('member_agent').get('enabled') is True:
                    from ..app_owner_review_allowance import owner_review_access
                    if owner_review_access(domain.original.account,'routine_review',domain.original.now):
                        public_result={**public_result,'agent_available':True}
                response['body']=json.dumps(public_result,ensure_ascii=False,separators=(',',':'),allow_nan=False)
                if len(response['body'].encode())>policy['max_response_bytes']:
                    raise ValueError('KB result exceeds transport limit')
                prepared_response=response

            try:
                if command=='save_slm_result':
                    from . import member_slm_result
                    op=_issue_server_quota_operation_context(body['operation_ref'],'routine_review')
                    def save_explanation(domain):
                        member_slm_result.worker_policy(domain.original)
                        original=read_in_transaction(worker,domain,op)
                        member_slm_result.save(domain,op,original,body['result'],body['signature'])
                        acknowledgement={'status':'explanation_saved'}
                        prepare_delivery(domain,acknowledgement)
                        return acknowledgement
                    result=worker._tx(bound,save_explanation)
                elif command=='backfill_summaries':
                    from . import member_summary
                    def project(domain):
                        page=list_in_transaction(domain,body['before'],limit=1)
                        created=0
                        for row in page['records']:
                            op=_issue_server_quota_operation_context(row['operation_ref'],'routine_review')
                            created+=int(member_summary.backfill_in_transaction(worker,domain,op))
                        value={'created':created,'examined':len(page['records']),'next_cursor':page['next_cursor']}
                        prepare_delivery(domain,value)
                        return value
                    result=worker._tx(bound,project)
                elif command=='preview':
                    result=worker._tx(bound,lambda d:member_rounds.edited_draft(bridge,d.original,body))
                elif command in ('start','start_afa'):
                    result=member_rounds.start(worker,bridge,model,bound,body,editorial_version=editorial_version,on_delivery=prepare_delivery)
                elif command=='recover_start':
                    op=_issue_server_quota_operation_context(body['operation_ref'],'routine_review')
                    result=member_rounds.recover_start(worker,bridge,model,bound,op)
                elif command=='recover_selection':
                    op=_issue_server_quota_operation_context(body['operation_ref'],'routine_review')
                    result=member_rounds.recover_selection(worker,bridge,bound,op,body['step'])
                elif command=='cancel':
                    result=member_rounds.cancel(worker,bound,_issue_server_quota_operation_context(body['operation_ref'],'routine_review'))
                elif command=='finish':
                    result=member_rounds.finish(worker,bridge,bound,body,_http_release=True,on_delivery=prepare_delivery)
                else:
                    result=member_rounds.answer(worker,bridge,model,bound,body,on_delivery=prepare_delivery)
            except member_rounds.InvalidChoice:
                return _response(400,{'code':'invalid_kb_choice'})
            except member_rounds.StaleReview:
                return _response(409,{'code':'review_changed'})
            if prepared_response is None:
                # External selection/recovery and legacy paths retain a separate
                # fresh delivery transaction. Never hold locks across model I/O.
                try:worker._tx(bound,lambda domain:prepare_delivery(domain,result))
                except member_rounds.StaleReview:
                    return _response(409,{'code':'review_changed'})
            response=prepared_response
            adapters=worker.domain.records._database._adapters.values()
            metrics={'command':command,'server_ms':round((time.monotonic()-request_started)*1000,2),
                     'database_ms':round(sum(db._sdk_seconds for db in adapters)*1000,2),
                     'database_sdk_calls':sum(db._sdk_calls for db in adapters)}
            # Numeric diagnostics only. Keep existing ERROR-only application
            # logging, and never persist member payloads to obtain timings.
            response['headers']['Server-Timing']=(f"app;dur={metrics['server_ms']}, db;dur={metrics['database_ms']}, "
                f"db_calls;desc=\"{metrics['database_sdk_calls']}\"")
            return response
    route=policy['routes'][1]
    routes[(route['method'],route['path'])]=handle
    return routes
