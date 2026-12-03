"""Held TEST full-engine worker over original account, consent and quota SQL.

The new byte store is used directly, without promoting old synthetic adapters.
Only a fresh durable quota reservation dispatches. An uncertain reservation or
completion stays pending until an explicit read or explicit retained-input resume.
Reads never dispatch; resume uses the existing reservation without refund.
No HTTP registration, operating grants, credentials, or deployment.
"""
from copy import deepcopy
import base64
import binascii
import hashlib
import json
from pathlib import Path
import zlib

from .app_account_postgres import PostgresAccountRepository
from .app_auth_json import parse_auth_json
from .app_authenticated_freemium import AuthenticatedFreemiumService
from .app_freemium_postgres import PostgresFreemiumQuotaRepository
from .app_history import _ref
from .app_quota_operation import require_server_quota_operation_context
from .app_routine_portfolio import CONTRACT_VERSION, validate_portfolio
from .config_loader import load
from .consumer_api import _validate_care_request, analyze_care_request
from .consumer_care_delivery import validate_consumer_care_delivery
from .miray_closed_loop import _exact, _json, _time
from .miray_closed_loop_domain_test import TestDomainLoopStore, contract_sha256 as domain_digest, _unique
from .miray_closed_loop_envelope_store_test import _issue_server_loop_record_binding, _text
from .product_entry import validate_observation
from tools.consumer_engine_review import verify_review, review_digest, ROOT, _read, _file
from tools.miray_closed_loop_engine_review import _previous_decision_deferral

_ISSUER = object()


def contract_sha256():
    return hashlib.sha256(_json([load('miray_closed_loop_worker_test'), domain_digest(),
        load('app_freemium'), load('consumer_api'), load('miray_closed_loop_portfolio')])).hexdigest()


class _Prepared:
    __slots__ = ('encoded',)

    def __init__(self, value, *, issuer=None):
        if issuer is not _ISSUER:
            raise TypeError('original trusted worker evidence required')
        object.__setattr__(self, 'encoded', _json(value))

    def __setattr__(self, *_):
        raise AttributeError('worker evidence is immutable')


class _Admitted(_Prepared):
    """Server-only receipt of admission in the caller's locked transaction.

    Contains no authority cache or plaintext. Reservation and resume still use
    fresh transactions; resume reads and requalifies the immutable admission.
    """
    __slots__ = ()


