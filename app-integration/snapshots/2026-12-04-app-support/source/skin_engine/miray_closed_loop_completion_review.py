"""Disabled local worker seam: quota + result + fixed loop decision atomically.

No reservation dispatcher, HTTP/runtime registration, new DB roles or crypto.
The caller already owns a trusted reserved workflow. Known abstention is
returned without completion; uncertain storage never refunds or reruns it.
"""
from copy import deepcopy
import hashlib
import json

from .app_history import _ref
from .app_participant_context import require_server_participant_context
from .app_quota_operation import require_server_quota_operation_context
from .app_routine_result import PostgresRoutineResultRepository, _issue_server_routine_result_context
from .config_loader import load
from .miray_closed_loop import _json, _time
from .miray_closed_loop_portfolio_review import _read_locked_portfolio
from .miray_closed_loop_postgres import ReviewPostgresClosedLoopStore
from tools.consumer_engine_review import verify_review
from tools.miray_closed_loop_engine_review import _calculate_snapshot_decision, _previous_decision_deferral
from tools.p3_a05_retention import _returned_rows

_ISSUER = object()


class ServerReviewLoopCompletion:
    """Immutable internal calculated evidence; no client dictionary accepted."""
    __slots__ = ('account_ref','operation_ref','decision_ref','_encoded','_result','_manifest','_catalog','_digest')

    def __init__(self, *, account_ref, workflow, decision_ref, snapshot, calculated,
                 manifest, catalog, digest, _issuer=None):
        if _issuer is not _ISSUER:
            raise TypeError('review worker must issue loop completion evidence')
        encoded=_json({'snapshot':snapshot,'decision':calculated['payload']})
        if len(encoded)>load('miray_closed_loop_completion')['max_prepared_bytes']:
            raise ValueError('bounded prepared loop evidence required')
        for name,value in {'account_ref':account_ref,'operation_ref':workflow.operation_ref,
            'decision_ref':decision_ref,'_encoded':encoded,
            '_result':_issue_server_routine_result_context(account_ref=account_ref,operation=workflow,result=calculated['engine_response']),
            '_manifest':_json(manifest),'_catalog':_json(catalog),'_digest':digest}.items():
            object.__setattr__(self,name,value)

    def __setattr__(self,*args):
        raise AttributeError('loop completion evidence is immutable')


