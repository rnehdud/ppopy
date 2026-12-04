"""Candidate member workflow. No route registration or deployment.

An operation binds the server-issued review nonce to immutable server output and
authority. An uncertain reservation/completion is read on a fresh request; no
new operation or model invocation is manufactured by this workflow.
"""
from dataclasses import InitVar, dataclass
import json
from ..app_public_loop_worker import PublicLoopRoutineWorker
from ..app_quota_operation import require_server_quota_operation_context, _issue_server_quota_operation_context
from ..config_loader import load
from ..app_freemium_postgres import PostgresFreemiumQuotaRepository
from ..app_authenticated_freemium import AuthenticatedFreemiumService
from ..app_account_postgres import _rows
from ..app_routine_portfolio import CONTRACT_VERSION, PORTFOLIO_SNAPSHOT, PORTFOLIO_STAMP, validate_portfolio
from ..app_auth_json import parse_auth_json
from ..miray_closed_loop_envelope_store_test import _issue_server_loop_record_binding
from . import member_result, action_review, dialogue
from .app_bridge import digest, canonical
from .member_afa_v5 import UnavailablePinnedContract


_SERVER_ISSUER = object()


@dataclass(frozen=True, slots=True, repr=False)
class Submission:
    """Prepared by the server when delivering a final, confirmed KB result."""
    account: str
    consent: str
    operation: object
    portfolio_revision: int
    portfolio_hash: str
    encoded: bytes
    original_expiry: str | None
    replay: bytes
    issuer: InitVar[object] = None

    def __post_init__(self,issuer):
        if issuer is not _SERVER_ISSUER:
            raise TypeError('A submission must be issued from the member review or protected admission')


def operation_for_review(ctx,review):
    ref='sha256:'+digest(['kb-choice-review-operation-v1',ctx.account,ctx.consent,review.operation_ref])
    return _issue_server_quota_operation_context(ref,'routine_review')


def prepare(ctx, review, result, *, original_expiry, bridge=None, editorial_version=None):
    review = require_server_quota_operation_context(review)
    if review.feature != 'routine_review' or ctx.store.mode != 'write':
        raise ValueError('Server routine workflow required')
    ctx.live()
    doc = result['input']
    if "afa_display" in result:
        encoded = result["afa_display"]
    elif editorial_version is None:
        encoded = member_result.snapshot(result)
    else:
        from .member_editorial import snapshot
        encoded = snapshot(result,bridge,editorial_version)
    if doc.get('context_text') or doc.get('dialogue_history'):
        raise ValueError('Only structured member submissions are supported')
    selection = json.loads(encoded)['selection']
    turn = (result.get('dialogue') or {}).get('turn')
    replay_data = {
        'input':doc, 'selection':selection, 'question_paths':[q['path'] for q in result['questions']],
        'editing':bool((result.get('action_review') or {}).get('editing')),
        'turn':{'target':turn.get('target'),'status':turn.get('status'),
                'interpretation':{'value':turn.get('interpretation',{}).get('value')}} if turn else None,
    }
    display = json.loads(encoded)
    if 'recommendation_view' in display:
        # Only the final accepted explanation overlay, in the same encrypted
        # lifecycle. Recovery does not invoke a provider or extend retention.
        replay_data['explanation_overlay'] = {
            'plan_id': display['recommendation_plan']['plan_id'],
            'plan_revision': display['recommendation_plan']['plan_revision'],
            'explanations': display['recommendation_view']['explanations'],
            'trace': display['explanation_trace'],
        }
    if editorial_version is not None:
        replay_data['editorial_version'] = editorial_version
    replay = canonical(replay_data).encode()
    if original_expiry is not None:
        from ..miray_closed_loop_envelope_store_test import _text
        original_expiry = _text(original_expiry)
    op = operation_for_review(ctx,review).operation_ref
    return Submission(ctx.account,ctx.consent,_issue_server_quota_operation_context(op,'routine_review'),
                      doc['portfolio_revision'],doc['portfolio_fingerprint'],encoded,original_expiry,replay,_SERVER_ISSUER)


