"""Unregistered TEST HTTP entry to the original domain/full-engine worker.

Only pure intake validation is shared with old review code. No old store or
ciphertext is promoted. Catalog/manifests, account/consent, parent and quota
operation are server owned; HTTP carries an exact target correlation only.
"""
from copy import deepcopy
import hashlib
import json
import re

from .app_auth_json import parse_auth_json
from .app_participant_context import require_server_participant_context
from .app_quota_operation import _issue_server_quota_operation_context
from .app_routine_portfolio_route import _response
from .config_loader import load
from .miray_closed_loop import _exact, _json
from .miray_closed_loop_domain_test import TestDomainLoopStore, _validated_operation
from .miray_closed_loop_envelope_store_test import TestLoopEnvelopeRecordStore
from .miray_closed_loop_intake_decision_review import parse_review_intake_answers
from .miray_closed_loop_worker_test import TestLoopRoutineWorker, contract_sha256 as worker_digest
from tools.consumer_engine_review import verify_review


def contract_sha256():
    return hashlib.sha256(_json([load('miray_closed_loop_worker_http_test'),worker_digest(),
        load('miray_closed_loop_intake_review'),load('miray_closed_loop_intake_decision_review')])).hexdigest()


def _hash(value):return 'sha256:'+hashlib.sha256(_json(value)).hexdigest()


class _SessionEnded(PermissionError):pass


class HeldLoopEngineReview:
    """Request-local immutable JSON; consumers receive detached dictionaries.

    The reviewed 2.9MB catalog must not be reserialized at every local gate.
    The held bytes remain exact, while the existing manifest/source verification
    still runs at composition and at the full-engine boundaries.
    """
    __slots__ = ('_encoded', '_original_encoded')

    def __init__(self, *, catalog, manifest, expected_manifest_digest):
        encoded = _json(dict(catalog=catalog, manifest=manifest,
                             expected_manifest_digest=expected_manifest_digest))
        object.__setattr__(self, '_encoded', encoded)
        object.__setattr__(self, '_original_encoded', encoded)

    def __setattr__(self, *_):
        raise AttributeError('held engine review is immutable')

    def __delattr__(self, *_):
        raise AttributeError('held engine review is immutable')

    def require_original(self):
        if type(self._encoded) is not bytes or self._encoded is not self._original_encoded:
            raise PermissionError('original immutable engine review required')

    def view(self):
        self.require_original()
        return json.loads(self._encoded)


