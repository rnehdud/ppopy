"""Local UI port backed by authorized synthetic PostgreSQL transactions.

No HTTP/runtime import or real account/crypto activation. The composition must
supply its fixed decision and a trusted, same-transaction portfolio reader.
Client requests contain no account, consent, before/after instance or snapshot
identity. UI confirmation does not edit the product portfolio or run an engine.
"""
from __future__ import annotations

from copy import deepcopy
import hashlib
import re

from .app_history import _ref, _text
from .config_loader import load
from .miray_closed_loop import _exact, _json, _time, pending_actual_use_recommendations
from .miray_closed_loop_postgres import ReviewPostgresClosedLoopStore
from .miray_skin_state import validate_skin_state


def project_closed_loop_ui_episode(episode, portfolio_revision, *, domain_policy, ui_policy):
    """Pure UI projection; grants no storage, runtime or account authority."""
    products = {p['id']:p for p in episode['state']['payload']['portfolio']['products']}
    questions = []; unsupported = 0
    eligible = domain_policy['followup_questions']['actual_use_decisions']
    for rec in episode['decision']['payload']['recommendations']:
        if rec['target_id'] is None or rec['action_type'] not in eligible.get(rec['namespace'], []): continue
        if rec['namespace'] != 'routine' or rec['action_type'] not in ui_policy['supported_actual_use_actions']:
            unsupported += 1
    for rec in pending_actual_use_recommendations(episode):
        if rec['namespace'] != 'routine' or rec['action_type'] not in ui_policy['supported_actual_use_actions']:
            continue
        product = products[rec['target_id']]
        questions.append({'recommendation_id':rec['id'], 'product_id':rec['target_id'],
            'product_name':product['name'], 'previous_frequency':product['frequency'],
            'proposed_action':rec['action_type'], 'proposed_frequency':rec['target_frequency_days_per_7']})
    actions = []
    # A late-registered product name is in the explicit new snapshot, not in
    # the previous decision's fixed product list. Use that immutable name;
    # never look up/edit the old event or infer a purchase from a current SKU.
    action_products = {**products, **({p['id']:p for p in episode['next_state']['payload']['portfolio']['products']} if episode['next_state'] else {})}
    for e in episode['actual_actions']:
        p = e['payload']; target = p['before'] or p['after']
        actions.append({'ref':e['ref'], 'recommendation_id':p['recommendation_id'], 'product_id':target['product_id'],
            'product_name':action_products.get(target['product_id'], {}).get('name', target['product_id']),
            'action_type':p['action_type'], 'frequency':p['after']['frequency'] if p['after'] else None,
            'effective_from':p['effective_from']})
    next_state = episode['next_state']
    if len(actions) > domain_policy['max_actual_actions']:
        raise ValueError('bounded actual action projection required')
    result = {'version':ui_policy['version'], 'decision_ref':episode['decision']['ref'],
        'decision_at':episode['decision']['collected_at'], 'portfolio_revision':portfolio_revision,
        'actual_use_questions':questions if not next_state else [], 'actual_actions':actions,
        'unconfirmed_count':len(episode['use_responses']),
        'unconfirmed_answers':[{'recommendation_id':e['payload']['recommendation_id'],'response':e['payload']['response']} for e in episode['use_responses']],
        'unsupported_count':unsupported,
        'followup':{'snapshot_ref':next_state['ref'], 'observed_at':next_state['payload']['observation']['observed_at']} if next_state else None}
    if len(_json(result)) > ui_policy['max_response_bytes']: raise ValueError('bounded UI response required')
    return result