def _commitment(submission):
    return canonical({'schema':'poppy-kb-submission-v1','portfolio_revision':submission.portfolio_revision,
                      'portfolio_hash':submission.portfolio_hash,'result_digest':digest(json.loads(submission.encoded)),
                      'original_expiry':submission.original_expiry,'replay':json.loads(submission.replay)}).encode()


def _admission(ctx, op):
    ref='sha256:'+digest(['kb-choice-admission-v1',ctx.account,ctx.consent,op.operation_ref])
    binding=_issue_server_loop_record_binding(scope='admission',record_ref=ref,
            kind=load('miray_closed_loop_admission')['purpose'],references=(op.operation_ref,))
    return binding


def _matches(ctx, binding, data):
    written=ctx.written_bytes(binding)
    if written is not None:
        if written!=data:raise ValueError('Original review differs; this operation cannot be reused')
        return True
    rows=ctx._metadata_many([binding.record_ref])
    if not rows:
        return False
    if ctx.read(binding=binding)!=data:
        raise ValueError('Original review differs; this operation cannot be reused')
    return True


def _lock_portfolio(ctx):
    ctx.query('SELECT pg_advisory_xact_lock(hashtextextended(:key,0))', {'key':'portfolio:'+ctx.account})


def _portfolio_snapshot(ctx):
    _lock_portfolio(ctx)
    rows = ctx.query(PORTFOLIO_SNAPSHOT, {'account': ctx.account})
    envelope = _portfolio_rows(rows)
    stamp = [{k: r[k] for k in ('contract_version', 'revision', 'fingerprint')} for r in rows]
    return envelope, stamp


def _portfolio(ctx):
    _lock_portfolio(ctx)
    rows=ctx.query('SELECT contract_version,revision,payload FROM service.app_routine_portfolio WHERE account_ref=:account',
                   {'account':ctx.account})
    return _portfolio_rows(rows)


def _portfolio_rows(rows):
    """Decode only; callers must acquire the original portfolio lock first."""
    if not rows:
        return {'revision':0,'portfolio':{'version':CONTRACT_VERSION,'products':[],'periods':{'am':[],'pm':[]}}}
    if len(rows)!=1 or type(rows[0]['revision']) is not int or rows[0]['revision']<0:
        raise ValueError('Invalid member portfolio revision')
    row=rows[0]
    payload=parse_auth_json(row['payload']) if isinstance(row['payload'],str) else row['payload']
    if row['contract_version']!=payload['version']:
        raise ValueError('Stored portfolio schema differs')
    return {'revision':row['revision'],'portfolio':validate_portfolio(payload)}


def draft(worker, bridge, *, participant, sensitive_consent):
    if type(worker) is not PublicLoopRoutineWorker:
        raise TypeError('Original member worker required')
    def make(domain):
        from zoneinfo import ZoneInfo
        return bridge.from_portfolio(_portfolio(domain.original),date_key=domain.original.now.astimezone(ZoneInfo('Asia/Seoul')).date().isoformat())
    return worker._tx(dict(participant=participant,sensitive_consent=sensitive_consent),make)


def _check_portfolio(ctx, submission):
    portfolio=_portfolio(ctx)
    if (portfolio['revision']!=submission.portfolio_revision or
            digest(portfolio['portfolio'])!=submission.portfolio_hash):
        raise ValueError('The portfolio changed after review')


class _ConcurrentReviewStarted(Exception):
    """A matching operation was committed after this request sealed its draft."""


class _NewReviewAtCapacity(Exception):
    """Rollback tentative changes when the quota ledger declines a new start."""


