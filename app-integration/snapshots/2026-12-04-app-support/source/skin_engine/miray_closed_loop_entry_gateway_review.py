"""Prepared synthetic server port for the reviewed entry UI. No HTTP factory.

The server derives one operation per initial account/consent or fresh parent;
client entry_ref is correlation only. Full intake is separately prepared and
frozen before async hooks. No persistence of admission/full intake is added.
A saved snapshot without a quota receipt therefore blocks new input: this port
cannot safely reconstruct an interrupted admission from a new questionnaire.
"""
from copy import deepcopy
from dataclasses import dataclass
from datetime import timezone
import hashlib
import json

from .app_history import _ref
from .app_participant_context import require_server_participant_context
from .app_quota_operation import _issue_server_quota_operation_context
from .app_routine_portfolio import CONTRACT_VERSION
from .config_loader import load
from .consumer_api import _validate_care_request
from .miray_closed_loop import _exact, _json, _time
from .miray_closed_loop_dispatch_review import ReviewSingleDispatchLoopRoutine, ReviewInitialLoopRoutineEntry
from .miray_closed_loop_portfolio_review import _read_locked_portfolio
from .miray_closed_loop_reentry_review import ReviewFreshLoopRoutineEntry
from .miray_skin_state import validate_skin_state
from tools.consumer_engine_review import verify_review
from tools.p3_a05_retention import _returned_rows


@dataclass(frozen=True)
class _PreparedSelection:
    binding: tuple
    operation: object
    context: bytes
    inputs: bytes
    manifest_digest: str


