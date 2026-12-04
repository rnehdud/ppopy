"""TEST domain events over the held KMS/SQL store, never registered by HTTP.

Reuses only pure event semantics. Old synthetic classes/ciphertext are not
promoted. Domain/parent/period binding is checked on both append and every read.
Terminal fresh-input promotion still requires its separate original-input port.
"""
from copy import deepcopy
from functools import wraps
import hashlib
import json

from .config_loader import load
from .app_history import _ref
from .miray_closed_loop import ClosedLoopContract,_json,_exact,_time,project_episode
from .miray_closed_loop_envelope_store_test import (
    TestLoopEnvelopeRecordStore,contract_sha256 as store_contract_sha256,
    _issue_server_loop_record_binding,_text)

def contract_sha256():
    c=load('miray_closed_loop_domain_test')
    return hashlib.sha256(_json([c,load(c['domain_policy']),store_contract_sha256(),
        load('miray_closed_loop_terminal_promotion_review'),
        load('miray_closed_loop_state_http_test')])).hexdigest()

def _unique(pairs):
    result={}
    for key,value in pairs:
        if key in result:raise ValueError('duplicate authenticated event field')
        result[key]=value
    return result

def _validated_operation(method):
    """Coalesce nested pure-domain checks, never envelope/KMS authorization.

    Parent recursion and cached graph projections are in-memory validation.
    Their enclosing operation checks live authority/touched records on entry
    and before returning. Every envelope read/write and every external crypto
    boundary still calls original.live() independently, and delivery is checked
    again after commit. No result or validation scope survives a transaction.
    """
    @wraps(method)
    def run(self,*args,**kwargs):
        outer=self._validation_depth==0
        self.store._gate()
        if not self.original.open:raise PermissionError('domain transaction ended')
        if outer:self.original.live()
        self._validation_depth+=1
        try:
            result=method(self,*args,**kwargs)
        finally:
            self._validation_depth-=1
        if outer:self.original.live()
        return result
    return run

class _DomainLoopStore:
    def __init__(self,records,*,deployment_context):
        if type(records) is not TestLoopEnvelopeRecordStore or deployment_context!='aws_test':
            raise PermissionError('exact original TEST envelope store required')
        self.records=records;self.config=deepcopy(load('miray_closed_loop_domain_test'))
        self.digest=contract_sha256();self._gate()
    def _gate(self):
        c=self.config
        if (load('miray_closed_loop_domain_test')!=c or contract_sha256()!=self.digest
                or c['runtime_enabled'] is not False or c['runtime_registered'] is not False
                or c['automatic_recompute'] is not False or c['automatic_improvement_judgment'] is not False
                or any(load(c['domain_policy'])['flags'].values())
                or any(self.records.environment.get(k)!=v for k,v in c['required_environment'].items())
                or self.records.environment.get(c['contract_environment_variable'])!=self.digest):
            raise PermissionError('exact closed TEST domain attestation required')
        self.records._gate()
    def transaction(self,*,participant,sensitive_consent,work):
        self._gate()
        def domain_work(original):
            ctx=_DomainTransaction(self,original)
            self._gate()
            value=work(ctx)
            # The envelope calls original.live() as soon as this callback
            # returns, before releasing the bearer lock or committing. Keep
            # the domain policy check here; one final DB check covers both.
            self._gate()
            return value
        value=self.records.transaction(participant=participant,sensitive_consent=sensitive_consent,work=domain_work)
        self._gate();return value
    def append(self,*,participant,sensitive_consent,event_ref,kind,payload,existing_expires_at=None):
        return self.transaction(participant=participant,sensitive_consent=sensitive_consent,
            work=lambda ctx:ctx.append(event_ref=event_ref,kind=kind,payload=payload,existing_expires_at=existing_expires_at))
    def read_event(self,*,participant,sensitive_consent,event_ref):
        return self.transaction(participant=participant,sensitive_consent=sensitive_consent,work=lambda ctx:ctx.read(event_ref))
    def episode(self,*,participant,sensitive_consent,decision_ref):
        return self.transaction(participant=participant,sensitive_consent=sensitive_consent,work=lambda ctx:ctx.episode(decision_ref))

class TestDomainLoopStore(_DomainLoopStore):
    """Existing TEST admission for shared, authenticated domain operations."""