class _ReviewQuota(PostgresFreemiumQuotaRepository):
    """Preserve the existing allocation limits, lock order and replay policy."""
    def __init__(self, db, guard_parameters, sealed=None):
        super().__init__(db.execute,db.reserve_begin,db.commit,db.rollback)
        self.guard_parameters=guard_parameters
        self.sealed = sealed
        self.start_checked = False

    def _insert_usage(self, transaction_id, account_ref, operation_ref, allocation_ref, feature, now):
        result = super()._insert_usage(transaction_id, account_ref, operation_ref, allocation_ref, feature, now)
        if self.sealed is not None:
            rows = _rows(self.execute("""SELECT service.persist_reserved_review_session(
                :account,CAST(:participant AS uuid),:consent,:op,CAST(:revision AS integer),
                :notice,:terms,:general,:sensitive,:store,:crypto,:key,:binding,
                CAST(:collected AS timestamptz),CAST(:expiry AS timestamptz),:encrypted) AS saved""",
                {**self.guard_parameters, **self.sealed}, transaction_id=transaction_id, formatted=True))
            if rows != [{'saved': True}]:
                raise PermissionError('Review session and reservation must commit together')
            self.sealed = None
        return result

    def _require_member_in_transaction(self, transaction_id, *, account_ref, participant):
        # This existing DB guard already locks the active account/binding/session
        # and checks current terms, general/sensitive/history notices and clock,
        # then pins the original draft and portfolio. Repeating the weaker
        # generic member lock/notices reads adds no authority.
        p=self.guard_parameters
        if account_ref!=p['account'] or participant.participant_id!=p['participant']:
            raise PermissionError('Review owner changed')
        if self.sealed is not None:
            if self.start_checked:
                # Only a successful usage insert consumes the sealed draft.
                # Roll back cancellation/allocation bookkeeping on quota denial.
                raise _NewReviewAtCapacity
            rows = _rows(self.execute("""SELECT service.prepare_new_review_reservation(
                :account,CAST(:participant AS uuid),:consent,:op,CAST(:revision AS integer),
                :store,:notice,:terms,:general,:sensitive) AS prepared""",
                p, transaction_id=transaction_id, formatted=True))
            if rows == [{'prepared': 'existing'}]:
                raise _ConcurrentReviewStarted
            if rows != [{'prepared': 'prepared'}]:
                raise PermissionError('Review admission changed during preparation')
            self.start_checked = True
            return
        rows=_rows(self.execute("""SELECT service.guard_kb_choice_reservation(:account,CAST(:participant AS uuid),
            :consent,:op,CAST(:revision AS integer),:store,:notice,:terms,:general,:sensitive) AS admitted""",
            p,transaction_id=transaction_id,formatted=True))
        if rows!=[{'admitted':True}]:
            raise PermissionError('Original review no longer eligible for reservation')


def reserve_review(worker,participant,op,account,consent,revision,*,sealed=None):
    notices,history_notice=worker._completion_notices()
    parameters=dict(account=account,participant=participant.participant_id,consent=consent,
        op=op.operation_ref,revision=revision,store=worker.domain.records.digest,
        notice=history_notice,terms=notices['service_terms']['version'],
        general=notices['general_personal_information']['version'],sensitive=notices['sensitive_information']['version'])
    quotas=_ReviewQuota(worker.domain.records._database,parameters,sealed)
    from ..app_participant_context import require_server_participant_context
    from ..app_quota_operation import require_server_quota_operation_context
    from ..app_authenticated_freemium import _CLIENT_RESULT_FIELDS
    session=require_server_participant_context(participant)
    workflow=require_server_quota_operation_context(op)
    # Account/consent came from the original encrypted draft transaction, never
    # from HTTP. The stronger guard above revalidates that exact binding in the
    # reservation transaction and again before commit; no preliminary unheld
    # account lookup or separate access-state transactions are needed.
    try:
        result=quotas.reserve(account_ref=account,operation_ref=workflow.operation_ref,
            feature=workflow.feature,now=worker.freemium.clock(),
            resolve_bound_subscription=True,participant=session)
    except _ConcurrentReviewStarted:
        return {'status':'concurrent_start'}
    except _NewReviewAtCapacity:
        return {'status':'limit_reached'}
    return {field:result[field] for field in _CLIENT_RESULT_FIELDS}