class _LoopRoutineWorker:
    """Shared immutable-input engine/quota algorithm; subclasses own admission."""

    def _tx(self, auth, work, authority=None):
        self._gate()
        def guarded(ctx):
            original = ctx.original
            if authority is not None and (original.account, original.consent) != authority:
                raise PermissionError('original worker account/consent changed')
            value = work(ctx)
            self._gate()
            return value
        return self.domain.transaction(**auth, work=guarded)

    def _refs(self, account, operation):
        return {kind:'sha256:'+hashlib.sha256(_json([self.config['purpose'],
            self.config['version'], kind, account, operation.operation_ref])).hexdigest()
            for kind in ('admission', 'decision', 'result')}

    def _binding(self, scope, ref, operation, snapshot, previous=None, decision=None):
        references = (operation.operation_ref, snapshot)
        if previous is not None: references += (previous,)
        if decision is not None: references += (decision,)
        name = self.domain.records.config['binding_kind_config'][scope]
        return _issue_server_loop_record_binding(scope=scope, record_ref=ref,
            kind=load(name)['purpose'], references=references)

    @staticmethod
    def _decode(encoded):
        return json.loads(encoded, object_pairs_hook=_unique,
            parse_constant=lambda _: (_ for _ in ()).throw(ValueError('finite worker JSON required')))

    def _pack_inputs(self, inputs):
        """Lossless catalog storage; engine still receives the complete catalog."""
        _exact(inputs, {'request', 'catalog', 'manifest', 'expected_manifest_digest'})
        data = _json(inputs['catalog'])
        if len(data) > load('consumer_engine_review')['max_catalog_bytes']:
            raise ValueError('bounded immutable catalog required')
        if self.config['catalog_encoding'] != 'zlib-base64':
            raise ValueError('reviewed catalog encoding required')
        return dict(request=inputs['request'], manifest=inputs['manifest'],
            expected_manifest_digest=inputs['expected_manifest_digest'],
            catalog_uncompressed_bytes=len(data),
            catalog_zlib_base64=base64.b64encode(zlib.compress(data,
                level=self.config['catalog_compression_level'])).decode('ascii'))

    def _unpack_inputs(self, full, schema):
        if schema in self.config['legacy_input_schema_versions']:
            # Existing immutable v1 admissions are read in place, never rewritten.
            _exact(full, {'request', 'catalog', 'manifest', 'expected_manifest_digest'})
            return full
        if schema != self.config['input_schema_version']:
            raise ValueError('reviewed input schema required')
        _exact(full, {'request', 'manifest', 'expected_manifest_digest',
                      'catalog_uncompressed_bytes', 'catalog_zlib_base64'})
        size = full['catalog_uncompressed_bytes']; encoded = full['catalog_zlib_base64']
        if (type(size) is not int or not 0 < size <= load('consumer_engine_review')['max_catalog_bytes']
                or not isinstance(encoded, str) or not 0 < len(encoded) <= self.config['max_input_bytes']):
            raise ValueError('bounded compressed catalog required')
        try:
            compressed = base64.b64decode(encoded, validate=True)
            if base64.b64encode(compressed).decode('ascii') != encoded:
                raise ValueError('canonical catalog encoding required')
            decoder = zlib.decompressobj()
            data = decoder.decompress(compressed, size + 1)
            if (len(data) != size or not decoder.eof or decoder.unused_data or decoder.unconsumed_tail):
                raise ValueError('complete bounded catalog stream required')
            catalog = self._decode(data)
            if not isinstance(catalog, dict) or _json(catalog) != data:
                raise ValueError('canonical complete catalog required')
        except (binascii.Error, zlib.error, UnicodeError) as error:
            raise ValueError('compressed catalog integrity unavailable') from error
        return dict(request=full['request'], catalog=catalog, manifest=full['manifest'],
            expected_manifest_digest=full['expected_manifest_digest'])

    def _status(self, ctx, operation):
        from .miray_closed_loop_envelope_store_test import QUOTA_STATUS_SQL
        ctx.store._gate()
        rows = ctx.original.live_query(QUOTA_STATUS_SQL,
            {'operation':operation.operation_ref})
        if not rows: return None
        if len(rows) != 1 or set(rows[0]) != {'account_ref','feature','status','created_at','settled_at'}:
            raise RuntimeError('original operation integrity failure')
        r = rows[0]
        if r['account_ref'] != ctx.original.account or r['feature'] != operation.feature:
            raise PermissionError('original operation belongs to another account/workflow')
        created = _time(_text(r['created_at']))
        if (created > ctx.original.now or r['status'] not in {'reserved','completed','failed','cancelled','cached'}
                or (r['status']=='reserved' and r['settled_at'] is not None)
                or (r['status']!='reserved' and (r['settled_at'] is None
                    or not created <= _time(_text(r['settled_at'])) <= ctx.original.now))):
            raise RuntimeError('original operation chronology/status invalid')
        return r['status']

    def _portfolio(self, ctx, state):
        # The original save path uses this advisory lock, including missing rows.
        # SELECT FOR SHARE would require UPDATE rights; neither new caller gets
        # those rights just to read a portfolio. Admin writes are not serialized.
        o = ctx.original
        o.query('SELECT pg_advisory_xact_lock(hashtextextended(:lock_key,0))',
            {'lock_key':'portfolio:'+o.account})
        rows = o.query('''SELECT contract_version,revision,payload
            FROM service.app_routine_portfolio WHERE account_ref=:account''', {'account':o.account})
        if len(rows)>1: raise ValueError('portfolio integrity failure')
        if rows:
            r = rows[0]
            if isinstance(r['payload'],str):
                if len(r['payload'].encode()) > load('miray_closed_loop_portfolio')['max_portfolio_bytes']:
                    raise ValueError('bounded original portfolio JSON required')
                r = {**r, 'payload': parse_auth_json(r['payload'])}
            if (type(r['revision']) is not int or not isinstance(r['payload'],dict)
                    or r['contract_version'] != r['payload'].get('version')
                    or len(_json(r['payload'])) > load('miray_closed_loop_portfolio')['max_portfolio_bytes']):
                raise ValueError('bounded consistent original portfolio required')
            portfolio, revision = validate_portfolio(deepcopy(r['payload'])), r['revision']
        else:
            portfolio = dict(version=CONTRACT_VERSION, products=[], periods={'am':[], 'pm':[]})
            revision = 0
        if portfolio != state['portfolio'] or revision != state['portfolio_revision']:
            raise ValueError('current portfolio differs from original fixed snapshot')

    def _qualify(self, ctx, state, inputs, previous, *, current=True, before=None, cache=None):
        if current: self._portfolio(ctx, state['payload'])
        request = deepcopy(inputs['request'])
        if type(request) is not dict or request.get('deployment_context') != 'real_user':
            raise PermissionError('original full real_user intake required by SQL-owned TEST worker')
        _validate_care_request(request, _real_user_consent_gateway=True)
        products = state['payload']['portfolio']['products']
        ids = [p['id'] for p in products]
        if request['confirmed_current_product_ids'] != ids:
            raise ValueError('engine product order differs from original snapshot')
        observation = state['payload']['observation']
        discomfort = {'reported':'yes', 'none_reported':'no'}.get(
            observation['discomfort_presence'], observation['discomfort_presence'])
        frequencies = [dict(product_id=p['id'], days_per_week=int(p['frequency'])
            if p['frequency'] in {str(n) for n in range(8)} else p['frequency']) for p in products]
        supplied = request.get('routine_observation')
        if supplied is not None:
            validate_observation(supplied, ids)
            if supplied['products'] != frequencies or supplied['discomfort'] != discomfort:
                raise ValueError('full intake observation differs from original snapshot')
        reason = None
        if previous is not None:
            prior = ctx.episode(previous, cache, before=before)
            if prior['next_state'] is None or prior['next_state']['ref'] != state['ref']:
                raise ValueError('next engine decision requires original latest followup')
            reason = _previous_decision_deferral(prior)
        for field in ('concern_presence', 'discomfort_presence'):
            if reason is None and observation[field] in {'unknown','not_asked','user_refused'}:
                reason = field+':'+observation[field]
        if supplied is None:
            request['routine_observation'] = dict(version=load('product_entry_flow')['version'],
                products=frequencies, discomfort=discomfort,
                details={'timing':'not_asked','ongoing':'not_asked'} if discomfort=='yes' else None)
        _, _, _, abstained = _validate_care_request(request, _real_user_consent_gateway=True)
        if reason is None and abstained: reason = 'decision_abstained'
        return request, reason

    def _admission(self, ctx, operation, state, previous, inputs=None, *, cache=None):
        o = ctx.original; refs = self._refs(o.account, operation)
        binding = self._binding('admission', refs['admission'], operation, state['ref'], previous)
        if inputs is not None:
            value = dict(schema_version=self.config['input_schema_version'], operation_ref=operation.operation_ref,
                snapshot_ref=state['ref'], previous_decision_ref=previous, full_inputs=self._pack_inputs(inputs))
            encoded = _json(value)
            if len(encoded)>self.config['max_input_bytes']: raise ValueError('bounded original full input required')
            prior = o.query('SELECT record_ref FROM care_sensitive.app_history_record WHERE record_ref=:ref',
                {'ref':refs['admission']})
            if not prior:
                deadlines = [state['delete_after']]
                if previous is not None:
                    prior_episode = ctx.episode(previous, cache)
                    deadlines.append(prior_episode['followups'][-1]['delete_after'])
                deadlines = [_time(d) for d in deadlines if d is not None]
                o.append(binding=binding, plaintext=encoded,
                    existing_expires_at=min(deadlines) if deadlines else None)
        restored = self._decode(o.read(binding=binding))
        _exact(restored, {'schema_version','operation_ref','snapshot_ref','previous_decision_ref','full_inputs'})
        if (restored['operation_ref'] != operation.operation_ref or restored['snapshot_ref'] != state['ref']
                or restored['previous_decision_ref'] != previous):
            raise ValueError('original worker admission binding differs')
        full = self._unpack_inputs(restored['full_inputs'], restored['schema_version'])
        _exact(full, {'request','catalog','manifest','expected_manifest_digest'})
        if (review_digest(full['manifest']) != full['expected_manifest_digest']
                or hashlib.sha256(_json(full['catalog'])).hexdigest() != full['manifest']['catalog_sha256']):
            raise ValueError('retained original engine/catalog manifest differs')
        if inputs is not None and full != inputs:
            raise ValueError('original admitted input cannot be replaced')
        return full

    def _engine(self, request, inputs):
        # Current SQL authority is rechecked immediately before and after this
        # complete consumer engine. The private gate is never a client claim.
        verify_review(inputs['manifest'], inputs['catalog'], expected_digest=inputs['expected_manifest_digest'])
        for relative in inputs['manifest']['source_sha256']:
            if relative.startswith('skin_engine/config/') and relative.endswith('.json'):
                if _json(load(Path(relative).stem)) != _json(_read(_file(ROOT, relative))):
                    raise ValueError('loaded engine config differs from frozen disk')
        result = analyze_care_request(request, catalog=inputs['catalog'], _real_user_consent_gateway=True)
        self._result(result)
        verify_review(inputs['manifest'], inputs['catalog'], expected_digest=inputs['expected_manifest_digest'])
        return result

    @staticmethod
    def _result(value):
        c = load('consumer_api')
        _exact(value, {'api_schema_version','deployment_context','persistence','result'})
        if (value['deployment_context']!='real_user' or value['persistence']!='none'
                or value['api_schema_version']!=c['request_schema_version']
                or value['result'].get('schema_version')!=c['care_response_schema_version']):
            raise ValueError('original full engine response required')
        validate_consumer_care_delivery(value['result'])
        palette = [s for s in value['result']['sections'] if s['type']=='ingredient_plan']
        if len(palette)!=1 or len(palette[0]['items'])!=6:
            raise ValueError('complete six-ingredient engine palette required')

    def _decision(self, state, result, inputs, previous, ref):
        policy = load('miray_closed_loop')
        items = next(s for s in result['result']['sections'] if s['type']=='current_products')['items']
        ids = [p['id'] for p in state['payload']['portfolio']['products']]
        if [item['product_id'] for item in items] != ids:
            raise ValueError('complete engine assessments differ from snapshot')
        actions = [(i['product_id'],policy['legacy_engine_action_mapping'][i['decision']]) for i in items]
        if not actions: actions = [(None,'DEFER')]
        return dict(snapshot_ref=state['ref'], previous_decision_ref=previous, followup_due_at=None,
            versions=dict(engine='sha256:'+inputs['expected_manifest_digest'],
                catalog='sha256:'+inputs['manifest']['catalog_sha256'],
                policy='sha256:'+hashlib.sha256(_json(policy)).hexdigest()),
            recommendations=[dict(id='sha256:'+hashlib.sha256(_json([ref,target,action])).hexdigest(),
                namespace='routine', action_type=action,target_id=target,
                target_frequency_days_per_7=None,status='proposed') for target,action in actions])

    def _complete(self, auth, operation, prepared, authority, *, transaction=None, cache=None):
        if type(prepared) is not _Prepared: raise TypeError('original trusted worker evidence required')
        if cache is not None and transaction is None:raise PermissionError('same live completion transaction cache required')
        value = self._decode(prepared.encoded)
        def complete(ctx):
            o = ctx.original; refs = self._refs(o.account, operation)
            if self._status(ctx, operation) != 'reserved': raise ValueError('original reserved operation required')
            events = {} if cache is None else cache
            state = ctx.read(value['snapshot_ref'], 'snapshot', events)
            inputs = self._admission(ctx, operation, state, value['previous_decision_ref'],cache=events)
            _, reason = self._qualify(ctx, state, inputs, value['previous_decision_ref'], cache=events)
            if reason is not None or value['account'] != o.account or value['consent'] != o.consent:
                raise PermissionError('original calculated worker binding ended')
            if inputs != value['inputs'] or state != value['state']:
                raise ValueError('original calculated inputs changed')
            verify_review(inputs['manifest'], inputs['catalog'], expected_digest=inputs['expected_manifest_digest'])
            self._result(value['result'])
            payload = self._decision(state, value['result'], inputs, value['previous_decision_ref'], refs['decision'])
            ctx.append(event_ref=refs['decision'], kind='decision',payload=payload,cache=events)
            decision = ctx.read(refs['decision'], 'decision', events)
            encoded = _json(dict(schema_version=self.config['result_schema_version'],
                operation_ref=operation.operation_ref, decision_ref=refs['decision'],
                snapshot_ref=state['ref'], response=value['result']))
            if len(encoded)>self.config['max_result_bytes']: raise ValueError('bounded original engine result required')
            admission_meta = o._metadata(refs['admission'])[0]
            deadlines = [_time(_text(d)) for d in (decision['delete_after'],admission_meta['delete_after']) if d is not None]
            deadline = min(deadlines) if deadlines else None
            o.append(binding=self._binding('routine_result', refs['result'], operation,
                state['ref'], decision=refs['decision']), plaintext=encoded, existing_expires_at=deadline)
            notices,history_notice = self._completion_notices()
            r = o.query(f'''SELECT {self._completion_function()}(:account,:operation,
                CAST(:participant AS uuid),:consent,:decision,:result,:admission,:store,
                :history,:terms,:general,:sensitive) AS completed''', dict(account=o.account,
                operation=operation.operation_ref,participant=o.participant,consent=o.consent,
                decision=refs['decision'],result=refs['result'],admission=refs['admission'],store=o.store.digest,
                history=history_notice,
                terms=notices['service_terms']['version'],general=notices['general_personal_information']['version'],
                sensitive=notices['sensitive_information']['version']))
            if r != [{'completed':True}] or self._status(ctx, operation) != 'completed':
                raise RuntimeError('atomic original worker completion unconfirmed')
            restored = self._decode(o.read(binding=self._binding('routine_result',refs['result'],operation,
                state['ref'],decision=refs['decision'])))
            if restored['response'] != value['result']: raise RuntimeError('original result readback differs')
            verify_review(inputs['manifest'], inputs['catalog'], expected_digest=inputs['expected_manifest_digest'])
            from .miray_closed_loop_state_http_test import TestLoopStateHttpRoute
            stamp=TestLoopStateHttpRoute._delivery_stamp(ctx)
            return (dict(status='completed', quota_status='completed',
                result=dict(decision_ref=refs['decision'], response=deepcopy(restored['response'])), reason=None,
                evaluation_scope=self.config['scope'], execution_attested=False), deepcopy(o.touched),stamp)
        if transaction is None:
            return self._tx(auth, complete, authority)
        else:
            if (transaction.store is not self.domain or
                    (transaction.original.account, transaction.original.consent) != authority):
                raise PermissionError('original resume transaction required')
            return complete(transaction)

    def _deliver_completed(self, auth, operation, receipt, authority, *, release_check=None):
        # Completion already validated and read back these exact bytes inside
        # the committing transaction. Re-reading/decrypting the full graph adds
        # no evidence. Fresh post-commit authority, status and EVERY touched
        # record are still required before any response is released.
        value, touched, source_stamp = receipt
        from .miray_closed_loop_state_http_test import TestLoopStateHttpRoute
        def release(ctx):
            if (self._status(ctx, operation) != 'completed'
                    or TestLoopStateHttpRoute._delivery_stamp(ctx)!=source_stamp):
                raise PermissionError('original completion changed before delivery')
            ctx.original.touched.update(touched)
            ctx.live()
            if release_check is not None:release_check(ctx)
        self._tx(auth, release, authority)
        # Request worker only. HTTP uses this exact post-commit stamp to avoid
        # decrypting the same result/lineage in another selection transaction.
        self._completed_release=(authority,operation.operation_ref,source_stamp)
        self._gate()
        return value

    def resume(self, *, participant, sensitive_consent, operation, snapshot_ref,
               previous_decision_ref=None,_release_check=None):
        """Explicit replay of immutable admitted input, never a GET side effect.

        The account history transaction lock serializes calculation AND completion
        with other resumes and original completion. A completed operation does not
        calculate again. Pure engine calculation may be repeated after interruption;
        the original quota, admission, deadlines and single result identity remain.
        No new user answers, quota reservation or actual-use confirmation is issued.
        """
        self._completed_release=None
        operation = require_server_quota_operation_context(operation)
        if operation.feature != 'routine_review':
            raise ValueError('routine review operation required')
        _ref(snapshot_ref, 'snapshot')
        if previous_decision_ref is not None: _ref(previous_decision_ref, 'previous decision')
        auth = dict(participant=participant, sensitive_consent=sensitive_consent)
        def recover(ctx):
            status = self._status(ctx, operation)
            if status == 'completed': return
            if status != 'reserved': raise ValueError('existing reserved operation required')
            cache = {}
            state = ctx.read(snapshot_ref, 'snapshot', cache)
            full = self._admission(ctx, operation, state, previous_decision_ref)
            request, reason = self._qualify(ctx, state, full, previous_decision_ref, cache=cache)
            if reason is not None: raise PermissionError('original resume inputs no longer qualify')
            authority = (ctx.original.account, ctx.original.consent)
            ctx.live()
            response = self._engine(request, full)
            ctx.live()
            prepared = _Prepared(dict(account=authority[0], consent=authority[1],
                snapshot_ref=snapshot_ref, previous_decision_ref=previous_decision_ref,
                state=state, inputs=full, result=response), issuer=_ISSUER)
            return self._complete(auth, operation, prepared, authority, transaction=ctx,cache=cache), authority
        completed = self._tx(auth, recover)
        if completed is None:
            return self.read(**auth, operation=operation)
        receipt, authority = completed
        return self._deliver_completed(auth, operation, receipt, authority,release_check=_release_check)

    def _read_view(self, ctx, operation, *, cache=None):
        """Read inside the caller's live transaction; never releases a response.

        A selection caller may reuse its authenticated event cache only within
        this transaction. The caller must retain touched records and perform
        fresh post-commit release checks before returning any value.
        """
        operation = require_server_quota_operation_context(operation)
        if operation.feature != 'routine_review':
            raise ValueError('routine review operation required')
        cache = {} if cache is None else cache
        o = ctx.original; status = self._status(ctx, operation)
        authority = (o.account,o.consent)
        value = dict(status='not_started' if status is None else 'pending' if status=='reserved'
            else 'completed' if status=='completed' else 'terminal_without_result', quota_status=status,
            result=None, reason=None,evaluation_scope=self.config['scope'], execution_attested=False)
        if status=='completed':
            refs = self._refs(o.account,operation); decision = ctx.read(refs['decision'],'decision',cache)
            state = ctx.read(decision['payload']['snapshot_ref'],'snapshot',cache)
            inputs = self._admission(ctx,operation,state,decision['payload']['previous_decision_ref'])
            _,reason = self._qualify(ctx,state,inputs,decision['payload']['previous_decision_ref'],
                current=False,before=_time(decision['collected_at']),cache=cache)
            if reason is not None: raise ValueError('completed original inputs are unqualified')
            restored = self._decode(o.read(binding=self._binding('routine_result',refs['result'],operation,
                state['ref'],decision=refs['decision'])))
            _exact(restored, {'schema_version','operation_ref','decision_ref','snapshot_ref','response'})
            if (restored['schema_version']!=self.config['result_schema_version']
                    or restored['operation_ref']!=operation.operation_ref
                    or restored['decision_ref']!=refs['decision'] or restored['snapshot_ref']!=state['ref']):
                raise ValueError('original result delivery binding differs')
            self._result(restored['response'])
            if self._decision(state,restored['response'],inputs,
                    decision['payload']['previous_decision_ref'],refs['decision']) != decision['payload']:
                raise ValueError('original full result/decision evidence differs')
            value['result'] = dict(decision_ref=refs['decision'], response=restored['response'])
        return value,authority,deepcopy(o.touched)

    def read(self, *, participant, sensitive_consent, operation):
        operation = require_server_quota_operation_context(operation)
        if operation.feature!='routine_review': raise ValueError('routine review operation required')
        auth = dict(participant=participant, sensitive_consent=sensitive_consent)
        def read(ctx):
            return self._read_view(ctx, operation)
        value,authority,touched = self._tx(auth,read)
        # A commit can succeed while SQL membership or an original deadline ends.
        # Fresh metadata-only release checks every decrypted record, without
        # re-running the engine, recollecting or refreshing the original TTL.
        def release(ctx):
            if self._status(ctx,operation)!=value['quota_status']:
                raise PermissionError('original operation changed before delivery')
            ctx.original.touched.update(touched);ctx.live()
        self._tx(auth,release,authority)
        self._gate()
        return value

    def _prepare_run(self, ctx, *, operation, state, previous, inputs, cache):
        """Admit inside the same locked selection, before its commit.

        Only trusted HTTP composition calls this. No quota/engine dispatch here.
        The opaque receipt never replaces the subsequent fresh resume checks.
        """
        if ctx.store is not self.domain:raise PermissionError('original admission transaction required')
        self._gate();ctx.live()
        status=self._status(ctx,operation);reason=None
        if status is None:
            verify_review(inputs['manifest'],inputs['catalog'],expected_digest=inputs['expected_manifest_digest'])
            _,reason=self._qualify(ctx,state,inputs,previous,cache=cache)
            if reason is None:self._admission(ctx,operation,state,previous,inputs,cache=cache)
        return _Admitted(dict(account=ctx.original.account,consent=ctx.original.consent,
            operation_ref=operation.operation_ref,snapshot_ref=state['ref'],previous=previous,
            inputs_digest=hashlib.sha256(_json(inputs)).hexdigest(),contract=self.digest,
            status=status,reason=reason),issuer=_ISSUER)

    def run(self, *, participant, sensitive_consent, operation, snapshot_ref,
            request, catalog, manifest, expected_manifest_digest, previous_decision_ref=None,_admitted=None,_release_check=None,
            _reservation_check=None):
        self._completed_release=None
        operation = require_server_quota_operation_context(operation)
        if operation.feature!='routine_review': raise ValueError('routine review operation required')
        auth = dict(participant=participant,sensitive_consent=sensitive_consent)
        if _admitted is None:
            authority,status = self._tx(auth,lambda ctx:((ctx.original.account,ctx.original.consent),self._status(ctx,operation)))
            if status is not None:return self.read(**auth,operation=operation)
        _ref(snapshot_ref,'snapshot')
        if previous_decision_ref is not None: _ref(previous_decision_ref,'previous decision')
        inputs = deepcopy(dict(request=request,catalog=catalog,manifest=manifest,
            expected_manifest_digest=expected_manifest_digest))
        verify_review(inputs['manifest'],inputs['catalog'],expected_digest=inputs['expected_manifest_digest'])
        def admit(ctx):
            cache = {}
            state = ctx.read(snapshot_ref,'snapshot',cache)
            _,reason = self._qualify(ctx,state,inputs,previous_decision_ref,cache=cache)
            if reason is None: self._admission(ctx,operation,state,previous_decision_ref,inputs,cache=cache)
            return reason
        if _admitted is None:
            reason = self._tx(auth,admit,authority)
        else:
            if type(_admitted) is not _Admitted:raise TypeError('original selected admission receipt required')
            a=self._decode(_admitted.encoded)
            if (a['contract']!=self.digest or a['operation_ref']!=operation.operation_ref
                    or a['snapshot_ref']!=snapshot_ref or a['previous']!=previous_decision_ref
                    or a['inputs_digest']!=hashlib.sha256(_json(inputs)).hexdigest()):
                raise PermissionError('original selected admission differs')
            authority=(a['account'],a['consent']);status=a['status'];reason=a['reason']
            if status is not None:return self.read(**auth,operation=operation)
        if reason is not None:
            def confirm_defer(ctx):
                state=ctx.read(snapshot_ref,'snapshot')
                _,current=self._qualify(ctx,state,inputs,previous_decision_ref)
                if current!=reason:raise PermissionError('original abstention changed before delivery')
            self._tx(auth,confirm_defer,authority)
            return dict(status='deferred',quota_status=None,result=None,reason=reason,
                evaluation_scope=self.config['scope'],execution_attested=False)
        self._gate()
        if _reservation_check is None:
            receipt = self.freemium.reserve_for_participant(participant=participant,operation=operation)
        else:
            if (type(_admitted) is not _Admitted or not callable(_reservation_check)
                    or not self._guarded_reservation_available()):
                raise PermissionError('original separate reservation composition required')
            def reserve(ctx):
                # The original history lock serializes explicit state refreshes
                # and this admission check through the separate quota commit.
                # No engine runs and no old answers move to another snapshot.
                _reservation_check(ctx)
                return self.freemium.reserve_for_participant(participant=participant,operation=operation)
            receipt = self._tx(auth,reserve,authority)
        self._gate()
        if receipt['dispatch'] is not True:
            recovered = self.read(**auth,operation=operation)
            if recovered['status']=='not_started':
                recovered.update(status='not_dispatched',reason=receipt['reason'])
            return recovered
        if receipt['status']!='reserved': raise RuntimeError('fresh durable reservation required')
        # Use the same serialized retained-input path as an explicit recovery.
        # The durable reservation and immutable admission already exist. Holding
        # the original account/history lock through the pure local engine avoids
        # repeatedly decrypting the previous episode in separate transactions.
        # Resume still checks fresh authority before/after calculation, requalifies
        # admitted inputs before completion, and releases only after commit.
        return self.resume(**auth, operation=operation, snapshot_ref=snapshot_ref,
            previous_decision_ref=previous_decision_ref,_release_check=_release_check)