class _DomainTransaction(ClosedLoopContract):
    def __init__(self,store,original):
        self.store=store;self.original=original;self.config=deepcopy(load(store.config['domain_policy']))
        self._validation_depth=0
    def live(self):
        self.store._gate()
        if not self.original.open:raise PermissionError('domain transaction ended')
        return True if self._validation_depth else self.original.live()
    def _meta(self,ref):
        return self.original.query('''SELECT e.kind,e.decision_ref,
            r.first_collected_at::text AS first_collected_at,r.delete_after::text AS delete_after,
            COALESCE((SELECT jsonb_agg(jsonb_build_array(p.parent_ref,p.parent_kind)
                ORDER BY p.parent_ref,p.parent_kind) FROM (
                    SELECT parent_ref,parent_kind FROM care_sensitive.app_closed_loop_parent
                    WHERE child_ref=e.record_ref ORDER BY parent_ref,parent_kind LIMIT :limit
                ) p),'[]'::jsonb)::text AS parent_links
            FROM care_sensitive.app_closed_loop_event e JOIN care_sensitive.app_history_record r USING(record_ref)
            WHERE e.record_ref=:ref AND r.account_ref=:account AND r.consent_ref=:consent''',
            dict(ref=ref,account=self.original.account,consent=self.original.consent,
                limit=self.config['max_actual_actions']+3))
    def _links(self,encoded):
        if type(encoded) is not str:raise ValueError('exact original parent wire required')
        rows=json.loads(encoded,parse_constant=lambda _:(_ for _ in ()).throw(ValueError('finite parent links required')))
        if (type(rows) is not list or len(rows)>self.config['max_actual_actions']+2
                or any(type(r) is not list or len(r)!=2 or any(type(v) is not str for v in r) for r in rows)):
            raise ValueError('bounded exact original parent set required')
        links={tuple(r) for r in rows}
        if len(links)!=len(rows):raise ValueError('duplicate original parent link')
        return links
    @staticmethod
    def _binding(ref,kind,decision,links):
        digest='sha256:'+hashlib.sha256(_json([decision,sorted(links)])).hexdigest()
        return _issue_server_loop_record_binding(scope='loop_event',record_ref=ref,kind=kind,references=(digest,))
    @_validated_operation
    def read(self,ref,expected=None,cache=None):
        _ref(ref,'event');self.live();cache={} if cache is None else cache
        if ref in cache:
            event=cache[ref]
            if event is None:raise ValueError('cyclic TEST event parent')
            if expected is not None and event['kind']!=expected:raise ValueError('unexpected TEST parent kind')
            self.live();return event
        if len(cache)>=self.store.config['max_parent_graph_records']:raise ValueError('bounded original TEST parent graph required')
        cache[ref]=None;rows=self._meta(ref)
        if len(rows)!=1:raise PermissionError('original same-account same-consent domain event required')
        row=rows[0];kind=row['kind'];links=self._links(row['parent_links'])
        if kind not in self.config['categories'] or (expected is not None and kind!=expected):raise ValueError('unexpected TEST event kind')
        plaintext=self.original.read(binding=self._binding(ref,kind,row['decision_ref'],links))
        if len(plaintext)>self.store.config['max_envelope_bytes']:raise ValueError('bounded authenticated TEST event required')
        value=json.loads(plaintext,object_pairs_hook=_unique,
            parse_constant=lambda _:(_ for _ in ()).throw(ValueError('finite TEST event required')))
        _exact(value,{'schema_version','payload'})
        if value['schema_version']!=self.store.config['event_schema_version']:raise ValueError('exact new TEST event schema required')
        collected=_time(_text(row['first_collected_at']));expiry=_text(row['delete_after'])
        event=dict(ref=ref,kind=kind,collected_at=_text(collected),delete_after=expiry,payload=value['payload'])
        parents={}
        def parent(p,parent_kind):
            found=self.read(p,parent_kind,cache);parents[p]=found
            if _time(found['collected_at'])>collected:raise ValueError('parent follows its child')
            if found['delete_after'] and (expiry is None or _time(expiry)>_time(found['delete_after'])):
                raise ValueError('child extends current original parent expiry')
            return found['payload']
        self._validate(kind,event['payload'],collected,parent,lambda p:_time(parents[p]['collected_at']))
        if kind=='decision':self._previous_parent(event['payload'],cache,parent,collected)
        if links!={(p,e['kind']) for p,e in parents.items()}:raise ValueError('authenticated TEST parent links differ')
        decision=ref if kind=='decision' else event['payload'].get('decision_ref')
        if decision!=row['decision_ref']:raise ValueError('original TEST episode metadata differs')
        self._qualify_snapshot(event['payload'] if kind=='snapshot' else None)
        self.live();cache[ref]=event;return event
    def _previous_parent(self,payload,cache,parent,before):
        if payload['previous_decision_ref'] is None:return
        # A later followup cannot rewrite an already fixed next decision.
        previous=self.episode(payload['previous_decision_ref'],cache,before=before)
        if previous['next_state'] is None or previous['next_state']['ref']!=payload['snapshot_ref']:
            raise ValueError('next decision requires original latest followup state')
        # Retain the followup itself as a parent, including its action-derived
        # deadline. The snapshot alone is insufficient retention provenance.
        parent(previous['followups'][-1]['ref'],'followup')
    def _qualify_snapshot(self,payload):
        if payload is not None and payload['source']==load('miray_closed_loop_terminal_promotion_review')['snapshot_source']:
            raise PermissionError('terminal snapshot requires original full-input operating adapter')
    def _insert(self,sql,params):
        self.live();ack=self.original.store.execute(sql,params,transaction_id=self.original.tx).get('numberOfRecordsUpdated')
        if type(ack) is not int or ack!=1:raise RuntimeError('TEST domain insert acknowledgement invalid')
    @_validated_operation
    def append(self,*,event_ref,kind,payload,existing_expires_at=None,cache=None):
        _ref(event_ref,'event');self.live()
        if kind not in self.config['categories']:raise ValueError('supported TEST event kind required')
        payload=json.loads(_json(payload))
        if len(_json(payload))>self.store.config['max_payload_bytes']:raise ValueError('bounded TEST event payload required')
        prior=self.original.query('SELECT record_ref FROM care_sensitive.app_history_record WHERE record_ref=:ref',{'ref':event_ref})
        if prior:
            event=self.read(event_ref,kind)
            if event['payload']!=payload:raise ValueError('TEST event identity cannot overwrite original history')
            return dict(saved=True,event_ref=event_ref,replayed=True)
        cache={} if cache is None else cache;parents={}
        def parent(ref,expected):
            event=self.read(ref,expected,cache);parents[ref]=event;return event['payload']
        self._validate(kind,payload,self.original.now,parent,lambda p:_time(parents[p]['collected_at']))
        self._qualify_snapshot(payload if kind=='snapshot' else None)
        if kind=='decision':self._previous_parent(payload,cache,parent,self.original.now)
        decision=event_ref if kind=='decision' else payload.get('decision_ref')
        if decision is not None:
            rows=self.original.query('SELECT count(*) AS count FROM care_sensitive.app_closed_loop_event WHERE decision_ref=:decision',{'decision':decision})
            if len(rows)!=1 or type(rows[0]['count']) is not int or rows[0]['count']>=self.config['max_episode_events']:
                raise ValueError('TEST episode event limit exceeded')
        deadlines=[_time(e['delete_after']) for e in parents.values() if e['delete_after']]
        if existing_expires_at is not None:deadlines.append(_time(_text(existing_expires_at)))
        links={(p,e['kind']) for p,e in parents.items()}
        encoded=_json(dict(schema_version=self.store.config['event_schema_version'],payload=payload))
        if len(encoded)>self.store.config['max_envelope_bytes']:raise ValueError('bounded TEST event envelope required')
        self.original.append(binding=self._binding(event_ref,kind,decision,links),plaintext=encoded,
            existing_expires_at=min(deadlines) if deadlines else None)
        self._insert('INSERT INTO care_sensitive.app_closed_loop_event(record_ref,kind,decision_ref) VALUES(:ref,:kind,:decision)',
            dict(ref=event_ref,kind=kind,decision=decision))
        for p,pk in sorted(links):
            self._insert('INSERT INTO care_sensitive.app_closed_loop_parent(child_ref,parent_ref,parent_kind) VALUES(:child,:parent,:kind)',
                dict(child=event_ref,parent=p,kind=pk))
        self.read(event_ref,kind,cache);self.live();return dict(saved=True,event_ref=event_ref,replayed=False)
    @_validated_operation
    def episode(self,decision_ref,cache=None,*,before=None):
        self.live();cache={} if cache is None else cache
        decision=self.read(decision_ref,'decision',cache);state=self.read(decision['payload']['snapshot_ref'],'snapshot',cache)
        rows=self.original.query('''SELECT e.record_ref FROM care_sensitive.app_closed_loop_event e
            JOIN care_sensitive.app_history_record r USING(record_ref)
            WHERE r.account_ref=:account AND r.consent_ref=:consent AND e.decision_ref=:decision
              AND e.kind IN ('actual_action','followup','recommendation_response','actual_use_response')
              AND (CAST(:before AS timestamptz) IS NULL OR r.first_collected_at<=CAST(:before AS timestamptz))
            ORDER BY r.first_collected_at,r.record_ref LIMIT :limit''',
            dict(account=self.original.account,consent=self.original.consent,decision=decision_ref,before=_text(before),limit=self.config['max_episode_events']+1))
        # An expired/missing child is an unavailable episode, not proof that no
        # action occurred. Do not filter it out and fabricate a partial outcome.
        if len(rows)>self.config['max_episode_events']:raise ValueError('TEST episode query overflow')
        events=[self.read(r['record_ref'],cache=cache) for r in rows]
        followups=[e for e in events if e['kind']=='followup']
        next_state=self.read(followups[-1]['payload']['next_snapshot_ref'],'snapshot',cache) if followups else None
        result=project_episode(decision,state,events,next_state)
        if len(_json(result))>self.config['max_context_bytes']:raise ValueError('bounded TEST episode projection required')
        self.live();return result