def has_review_capacity(worker,ctx,participant):
    db=ctx.store._database
    quotas=PostgresFreemiumQuotaRepository(db.execute,db.quota_projection_begin,db.commit,db.rollback)
    info=quotas.read_status(account_ref=ctx.account,participant=participant,now=worker.freemium.clock())
    feature=next(f for f in info['features'] if f['feature']=='routine_review')
    return feature['remaining']!=0


def finish(worker, *, participant, sensitive_consent, submission, _http_release=False, _sealed_status=None):
    """Called with an existing request-owned public worker and server-held submission."""
    if type(worker) is not PublicLoopRoutineWorker or type(submission) is not Submission:
        raise TypeError('Original worker and prepared submission required')
    worker._gate()
    auth=dict(participant=participant,sensitive_consent=sensitive_consent)
    op=submission.operation
    authority=(submission.account,submission.consent)
    if worker.domain.records.mode!='write':
        raise PermissionError('Member intake required')

    def admit(domain):
        ctx=domain.original
        binding=_admission(ctx,op)
        data=_commitment(submission)
        if _matches(ctx,binding,data):
            return worker._status(domain,op) or 'admitted'
        if worker._status(domain,op) is not None:
            raise ValueError('Missing original KB admission')
        _check_portfolio(ctx,submission)
        # Leave no receipt for a request that already exhausted its allowance.
        if not has_review_capacity(worker,ctx,participant):
            return 'quota_unavailable'
        ctx.append(binding=binding,plaintext=data,existing_expires_at=submission.original_expiry)
        return 'admitted'

    # The round handler already committed the exact admission. Its status
    # only selects a path: settle independently rechecks commitment, original
    # authority and quota in its new transaction before it can write.
    status=(_sealed_status if _sealed_status in ('reserved','completed')
            else worker._tx(auth,admit,authority))
    if status=='quota_unavailable':
        return {'status':'quota_unavailable','result':None}

    if status=='admitted':
        reservation=reserve_review(worker,participant,op,submission.account,submission.consent,submission.portfolio_revision)
        if reservation['status'] in ('limit_reached','in_progress'):
            return {'status':'quota_unavailable','result':None}
        if reservation['status'] not in ('reserved','completed'):
            raise ValueError('This review cannot be settled')

    def settle(domain):
        return settle_in_transaction(worker,domain,submission)

    worker._tx(auth,settle,authority)
    if _http_release:
        # Legacy callers without an in-transaction delivery receipt still use
        # the HTTP handler's fresh delivery transaction before returning bytes.
        return {'status':'completed','result':json.loads(submission.encoded)}
    return read(worker,participant=participant,sensitive_consent=sensitive_consent,operation=op)