class ReviewPreparedLoopEntryGateway:
    def __init__(self, dispatcher, *, participant, sensitive_consent, mode,
                 previous_snapshot_ref, expected_portfolio_revision,
                 request, catalog, manifest, expected_manifest_digest,
                 deployment_context):
        self.config = deepcopy(load('miray_closed_loop_entry_gateway'))
        self.ui = deepcopy(load('miray_closed_loop_entry_ui'))
        if (type(dispatcher) is not ReviewSingleDispatchLoopRoutine
                or deployment_context != 'synthetic_test'):
            raise PermissionError('exact synthetic reviewed dispatcher required')
        self.dispatcher = dispatcher
        self.auth = {'participant': participant, 'sensitive_consent': sensitive_consent}
        self._review_only()
        # No mutation hook can change these untrusted full inputs after capture.
        encoded = _json(deepcopy([request, catalog, manifest]))
        if len(encoded) > dispatcher.config['max_input_bytes']:
            raise ValueError('bounded prepared worker inputs required')
        request, catalog, manifest = json.loads(encoded)
        _validate_care_request(request)
        if request['deployment_context'] != 'synthetic_test':
            raise PermissionError('synthetic full intake required')
        verify_review(manifest, catalog, expected_digest=expected_manifest_digest)
        if (type(expected_portfolio_revision) is not int
                or not 0 <= expected_portfolio_revision <= 9007199254740991):
            raise ValueError('safe server portfolio revision required')
        if mode == 'initial':
            if previous_snapshot_ref is not None:
                raise ValueError('initial entry has no parent')
        elif mode == 'fresh':
            _ref(previous_snapshot_ref, 'previous snapshot')
        else:
            raise ValueError('reviewed entry mode required')
        binding = dispatcher._authorized(self.auth, lambda a, tx: a[:2])
        # No client ref or revision can allocate another workflow for the same
        # parent. Internal capability is issued only after server authorization.
        operation_ref = self._hash([self.config['purpose'], self.config['version'],
                                   *binding, mode, previous_snapshot_ref])
        operation = _issue_server_quota_operation_context(operation_ref, 'routine_review')
        context = {'entry_ref': self._hash([self.ui['version'], *binding, operation_ref,
                    mode, previous_snapshot_ref, expected_portfolio_revision]),
                   'mode': mode, 'previous_snapshot_ref': previous_snapshot_ref,
                   'portfolio_revision': expected_portfolio_revision}
        self.selection = _PreparedSelection(binding, operation, _json(context), encoded, expected_manifest_digest)
        self._guard(lambda a, tx: None)

    @staticmethod
    def _hash(value):
        return 'sha256:' + hashlib.sha256(_json(value)).hexdigest()

    def _review_only(self):
        self.dispatcher._review_only()
        current = load('miray_closed_loop_entry_gateway')
        ui = load('miray_closed_loop_entry_ui')
        if (current != self.config or ui != self.ui
                or current['enabled'] is not False
                or current['deployment_context'] != 'synthetic_test'
                or any(current[k] is not False for k in ('durable_admission_enabled', 'automatic_retry', 'automatic_poll'))
                or ui['enabled'] is not False or ui['automatic_retry'] is not False or ui['automatic_poll'] is not False
                or any(load('miray_closed_loop')['flags'].values())
                or self.dispatcher.completion.store.config != load('miray_closed_loop')):
            raise PermissionError('entry gateway activation is not approved')

    def _guard(self, work):
        self._review_only()
        def guarded(a, tx):
            value = work(a, tx)
            self._review_only()
            return value
        return self.dispatcher._authorized(self.auth, guarded, self.selection.binding)

    def _require_result_projection_authority(self):
        self._review_only()
        self.dispatcher.completion._require_result_authority()

    def _context(self):
        return json.loads(self.selection.context)

    def _root_ref(self):
        return self._hash([load('miray_closed_loop_instances')['version'],
                           'first-registration', *self.selection.binding])

    def _snapshot_ref(self):
        if self._context()['mode'] == 'initial':
            return self._root_ref()
        return ReviewFreshLoopRoutineEntry(self.dispatcher, deployment_context='synthetic_test')._snapshot_ref(
            self.selection.binding, self.selection.operation)

    def _view(self, status, *, reason=None, decision_ref=None, result=None):
        value = {'version': self.ui['version'], 'context': self._context(), 'status': status,
                 'decision_ref': decision_ref, 'result': result, 'reason': reason,
                 'evaluation_scope': self.ui['evaluation_scope']}
        if len(_json(value)) > self.ui['max_response_bytes']:
            raise ValueError('bounded entry delivery required')
        if status not in self.ui['statuses'] or (status == 'blocked' and reason not in self.ui['blocked_reasons']):
            raise ValueError('reviewed UI status required')
        return value

    def _admission(self):
        """Read only. Does not create snapshots, operations, reservations or IDs."""
        return self._guard(self._admission_work)

    def _admission_work(self, a, tx):
        store = self.dispatcher.completion.store
        context = self._context()
        bound = store.config['max_episode_events']
        rows = _returned_rows(store.execute('''SELECT e.record_ref,e.kind
            FROM care_sensitive.app_closed_loop_event e
            JOIN care_sensitive.app_history_record r USING(record_ref)
            WHERE r.account_ref=:account_ref AND r.consent_ref=:consent_ref
            ORDER BY e.record_ref LIMIT :limit''',
            {'account_ref': a[0], 'consent_ref': a[1], 'limit': bound + 1}, transaction_id=tx, formatted=True))
        if (len(rows) > bound or any(set(r) != {'record_ref', 'kind'} for r in rows)):
            raise RuntimeError('bounded episode metadata required')
        if any(r['kind'] == 'decision' for r in rows):
            return 'existing_episode'
        if any(r['record_ref'] == self._snapshot_ref() for r in rows):
            return 'saved_input_requires_recovery'
        baseline = {'portfolio_revision': 0, 'portfolio': {
            'version': CONTRACT_VERSION, 'products': [], 'periods': {'am': [], 'pm': []}}}
        if context['mode'] == 'initial':
            if rows:
                return 'saved_input_requires_recovery'
        else:
            cache = {}
            root = store._read(self._root_ref(), 'snapshot', a, tx, cache)
            previous = store._read(context['previous_snapshot_ref'], 'snapshot', a, tx, cache)
            cursor = previous
            field = load('miray_closed_loop_reentry')['snapshot_parent_contract']['parent_field']
            while cursor['ref'] != root['ref']:
                parent = cursor['payload'].get(field)
                if parent is None:
                    raise ValueError('fresh parent must descend from registration')
                cursor = store._read(parent, 'snapshot', a, tx, cache)
            for r in rows:
                if r['kind'] != 'snapshot':
                    return 'existing_episode'
                value = store._read(r['record_ref'], 'snapshot', a, tx, cache)
                if value['payload'].get(field) == previous['ref']:
                    return 'saved_input_requires_recovery'
            baseline = previous['payload']
        blocked = _returned_rows(store.execute('''SELECT EXISTS (
            SELECT 1 FROM service.app_quota_usage WHERE account_ref=:account_ref
            AND feature='routine_review' AND status NOT IN ('failed','cancelled','cached')) AS blocked''',
            {'account_ref': a[0]}, transaction_id=tx, formatted=True))
        if len(blocked) != 1 or set(blocked[0]) != {'blocked'} or type(blocked[0]['blocked']) is not bool:
            raise RuntimeError('work metadata unconfirmed')
        if blocked[0]['blocked']:
            return 'saved_input_requires_recovery'
        current = _read_locked_portfolio(store, a, tx, baseline)
        if (current['portfolio_revision'] != context['portfolio_revision']
                or (context['mode'] == 'fresh' and any(current[k] != baseline[k] for k in current))):
            return 'portfolio_changed'
        request, _, _ = json.loads(self.selection.inputs)
        if request['confirmed_current_product_ids'] != [p['id'] for p in current['portfolio']['products']]:
            return 'full_intake_required'
        return None

    def _completed(self):
        """Project exact retained operation in one TX, then recheck delivery."""
        completion = self.dispatcher.completion
        store = completion.store
        workflow = self.selection.operation
        session = require_server_participant_context(self.auth['participant'])
        def work(a, tx):
            decision_ref = completion._decision_ref(a[0], workflow)
            cache = {}
            decision = store._read(decision_ref, 'decision', a, tx, cache)
            snapshot = store._read(decision['payload']['snapshot_ref'], 'snapshot', a, tx, cache)
            c = self._context()
            if (snapshot['ref'] != self._snapshot_ref()
                    or snapshot['payload']['portfolio_revision'] != c['portfolio_revision']
                    or snapshot['payload'].get('previous_snapshot_ref') != c['previous_snapshot_ref']):
                raise PermissionError('completed entry context differs')
            result = completion.results._read_in_transaction(tx, session, a[0], workflow, a[1],
                self._require_result_projection_authority)
            a[5].add(completion.results._record_ref(a[0], workflow))
            rows = _returned_rows(store.execute('''SELECT account_ref,feature,status,created_at,settled_at,
                clock_timestamp() AS observed_at FROM service.app_quota_usage WHERE operation_ref=:operation_ref''',
                {'operation_ref': workflow.operation_ref}, transaction_id=tx, formatted=True))
            if len(rows) != 1 or set(rows[0]) != {'account_ref','feature','status','created_at','settled_at','observed_at'}:
                raise RuntimeError('exact completed operation time required')
            row = rows[0]
            parse = self.dispatcher.freemium.quotas._settlement_time
            if (row['account_ref'] != a[0] or row['feature'] != workflow.feature or row['status'] != 'completed'
                    or not parse(row['created_at']) <= parse(row['settled_at']) <= parse(row['observed_at'])):
                raise RuntimeError('completed operation chronology differs')
            delivery = {'state': 'available', 'completed_at': parse(row['settled_at']).astimezone(timezone.utc).isoformat().replace('+00:00','Z'), 'result': result}
            return self._view('completed', decision_ref=decision_ref, result=delivery), a
        value, authority = self._guard(work)
        self._guard(lambda a, tx: None)
        completion._release(**self.auth, value=value, authority=authority)
        self._review_only()
        return value

    def _project(self, response):
        status = response['status']
        if status == 'completed':
            return self._completed()
        if status == 'not_started':
            reason = self._admission()
            value = self._view('blocked', reason=reason) if reason else self._view('ready')
        elif status == 'not_dispatched':
            value = self._view('blocked', reason='quota_unavailable')
        elif status == 'deferred':
            if response['reason'] not in self.dispatcher.config['known_defer_reasons']:
                raise RuntimeError('unknown transient deferral')
            value = self._view('deferred', reason=response['reason'])
        elif status in ('pending', 'terminal_without_result'):
            value = self._view(status)
        else:
            raise RuntimeError('unreviewed dispatcher status')
        def delivery(a, tx):
            if status == 'deferred':
                self.dispatcher.completion.store._read(self._snapshot_ref(), 'snapshot', a, tx, {})
            return a
        authority = self._guard(delivery)
        self.dispatcher.completion._release(**self.auth, value=value, authority=authority)
        self._review_only()
        return value

    def read(self):
        self._guard(lambda a, tx: None)
        response = self.dispatcher._recover(self.auth, self.selection.operation, self.selection.binding)
        return self._project(response)

    def recover(self, entry_ref):
        _ref(entry_ref, 'entry correlation')
        if entry_ref != self._context()['entry_ref']:
            raise PermissionError('entry correlation differs from server selection')
        return self.read()

    def _validate_submission(self, value):
        self._review_only()
        value = deepcopy(_exact(value, {'version','entry_ref','previous_snapshot_ref','expected_portfolio_revision','observation'}))
        c = self._context()
        if (len(_json(value)) > self.ui['max_request_bytes'] or value['version'] != self.ui['version']
                or value['entry_ref'] != c['entry_ref'] or value['previous_snapshot_ref'] != c['previous_snapshot_ref']
                or type(value['expected_portfolio_revision']) is not int
                or value['expected_portfolio_revision'] != c['portfolio_revision']):
            raise ValueError('exact selected entry request required')
        validate_skin_state(value['observation'])
        if (value['observation']['kind'] != ('baseline' if c['mode'] == 'initial' else 'checkin')
                or any(value['observation'][k] == 'not_asked' for k in ('concern_presence','discomfort_presence'))):
            raise ValueError('both explicit core answers required')
        def observed(a, tx):
            if not a[3] <= _time(value['observation']['observed_at']) <= a[4]:
                raise ValueError('current consent observation required')
        self._guard(observed)
        return value

    def submit(self, value):
        value = self._validate_submission(value)
        c = self._context()
        existing = self.dispatcher._recover(self.auth, self.selection.operation, self.selection.binding)
        if existing['status'] != 'not_started':
            return self._project(existing)
        reason = self._admission()
        if reason:
            return self._project(self.dispatcher._response('not_started', None))
        request, catalog, manifest = json.loads(self.selection.inputs)
        args = dict(**self.auth, operation=self.selection.operation, request=request, catalog=catalog,
                    manifest=manifest, expected_manifest_digest=self.selection.manifest_digest)
        registration = {'version': load('miray_closed_loop_instances' if c['mode'] == 'initial' else 'miray_closed_loop_reentry')['version'],
                        'observation': value['observation'], 'expected_portfolio_revision': c['portfolio_revision']}
        if c['mode'] == 'initial':
            response = ReviewInitialLoopRoutineEntry(self.dispatcher).run(registration=registration, **args)
        else:
            registration['previous_snapshot_ref'] = c['previous_snapshot_ref']
            response = ReviewFreshLoopRoutineEntry(self.dispatcher, deployment_context='synthetic_test').run(reentry=registration, **args)
        return self._project(response)
