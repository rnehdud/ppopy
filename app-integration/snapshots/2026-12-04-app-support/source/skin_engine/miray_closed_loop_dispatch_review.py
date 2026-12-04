"""Single synchronous local review dispatch, using the existing quota ledger.

Only the creator of a durable reservation can calculate. Existing reservations
remain pending even after a process restart; there is no takeover or retry
timer. A known returned abstention settles as failed (no completed unit), but
an exception or uncertain reservation/storage acknowledgement never does.
No HTTP factory, provider, persistent queue, operational permissions or deploy.
"""
from copy import deepcopy
from datetime import datetime, timezone

from .app_authenticated_freemium import AuthenticatedFreemiumService
from .app_freemium_postgres import PostgresFreemiumQuotaRepository
from .app_history import _ref
from .app_quota_operation import require_server_quota_operation_context
from .app_quota_worker_outcome import _issue_server_quota_outcome_context
from .config_loader import load
from .consumer_api import _validate_care_request
from .miray_closed_loop import _json
from .miray_closed_loop_completion_review import ReviewAtomicLoopRoutineCompletion
from .miray_closed_loop_instances_review import ReviewInitialLoopSnapshotService
from tools.consumer_engine_review import verify_review
from tools.p3_a05_retention import _returned_rows


class ReviewSingleDispatchLoopRoutine:
    """Trusted worker entry; an operation capability is never a client token."""

    def __init__(self, completion, freemium, *, deployment_context,
                 clock=lambda: datetime.now(timezone.utc)):
        self.config = deepcopy(load('miray_closed_loop_dispatch'))
        self.completion = completion
        self.freemium = freemium
        self.clock = clock
        if deployment_context != self.config['deployment_context']:
            raise PermissionError('synthetic local dispatch only')
        self._review_only()

    def _review_only(self):
        current = load('miray_closed_loop_dispatch')
        if (current != self.config or current['enabled'] is not False
                or current['deployment_context'] != 'synthetic_test'
                or current['automatic_recompute'] is not False
                or current['automatic_pending_refund'] is not False
                or current['persistent_queue_enabled'] is not False
                or current['known_defer_quota_outcome'] != 'failed'):
            raise PermissionError('local dispatch runtime is not approved')
        if (type(self.completion) is not ReviewAtomicLoopRoutineCompletion
                or type(self.freemium) is not AuthenticatedFreemiumService
                or type(self.freemium.quotas) is not PostgresFreemiumQuotaRepository
                or self.freemium.accounts is not self.completion.store.accounts
                or any(getattr(self.freemium.quotas, n) != getattr(self.completion.store, n)
                       for n in ('execute', 'begin', 'commit', 'rollback'))):
            raise PermissionError('same server account/executor composition required')
        # Revalidate dependencies, including a composition changed after init.
        ReviewAtomicLoopRoutineCompletion(self.completion.store, self.completion.results,
                                         deployment_context='synthetic_test')

    def _require_dispatch_authority(self):
        """Keep this worker's captured review and exact notice current."""
        self._review_only()
        self.completion._require_result_authority()

    def _authorized(self, auth, work, binding=None):
        self._review_only()
        def guarded(authority, tx):
            if binding is not None and authority[:2] != binding:
                raise PermissionError('worker account or history consent changed')
            value = work(authority, tx)
            self._review_only()
            return value
        return self.completion.store._transaction(**auth, work=guarded)

    def _status(self, auth, workflow, binding):
        def read(authority, tx):
            rows = _returned_rows(self.completion.store.execute('''SELECT account_ref,feature,status,
                created_at,settled_at FROM service.app_quota_usage
                WHERE operation_ref=:operation_ref''', {'operation_ref': workflow.operation_ref},
                transaction_id=tx, formatted=True))
            if not rows:
                return None
            fields = {'account_ref', 'feature', 'status', 'created_at', 'settled_at'}
            if len(rows) != 1 or set(rows[0]) != fields:
                raise RuntimeError('operation metadata integrity failure')
            row = rows[0]
            if row['account_ref'] != authority[0] or row['feature'] != workflow.feature:
                raise PermissionError('operation belongs to another account or workflow')
            quota = self.freemium.quotas
            now = quota._settlement_clock(tx)
            created = quota._settlement_time(row['created_at'])
            status = row['status']
            if created > now or status not in {'reserved', 'completed', 'failed', 'cancelled', 'cached'}:
                raise RuntimeError('operation chronology or status invalid')
            if status == 'reserved':
                if row['settled_at'] is not None:
                    raise RuntimeError('reserved operation has terminal time')
            elif not created <= quota._settlement_time(row['settled_at']) <= now:
                raise RuntimeError('terminal operation chronology invalid')
            return status
        return self._authorized(auth, read, binding)

    @staticmethod
    def _response(status, quota_status, *, result=None, reason=None):
        return {'status': status, 'quota_status': quota_status, 'result': result,
                'reason': reason, 'evaluation_scope': 'synthetic_local_review_only'}

    def _recover(self, auth, workflow, binding):
        status = self._status(auth, workflow, binding)
        if status is None:
            return self._response('not_started', None)
        if status == 'completed':
            value = self.completion.read(**auth, operation=workflow,
                require_dispatch_authority=self._require_dispatch_authority)
            self._review_only()
            return self._response('completed', status, result=value)
        # A failed outcome alone cannot recover a sensitive abstention reason.
        # Never invent it, reissue a result, or infer cancellation of pending work.
        return self._response('pending' if status == 'reserved' else 'terminal_without_result', status)

    def read(self, *, participant, sensitive_consent, operation):
        """Explicit recovery; never allocate, calculate or settle an operation."""
        workflow = require_server_quota_operation_context(operation)
        if workflow.feature != 'routine_review':
            raise ValueError('routine review operation required')
        auth = {'participant': participant, 'sensitive_consent': sensitive_consent}
        binding = self._authorized(auth, lambda authority, tx: authority[:2])
        return self._recover(auth, workflow, binding)

    def run(self, *, participant, sensitive_consent, operation, snapshot_ref,
            request, catalog, manifest, expected_manifest_digest, previous_decision_ref=None):
        workflow = require_server_quota_operation_context(operation)
        if workflow.feature != 'routine_review':
            raise ValueError('routine review operation required')
        if not isinstance(request, dict) or request.get('deployment_context') != 'synthetic_test':
            raise PermissionError('synthetic full intake required')
        # Capture input before any authorization/reservation hook can mutate it.
        request, catalog, manifest = deepcopy((request, catalog, manifest))
        if len(_json([request, catalog, manifest])) > self.config['max_input_bytes']:
            raise ValueError('bounded local worker input required')
        auth = {'participant': participant, 'sensitive_consent': sensitive_consent}
        binding = self._authorized(auth, lambda authority, tx: authority[:2])
        if self._status(auth, workflow, binding) is not None:
            return self._recover(auth, workflow, binding)
        _ref(snapshot_ref, 'snapshot')
        if previous_decision_ref is not None:
            _ref(previous_decision_ref, 'previous decision')
        _validate_care_request(request)
        verify_review(manifest, catalog, expected_digest=expected_manifest_digest)
        self._authorized(auth, lambda authority, tx: self.completion._snapshot(
            authority, tx, snapshot_ref, previous_decision_ref,workflow,
            {'request':request,'catalog':catalog,'manifest':manifest,'expected_manifest_digest':expected_manifest_digest}), binding)
        # This durable, operation-scoped receipt is the only dispatch claim.
        # A lost commit ACK raises before compute; a replay stays pending.
        self._require_dispatch_authority()
        receipt = self.freemium.reserve_for_participant(participant=participant, operation=workflow)
        if receipt['dispatch'] is not True:
            recovery = self._recover(auth, workflow, binding)
            if recovery['status'] == 'not_started':
                return self._response('not_dispatched', receipt['status'], reason=receipt['reason'])
            return recovery
        if receipt['status'] != 'reserved' or self._status(auth, workflow, binding) != 'reserved':
            raise RuntimeError('new durable reservation required for dispatch')
        prepared = self.completion.prepare(**auth, operation=workflow, snapshot_ref=snapshot_ref,
            request=request, catalog=catalog, manifest=manifest,
            expected_manifest_digest=expected_manifest_digest, previous_decision_ref=previous_decision_ref,
            require_dispatch_authority=self._require_dispatch_authority)
        if prepared['status'] == 'deferred':
            if (prepared['prepared'] is not None
                    or prepared['reason'] not in self.config['known_defer_reasons']):
                raise RuntimeError('unrecognized terminal abstention; keep reservation')
            # The in-process helper returned, and neither result nor decision
            # completion was attempted. The reason remains transient, never in
            # quota metadata. Ending phone authority does not strand stopped work.
            now = self.clock()
            if not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset() is None:
                raise ValueError('trusted aware worker clock required')
            assertion = _issue_server_quota_outcome_context({
                'contract_version': load('app_quota_worker_outcome')['version'],
                'source': 'workflow_worker', 'operation_ref': workflow.operation_ref,
                'outcome': self.config['known_defer_quota_outcome'], 'server_verified': True,
                'observed_at': now.astimezone(timezone.utc).isoformat().replace('+00:00', 'Z')})
            self._review_only()
            self.freemium.quotas.settle(assertion=assertion)
            if self._status(auth, workflow, binding) != 'failed':
                raise RuntimeError('terminal abstention was not confirmed')
            # The transient reason also came from sensitive retained parents.
            # Recheck them before delivery, even though settlement can complete
            # after expiry/withdrawal without releasing that reason.
            self._authorized(auth, lambda authority, tx: self.completion._snapshot(
                authority, tx, snapshot_ref, previous_decision_ref,workflow), binding)
            return self._response('deferred', 'failed', reason=prepared['reason'])
        if prepared['status'] != 'review_calculated':
            raise RuntimeError('unrecognized preparation; keep reservation')
        self._review_only()
        self.completion.complete(**auth, operation=workflow, prepared=prepared['prepared'],
            require_dispatch_authority=self._require_dispatch_authority)
        if self._status(auth, workflow, binding) != 'completed':
            raise RuntimeError('atomic completion was not confirmed')
        # The final read rechecks the live result and every retained parent,
        # rather than releasing a value held across the quota metadata lookup.
        value = self.completion.read(**auth, operation=workflow,
            require_dispatch_authority=self._require_dispatch_authority)
        self._review_only()
        return self._response('completed', 'completed', result=value)