def settle_in_transaction(worker,domain,submission):
    """Settle a server-prepared result under the caller's live record lock.

    The immutable admission and quota are checked here. Own write ACKs bind the
    response; fresh transaction release and post-commit authority remain required.
    """
    if type(worker) is not PublicLoopRoutineWorker or type(submission) is not Submission:
        raise TypeError('Original worker and prepared submission required')
    op=submission.operation
    ctx=domain.original
    if not _matches(ctx,_admission(ctx,op),_commitment(submission)):
        raise ValueError('Missing original KB admission')
    status=worker._status(domain,op)
    if status=='completed':
        if member_result.display_bytes(ctx.read(binding=member_result.binding(ctx,op)))!=submission.encoded:
            raise ValueError('Stored result differs from the submitted review')
        return 'completed'
    if status!='reserved':
        raise ValueError('Original reserved review required')
    ctx.append(binding=member_result.binding(ctx,op),plaintext=member_result.stored_bytes(submission.encoded),
               existing_expires_at=submission.original_expiry)
    notices,history_notice=worker._completion_notices()
    rows=ctx.query('''SELECT service.complete_kb_choice_result(:account,CAST(:participant AS uuid),
        :consent,:op,:store,:notice,:terms,:general,:sensitive) AS completed''',
        dict(account=ctx.account,participant=ctx.participant,consent=ctx.consent,op=op.operation_ref,
             store=ctx.store.digest,notice=history_notice,
             terms=notices['service_terms']['version'],general=notices['general_personal_information']['version'],
             sensitive=notices['sensitive_information']['version']))
    # The reviewed function returns true iff exactly one reserved row changed
    # to completed under the operation lock. Reading status again adds no proof.
    if rows!=[{'completed':True}]:
        raise RuntimeError('KB completion not acknowledged')
    if member_result.display_bytes(ctx.written_bytes(member_result.binding(ctx,op)))!=submission.encoded:
        raise RuntimeError('Acknowledged KB result differs')
    from . import member_summary
    member_summary.save(ctx,op,json.loads(submission.encoded),original_expiry=submission.original_expiry)
    return 'completed'


def read(worker, *, participant, sensitive_consent, operation):
    """Resolve uncertain outcomes without allocating, encrypting or calling Qwen."""
    if type(worker) is not PublicLoopRoutineWorker:
        raise TypeError('Original public worker required')
    op=require_server_quota_operation_context(operation)
    if op.feature!='routine_review':
        raise ValueError('Routine operation required')
    return worker._tx(dict(participant=participant,sensitive_consent=sensitive_consent),
                      lambda domain:read_in_transaction(worker,domain,op))


def read_in_transaction(worker,domain,op):
    ctx=domain.original
    receipt=_admission(ctx,op)
    admissions = ctx.read_many([receipt], allow_missing=True)
    if receipt.record_ref not in admissions:
        return {'status':'not_started','result':None}
    admission=json.loads(admissions[receipt.record_ref])
    if admission['schema']!='poppy-kb-submission-v1':
        raise ValueError('Unsupported review admission')
    status=worker._status(domain,op)
    if status=='completed':
        result=member_result.read(ctx,op)
        if admission['result_digest']!=digest(result):
            raise ValueError('Original submitted KB result required')
        return {'status':'completed','result':result}
    if status is None:
        return {'status':'submitted','result':None}
    return {'status':{'reserved':'pending'}.get(status,'terminal'),'result':None}


def replay_submission(ctx,op,bridge,record):
    try:
        return _replay_submission(ctx,op,bridge,record,dialogue)
    except UnavailablePinnedContract:
        raise
    except ValueError as current_error:
        from .historical_auth18_replay import bridges
        for previous in bridges(bridge,record.get('replay',{}).get('input',{})):
            try:return _replay_submission(ctx,op,previous,record,dialogue)
            except ValueError:pass
        # The encrypted admission must still reproduce its exact original
        # digest. A policy upgrade is never permission to rewrite that result.
        from .historical_auth12_replay import historical_bridge, historical_dialogue
        legacy=historical_bridge(bridge)
        if legacy is None:
            raise current_error
        return _replay_submission(ctx,op,legacy,record,historical_dialogue)


