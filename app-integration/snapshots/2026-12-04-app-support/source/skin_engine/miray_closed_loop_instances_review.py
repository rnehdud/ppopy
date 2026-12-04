"""First registration identities, not evidence that a product was used.

Disabled local synthetic composition. No registry table/route/grants/real crypto.
The first immutable encrypted snapshot holds random registration identities.
Account+consent determines its server-owned identity. Reads/retries/edits never
mint replacement bottles. Subsequent snapshots must use episode continuity.
"""
from copy import deepcopy
import hashlib
import secrets

from .app_account_postgres import _rows
from .app_routine_portfolio import CONTRACT_VERSION
from .config_loader import load
from .miray_closed_loop import _exact, _json, _time
from .miray_closed_loop_portfolio_review import _read_locked_portfolio
from .miray_closed_loop_postgres import ReviewPostgresClosedLoopStore
from .miray_skin_state import validate_skin_state


def new_registration_instance(config):
    return 'sha256:' + secrets.token_hex(config['new_instance_bytes'])


class ReviewInitialLoopSnapshotService:
    def __init__(self, store, *, deployment_context):
        self.config = deepcopy(load('miray_closed_loop_instances'))
        if type(store) is not ReviewPostgresClosedLoopStore or deployment_context != self.config['deployment_context']:
            raise PermissionError('explicit synthetic instance review only')
        self.store = store
        self._review_only()

    def _review_only(self):
        current = load('miray_closed_loop_instances')
        if (current != self.config or current['enabled'] is not False
                or current['registration_confirms_actual_use'] is not False
                or current['new_instance_bytes'] != 32
                or any(load('miray_closed_loop')['flags'].values())):
            raise PermissionError('initial instance activation is not approved')

    def register(self, request, *, participant, sensitive_consent):
        self._review_only()
        if len(_json(request)) > self.config['max_request_bytes']:
            raise ValueError('bounded initial snapshot required')
        request = deepcopy(_exact(request, {'version', 'observation', 'expected_portfolio_revision'}))
        if request['version'] != self.config['version']:
            raise ValueError('reviewed registration version required')
        validate_skin_state(request['observation'])
        if any(request['observation'][k] == 'not_asked' for k in ('concern_presence', 'discomfort_presence')):
            raise ValueError('both independent core questions require an explicit answer')
        if type(request['expected_portfolio_revision']) is not int or request['expected_portfolio_revision'] < 0:
            raise ValueError('authoritative portfolio revision required')

        def work(authority, tx):
            self._review_only()
            account, consent = authority[:2]
            event_ref = 'sha256:' + hashlib.sha256(_json([self.config['version'], 'first-registration', account, consent])).hexdigest()
            prior = _rows(self.store.execute('''SELECT record_ref FROM care_sensitive.app_history_record
                WHERE record_ref=:event_ref''', {'event_ref': event_ref}, transaction_id=tx, formatted=True))
            if prior:
                saved = self.store._read(event_ref, 'snapshot', authority, tx, {})
                if (saved['payload']['observation'] != request['observation']
                        or saved['payload']['portfolio_revision'] != request['expected_portfolio_revision']):
                    raise ValueError('first snapshot cannot overwrite an earlier answer or revision')
                return saved
            # The consent lock serializes concurrent first-registration calls.
            # Existing episodes cannot be bypassed by issuing fresh bottle IDs.
            existing = _rows(self.store.execute('''SELECT e.record_ref FROM care_sensitive.app_closed_loop_event e
                JOIN care_sensitive.app_history_record r USING(record_ref)
                WHERE r.account_ref=:account_ref AND r.consent_ref=:consent_ref LIMIT 1''',
                {'account_ref': account, 'consent_ref': consent}, transaction_id=tx, formatted=True))
            if existing:
                raise ValueError('existing loop requires its instance continuity; initial registration unavailable')
            observed = _time(request['observation']['observed_at'])
            if not authority[3] <= observed <= authority[4]:
                raise ValueError('new explicit observation within current consent required')
            baseline = {'portfolio_revision': 0, 'portfolio': {'version': CONTRACT_VERSION,
                'products': [], 'periods': {'am': [], 'pm': []}}}
            current = _read_locked_portfolio(self.store, authority, tx, baseline)
            if current['portfolio_revision'] != request['expected_portfolio_revision']:
                raise ValueError('portfolio changed; reread before registration')
            payload = {**current, 'observation': request['observation'], 'source': self.config['snapshot_source'],
                'usage_instances': {p['id']: new_registration_instance(self.config) for p in current['portfolio']['products']}}
            self.store._append(authority, tx, event_ref, 'snapshot', payload)
            saved = self.store._read(event_ref, 'snapshot', authority, tx, {})
            if saved['payload'] != payload:
                raise RuntimeError('initial snapshot readback differs')
            self._review_only()
            return saved
        saved = self.store._transaction(participant, sensitive_consent, work)
        # A committed write can outlive the delivering session. Readback under
        # fresh authority withholds it after withdrawal; it never reissues IDs.
        def deliver(authority, tx):
            self._review_only()
            value = self.store._read(saved['ref'], 'snapshot', authority, tx, {})
            self._review_only()
            return value
        return self.store._transaction(participant, sensitive_consent, deliver)
