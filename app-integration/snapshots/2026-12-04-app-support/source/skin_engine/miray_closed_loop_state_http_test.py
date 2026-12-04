"""Held original TEST state/action/followup HTTP, using no synthetic store.

Account/consent/portfolio/instances/decision parents are server-owned. Pure
legacy event and UI semantics are shared without activating their runtimes.
"""
from copy import deepcopy
import hashlib
import json
import re
import secrets

from .app_auth_json import parse_auth_json
from .app_participant_context import require_server_participant_context
from .app_routine_portfolio import CONTRACT_VERSION,validate_portfolio
from .app_routine_portfolio_route import _response
from .config_loader import load
from .miray_closed_loop import _exact,_json,_time
from .miray_closed_loop_portfolio_review import project_usage_instances
from .miray_closed_loop_ui_review import project_closed_loop_ui_episode
from .miray_closed_loop_worker_http_test import TestLoopWorkerHttpRoute,_SessionEnded
from .miray_skin_state import validate_skin_state


def contract_sha256():
    from .miray_closed_loop_worker_http_test import contract_sha256 as worker_http_digest
    return hashlib.sha256(_json([load('miray_closed_loop_state_http_test'),worker_http_digest(),
        load('miray_closed_loop_ui'),load('miray_skin_state'),load('miray_closed_loop_instances')])).hexdigest()


def _ref(value):return 'sha256:'+hashlib.sha256(_json(value)).hexdigest()


def _validation_location(error):
    """Numeric code location only: never exception text, locals or member data.

    This route is held behind its original TEST attestation. Diagnostics must
    not change its response, authorization, transactions or retry behavior.
    """
    modules = ('miray_closed_loop_state_http_test.py', 'miray_closed_loop_worker_http_test.py',
        'miray_closed_loop_worker_test.py', 'miray_closed_loop_domain_test.py',
        'miray_closed_loop.py', 'miray_closed_loop_ui_review.py',
        'app_routine_portfolio.py', 'miray_skin_state.py', 'consumer_contract.py',
        'miray_closed_loop_envelope_store_test.py', 'miray_closed_loop_kms_test.py',
        'miray_closed_loop_portfolio_review.py')
    try:
        module = line = 0
        trace = error.__traceback__
        while trace is not None:
            name = trace.tb_frame.f_code.co_filename.replace('\\', '/').rsplit('/', 1)[-1]
            if name in modules and 0 < trace.tb_lineno < 10000:
                module, line = modules.index(name) + 1, trace.tb_lineno
            trace = trace.tb_next
        print('P3_A05_STATE_VALIDATION_V1 ' + json.dumps(
            dict(module=module, line=line, kind=3 if isinstance(error, PermissionError) else 1 if isinstance(error, ValueError) else 2),
            separators=(',', ':')))
    except Exception:
        pass