class ReviewInitialLoopRoutineEntry:
    """Local first-entry composition; explicit observation is supplied by caller.

    Registration is not actual use. This does not collect a real user's answer,
    enable UI/HTTP routing, or synthesize missing full-engine intake.
    """
    def __init__(self, dispatcher):
        if type(dispatcher) is not ReviewSingleDispatchLoopRoutine:
            raise PermissionError('review dispatcher required')
        self.dispatcher = dispatcher

    def run(self, *, registration, participant, sensitive_consent, operation,
            request, catalog, manifest, expected_manifest_digest):
        workflow = require_server_quota_operation_context(operation)
        if workflow.feature != 'routine_review':
            raise ValueError('routine review operation required')
        registration, request, catalog, manifest = deepcopy((registration, request, catalog, manifest))
        if not isinstance(request, dict) or request.get('deployment_context') != 'synthetic_test':
            raise PermissionError('synthetic full intake required')
        dispatcher = self.dispatcher
        dispatcher._review_only()
        auth = {'participant': participant, 'sensitive_consent': sensitive_consent}
        binding = dispatcher._authorized(auth, lambda authority, tx: authority[:2])
        if dispatcher._status(auth, workflow, binding) is not None:
            return dispatcher._recover(auth, workflow, binding)
        # Invalid full input must not create a first snapshot or quota usage.
        _validate_care_request(request)
        if len(_json([registration, request, catalog, manifest])) > dispatcher.config['max_input_bytes']:
            raise ValueError('bounded local worker input required')
        verify_review(manifest, catalog, expected_digest=expected_manifest_digest)
        issuer = ReviewInitialLoopSnapshotService(dispatcher.completion.store, deployment_context='synthetic_test')
        snapshot = issuer.register(registration, **auth)
        dispatcher._authorized(auth, lambda authority, tx: None, binding)
        return dispatcher.run(**auth, operation=workflow, snapshot_ref=snapshot['ref'],
            request=request, catalog=catalog, manifest=manifest,
            expected_manifest_digest=expected_manifest_digest)