class ReviewAtomicLoopRoutineCompletion:
    def __init__(self, loop_store, result_store, *, deployment_context):
        self.config=deepcopy(load('miray_closed_loop_completion'))
        if (type(loop_store) is not ReviewPostgresClosedLoopStore
                or type(result_store) is not PostgresRoutineResultRepository
                or deployment_context != self.config['deployment_context']
                or result_store.history_notice_version != loop_store.notice_version
                or result_store.access.accounts is not loop_store.accounts
                or any(getattr(loop_store,n) != getattr(result_store,n) for n in ('execute','begin','commit','rollback'))):
            raise PermissionError('same executor/transaction/account composition required')
        self.store=loop_store;self.results=result_store
        self._review_only()

    def _review_only(self):
        current=load('miray_closed_loop_completion')
        if (current['enabled'] is not False or current['version'] != self.config['version']
                or current['automatic_recompute'] is not False
                or current['automatic_pending_refund'] is not False
                or current['deferred_completion_enabled'] is not False
                or any(load('miray_closed_loop')['flags'].values())):
            raise PermissionError('atomic loop runtime is not approved')

    def _decision_ref(self, account, workflow):
        return 'sha256:'+hashlib.sha256(_json([self.config['purpose'],self.config['version'],account,workflow.operation_ref])).hexdigest()

    def _require_result_authority(self):
        """Per-call guard shared by atomic completion and retained delivery."""
        self._review_only()
        self.store._require_review_authority()

    def _dispatch_result_guard(self, require_dispatch_authority):
        # Capture the owning worker's check for this call, never install it on
        # the shared repository or replace another caller's review authority.
        def check():
            self._require_result_authority()
            if require_dispatch_authority is not None:
                require_dispatch_authority()
        return check

    def _release(self, participant, sensitive_consent, value, authority,
                 require_dispatch_authority=None):
        # Commit can succeed while the response is delayed. Recheck the exact
        # account, consent and live parent/result records before releasing text.
        session,account=self.results._authorize(participant,sensitive_consent)
        if account != authority[0]:raise PermissionError('member binding changed before delivery')
        self.store._live(authority,None,session.participant_id)
        self._dispatch_result_guard(require_dispatch_authority)()
        return value

    def _snapshot(self, authority, tx, snapshot_ref, previous_decision_ref, operation=None, full_inputs=None):
        snapshot=self.store._read(snapshot_ref,'snapshot',authority,tx,{})
        promoted=None
        if snapshot['payload']['source']==load('miray_closed_loop_terminal_promotion_review')['snapshot_source']:
            from .miray_closed_loop_terminal_promotion_review import read_promoted_snapshot
            if operation is None:raise PermissionError('promoted snapshot requires its admitted server operation')
            promoted=read_promoted_snapshot(self.store,authority,tx,snapshot,operation)
            if full_inputs is not None and _json(full_inputs)!=_json(promoted['full_inputs']):
                raise PermissionError('promoted operation requires its exact retained engine inputs')
            if previous_decision_ref!=promoted['context']['parent_decision_ref']:
                raise PermissionError('promoted snapshot requires its original decision parent')
        elif load('miray_closed_loop')['reentry_snapshot_contract']['parent_field'] in snapshot['payload']:
            if previous_decision_ref is not None:
                raise ValueError('reentry is before a decision; use its linked followup instead')
            rows = _returned_rows(self.store.execute('''SELECT EXISTS (
                SELECT 1 FROM care_sensitive.app_closed_loop_event e
                JOIN care_sensitive.app_history_record r USING(record_ref)
                WHERE r.account_ref=:account_ref AND r.consent_ref=:consent_ref
                  AND e.kind='decision') AS has_decision''',
                {'account_ref': authority[0], 'consent_ref': authority[1]}, transaction_id=tx, formatted=True))
            if len(rows) != 1 or set(rows[0]) != {'has_decision'} or type(rows[0]['has_decision']) is not bool:
                raise RuntimeError('reentry episode metadata unconfirmed')
            if rows[0]['has_decision']:
                raise ValueError('existing decision requires its linked followup, not a new first episode')
        current=_read_locked_portfolio(self.store,authority,tx,snapshot['payload'])
        if (current['portfolio_revision'] != snapshot['payload']['portfolio_revision']
                or current['portfolio'] != snapshot['payload']['portfolio']):
            raise ValueError('current portfolio differs from fixed engine snapshot')
        prior_defer_reason=None
        if previous_decision_ref is not None:
            previous=self.store._episode(authority,tx,previous_decision_ref)
            if (previous['next_state'] is None or (previous['next_state']['ref'] != snapshot_ref
                    and (promoted is None or promoted['input']['context']['previous_snapshot_ref']!=previous['next_state']['ref']))):
                raise ValueError('next decision requires the previous fresh followup')
            prior_defer_reason=_previous_decision_deferral(previous)
        return snapshot,prior_defer_reason

    def prepare(self, *, participant, sensitive_consent, operation, snapshot_ref,
                request, catalog, manifest, expected_manifest_digest, previous_decision_ref=None,
                require_dispatch_authority=None):
        """Calculate once outside DB locks, after a reserved-worker preflight.

        This is a worker helper, not an idempotent client entry or dispatcher.
        Repeated preparation must be prevented by the owning worker lifecycle.
        """
        check=self._dispatch_result_guard(require_dispatch_authority)
        check()
        workflow=require_server_quota_operation_context(operation)
        if workflow.feature!='routine_review':raise ValueError('routine workflow required')
        _ref(snapshot_ref,'snapshot')
        request=deepcopy(request);catalog=deepcopy(catalog);manifest=deepcopy(manifest)
        auth={'participant':participant,'sensitive_consent':sensitive_consent}
        def preflight(authority,tx):
            usage=self.results._operation(tx,workflow,authority[0],writing=False)
            if usage is None or usage['status']!='reserved':
                raise ValueError('reserved workflow required; terminal work must be read')
            return authority[0],self._snapshot(authority,tx,snapshot_ref,previous_decision_ref,workflow,
                {'request':request,'catalog':catalog,'manifest':manifest,'expected_manifest_digest':expected_manifest_digest})
        account,(snapshot,prior_defer_reason)=self.store._transaction(**auth,work=preflight)
        # The read transaction can finish while the trusted review conditions
        # end. Do not start new engine work or issue obsolete worker evidence.
        check()
        decision_ref=self._decision_ref(account,workflow)
        calculated=_calculate_snapshot_decision(snapshot=snapshot,event_ref=decision_ref,request=request,
            catalog=catalog,manifest=manifest,expected_manifest_digest=expected_manifest_digest,
            previous_decision_ref=previous_decision_ref,prior_defer_reason=prior_defer_reason)
        check()
        if calculated['engine_response'] is None:
            # Caller may handle a known terminal abstention using its trusted
            # settlement contract. This helper never guesses worker outcome.
            return {'status':'deferred','reason':calculated['reason'],'prepared':None}
        prepared=ServerReviewLoopCompletion(account_ref=account,workflow=workflow,decision_ref=decision_ref,
            snapshot=snapshot,calculated=calculated,manifest=manifest,catalog=catalog,
            digest=expected_manifest_digest,_issuer=_ISSUER)
        check()
        return {'status':'review_calculated','reason':None,'prepared':prepared}

    def complete(self, *, participant, sensitive_consent, operation, prepared,
                 require_dispatch_authority=None):
        check=self._dispatch_result_guard(require_dispatch_authority)
        check()
        workflow=require_server_quota_operation_context(operation)
        if (type(prepared) is not ServerReviewLoopCompletion
                or prepared.operation_ref != workflow.operation_ref or workflow.feature!='routine_review'):
            raise ValueError('matching immutable worker evidence required')
        data=json.loads(prepared._encoded)
        manifest=json.loads(prepared._manifest);catalog=json.loads(prepared._catalog)
        verify_review(manifest,catalog,expected_digest=prepared._digest)
        session=require_server_participant_context(participant)
        def work(authority,tx):
            check()
            if (authority[0]!=prepared.account_ref
                    or self._decision_ref(authority[0],workflow)!=prepared.decision_ref):
                raise PermissionError('worker result belongs to another member')
            fixed,prior_defer_reason=self._snapshot(authority,tx,data['snapshot']['ref'],data['decision']['previous_decision_ref'],workflow)
            if prior_defer_reason is not None:raise ValueError('previous episode requires decision deferral')
            if fixed!=data['snapshot']:raise ValueError('prepared snapshot or retention changed')
            # Completion is not an upsert. Lost ACKs are recovered by read(),
            # never by repeating calculation/settlement or extending retention.
            usage=self.results._operation(tx,workflow,authority[0])
            if usage is None or usage['status']!='reserved':raise ValueError('terminal workflow must be read')
            deadline=_time(fixed['delete_after']) if fixed['delete_after'] else None
            self.results._complete_in_transaction(tx,session,authority[0],workflow,prepared._result,
                authority[4],delete_after=deadline,require_review_authority=check)
            check()
            receipt=self.store._append(authority,tx,prepared.decision_ref,'decision',data['decision'])
            decision=self.store._read(prepared.decision_ref,'decision',authority,tx,{})
            result=self.results._read_in_transaction(tx,session,authority[0],workflow,authority[1],
                check)
            if decision['payload']!=data['decision'] or _json(result)!=_json(json.loads(prepared._result._encoded)['result']):
                raise ValueError('atomic readback differs from prepared engine evidence')
            self.store.execute('SELECT record_ref FROM care_sensitive.app_history_record WHERE record_ref=:ref FOR SHARE',
                {'ref':self.results._record_ref(authority[0],workflow)},transaction_id=tx)
            authority[5].add(self.results._record_ref(authority[0],workflow))
            # Parent retention can expire while the second cipher runs.
            verify_review(manifest,catalog,expected_digest=prepared._digest)
            check()
            return ({'saved':receipt['saved'],'decision_ref':prepared.decision_ref,'result':result,
                    'evaluation_scope':'synthetic_local_review_only'},authority)
        value,authority=self.store._transaction(participant,sensitive_consent,work)
        return self._release(participant,sensitive_consent,value,authority,require_dispatch_authority)

    def read(self, *, participant, sensitive_consent, operation, require_dispatch_authority=None):
        """Explicit recovery: no engine, reserve, settle, refund or old fallback."""
        check=self._dispatch_result_guard(require_dispatch_authority)
        check();workflow=require_server_quota_operation_context(operation)
        if workflow.feature!='routine_review':raise ValueError('routine workflow required')
        session=require_server_participant_context(participant)
        def work(authority,tx):
            check()
            decision_ref=self._decision_ref(authority[0],workflow)
            decision=self.store._read(decision_ref,'decision',authority,tx,{})
            # Recovery must retain the same original operation qualification.
            snapshot=self.store._read(decision['payload']['snapshot_ref'],'snapshot',authority,tx,{})
            if snapshot['payload']['source']==load('miray_closed_loop_terminal_promotion_review')['snapshot_source']:
                self._snapshot(authority,tx,snapshot['ref'],decision['payload']['previous_decision_ref'],workflow)
            result=self.results._read_in_transaction(tx,session,authority[0],workflow,authority[1],
                check)
            authority[5].add(self.results._record_ref(authority[0],workflow))
            check()
            return ({'saved':True,'decision_ref':decision['ref'],'result':result,
                    'evaluation_scope':'synthetic_local_review_only'},authority)
        value,authority=self.store._transaction(participant,sensitive_consent,work)
        return self._release(participant,sensitive_consent,value,authority,require_dispatch_authority)