class _LoopWorkerHttpRoute:
    """Shared request/selection algorithm; subclasses own runtime admission."""
    @property
    def review(self):
        self._require_review()
        return self._held_review.view()

    def _require_review(self):
        if type(self._held_review) is not HeldLoopEngineReview or self._held_review is not self._original_review:
            raise PermissionError('original immutable engine review required')
        self._held_review.require_original()

    def _operation(self, ctx, snapshot_ref, previous):
        return _issue_server_quota_operation_context(_hash([self.config['purpose'],self.config['version'],
            ctx.original.account,ctx.original.consent,snapshot_ref,previous]),'routine_review')

    def _selection(self, worker, auth, *, transaction=None, event_cache=None, episode_cache=None, current_portfolio=None):
        if current_portfolio is not None and transaction is None:
            raise PermissionError('current portfolio belongs to the enclosing transaction')
        if event_cache is not None and (transaction is None or type(event_cache) is not dict or event_cache):
            raise PermissionError('empty caller-owned transaction event cache required')
        if episode_cache is not None and (transaction is None or type(episode_cache) is not dict or episode_cache):
            raise PermissionError('empty caller-owned transaction episode cache required')
        # Pure graph projection only. Envelope/KMS boundaries remain fresh;
        # cached recursive validation has one enclosing authority check pair.
        @_validated_operation
        def inspect(ctx):
            episodes={} if episode_cache is None else episode_cache
            def episode(ref):
                if ref not in episodes:episodes[ref]=ctx.episode(ref,cache)
                return episodes[ref]
            c=self.config;o=ctx.original
            rows=o.query('''SELECT e.record_ref,e.kind FROM care_sensitive.app_closed_loop_event e
                JOIN care_sensitive.app_history_record r USING(record_ref)
                WHERE r.account_ref=:account AND r.consent_ref=:consent AND e.kind IN ('snapshot','decision')
                ORDER BY r.first_collected_at,e.record_ref LIMIT :limit''',
                dict(account=o.account,consent=o.consent,limit=c['max_target_events']+1))
            if len(rows)>c['max_target_events'] or any(set(r)!={'record_ref','kind'} for r in rows):
                raise PermissionError('bounded original account lineage required')
            if not rows:raise PermissionError('original snapshot registration required')
            # Old cipher, missing/expired parents and conflicting branches are
            # unavailable history, never an empty state or a guessed newest row.
            cache={} if event_cache is None else event_cache
            events={r['record_ref']:ctx.read(r['record_ref'],r['kind'],cache) for r in rows}
            states={r:e for r,e in events.items() if e['kind']=='snapshot'}
            decisions={r:e for r,e in events.items() if e['kind']=='decision'}
            roots=[r for r,e in states.items() if e['payload']['source']=='onboarding']
            if len(roots)!=1:raise PermissionError('one original registration root required')
            known={};children={}
            for r,d in decisions.items():
                s=d['payload']['snapshot_ref'];previous=d['payload']['previous_decision_ref']
                op=self._operation(ctx,s,previous)
                if worker._refs(o.account,op)['decision']!=r:
                    raise PermissionError('original worker decision identity required')
                known[op.operation_ref]=op
                if previous is not None:
                    if previous not in decisions or previous in children:
                        raise PermissionError('one unbranched original decision lineage required')
                    children[previous]=r
            if decisions:
                starts=[r for r,d in decisions.items() if d['payload']['previous_decision_ref'] is None]
                if len(starts)!=1 or decisions[starts[0]]['payload']['snapshot_ref']!=roots[0]:
                    raise PermissionError('one rooted original decision lineage required')
                head=starts[0];seen=set()
                while head not in seen:
                    seen.add(head)
                    if head not in children:break
                    head=children[head]
                if seen!=set(decisions):raise PermissionError('cyclic or orphan original decision history')
                head_episode=episode(head)
                if head_episode['next_state'] is not None:
                    state=head_episode['next_state'];previous=head;mode='next'
                else:
                    state=head_episode['state'];previous=decisions[head]['payload']['previous_decision_ref'];mode='original'
                linked={d['payload']['snapshot_ref'] for d in decisions.values()}
                for r in decisions:
                    # Reuse authenticated events only in this transaction;
                    # episode/read still refresh authority and touched metadata.
                    # Explicit refreshes append a new followup before the next
                    # operation starts. Every earlier fixed snapshot remains a
                    # linked original, never an orphan to discard or overwrite.
                    linked.update(f['payload']['next_snapshot_ref'] for f in episode(r)['followups'])
                if set(states)!=linked:raise PermissionError('orphan state requires explicit original recovery')
            else:
                if set(states)!={roots[0]}:raise PermissionError('fresh state requires its original input adapter')
                state=states[roots[0]];previous=None;mode='initial'
            operation=self._operation(ctx,state['ref'],previous);known[operation.operation_ref]=operation
            quotas=o.query('''SELECT operation_ref,status FROM service.app_quota_usage
                WHERE account_ref=:account AND feature='routine_review' ORDER BY operation_ref LIMIT :limit''',
                dict(account=o.account,limit=c['max_quota_rows']+1))
            if (len(quotas)>c['max_quota_rows'] or any(set(q)!={'operation_ref','status'} for q in quotas)
                    or any(q['status'] in ('reserved','completed') and q['operation_ref'] not in known for q in quotas)):
                raise PermissionError('unresolved original operation requires explicit recovery')
            status=worker._status(ctx,operation)
            if mode=='original' and status!='completed':raise PermissionError('original completed operation required')
            from .miray_closed_loop_state_http_test import TestLoopStateHttpRoute
            current=(TestLoopStateHttpRoute._portfolio(ctx) if current_portfolio is None else current_portfolio)
            if current['portfolio_revision']<state['payload']['portfolio_revision']:
                raise ValueError('current portfolio revision regressed')
            # A normal edit is a readable blocked selection, not invalid HTTP
            # input. Dispatch retains the worker's exact fixed-snapshot check.
            context=dict(target_ref=_hash([c['version'],o.account,o.consent,state['ref'],previous]),
                mode=mode,snapshot_ref=state['ref'],previous_decision_ref=previous,
                portfolio_revision=current['portfolio_revision'])
            return context,state,operation,(o.account,o.consent),current
        if transaction is not None:
            if transaction.store is not worker.domain:
                raise PermissionError('original request transaction required')
            transaction.live()
            return inspect(transaction)
        return worker._tx(auth,inspect)

    def _selected_read(self, worker, auth):
        # Selection and result restoration share exactly one locked transaction.
        # No graph/cache survives it. Fresh metadata/stamp verification after
        # commit rejects changes to the full selection, not only the result.
        from .miray_closed_loop_state_http_test import TestLoopStateHttpRoute
        stamp = TestLoopStateHttpRoute._delivery_stamp
        def capture(ctx):
            events = {}
            context, state, operation, authority, current = self._selection(
                worker, auth, transaction=ctx, event_cache=events)
            value, read_authority, touched = worker._read_view(ctx, operation, cache=events)
            value=self._portfolio_view(value,state,current)
            if read_authority != authority:
                raise PermissionError('original selection authority changed')
            return context, operation, authority, value, touched, stamp(ctx)
        context, operation, authority, value, touched, source_stamp = worker._tx(auth, capture)
        def release(ctx):
            if (worker._status(ctx, operation) != value['quota_status']
                    or stamp(ctx) != source_stamp):
                raise PermissionError('original selection changed before delivery')
            ctx.original.touched.update(touched)
            ctx.live()
        worker._tx(auth, release, authority)
        return context, value

    @staticmethod
    def _portfolio_view(value,state,current):
        if value['quota_status'] is None and any(current[k]!=state['payload'][k] for k in current):
            return {**value,'status':'deferred','reason':'portfolio_changed'}
        return value

    @staticmethod
    def _intake(answers,state,observation):
        parsed,complete=parse_review_intake_answers(answers)
        if not complete:return None
        v={k:a['value'] for k,a in parsed.items()};consumer=load('consumer_api')
        request=dict(schema_version=consumer['request_schema_version'],deployment_context='real_user',
            confirmed_current_product_ids=[p['id'] for p in state['payload']['portfolio']['products']],
            **{k:v[k] for k in ('product_context_status','care_priorities','aggravating_answers')},
            survey={k:v[k] for k in consumer['allowed_survey_fields']})
        if observation is not None:request['routine_observation']=deepcopy(observation)
        return request

    def _selected_submit(self,worker,auth,payload):
        # Selection and immutable admission share one original locked transaction.
        # No graph/cache leaves it. Output slots are deterministic server refs;
        # every other source byte/link/quota/portfolio must remain unchanged.
        from .miray_closed_loop_state_http_test import TestLoopStateHttpRoute
        def capture(ctx):
            events={}
            context,state,operation,authority,current=self._selection(worker,auth,transaction=ctx,event_cache=events)
            if payload['target_ref']!=context['target_ref']:return None
            outputs=tuple(worker._refs(ctx.original.account,operation).values())
            source_stamp=TestLoopStateHttpRoute._delivery_stamp(ctx,
                excluded_records=outputs,excluded_operation=operation.operation_ref)
            request=admitted=None
            changed=(worker._status(ctx,operation) is None and any(current[k]!=state['payload'][k] for k in current))
            if not changed and payload.get('resume') is not True:
                request=self._intake(payload['answers'],state,payload['routine_observation'])
                if request is not None:
                    admitted=worker._prepare_run(ctx,operation=operation,state=state,
                        previous=context['previous_decision_ref'],inputs=dict(request=request,**self.review),cache=events)
            reservation_stamp=(TestLoopStateHttpRoute._delivery_stamp(ctx)
                if admitted is not None and self._guarded_reservation_available() else None)
            return context,state,operation,authority,request,admitted,source_stamp,outputs,deepcopy(ctx.original.touched),changed,reservation_stamp
        return worker._tx(auth,capture)

    def _reservation_check(self,selected):
        from .miray_closed_loop_state_http_test import TestLoopStateHttpRoute
        _,_,_,authority,_,_,_,_,touched,_,stamp=selected
        if stamp is None:return None
        def check(ctx):
            TestLoopStateHttpRoute._portfolio(ctx)
            if ((ctx.original.account,ctx.original.consent)!=authority
                    or TestLoopStateHttpRoute._delivery_stamp(ctx)!=stamp):
                raise PermissionError('original admitted selection changed before reservation')
            ctx.original.touched.update(touched);ctx.live();self._gate()
        return check

    def _completion_release_check(self,worker,selected,released):
        from .miray_closed_loop_state_http_test import TestLoopStateHttpRoute
        context,_,operation,authority,_,_,source_stamp,outputs,touched,_,_=selected
        def release(ctx):
            # Called only by the completed worker's fresh post-commit release,
            # after exact quota/full-source/touched checks. Add original selection
            # protection here so a second identical release transaction is absent.
            if ((ctx.original.account,ctx.original.consent)!=authority
                    or TestLoopStateHttpRoute._delivery_stamp(ctx,excluded_records=outputs,
                        excluded_operation=operation.operation_ref)!=source_stamp):
                raise PermissionError('original selected sources changed before delivery')
            ctx.original.touched.update(touched);ctx.live()
            released.append({**context,'mode':'original'})
        return release

    def handle(self,event):
        try:self._gate()
        except Exception:return _response(503,{'code':'route_not_available'})
        if not isinstance(event,dict):return _response(400,{'code':'invalid_request'})
        rc=event.get('requestContext');http=rc.get('http') if isinstance(rc,dict) else None
        action=next((k for k,r in self.config['routes'].items() if isinstance(http,dict)
            and http.get('method')==r['method'] and event.get('rawPath')==r['path']),None)
        if (action is None or event.get('rawQueryString','') or event.get('queryStringParameters') not in (None,{})
                or event.get('isBase64Encoded',False) is not False):return _response(404,{'code':'not_found'})
        headers=event.get('headers')
        def header(name):return [v for k,v in headers.items() if str(k).lower()==name] if isinstance(headers,dict) else []
        tokens=header('authorization');token=tokens[0][7:] if len(tokens)==1 and isinstance(tokens[0],str) and tokens[0].startswith('Bearer ') else ''
        if re.fullmatch(r'[A-Za-z0-9_-]{32,200}',token) is None:return _response(401,{'code':'session_required'})
        body=event.get('body');payload=None
        if action=='read':
            if body not in (None,''):return _response(400,{'code':'invalid_request'})
        else:
            if header('content-type')!=['application/json'] or not isinstance(body,str):return _response(400,{'code':'invalid_request'})
            try:
                if not 0<len(body.encode('utf-8'))<=self.config['max_request_bytes']:return _response(413,{'code':'invalid_request'})
                payload=parse_auth_json(body)
                resuming = set(payload) == {'version','target_ref','resume'}
                if resuming:
                    if payload['resume'] is not True: raise ValueError('explicit resume required')
                else: _exact(payload,{'version','target_ref','answers','routine_observation'})
                if payload['version']!=self.config['version'] or re.fullmatch(r'sha256:[0-9a-f]{64}',payload['target_ref']) is None:
                    raise ValueError('exact target correlation required')
                if not resuming: parse_review_intake_answers(payload['answers'])
            except (ValueError,TypeError,UnicodeError):return _response(400,{'code':'invalid_request'})
        try:participant=require_server_participant_context(self.verify_session(token))
        except (PermissionError,ValueError):return _response(401,{'code':'session_required'})
        except Exception:return _response(503,{'code':'temporarily_unavailable'})
        try:
            def guard():
                try:current=require_server_participant_context(self.verify_session(token))
                except (ValueError,PermissionError) as exc:raise _SessionEnded('original bearer ended') from exc
                if current.participant_id!=participant.participant_id:raise _SessionEnded('original bearer ended')
                return True
            auth=dict(participant=participant,sensitive_consent=self.verify_sensitive_consent(participant))
            worker=self._request_worker(guard)
            if action=='read':
                final,value=self._selected_read(worker,auth)
            else:
                selected=self._selected_submit(worker,auth,payload)
                if selected is None:
                    return _response(409,{'code':'target_changed'})
                context,state,operation,authority,request,admitted,_,_,_,changed,_=selected
                released=[];release_check=self._completion_release_check(worker,selected,released)
                if changed:
                    value=dict(status='deferred',quota_status=None,result=None,reason='portfolio_changed',
                        evaluation_scope=self.config['scope'],execution_attested=False)
                elif action=='submit' and payload.get('resume') is True:
                    value=worker.resume(**auth,operation=operation,snapshot_ref=state['ref'],
                        previous_decision_ref=context['previous_decision_ref'],_release_check=release_check)
                elif action=='submit' and admitted is not None:
                    value=worker.run(**auth,operation=operation,snapshot_ref=state['ref'],
                        previous_decision_ref=context['previous_decision_ref'],request=request,
                        **deepcopy(self.review),_admitted=admitted,_release_check=release_check,
                        _reservation_check=self._reservation_check(selected))
                elif action=='submit' and worker._tx(auth,lambda ctx:worker._status(ctx,operation),authority) is None:
                    if request is None:
                        value=dict(status='deferred',quota_status=None,result=None,reason='full_intake_required',
                            evaluation_scope=self.config['scope'],execution_attested=False)
                    else:value=worker.run(**auth,operation=operation,snapshot_ref=state['ref'],
                        previous_decision_ref=context['previous_decision_ref'],request=request,**deepcopy(self.review),_release_check=release_check)
                # An existing submission is recovered by the protected read below.
                else:value=None
                # A completed mutation may turn initial/next into original. Only
                # its mode may advance; the original target/account/parents stay fixed.
                final=released[0] if len(released)==1 and value is not None and value['status']=='completed' else None
                if final is None:
                    final,_,final_op,final_authority,_=self._selection(worker,auth)
                    if (final_authority!=authority or final_op.operation_ref!=operation.operation_ref
                            or {k:v for k,v in context.items() if k!='mode'}!={k:v for k,v in final.items() if k!='mode'}):
                        raise PermissionError('original target changed before delivery')
            if value is not None and value['status'] in ('deferred','not_dispatched'):
                value['result']=None
            elif action!='read' and (value is None or value['status']!='completed'):
                value=worker.read(**auth,operation=operation)
            # A completed mutation has already read back its exact result and
            # passed fresh post-commit release; final selection above is fresh.
            # Do not decrypt/revalidate the full result a second time.
            guard();self._gate()
            response=dict(version=self.config['version'],context=final,**value)
            if len(_json(response))>self.config['max_response_bytes']:raise ValueError('bounded original worker response required')
        except _SessionEnded:return _response(401,{'code':'session_required'})
        except PermissionError:
            # A crypto authority callback may intentionally collapse exception
            # types. Recheck the bearer without retrying any sensitive operation.
            try:guard()
            except _SessionEnded:return _response(401,{'code':'session_required'})
            except Exception:return _response(503,{'code':'temporarily_unavailable'})
            return _response(403,{'code':'consent_or_selection_required'})
        except (ValueError,TypeError):return _response(400,{'code':'invalid_request'})
        except Exception:return _response(503,{'code':'temporarily_unavailable'})
        return _response(200,response)