class _LoopStateHttpRoute:
    """Shared original state/action semantics; no runtime authority."""
    @staticmethod
    def _portfolio(ctx):
        o=ctx.original
        o.query('SELECT pg_advisory_xact_lock(hashtextextended(:lock_key,0))',{'lock_key':'portfolio:'+o.account})
        rows=o.query('SELECT contract_version,revision,payload FROM service.app_routine_portfolio WHERE account_ref=:account',{'account':o.account})
        if len(rows)>1:raise ValueError('one current original portfolio required')
        if not rows:return dict(portfolio_revision=0,portfolio=dict(version=CONTRACT_VERSION,products=[],periods={'am':[],'pm':[]}))
        r=rows[0]
        # Data API JSONB is a JSON string; psycopg review rows are objects.
        # Bound raw bytes before strict decoding, then keep all row checks.
        if isinstance(r['payload'],str):
            if len(r['payload'].encode())>load('miray_closed_loop_portfolio')['max_portfolio_bytes']:
                raise ValueError('bounded original portfolio JSON required')
            r={**r,'payload':parse_auth_json(r['payload'])}
        if (type(r['revision'])is not int or r['revision']<0 or not isinstance(r['payload'],dict)
                or r['contract_version']!=r['payload'].get('version')
                or len(_json(r['payload']))>load('miray_closed_loop_portfolio')['max_portfolio_bytes']):
            raise ValueError('exact bounded original portfolio required')
        return dict(portfolio_revision=r['revision'],portfolio=validate_portfolio(deepcopy(r['payload'])))

    def _capture(self,ctx,worker,auth):
        o=ctx.original;c=self.config;current=self._portfolio(ctx)
        rows=o.query('''SELECT e.record_ref FROM care_sensitive.app_closed_loop_event e
            JOIN care_sensitive.app_history_record r USING(record_ref)
            WHERE r.account_ref=:account AND r.consent_ref=:consent LIMIT 1''',
            dict(account=o.account,consent=o.consent))
        if not rows:
            unresolved=o.query("SELECT operation_ref FROM service.app_quota_usage WHERE account_ref=:account AND feature='routine_review' AND status IN ('reserved','completed') LIMIT 1",{'account':o.account})
            retained=o.query('''SELECT e.record_ref FROM care_sensitive.app_loop_envelope_record e
                JOIN care_sensitive.app_history_record r USING(record_ref)
                WHERE r.account_ref=:account AND r.consent_ref=:consent LIMIT 1''',dict(account=o.account,consent=o.consent))
            if unresolved or retained:raise PermissionError('retained original work requires explicit recovery')
            state=None;episode=None;mode='registration';head=None
            entry=None
        else:
            # Selection validates the entire original lineage and refuses old
            # cipher/missing/expired/branched/foreign operation histories.
            event_cache={};episodes={}
            selected,state,operation,authority,selected_current=self.http._selection(worker,auth,transaction=ctx,event_cache=event_cache,episode_cache=episodes,current_portfolio=current)
            entry=(selected,operation,authority,event_cache,selected_current)
            if selected['mode']=='initial':episode=None;mode='registration';head=None
            else:
                head=(selected['previous_decision_ref'] if selected['mode']=='next'
                    else worker._refs(o.account,operation)['decision'])
                episode=episodes[head];mode='episode'
        context=dict(target_ref=_ref([c['purpose'],c['version'],o.account,o.consent,
            mode,head,current]),mode=mode,portfolio_revision=current['portfolio_revision'])
        return dict(context=context,current=current,state=state,episode=episode,head=head,entry=entry)

    @staticmethod
    def _delivery_stamp(ctx, *, excluded_records=(), excluded_operation=None):
        # Compare the complete protected source set after commit, including
        # additions/deletions and links, without decrypting the graph twice.
        # Only SHA-256 digests leave SQL; no payload is logged or returned.
        # Fresh live()/touched checks separately enforce clock-based expiry.
        if (type(excluded_records) is not tuple or len(excluded_records) not in (0,3)
                or len(set(excluded_records))!=len(excluded_records)
                or any(re.fullmatch(r'sha256:[0-9a-f]{64}',r) is None for r in excluded_records)
                or (excluded_operation is not None and re.fullmatch(r'sha256:[0-9a-f]{64}',excluded_operation) is None)
                or bool(excluded_records)!=(excluded_operation is not None)):
            raise PermissionError('exact original worker output exclusions required')
        o=ctx.original
        rows=o.query('''WITH source_rows AS (
            SELECT 'record' AS source, jsonb_build_array(r.record_ref,r.account_ref,
                r.consent_ref,r.category,encode(sha256(r.payload_ciphertext),'hex'),
                r.encryption_key_ref,r.first_collected_at::text,r.delete_after::text,r.state,
                e.scope,e.kind,e.binding_sha256,e.crypto_contract_sha256,e.store_contract_sha256,
                e.sealed_collected_at::text,e.sealed_delete_after::text,d.kind,d.decision_ref) AS value
            FROM care_sensitive.app_history_record r
            LEFT JOIN care_sensitive.app_loop_envelope_record e USING(record_ref)
            LEFT JOIN care_sensitive.app_closed_loop_event d USING(record_ref)
            WHERE r.account_ref=:account AND r.consent_ref=:consent
              AND r.record_ref NOT IN (SELECT jsonb_array_elements_text(CAST(:excluded AS jsonb)))
            UNION ALL
            SELECT 'parent',jsonb_build_array(p.child_ref,p.parent_ref,p.parent_kind)
            FROM care_sensitive.app_closed_loop_parent p
            JOIN care_sensitive.app_history_record r ON r.record_ref=p.child_ref
            WHERE r.account_ref=:account AND r.consent_ref=:consent
              AND p.child_ref NOT IN (SELECT jsonb_array_elements_text(CAST(:excluded AS jsonb)))
            UNION ALL
            SELECT 'quota',jsonb_build_array(operation_ref,feature,status,created_at::text,settled_at::text)
            FROM service.app_quota_usage WHERE account_ref=:account AND feature='routine_review'
              AND (CAST(:operation AS text) IS NULL OR operation_ref<>:operation)
            UNION ALL
            SELECT 'portfolio',jsonb_build_array(contract_version,revision,payload)
            FROM service.app_routine_portfolio WHERE account_ref=:account
        ), digests AS (
            SELECT source,encode(sha256(convert_to(value::text,'UTF8')),'hex') AS digest FROM source_rows
        ) SELECT encode(sha256(convert_to(COALESCE(string_agg(source || ':' || digest,
            ',' ORDER BY source,digest),''),'UTF8')),'hex') AS digest FROM digests''',
            dict(account=o.account,consent=o.consent,excluded=json.dumps(excluded_records),operation=excluded_operation))
        if (len(rows)!=1 or not isinstance(rows[0].get('digest'),str)
                or re.fullmatch(r'[0-9a-f]{64}',rows[0]['digest']) is None):
            raise PermissionError('exact protected source stamp required')
        return rows[0]['digest']

    @staticmethod
    def _unregistered_products(captured,include_current_use=False,confirmation_modes=None):
        """Current additions needing explicit use evidence, never auto-identities."""
        e=captured['episode']
        if not e:return None
        products=captured['current']['portfolio']['products']
        baseline=e['state']['payload']['usage_instances']
        known=set(baseline)
        for event in e['actual_actions']:
            after=event['payload']['after']
            if after:known.add(after['product_id'])
        # Validate known continuity too. A conflict in old actions must not be
        # disguised as a newly added product or repaired by this narrow flow.
        instances=project_usage_instances(e,{'products':[p for p in products if p['id'] in known]})
        missing=[{k:p[k]for k in ('id','name','frequency')}for p in products
            if p['id'] not in instances and p['id'] not in baseline]
        linked=set(e['followups'][-1]['payload']['actual_action_refs'])if e['followups']else set()
        confirmations=[dict(ref=a['ref'],product_id=a['payload']['after']['product_id'],
            frequency=a['payload']['after']['frequency'],effective_from=a['payload']['effective_from'],
            **({'action_type':a['payload']['action_type']}if include_current_use else {}))
            for a in e['actual_actions']if a['ref']not in linked and a['payload']['action_type']in ('product_added','current_use_confirmed')]
        value=dict(decision_ref=e['decision']['ref'],decision_at=e['decision']['collected_at'],products=missing,
            confirmations=confirmations)
        if include_current_use:value['confirmation_modes']=deepcopy(confirmation_modes if confirmation_modes is not None else load('miray_closed_loop_state_http_test')['product_confirmation_modes'])
        return value

    def _view(self,ctx,captured,include_products=False,include_current_use=False):
        state=captured['state'];episode=captured['episode']
        # Diagnose the same pure continuity guard on an explicit read, before
        # asking for another state submission. No extra DB call or write and
        # no response change: failed continuity still cannot mint identities.
        entry=captured['entry']
        if (episode and entry and entry[0]['mode']=='next'
                and any(captured['current'][k]!=state['payload'][k] for k in captured['current'])):
            try:
                project_usage_instances(episode,captured['current']['portfolio'])
            except (ValueError,TypeError) as error:
                _validation_location(error)
        projected_episode=episode
        if episode and episode['followups']:
            # A later addition belongs to the next explicit observation; never
            # attach it retroactively to a previously saved followup summary.
            linked=set(episode['followups'][-1]['payload']['actual_action_refs'])
            projected_episode={**episode,'actual_actions':[a for a in episode['actual_actions']if a['ref']in linked]}
        value=dict(version=self.config['version'],context=captured['context'],
            snapshot=(dict(snapshot_ref=state['ref'],observation=state['payload']['observation'])
                if state is not None else None),
            episode=(project_closed_loop_ui_episode(projected_episode,captured['current']['portfolio_revision'],
                domain_policy=ctx.config,ui_policy=self.ui) if episode else None),
            evaluation_scope=self.config['scope'],execution_attested=False)
        if include_products:value['unregistered_products']=self._unregistered_products(captured,include_current_use,self.config['product_confirmation_modes'])
        return value

    def _entry_view(self,ctx,captured,worker,include_products=False,include_current_use=False):
        # One original transaction selects the state and restores its worker
        # view. The same fresh post-commit source stamp covers both, including
        # every decrypted result record and quota status. Never dispatch here.
        view=self._view(ctx,captured,include_products,include_current_use)
        entry=captured['entry']
        if entry is None:
            view['worker_view']=None
        else:
            selected,operation,authority,events,current=entry
            value,read_authority,_=worker._read_view(ctx,operation,cache=events)
            value=self.http._portfolio_view(value,captured['state'],current)
            if read_authority!=authority:
                raise PermissionError('original combined entry authority changed')
            response=dict(version=self.http.config['version'],context=selected,**value)
            if len(_json(response))>self.http.config['max_response_bytes']:
                raise ValueError('bounded original entry worker response required')
            view['worker_view']=response
        return view

    def _event(self,ctx,request,kind,decision=None):
        uid=request['request_id']
        if not isinstance(uid,str)or re.fullmatch(r'[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}',uid)is None:
            raise ValueError('explicit random request UUID required')
        return _ref([self.config['purpose'],self.config['version'],ctx.original.account,
            ctx.original.consent,decision,kind,uid])

    def _register(self,ctx,captured,request):
        _exact(request,{'request_id','expected_portfolio_revision','observation'})
        observation=validate_skin_state(deepcopy(request['observation']))
        if (captured['context']['mode']!='registration' or observation['kind']!='baseline'
                or any(observation[k]=='not_asked' for k in ('concern_presence','discomfort_presence'))
                or type(request['expected_portfolio_revision'])is not int
                or request['expected_portfolio_revision']!=captured['current']['portfolio_revision']):
            raise ValueError('explicit two-question initial state/current revision required')
        ref=self._event(ctx,request,'snapshot');old=captured['state']
        if old is not None:
            if old['ref']!=ref or old['payload']['observation']!=observation:
                raise ValueError('registration cannot replace original state')
            return
        payload={**captured['current'], 'source':'onboarding','observation':observation,
            'usage_instances':{p['id']:'sha256:'+secrets.token_hex(load('miray_closed_loop_instances')['new_instance_bytes'])
                for p in captured['current']['portfolio']['products']}}
        # Registration identity is provenance only, never an actual action.
        ctx.append(event_ref=ref,kind='snapshot',payload=payload)

    def _actual(self,ctx,captured,request):
        if isinstance(request,dict) and 'action_type' in request:
            return self._added(ctx,captured,request)
        _exact(request,{'version','decision_ref','request_id','recommendation_id','frequency','effective_from'})
        e=captured['episode']
        if e is None or request['version']!=self.ui['version']or request['decision_ref']!=captured['head']:
            raise ValueError('current original episode confirmation required')
        rec=ctx._recommendation(e['decision']['payload'],request['recommendation_id'])
        if rec['namespace']!='routine'or rec['action_type']not in self.ui['supported_actual_use_actions']or rec['target_id']is None:
            raise ValueError('separate reviewed action input required')
        p=e['state']['payload'];product=next(x for x in p['portfolio']['products']if x['id']==rec['target_id'])
        frequency=request['frequency']
        if frequency in self.ui['unconfirmed_values']:
            if request['effective_from']is not None:raise ValueError('unconfirmed use has no action time')
            kind='actual_use_response';payload=dict(decision_ref=captured['head'],recommendation_id=rec['id'],response=frequency)
        else:
            if frequency not in self.ui['frequency_values']or product['frequency']not in self.ui['frequency_values']:
                raise ValueError('explicit known before/after required')
            before=dict(product_id=product['id'],frequency=product['frequency'],usage_instance_ref=p['usage_instances'][product['id']])
            action=('kept' if frequency==before['frequency']else 'product_paused' if frequency=='0'
                else 'product_resumed' if before['frequency']=='0'else 'frequency_changed')
            kind='actual_action';payload=dict(decision_ref=captured['head'],recommendation_id=rec['id'],action_type=action,
                before=before,after={**before,'frequency':frequency},effective_from=request['effective_from'],confirmation_source='user_explicit')
        ref=self._event(ctx,request,kind,captured['head'])
        existing=next((x for x in e['actual_actions']+e['use_responses']if x['ref']==ref),None)
        if existing is None:
            view=self._view(ctx,captured)['episode']
            if e['followups']or rec['id']not in {q['recommendation_id']for q in view['actual_use_questions']}:
                raise ValueError('original use already answered or followup completed')
        ctx.append(event_ref=ref,kind=kind,payload=payload)

    def _unstarted_refresh(self,ctx,captured):
        """Existing next-input guard; old admission/results remain immutable."""
        e=captured['episode'];selected,operation,_,_,current=captured['entry']
        if selected['mode']!='next':
            raise PermissionError('original unstarted next selection required')
        if self.http.worker._status(ctx,operation) is not None:
            raise ValueError('started next operation cannot replace its fixed state')
        if all(current[k]==e['next_state']['payload'][k] for k in current):
            raise ValueError('unchanged original followup already completed')
        outputs=self.http.worker._refs(ctx.original.account,operation)
        retained=ctx.original.query('''SELECT record_ref FROM care_sensitive.app_history_record
            WHERE record_ref IN (SELECT jsonb_array_elements_text(CAST(:refs AS jsonb)))''',{'refs':json.dumps(list(outputs.values()))})
        if retained:
            if (not self.http._guarded_reservation_available()
                    or retained!=[{'record_ref':outputs['admission']}]):
                raise PermissionError('retained original output cannot be retargeted')
            self.http.worker._admission(ctx,operation,e['next_state'],captured['head'])

    def _added(self,ctx,captured,request):
        """User-confirmed addition only; no registration/purchase inference."""
        _exact(request,{'version','decision_ref','request_id','action_type','product_id',
            'frequency','effective_from','expected_portfolio_revision'})
        e=captured['episode']
        if (e is None or request['version']!=self.ui['version']
                or request['decision_ref']!=captured['head'] or request['action_type']not in ('product_added','current_use_confirmed')
                or type(request['expected_portfolio_revision'])is not int
                or request['expected_portfolio_revision']!=captured['current']['portfolio_revision']
                or request['frequency'] not in [str(n)for n in range(1,8)]):
            raise ValueError('explicit active product addition/current revision required')
        current_use=request['action_type']=='current_use_confirmed'
        # Null means no supplied/inferred use-start date. Only the explicit
        # present-use action is timestamped with the authoritative server clock.
        if current_use and request['effective_from']is not None:
            raise ValueError('current use must not claim a historical start')
        ref=self._event(ctx,request,'actual_action',captured['head'])
        existing=next((x for x in e['actual_actions']if x['ref']==ref),None)
        product=next((p for p in captured['current']['portfolio']['products']if p['id']==request['product_id']),None)
        if product is None or product['frequency']!=request['frequency']:
            raise ValueError('registered frequency and explicitly confirmed use must agree')
        if existing is None:
            if request['product_id'] not in {p['id']for p in self._unregistered_products(captured)['products']}:
                raise ValueError('only an unconfirmed current addition can be recorded')
            if e['followups']:self._unstarted_refresh(ctx,captured)
        payload=dict(decision_ref=captured['head'],recommendation_id=None,action_type=request['action_type'],before=None,
            after=dict(product_id=product['id'],frequency=request['frequency'],
                usage_instance_ref=(existing['payload']['after']['usage_instance_ref']if existing and existing['payload']['after']
                    else 'sha256:'+secrets.token_hex(load('miray_closed_loop_instances')['new_instance_bytes']))),
            effective_from=(existing['payload']['effective_from']if existing else ctx.original.now.isoformat())if current_use else request['effective_from'],confirmation_source='user_explicit')
        # Domain validation checks time, decision ownership and immutable replay.
        # The old followup does not acquire this new action until a new explicit
        # state observation is appended after it. No quota or engine work here.
        ctx.append(event_ref=ref,kind='actual_action',payload=payload)

    def _followup(self,ctx,captured,request):
        _exact(request,{'version','decision_ref','request_id','observation','expected_portfolio_revision','other_changes'})
        e=captured['episode'];observation=validate_skin_state(deepcopy(request['observation']))
        if (e is None or request['version']!=self.ui['version']or request['decision_ref']!=captured['head']
                or observation['kind']!='checkin'or request['other_changes']!=self.ui['other_changes_default']
                or any(observation[k]=='not_asked'for k in ('concern_presence','discomfort_presence'))
                or type(request['expected_portfolio_revision'])is not int
                or request['expected_portfolio_revision']!=captured['current']['portfolio_revision']):
            raise ValueError('two explicit followup answers/current revision required')
        snapshot=self._event(ctx,request,'snapshot',captured['head']);follow=self._event(ctx,request,'followup',captured['head'])
        existing=next((x for x in e['followups']if x['ref']==follow),None)
        if existing:
            old=ctx.read(snapshot,'snapshot')['payload']
            if old['observation']!=observation or old['portfolio_revision']!=request['expected_portfolio_revision']:
                raise ValueError('followup cannot overwrite original input')
            return
        deadline=None
        if e['followups']:
            self._unstarted_refresh(ctx,captured)
            if _time(observation['observed_at'])<=max(_time(x['collected_at']) for x in e['followups']+[e['next_state']]):
                raise ValueError('explicit refreshed state must follow the previous followup')
            deadline=min((_time(x['delete_after']) for x in e['followups']+[e['next_state']] if x['delete_after']),default=None)
        # Explicit use may preserve identities, but a portfolio edit alone may
        # not create new bottle/actual-use facts. Pure continuity checks reject it.
        instances=project_usage_instances(e,captured['current']['portfolio'])
        for event in e['actual_actions']:
            after=event['payload']['after']
            current=next((p for p in captured['current']['portfolio']['products']if after and p['id']==after['product_id']),None)
            if after and current and after['frequency']!=current['frequency']:
                raise ValueError('reconcile registered frequency with explicit use before followup')
        if _time(observation['observed_at'])<max([_time(e['decision']['collected_at'])]+[_time(x['collected_at'])for x in e['actual_actions']]):
            raise ValueError('fresh state must follow its own confirmed actions')
        ctx.append(event_ref=snapshot,kind='snapshot',payload={**captured['current'],
            'usage_instances':instances,'source':'followup','observation':observation},existing_expires_at=deadline)
        ctx.append(event_ref=follow,kind='followup',payload=dict(decision_ref=captured['head'],
            actual_action_refs=[x['ref']for x in e['actual_actions']],next_snapshot_ref=snapshot,other_changes=request['other_changes']),existing_expires_at=deadline)

    def handle(self,event):
        try:self._gate()
        except Exception:return _response(503,{'code':'route_not_available'})
        if not isinstance(event,dict):return _response(400,{'code':'invalid_request'})
        rc=event.get('requestContext');http=rc.get('http')if isinstance(rc,dict)else None
        action=next((k for k,r in self.config['routes'].items()if isinstance(http,dict)
            and http.get('method')==r['method']and event.get('rawPath')==r['path']),None)
        if action is None or event.get('rawQueryString','')or event.get('queryStringParameters')not in (None,{})or event.get('isBase64Encoded',False)is not False:
            return _response(404,{'code':'not_found'})
        headers=event.get('headers')
        def header(name):return [v for k,v in headers.items()if str(k).lower()==name]if isinstance(headers,dict)else []
        tokens=header('authorization');token=tokens[0][7:]if len(tokens)==1 and isinstance(tokens[0],str)and tokens[0].startswith('Bearer ')else ''
        if re.fullmatch(r'[A-Za-z0-9_-]{32,200}',token)is None:return _response(401,{'code':'session_required'})
        body=event.get('body');payload=None
        if action=='read':
            if body not in (None,''):return _response(400,{'code':'invalid_request'})
        else:
            try:
                if header('content-type')!=['application/json']or not isinstance(body,str):raise ValueError('JSON required')
                if not 0<len(body.encode())<=self.config['max_request_bytes']:return _response(413,{'code':'invalid_request'})
                payload=parse_auth_json(body);_exact(payload,{'version','target_ref','request'})
                if payload['version']!=self.config['version']or re.fullmatch(r'sha256:[0-9a-f]{64}',payload['target_ref'])is None:
                    raise ValueError('exact state correlation required')
            except (ValueError,TypeError,UnicodeError):return _response(400,{'code':'invalid_request'})
        try:participant=require_server_participant_context(self.http.verify_session(token))
        except (PermissionError,ValueError):return _response(401,{'code':'session_required'})
        except Exception:return _response(503,{'code':'temporarily_unavailable'})
        try:
            def guard():
                self._gate()
                try:current=require_server_participant_context(self.http.verify_session(token))
                except (PermissionError,ValueError)as exc:raise _SessionEnded('original bearer ended')from exc
                if current.participant_id!=participant.participant_id:raise _SessionEnded('original bearer changed')
                return True
            auth=dict(participant=participant,sensitive_consent=self.http.verify_sensitive_consent(participant))
            worker=self.http._request_worker(guard)
            def work(ctx):
                before=self._capture(ctx,worker,auth)
                accepted=header('accept')
                include_current_use=accepted in (['application/vnd.poppy.loop-products-v2+json'],
                    ['application/vnd.poppy.loop-entry+json; products=2'])
                include_products=include_current_use or accepted in (['application/vnd.poppy.loop-products+json'],
                    ['application/vnd.poppy.loop-entry+json; products=1'])
                # A read has no mutation to recapture in this transaction.
                # The protected post-commit source comparison below still
                # refreshes authority and checks every source before returning.
                if payload is None:
                    view=(self._entry_view(ctx,before,worker,include_products,include_current_use) if accepted in
                        (['application/vnd.poppy.loop-entry+json'],['application/vnd.poppy.loop-entry+json; products=1'],['application/vnd.poppy.loop-entry+json; products=2'])
                        else self._view(ctx,before,include_products,include_current_use))
                    return view,deepcopy(ctx.original.touched),self._delivery_stamp(ctx),(ctx.original.account,ctx.original.consent)
                if payload['target_ref']!=before['context']['target_ref']:raise PermissionError('original selected state changed')
                if action=='actual' and isinstance(payload['request'],dict) and payload['request'].get('action_type')=='current_use_confirmed' and not include_current_use:
                    raise ValueError('explicit current-use capability negotiation required')
                getattr(self,'_'+{'registration':'register','actual':'actual','followup':'followup'}[action])(ctx,before,payload['request'])
                after=self._capture(ctx,worker,auth)
                return self._view(ctx,after,include_products,include_current_use),deepcopy(ctx.original.touched),self._delivery_stamp(ctx),(ctx.original.account,ctx.original.consent)
            value,touched,stamp,authority=worker._tx(auth,work)
            # Reacquire original locks and verify complete source identity after
            # commit. A lost acknowledgement never repeats a mutation.
            def release(ctx):
                self._portfolio(ctx)
                ctx.original.touched.update(touched);ctx.live()
                if self._delivery_stamp(ctx)!=stamp:
                    raise PermissionError('state advanced before delivery')
            worker._tx(auth,release,authority)
            final=value
            guard();self._gate()
            if len(_json(final))>self.config['max_response_bytes']:raise ValueError('bounded original state response required')
        except _SessionEnded:return _response(401,{'code':'session_required'})
        except PermissionError as error:
            _validation_location(error)
            try:guard()
            except _SessionEnded:return _response(401,{'code':'session_required'})
            except Exception:return _response(503,{'code':'temporarily_unavailable'})
            return _response(403,{'code':'consent_or_selection_required'})
        except (ValueError,TypeError) as error:
            _validation_location(error)
            return _response(400,{'code':'invalid_request'})
        except Exception:return _response(503,{'code':'temporarily_unavailable'})
        return _response(200,final)


class TestLoopStateHttpRoute(_LoopStateHttpRoute):
    def __init__(self,worker_http,*,deployment_context):
        if type(worker_http)is not TestLoopWorkerHttpRoute or deployment_context!='aws_test':
            raise PermissionError('original TEST worker HTTP composition required')
        self.http=worker_http;self.config=deepcopy(load('miray_closed_loop_state_http_test'))
        self.digest=contract_sha256();self.ui=deepcopy(load('miray_closed_loop_ui'));self._gate()

    def _gate(self):
        self.http._gate();c=self.config
        if (load('miray_closed_loop_state_http_test')!=c or contract_sha256()!=self.digest
                or c['scope']!='aws_test_candidate_not_applied'
                or any(c[k]is not False for k in ('runtime_enabled','runtime_registered','automatic_retry',
                    'automatic_poll','registration_confirms_actual_use','portfolio_edit_confirms_actual_use'))
                or any(self.http.worker.domain.records.environment.get(k)!=v for k,v in c['required_environment'].items())
                or self.http.worker.domain.records.environment.get(c['contract_environment_variable'])!=self.digest
                or load('miray_closed_loop_ui')!=self.ui):
            raise PermissionError('original state HTTP attestation required')