class ReviewClosedLoopUIService:
    def __init__(self, store, *, decision_ref, portfolio_reader, deployment_context):
        self.config = load('miray_closed_loop_ui')
        if (type(store) is not ReviewPostgresClosedLoopStore
                or deployment_context != self.config['deployment_context'] or self.config['enabled'] is not False):
            raise PermissionError('explicit local synthetic UI review only')
        _ref(decision_ref, 'decision')
        self.store = store; self.decision_ref = decision_ref; self.portfolio_reader = portfolio_reader

    def _portfolio(self, authority, tx, observation):
        # Reader must resolve revision, product data and bottle identities from
        # authoritative account storage under this transaction; no client fallback.
        value = deepcopy(self.portfolio_reader(authority=authority, transaction_id=tx))
        _exact(value, {'portfolio_revision', 'portfolio', 'usage_instances'})
        snapshot = {**value, 'observation': observation, 'source': 'followup'}
        self.store._validate('snapshot', snapshot, authority[4], None, None)
        return snapshot

    def _review_only(self):
        current = load('miray_closed_loop_ui')
        if current['enabled'] is not False or current['version'] != self.config['version']:
            raise PermissionError('UI activation is not approved')

    def _project(self, episode, portfolio_revision):
        return project_closed_loop_ui_episode(episode, portfolio_revision,
            domain_policy=self.store.config, ui_policy=self.config)

    def _read(self, authority, tx):
        self._review_only()
        episode = self.store._episode(authority, tx, self.decision_ref)
        portfolio = self._portfolio(authority, tx, episode['state']['payload']['observation'])
        return self._project(episode, portfolio['portfolio_revision'])

    def read(self, *, participant, sensitive_consent):
        return self.store._transaction(participant, sensitive_consent, self._read)

    def _request(self, value, keys):
        self._review_only()
        if len(_json(value)) > self.config['max_request_bytes']: raise ValueError('bounded UI request required')
        value = _exact(deepcopy(value), keys | {'version', 'decision_ref', 'request_id'})
        if value['version'] != self.config['version'] or value['decision_ref'] != self.decision_ref:
            raise ValueError('current reviewed decision required')
        if not isinstance(value['request_id'],str) or not re.fullmatch(r'[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}',value['request_id']):
            raise ValueError('random request UUID required')
        return value

    def _event_ref(self, request, kind):
        return 'sha256:' + hashlib.sha256(_json([self.config['version'],self.decision_ref,kind,request['request_id']])).hexdigest()

    def confirm_actual(self, request, *, participant, sensitive_consent):
        request = self._request(request, {'recommendation_id','frequency','effective_from'})
        _ref(request['recommendation_id'], 'recommendation')
        if request['frequency'] not in self.config['frequency_values'] + self.config['unconfirmed_values']:
            raise ValueError('explicit current-use response required')
        def work(authority, tx):
            episode = self.store._episode(authority,tx,self.decision_ref)
            rec = self.store._recommendation(episode['decision']['payload'],request['recommendation_id'])
            if rec['namespace'] != 'routine' or rec['action_type'] not in self.config['supported_actual_use_actions'] or rec['target_id'] is None:
                raise ValueError('this action needs a separate reviewed input')
            state = episode['state']['payload']; product = next(p for p in state['portfolio']['products'] if p['id']==rec['target_id'])
            frequency = request['frequency']
            if frequency in self.config['unconfirmed_values']:
                if request['effective_from'] is not None: raise ValueError('unknown use has no invented action time')
                kind = 'actual_use_response'; payload = {'decision_ref':self.decision_ref,'recommendation_id':rec['id'],'response':frequency}
            else:
                if product['frequency'] not in self.config['frequency_values']: raise ValueError('unknown before cannot prove frequency change')
                effective = _time(request['effective_from'])
                if not _time(episode['decision']['collected_at']) <= effective <= authority[4]: raise ValueError('invalid action interval')
                before = {'product_id':product['id'],'frequency':product['frequency'],'usage_instance_ref':state['usage_instances'][product['id']]}
                action = ('kept' if frequency==before['frequency'] else 'product_paused' if frequency=='0' else 'product_resumed' if before['frequency']=='0' else 'frequency_changed')
                kind = 'actual_action'; payload = {'decision_ref':self.decision_ref,'recommendation_id':rec['id'],'action_type':action,
                    'before':before,'after':{**before,'frequency':frequency},'effective_from':request['effective_from'],'confirmation_source':'user_explicit'}
            event_ref = self._event_ref(request,kind)
            # A replay is immutable and scoped to the same current consent. A new
            # request cannot silently replace an existing product confirmation.
            existing = next((e for e in episode['actual_actions'] + episode['use_responses'] if e['ref']==event_ref),None)
            if existing is None:
                if episode['followups']: raise ValueError('followup already completed')
                pending = self._project(episode,0)['actual_use_questions']
                if rec['id'] not in {q['recommendation_id'] for q in pending}: raise ValueError('use already answered; reread current history')
            self.store._append(authority,tx,event_ref,kind,payload)
            return self._read(authority,tx)
        return self.store._transaction(participant,sensitive_consent,work)

    def save_followup(self, request, *, participant, sensitive_consent):
        request = self._request(request, {'observation','expected_portfolio_revision','other_changes'})
        validate_skin_state(request['observation'])
        if request['observation']['kind'] != 'checkin' or request['other_changes'] != self.config['other_changes_default']:
            raise ValueError('fresh minimal checkin required; optional context stays unasked')
        if any(request['observation'][key] == 'not_asked' for key in ('concern_presence', 'discomfort_presence')):
            raise ValueError('both independent core questions must be answered explicitly')
        if type(request['expected_portfolio_revision']) is not int or request['expected_portfolio_revision'] < 0:
            raise ValueError('expected authoritative portfolio revision required')
        def work(authority, tx):
            episode = self.store._episode(authority,tx,self.decision_ref)
            snapshot_ref = self._event_ref(request,'snapshot'); follow_ref = self._event_ref(request,'followup')
            existing = next((e for e in episode['followups'] if e['ref']==follow_ref), None)
            if existing:
                snapshot = self.store._read(snapshot_ref,'snapshot',authority,tx,{})
                if snapshot['payload']['observation'] != request['observation'] or snapshot['payload']['portfolio_revision'] != request['expected_portfolio_revision']:
                    raise ValueError('retry cannot overwrite observation')
                return self._read(authority,tx)
            if episode['followups']: raise ValueError('followup already completed; reread history')
            snapshot = self._portfolio(authority,tx,request['observation'])
            if snapshot['portfolio_revision'] != request['expected_portfolio_revision']: raise ValueError('portfolio changed; reread before confirming')
            if _time(request['observation']['observed_at']) < max([_time(episode['decision']['collected_at'])] + [_time(e['collected_at']) for e in episode['actual_actions']]):
                raise ValueError('fresh observation must follow confirmed actions')
            self.store._append(authority,tx,snapshot_ref,'snapshot',snapshot)
            self.store._append(authority,tx,follow_ref,'followup',{'decision_ref':self.decision_ref,
                'actual_action_refs':[e['ref'] for e in episode['actual_actions']], 'next_snapshot_ref':snapshot_ref, 'other_changes':request['other_changes']})
            # Readback in the same transaction; missing acknowledgements, crypto
            # errors or ended authority roll back both snapshot and parent link.
            return self._read(authority,tx)
        return self.store._transaction(participant,sensitive_consent,work)