def _replay_submission(ctx,op,bridge,record,dialogue):
    if record['schema']!='poppy-kb-submission-v1':
        raise ValueError('Unsupported review admission')
    replay=record['replay']
    doc=replay['input']
    from .member_context import validate_sources
    validate_sources(ctx, doc.get('afa_review', {}).get('memory', {}).get('sources', []))
    if 'afa_review' in doc:
        from .member_afa import assess
        encoded=assess(bridge,doc)['afa_display']
        if 'explanation_overlay' in replay:
            display=json.loads(encoded)
            overlay=replay['explanation_overlay']
            plan=display['recommendation_plan']
            if any(overlay[k]!=plan[k] for k in ('plan_id','plan_revision')):
                raise UnavailablePinnedContract('Original explanation plan required')
            display['recommendation_view']['explanations']=overlay['explanations']
            display['explanation_trace']=overlay['trace']
            encoded=canonical(display).encode()
        if digest(json.loads(encoded))!=record['result_digest']:
            raise ValueError('Original AFA evaluation required for recovery')
        return Submission(ctx.account,ctx.consent,op,record['portfolio_revision'],record['portfolio_hash'],
                          encoded,record['original_expiry'],canonical(replay).encode(),_SERVER_ISSUER)
    raw=bridge.evaluate(doc)
    card=action_review.presentation(doc,raw,replay['editing'])
    if card:
        result=action_review.attach(raw,card)
    else:
        result=dialogue.prepare_result(bridge,doc)
        offered=dialogue.select_packet(result,replay['turn'])['actions']
        selected=replay['selection']['action']
        paths=replay['question_paths']
        if selected=='ask':
            if len(paths)!=1 or not any(a['kind']=='ask' and a['target']==paths[0] for a in offered):
                raise ValueError('Original selected question cannot be replayed')
        elif paths or selected not in ('present','hold'):
            raise ValueError('Invalid historical action')
        result['questions']=[q for q in result['questions'] if q['path'] in paths]
    selected=replay['selection']
    # Historical provenance from the encrypted admission. No new inference.
    result['agent']={'choice':{'action':selected['action']},'mode':selected['mode'],
                     'actual_llm_called':selected['model_called'],'actual_llm_validated':selected['validated'],
                     'model_identity':{'revision':selected['model_revision']}}
    if 'editorial_version' in replay:
        from .member_editorial import snapshot
        encoded=snapshot(result,bridge,replay['editorial_version'])
    else:
        encoded=member_result.snapshot(result)
    if digest(json.loads(encoded))!=record['result_digest']:
        raise ValueError('The original KB/catalog implementation is required for recovery')
    return Submission(ctx.account,ctx.consent,op,record['portfolio_revision'],record['portfolio_hash'],
                      encoded,record['original_expiry'],canonical(replay).encode(),_SERVER_ISSUER)


def resume(worker, bridge, *, participant, sensitive_consent, operation):
    """Explicit recovery of the sealed submission, even after process replacement."""
    if type(worker) is not PublicLoopRoutineWorker or worker.domain.records.mode!='write':
        raise TypeError('Original member intake worker required')
    op=require_server_quota_operation_context(operation)
    if op.feature!='routine_review':
        raise ValueError('Routine operation required')
    auth=dict(participant=participant,sensitive_consent=sensitive_consent)
    def restore(domain):
        ctx=domain.original
        if worker._status(domain,op)=='completed':
            return None
        record=json.loads(ctx.read(binding=_admission(ctx,op)))
        try:
            return replay_submission(ctx,op,bridge,record)
        except UnavailablePinnedContract:
            return {'status':'save_pending','operation_ref':op.operation_ref,
                    'reason':'pinned_runtime_required'}
    recovered=worker._tx(auth,restore)
    if recovered is None:
        return read(worker,**auth,operation=op)
    if isinstance(recovered,dict):
        return recovered
    return finish(worker,**auth,submission=recovered)


def list_completed(worker, *, participant, sensitive_consent, before=None, limit=20):
    """Page only this consent's completed KB records. No model or KMS invocation."""
    if type(worker) is not PublicLoopRoutineWorker:raise ValueError('Original public worker required')
    return worker._tx(dict(participant=participant,sensitive_consent=sensitive_consent),
                      lambda d:list_in_transaction(d,before,limit))