class TestLoopWorkerHttpRoute(_LoopWorkerHttpRoute):
    """Trusted injected server composition only; never a default runtime import."""
    def __init__(self, worker, *, verify_session, verify_sensitive_consent,
                 catalog, manifest, expected_manifest_digest, deployment_context):
        if (type(worker) is not TestLoopRoutineWorker or deployment_context!='aws_test'
                or not callable(verify_session) or not callable(verify_sensitive_consent)):
            raise PermissionError('exact original TEST HTTP worker required')
        self.worker=worker;self.verify_session=verify_session;self.verify_sensitive_consent=verify_sensitive_consent
        self.config=deepcopy(load('miray_closed_loop_worker_http_test'));self.digest=contract_sha256()
        self._held_review=HeldLoopEngineReview(catalog=catalog,manifest=manifest,expected_manifest_digest=expected_manifest_digest)
        self._original_review=self._held_review;self._gate()
        review=self.review
        verify_review(review['manifest'],review['catalog'],expected_digest=review['expected_manifest_digest'])

    def _gate(self):
        c=self.config;self.worker._gate()
        if (load('miray_closed_loop_worker_http_test')!=c or contract_sha256()!=self.digest
                or c['scope']!='aws_test_candidate_not_applied'
                or any(c[k] is not False for k in ('runtime_enabled','runtime_registered','automatic_retry',
                    'automatic_poll','registration_confirms_actual_use'))
                or any(self.worker.domain.records.environment.get(k)!=v for k,v in c['required_environment'].items())
                or self.worker.domain.records.environment.get(c['contract_environment_variable'])!=self.digest):
            raise PermissionError('exact original HTTP attestation required')
        self._require_review()

    def _request_worker(self, guard):
        # New per-request instance; never change a shared store's callback.
        original=self.worker.domain.records
        from .miray_closed_loop_envelope_store_test import LockBoundLoopBearerVerifier
        verifier=getattr(self.verify_session,'__self__',None)
        if type(verifier) is not LockBoundLoopBearerVerifier:verifier=None
        def authority():
            self._gate()
            if original.request_authority is not None and original.request_authority() is not True:
                raise PermissionError('original server composition ended')
            return guard()
        records=TestLoopEnvelopeRecordStore(original.execute,original.begin,original.commit,original.rollback,
            deployment_context='aws_test',environment=original.environment,client_factory=original.client_factory,
            mode=original.mode,request_authority=authority,locked_session_verifier=verifier)
        domain=TestDomainLoopStore(records,deployment_context='aws_test')
        return TestLoopRoutineWorker(domain,self.worker.freemium,deployment_context='aws_test')

    def _guarded_reservation_available(self):
        # This composition owns separate writer/reserver transactions. Holding
        # the existing history lock through reservation must not nest two
        # transactions on an unreviewed shared connection.
        from tools.p3_a05_loop_joined_request_test import RequestLoopDataApi
        return type(getattr(self.worker.domain.records.execute,'__self__',None)) is RequestLoopDataApi