class TestLoopRoutineWorker(_LoopRoutineWorker):
    """Internal server capability entry. The engine real_user gate is SQL-owned.

    Tests still use synthetic identity/catalog/KMS on disposable PostgreSQL.
    Static engine manifests retain their local-review scope; they do not attest
    a deployed process, packages, actual member or external KMS execution.
    """

    def __init__(self, domain, freemium, *, deployment_context):
        if deployment_context != 'aws_test':
            raise PermissionError('explicit held TEST worker required')
        self.domain = domain
        self.freemium = freemium
        self.config = deepcopy(load('miray_closed_loop_worker_test'))
        self.digest = contract_sha256()
        self._gate()

    def _gate(self):
        c = self.config
        if (load('miray_closed_loop_worker_test') != c or contract_sha256() != self.digest
                or c['scope'] != 'aws_test_candidate_not_applied'
                or any(c[k] is not False for k in ('runtime_enabled', 'runtime_registered',
                    'automatic_recompute', 'automatic_pending_refund', 'persistent_queue_enabled'))
                or type(self.domain) is not TestDomainLoopStore
                or type(self.freemium) is not AuthenticatedFreemiumService
                or type(self.freemium.accounts) is not PostgresAccountRepository
                or type(self.freemium.quotas) is not PostgresFreemiumQuotaRepository
                or self.freemium.accounts.execute != self.domain.records.execute
                or self.freemium.quotas.execute != self.domain.records.execute
                or any(self.domain.records.environment.get(k) != v for k,v in c['required_environment'].items())
                or self.domain.records.environment.get(c['contract_environment_variable']) != self.digest):
            raise PermissionError('exact original TEST worker composition/attestation required')
        self.domain._gate()

    def _completion_function(self):
        return 'service.complete_app_loop_test_operation'

    def _completion_notices(self):
        return load('beta_privacy')['notices'],load('app_history_consent')['notice']['version']

    def _guarded_reservation_available(self):
        from tools.p3_a05_loop_joined_request_test import RequestLoopDataApi
        return type(getattr(self.domain.records.execute,'__self__',None)) is RequestLoopDataApi