def list_in_transaction(domain,before=None,limit=20):
    from ..app_identity import _ref
    from ..miray_closed_loop_envelope_store_test import _text
    if type(limit) is not int or not 1<=limit<=20:
        raise ValueError('Bounded member history page required')
    params={'limit':limit+1}
    cursor_sql=''
    if before is not None:
        if not isinstance(before,dict) or set(before)!={'collected_at','record_ref'}:
            raise ValueError('Invalid history cursor')
        params.update(before_time=_text(before['collected_at']),before_ref=_ref(before['record_ref'],'record'))
        cursor_sql=' AND (r.first_collected_at,r.record_ref)<(CAST(:before_time AS timestamptz),:before_ref)'
    ctx=domain.original
    rows=ctx.query('''SELECT q.operation_ref,r.record_ref,r.first_collected_at::text AS collected_at
        FROM service.app_quota_usage q JOIN care_sensitive.app_history_record r ON
            r.record_ref=('sha256:' || encode(sha256(convert_to(
              '["poppy-kb-choice-result-v1","' || q.account_ref || '","' || r.consent_ref || '","' ||
              q.operation_ref || '"]','UTF8')),'hex')) AND r.account_ref=q.account_ref
        JOIN care_sensitive.app_loop_envelope_record e USING(record_ref)
        JOIN care_sensitive.app_history_record a ON a.record_ref=('sha256:' || encode(sha256(convert_to(
              '["kb-choice-admission-v1","' || q.account_ref || '","' || r.consent_ref || '","' ||
              q.operation_ref || '"]','UTF8')),'hex')) AND a.account_ref=q.account_ref AND a.consent_ref=r.consent_ref
        JOIN care_sensitive.app_loop_envelope_record ae ON ae.record_ref=a.record_ref
        WHERE a.category='questionnaire' AND ae.scope='admission' AND ae.kind='miray_original_loop_entry_admission'
          AND ae.store_contract_sha256=:store AND ((a.state='ACTIVE' AND a.delete_after IS NULL) OR
               (a.state='PENDING_DELETE' AND a.delete_after>clock_timestamp()))
          AND q.account_ref=:account AND r.consent_ref=:consent AND q.feature='routine_review' AND q.status='completed'
          AND r.category='personalized_result' AND e.scope='routine_result'
          AND e.kind='app_routine_result_delivery' AND e.store_contract_sha256=:store
          AND ((r.state='ACTIVE' AND r.delete_after IS NULL) OR
               (r.state='PENDING_DELETE' AND r.delete_after>clock_timestamp()))
        '''+cursor_sql+' ORDER BY r.first_collected_at DESC,r.record_ref DESC LIMIT :limit',
        dict(params,account=ctx.account,consent=ctx.consent,store=ctx.store.digest))
    items=rows[:limit]
    next_cursor=({k:items[-1][k] for k in ('collected_at','record_ref')} if len(rows)>limit else None)
    return {'records':items,'next_cursor':next_cursor}


def list_summaries_in_transaction(domain, before=None, *, limit=5):
    """Read encrypted summary projections; legacy bodies remain read-compatible."""
    from ..app_quota_operation import _issue_server_quota_operation_context
    from . import member_summary
    page = list_in_transaction(domain,before,limit=limit)
    operations=[_issue_server_quota_operation_context(row['operation_ref'],'routine_review') for row in page['records']]
    projections=member_summary.read_page(domain.original,operations)
    for item in page['records']:
        op = _issue_server_quota_operation_context(item['operation_ref'],'routine_review')
        if op.operation_ref in projections:
            summary=projections[op.operation_ref]
        else:
            # Read-only compatibility: never manufacture or backfill history
            # on a list request. A maintenance migration can project legacy rows.
            summary=member_result.read(domain.original,op).get('review_summary')
        if summary is not None:
            if (type(summary) is not dict or set(summary)!={'concern','routine','result'}
                    or any(type(v) is not str or len(v)>400 for v in summary.values())):
                raise ValueError('Invalid saved history summary')
            item['summary'] = summary
    return page
