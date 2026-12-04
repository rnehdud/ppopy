"""Explicit fresh answers before any first decision, synthetic local only.

Append a linked snapshot, never edit the initial answer or mint bottle IDs.
The same trusted operation owns its immutable new snapshot. No client operation
issuer, HTTP binding, plaintext state cache, automatic retry or live deployment.
"""
from copy import deepcopy
import hashlib
import json

from .app_history import _ref
from .app_quota_operation import require_server_quota_operation_context
from .config_loader import load
from .consumer_api import _validate_care_request
from .miray_closed_loop import _exact, _json, _time
from .miray_closed_loop_dispatch_review import ReviewSingleDispatchLoopRoutine
from .miray_closed_loop_portfolio_review import _read_locked_portfolio
from .miray_skin_state import validate_skin_state
from tools.consumer_engine_review import verify_review
from tools.p3_a05_retention import _returned_rows


class ReviewFreshLoopRoutineEntry:
    def __init__(self, dispatcher, *, deployment_context):
        self.config = deepcopy(load('miray_closed_loop_reentry'))
        if (type(dispatcher) is not ReviewSingleDispatchLoopRoutine
                or deployment_context != self.config['deployment_context']):
            raise PermissionError('synthetic reentry dispatcher required')
        self.dispatcher = dispatcher
        self._review_only()

    def _review_only(self):
        self.dispatcher._review_only()
        current = load('miray_closed_loop_reentry')
        loop = load('miray_closed_loop')
        if (current != self.config or current['enabled'] is not False
                or current['deployment_context'] != 'synthetic_test'
                or current['automatic_retry'] is not False
                or current['registration_confirms_actual_use'] is not False
                or current['permitted_terminal_statuses'] != ['failed', 'cancelled', 'cached']
                or current['snapshot_parent_contract'] != loop['reentry_snapshot_contract']
                or self.dispatcher.completion.store.config != loop):
            raise PermissionError('fresh reentry activation is not approved')

    def _snapshot_ref(self, authority, workflow):
        return 'sha256:' + hashlib.sha256(_json([
            self.config['purpose'], self.config['version'], *authority[:2], workflow.operation_ref])).hexdigest()

    def register(self, reentry, *, participant, sensitive_consent, operation):
        """Snapshot write only; no quota reservation, settlement or calculation."""
        self._review_only()
        workflow = require_server_quota_operation_context(operation)
        if workflow.feature != 'routine_review':
            raise ValueError('routine operation required')
        reentry = deepcopy(_exact(reentry, {
            'version', 'observation', 'previous_snapshot_ref', 'expected_portfolio_revision'}))
        if len(_json(reentry)) > self.config['max_request_bytes'] or reentry['version'] != self.config['version']:
            raise ValueError('bounded reviewed fresh-state request required')
        _ref(reentry['previous_snapshot_ref'], 'previous snapshot')
        validate_skin_state(reentry['observation'])
        if (reentry['observation']['kind'] != 'checkin'
                or any(reentry['observation'][k] == 'not_asked' for k in ('concern_presence', 'discomfort_presence'))
                or type(reentry['expected_portfolio_revision']) is not int
                or reentry['expected_portfolio_revision'] < 0):
            raise ValueError('both explicit core answers and a current revision required')
        store = self.dispatcher.completion.store

        def work(authority, tx):
            self._review_only()
            root_ref = 'sha256:' + hashlib.sha256(_json([
                load('miray_closed_loop_instances')['version'], 'first-registration', *authority[:2]])).hexdigest()
            cache = {}
            root = store._read(root_ref, 'snapshot', authority, tx, cache)
            previous = store._read(reentry['previous_snapshot_ref'], 'snapshot', authority, tx, cache)
            cursor = previous
            field = self.config['snapshot_parent_contract']['parent_field']
            while cursor['ref'] != root_ref:
                parent_ref = cursor['payload'].get(field)
                if parent_ref is None:
                    raise ValueError('reentry must descend from the first registration')
                cursor = store._read(parent_ref, 'snapshot', authority, tx, cache)
            if root['payload']['source'] != load('miray_closed_loop_instances')['snapshot_source']:
                raise ValueError('reviewed first registration required')
            event_ref = self._snapshot_ref(authority, workflow)
            payload = {k: deepcopy(previous['payload'][k]) for k in
                       self.config['snapshot_parent_contract']['preserved_fields']}
            payload.update(observation=reentry['observation'], source=self.config['snapshot_source'],
                           previous_snapshot_ref=previous['ref'])
            if payload['portfolio_revision'] != reentry['expected_portfolio_revision']:
                raise ValueError('registration revision changed; reentry cannot infer product use')
            rows = _returned_rows(store.execute('''SELECT record_ref FROM care_sensitive.app_history_record
                WHERE record_ref=:event_ref''', {'event_ref': event_ref}, transaction_id=tx, formatted=True))
            if rows:
                if len(rows) != 1 or rows[0] != {'record_ref': event_ref}:
                    raise RuntimeError('fresh-state identity metadata unconfirmed')
                saved = store._read(event_ref, 'snapshot', authority, tx, {})
                if saved['payload'] != payload:
                    raise ValueError('operation cannot overwrite its earlier fresh answer')
                return saved
            # Do not use reentry to reset an established episode or bypass a
            # pending reservation. A failed row does not recover a DEFER reason.
            store.execute('SELECT pg_advisory_xact_lock(hashtextextended(:lock_key,0))',
                {'lock_key': 'quota:' + authority[0] + ':routine_review'}, transaction_id=tx)
            metadata = _returned_rows(store.execute('''SELECT
                EXISTS (SELECT 1 FROM care_sensitive.app_closed_loop_event e
                    JOIN care_sensitive.app_history_record r USING(record_ref)
                    WHERE r.account_ref=:account_ref AND r.consent_ref=:consent_ref
                      AND e.kind='decision') AS has_decision,
                EXISTS (SELECT 1 FROM service.app_quota_usage
                    WHERE account_ref=:account_ref AND feature='routine_review'
                      AND status NOT IN (SELECT jsonb_array_elements_text(
                          CAST(:terminal_statuses AS jsonb)))) AS blocked_work''',
                {'account_ref': authority[0], 'consent_ref': authority[1],
                 'terminal_statuses': json.dumps(self.config['permitted_terminal_statuses'])},
                transaction_id=tx, formatted=True))
            if (len(metadata) != 1 or set(metadata[0]) != {'has_decision', 'blocked_work'}
                    or any(type(v) is not bool for v in metadata[0].values())):
                raise RuntimeError('predecision work metadata unconfirmed')
            if any(metadata[0].values()):
                raise ValueError('existing or unresolved work requires explicit recovery or linked followup')
            current = _read_locked_portfolio(store, authority, tx, previous['payload'])
            if any(current[k] != payload[k] for k in ('portfolio_revision', 'portfolio')):
                raise ValueError('portfolio changed; reentry cannot infer a new bottle or actual use')
            observed = _time(reentry['observation']['observed_at'])
            if not authority[3] <= observed <= authority[4]:
                raise ValueError('fresh explicit observation within current consent required')
            store._append(authority, tx, event_ref, 'snapshot', payload)
            saved = store._read(event_ref, 'snapshot', authority, tx, {})
            if saved['payload'] != payload:
                raise RuntimeError('fresh-state readback differs')
            self._review_only()
            return saved

        auth = {'participant': participant, 'sensitive_consent': sensitive_consent}
        saved = self.dispatcher._authorized(auth, work)
        # Record was committed; reacquire exactly its account/consent/parents
        # rather than deliver a value held across withdrawal or natural expiry.
        binding = self.dispatcher._authorized(auth, lambda a, tx: a[:2])
        def deliver(authority, tx):
            self._review_only()
            value = store._read(saved['ref'], 'snapshot', authority, tx, {})
            self._review_only()
            return value
        return self.dispatcher._authorized(auth, deliver, binding)

    def run(self, *, reentry, participant, sensitive_consent, operation,
            request, catalog, manifest, expected_manifest_digest):
        """Explicit new operation only; replay never writes today's answers."""
        self._review_only()
        workflow = require_server_quota_operation_context(operation)
        if workflow.feature != 'routine_review':
            raise ValueError('routine operation required')
        reentry, request, catalog, manifest = deepcopy((reentry, request, catalog, manifest))
        if not isinstance(request, dict) or request.get('deployment_context') != 'synthetic_test':
            raise PermissionError('synthetic full intake required')
        auth = {'participant': participant, 'sensitive_consent': sensitive_consent}
        binding = self.dispatcher._authorized(auth, lambda a, tx: a[:2])
        if self.dispatcher._status(auth, workflow, binding) is not None:
            value = self.dispatcher._recover(auth, workflow, binding)
            self._review_only()
            return value
        _validate_care_request(request)
        if len(_json([reentry, request, catalog, manifest])) > self.dispatcher.config['max_input_bytes']:
            raise ValueError('bounded full worker input required')
        verify_review(manifest, catalog, expected_digest=expected_manifest_digest)
        saved = self.register(reentry, **auth, operation=workflow)
        self.dispatcher._authorized(auth, lambda a, tx: None, binding)
        value = self.dispatcher.run(**auth, operation=workflow, snapshot_ref=saved['ref'],
            request=request, catalog=catalog, manifest=manifest, expected_manifest_digest=expected_manifest_digest)
        self._review_only()
        return value
