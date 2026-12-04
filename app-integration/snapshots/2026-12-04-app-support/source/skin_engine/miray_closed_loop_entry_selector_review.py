"""Account-owned initial/original/fresh/episode selection, local PG review only.

No HTTP factory, operational grants or runtime importer. Client refs only match
the selection resolved from current authorized history. Reads do not create a
snapshot, reservation, actual action, observation or persistent selection.
"""
from copy import deepcopy
import json

from .app_history import _ref
from .app_routine_portfolio import CONTRACT_VERSION
from .config_loader import load
from .miray_closed_loop import _exact, _json
from .miray_closed_loop_admission_review import ReviewDurableLoopEntryGateway
from .miray_closed_loop_dispatch_review import ReviewSingleDispatchLoopRoutine
from .miray_closed_loop_portfolio_review import _read_locked_portfolio, ReviewPostgresLoopPortfolioReader
from .miray_closed_loop_ui_review import ReviewClosedLoopUIService
from tools.p3_a05_retention import _returned_rows


class ReviewAccountLoopEntrySelector:
    def __init__(self, dispatcher, *, participant, sensitive_consent,
                 deployment_context, prepared_inputs=None):
        if type(dispatcher) is not ReviewSingleDispatchLoopRoutine or deployment_context != 'synthetic_test':
            raise PermissionError('exact synthetic dispatcher required')
        self.config = deepcopy(load('miray_closed_loop_entry_selector'))
        self.dependencies = {n:deepcopy(load(n)) for n in (
            'miray_closed_loop_entry_gateway','miray_closed_loop_entry_ui','miray_closed_loop_admission',
            'miray_closed_loop_instances','miray_closed_loop_reentry','miray_closed_loop_portfolio','miray_closed_loop_ui')}
        self.dispatcher = dispatcher
        self.auth = {'participant': participant, 'sensitive_consent': sensitive_consent}
        # Optional complete intake from trusted local composition, never state
        # answers or client mode/parent/revision. Originals use retained bytes.
        if prepared_inputs is not None:
            _exact(prepared_inputs, {'request','catalog','manifest','expected_manifest_digest'})
            encoded = _json(deepcopy(prepared_inputs))
            if len(encoded) > dispatcher.config['max_input_bytes']:
                raise ValueError('bounded separately prepared intake required')
            self.inputs = encoded
        else:
            self.inputs = None
        self._review_only()
        self.binding = dispatcher._authorized(self.auth, lambda a, tx: a[:2])

    def _probe(self):
        probe = ReviewDurableLoopEntryGateway.__new__(ReviewDurableLoopEntryGateway)
        probe.dispatcher = self.dispatcher
        probe.auth = self.auth
        probe.config = self.dependencies['miray_closed_loop_entry_gateway']
        probe.ui = self.dependencies['miray_closed_loop_entry_ui']
        probe.admission_config = self.dependencies['miray_closed_loop_admission']
        return probe

    def _review_only(self):
        self.dispatcher._review_only()
        current = load('miray_closed_loop_entry_selector')
        if (current != self.config or current['enabled'] is not False
                or current['deployment_context'] != 'synthetic_test'
                or any(current[k] is not False for k in ('automatic_retry','automatic_poll','persistent_selection_enabled'))
                or current['fresh_entry_requires_explicit_request'] is not True
                or any(load(n) != value for n,value in self.dependencies.items())):
            raise PermissionError('account entry selector activation is not approved')
        self._probe()._review_only()

    def _authorized(self, work):
        self._review_only()
        def checked(a, tx):
            value = work(a, tx)
            self._review_only()
            return value
        return self.dispatcher._authorized(self.auth, checked, self.binding)

    def _additional_admissions(self, a, tx, events):
        """Empty by default; only a separately reviewed selector may extend it."""
        return {}

    def _inspect(self, a, tx):
        store = self.dispatcher.completion.store
        probe = self._probe()
        bound = min(self.config['max_metadata_rows'], store.config['max_episode_events'])
        params = {'account': a[0], 'consent': a[1], 'key': probe.admission_config['encryption_key_ref'], 'limit': bound + 1}
        rows = _returned_rows(store.execute('''SELECT r.record_ref,e.kind
            FROM care_sensitive.app_history_record r
            LEFT JOIN care_sensitive.app_closed_loop_event e USING(record_ref)
            WHERE r.account_ref=:account AND r.consent_ref=:consent
            AND (e.record_ref IS NOT NULL OR r.encryption_key_ref=:key)
            ORDER BY r.record_ref LIMIT :limit''', params, transaction_id=tx, formatted=True))
        admissions = _returned_rows(store.execute('''SELECT d.entry_ref,d.record_ref
            FROM care_sensitive.app_loop_entry_admission d
            JOIN care_sensitive.app_history_record r USING(record_ref)
            WHERE r.account_ref=:account AND r.consent_ref=:consent
            ORDER BY d.entry_ref LIMIT :limit''', params, transaction_id=tx, formatted=True))
        if (len(rows) > bound or len(admissions) > bound
                or any(set(r) != {'record_ref','kind'} for r in rows)
                or any(set(r) != {'entry_ref','record_ref'} for r in admissions)):
            raise RuntimeError('bounded exact account entry metadata required')
        cache = {}
        events = {r['record_ref']: store._read(r['record_ref'], r['kind'], a, tx, cache) for r in rows if r['kind'] is not None}
        originals = {}
        for row in admissions:
            data = probe._load(a, tx, entry_ref=row['entry_ref'])
            if data is None or data['snapshot_ref'] in originals:
                raise PermissionError('one retained original per snapshot required')
            originals[data['snapshot_ref']] = data
        if {r['record_ref'] for r in rows if r['kind'] is None} != {r['record_ref'] for r in admissions}:
            raise PermissionError('original admission metadata missing')

        quotas = _returned_rows(store.execute('''SELECT operation_ref,status,created_at,settled_at
            FROM service.app_quota_usage WHERE account_ref=:account AND feature='routine_review'
            ORDER BY operation_ref LIMIT :limit''', params, transaction_id=tx, formatted=True))
        if len(quotas) > bound or any(set(r) != {'operation_ref','status','created_at','settled_at'} for r in quotas):
            raise RuntimeError('bounded account quota metadata required')
        parse = self.dispatcher.freemium.quotas._settlement_time
        for q in quotas:
            _ref(q['operation_ref'], 'stored operation')
            status = q['status']
            if (status not in ('reserved','completed','failed','cancelled','cached') or parse(q['created_at']) > a[4]
                    or (status == 'reserved' and q['settled_at'] is not None)
                    or (status != 'reserved' and not parse(q['created_at']) <= parse(q['settled_at']) <= a[4])):
                raise RuntimeError('exact quota chronology required')

        snapshots = {r:e for r,e in events.items() if e['kind'] == 'snapshot'}
        from .miray_closed_loop_terminal_promotion_review import read_promoted_snapshot
        promotion_source=load('miray_closed_loop_terminal_promotion_review')['snapshot_source']
        promotions={r:read_promoted_snapshot(store,a,tx,s) for r,s in snapshots.items()
                    if s['payload']['source']==promotion_source}
        decisions = {r:e for r,e in events.items() if e['kind'] == 'decision'}
        root = probe._hash([load('miray_closed_loop_instances')['version'], 'first-registration', *a[:2]])
        plan = {'binding': list(a[:2]), 'events': events, 'originals': originals, 'quotas': quotas,
                'kind':'initial', 'head':None, 'decision_ref':None, 'reason':None}
        baseline = {'portfolio_revision':0, 'portfolio':{'version':CONTRACT_VERSION,'products':[], 'periods':{'am':[],'pm':[]}}}
        if decisions:
            children = {}
            starts = []
            episodes = {r:store._episode(a, tx, r) for r in decisions}
            for r,e in decisions.items():
                parent = e['payload']['previous_decision_ref']
                if parent is None:
                    starts.append(r)
                elif parent not in decisions or parent in children:
                    raise PermissionError('one intact decision lineage required')
                else:
                    next_state = episodes[parent]['next_state']
                    promoted=promotions.get(e['payload']['snapshot_ref'])
                    if (next_state is None or (next_state['ref'] != e['payload']['snapshot_ref']
                            and (promoted is None or promoted['context']['parent_decision_ref']!=parent
                                or promoted['input']['context']['previous_snapshot_ref']!=next_state['ref']))):
                        raise PermissionError('next decision requires its linked followup')
                    children[parent] = r
            if len(starts) != 1:
                raise PermissionError('one account decision root required')
            cursor = starts[0]; seen = set()
            while cursor not in seen:
                seen.add(cursor)
                if cursor not in children: break
                cursor = children[cursor]
            if seen != set(decisions) or root not in snapshots:
                raise PermissionError('ambiguous or unregistered decision history')
            if any(s['payload']['source'] in ('onboarding','checkin') and r not in originals for r,s in snapshots.items()):
                raise PermissionError('original input missing from decision history')
            plan.update(kind='episode',decision_ref=cursor,head=decisions[cursor]['payload']['snapshot_ref'])
            baseline = snapshots[plan['head']]['payload']
        elif events:
            if len(events) != len(snapshots) or root not in snapshots or set(originals) != set(snapshots):
                plan.update(kind='blocked',reason='saved_input_requires_recovery')
            else:
                children = {}
                for r,s in snapshots.items():
                    parent = s['payload'].get('previous_snapshot_ref')
                    if r == root:
                        if parent is not None or s['payload']['source'] != load('miray_closed_loop_instances')['snapshot_source']:
                            raise PermissionError('exact registration root required')
                    elif (parent not in snapshots or parent in children
                            or s['payload']['source'] != load('miray_closed_loop_reentry')['snapshot_source']):
                        raise PermissionError('one intact original input lineage required')
                    else: children[parent] = r
                cursor = root; seen = set()
                while cursor not in seen:
                    seen.add(cursor)
                    if cursor not in children: break
                    cursor = children[cursor]
                if seen != set(snapshots):
                    raise PermissionError('orphan or branched original input history')
                plan.update(kind='original',head=cursor)
                baseline = snapshots[cursor]['payload']
        additional = self._additional_admissions(a, tx, events)
        if additional:
            plan['additional_admissions'] = additional
        known_ops = {d['operation_ref'] for d in originals.values()}
        known_ops.update(d['operation_ref'] for d in additional.values())
        known_ops.update(d['operation_ref'] for d in promotions.values())
        cfg = self.dispatcher.completion.config
        known_ops.update(q['operation_ref'] for q in quotas if q['status']=='completed'
            and probe._hash([cfg['purpose'],cfg['version'],a[0],q['operation_ref']]) in decisions)
        if any(q['status'] in ('reserved','completed') and q['operation_ref'] not in known_ops for q in quotas):
            plan.update(kind='blocked',reason='saved_input_requires_recovery')
        initial_op = probe._hash([probe.config['purpose'],probe.config['version'],*a[:2],'initial',None])
        if plan['kind']=='initial' and any(q['operation_ref']==initial_op for q in quotas):
            plan.update(kind='blocked',reason='saved_input_requires_recovery')
        plan['current'] = _read_locked_portfolio(store, a, tx, baseline)
        if plan['kind'] == 'original' and any(plan['current'][k] != baseline[k] for k in plan['current']):
            plan.update(kind='blocked',reason='portfolio_changed')
        if len(_json(plan)) > self.config['max_inspection_bytes']:
            raise ValueError('bounded account selection inspection required')
        return plan

    def _capture(self):
        return self._authorized(lambda a, tx: (self._inspect(a, tx), a))

    def _finish(self, before, value):
        after, authority = self._capture()
        if after != before:
            raise PermissionError('account entry changed before delivery')
        self.dispatcher.completion._release(**self.auth, value=value, authority=authority)
        self._review_only()
        return value

    def _blocked(self, reason):
        ui = load('miray_closed_loop_entry_ui')
        if reason not in ui['blocked_reasons']: raise ValueError('reviewed selection block required')
        return {'version':ui['version'],'context':None,'status':'blocked','decision_ref':None,
                'result':None,'reason':reason,'evaluation_scope':ui['evaluation_scope']}

    def _new(self, plan, *, fresh=False):
        if self.inputs is None: return None
        parent = plan['head'] if fresh else None
        service = ReviewDurableLoopEntryGateway(self.dispatcher, **self.auth,
            mode='fresh' if fresh else 'initial', previous_snapshot_ref=parent,
            expected_portfolio_revision=plan['current']['portfolio_revision'],
            deployment_context='synthetic_test', **json.loads(self.inputs))
        if any(q['operation_ref']==service.selection.operation.operation_ref for q in plan['quotas']):
            raise PermissionError('previous operation cannot acquire replacement input')
        return service

    def _original(self, plan):
        data = plan['originals'].get(plan['head'])
        if data is None: raise PermissionError('current retained original required')
        return ReviewDurableLoopEntryGateway.restore(self.dispatcher, **self.auth,
            entry_ref=data['context']['entry_ref'], deployment_context='synthetic_test')

    def _terminal(self, plan):
        data = plan['originals'][plan['head']]
        return next((q['status'] for q in plan['quotas'] if q['operation_ref']==data['operation_ref']), None) in ('failed','cancelled','cached')

    def _correlate(self, plan, entry_ref):
        _ref(entry_ref, 'entry correlation')
        if plan['kind'] in ('original','episode'):
            data = plan['originals'].get(plan['head'])
            if data and data['context']['entry_ref'] == entry_ref:
                return self._original(plan)
            if plan['kind']=='original' and self._terminal(plan):
                service = self._new(plan, fresh=True)
                if service and service._context()['entry_ref'] == entry_ref: return service
        elif plan['kind']=='initial':
            service = self._new(plan)
            if service and service._context()['entry_ref'] == entry_ref: return service
        raise PermissionError('correlation does not match current account selection')

    def read(self):
        plan, _ = self._capture()
        if plan['kind']=='blocked': value = self._blocked(plan['reason'])
        elif plan['kind']=='episode': value = self._blocked('existing_episode')
        else:
            service = self._original(plan) if plan['kind']=='original' else self._new(plan)
            value = service.read() if service else self._blocked('full_intake_required')
        return self._finish(plan, value)

    def recover(self, entry_ref):
        plan, _ = self._capture()
        service = self._correlate(plan, entry_ref)
        return self._finish(plan, service.recover(entry_ref))

    def start_fresh(self, entry_ref):
        """Explicit request, server-owned terminal parent; no persistent writes."""
        plan, _ = self._capture()
        if plan['kind'] != 'original' or not self._terminal(plan):
            raise PermissionError('fresh state requires a current terminal original')
        if self._original(plan)._context()['entry_ref'] != entry_ref:
            raise PermissionError('fresh request refers to another original')
        service = self._new(plan, fresh=True)
        value = service.read() if service else self._blocked('full_intake_required')
        return self._finish(plan, value)

    def _after_mutation(self, service, value):
        plan, authority = self._capture()
        data = plan['originals'].get(plan['head'])
        if (plan['kind'] not in ('original','episode') or data is None
                or data['context'] != service._context()
                or (value['status']=='completed' and plan['decision_ref'] != value['decision_ref'])):
            raise PermissionError('original entry advanced before acknowledgement')
        self.dispatcher.completion._release(**self.auth, value=value, authority=authority)
        self._review_only()
        return value

    def submit(self, value):
        value = deepcopy(_exact(value, {'version','entry_ref','previous_snapshot_ref','expected_portfolio_revision','observation'}))
        plan, _ = self._capture()
        service = self._correlate(plan, value['entry_ref'])
        # Current selection is rechecked before storage as well as after ACK.
        self._finish(plan, None)
        return self._after_mutation(service, service.submit(value))

    def resume(self, entry_ref):
        plan, _ = self._capture()
        service = self._correlate(plan, entry_ref)
        if plan['originals'].get(service._snapshot_ref()) is None:
            raise PermissionError('resume cannot create an original from correlation')
        self._finish(plan, None)
        return self._after_mutation(service, service.resume(entry_ref))

    def read_episode(self):
        """Trusted local followup port selection; no client decision capability."""
        plan, _ = self._capture()
        if plan['kind'] != 'episode': raise PermissionError('current decision episode required')
        store = self.dispatcher.completion.store
        reader = ReviewPostgresLoopPortfolioReader(store, decision_ref=plan['decision_ref'], deployment_context='synthetic_test')
        service = ReviewClosedLoopUIService(store, decision_ref=plan['decision_ref'], portfolio_reader=reader, deployment_context='synthetic_test')
        return self._finish(plan, service.read(**self.auth))
