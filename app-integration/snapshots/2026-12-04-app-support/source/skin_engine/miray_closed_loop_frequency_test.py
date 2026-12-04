"""Held original TEST frequency correction HTTP; no runtime registration.

Copies only an existing explicit actual frequency into the current declaration.
The original KMS envelope authenticates immutable before/after portfolios and
parent references. No old synthetic store, new action, question or engine call.
"""
from copy import deepcopy
import hashlib
import re

from .app_auth_json import parse_auth_json
from .app_participant_context import require_server_participant_context
from .app_routine_portfolio import CONTRACT_VERSION, validate_portfolio
from .app_routine_portfolio_route import _response
from .config_loader import load
from .miray_closed_loop import _exact, _json, _time
from .miray_closed_loop_envelope_store_test import _issue_server_loop_record_binding, _text
from .miray_closed_loop_portfolio_review import project_usage_instances
from .miray_closed_loop_state_http_test import TestLoopStateHttpRoute, contract_sha256 as state_digest
from .miray_closed_loop_worker_http_test import _SessionEnded


def _ref(value):
    return 'sha256:' + hashlib.sha256(_json(value)).hexdigest()


def contract_sha256():
    return hashlib.sha256(_json([load('miray_closed_loop_frequency_test'),
        load('miray_closed_loop_frequency_review'), state_digest()])).hexdigest()


class _LoopFrequencyHttpRoute:
    """Shared explicit frequency correction; subclasses own admission and SQL."""
    def _request(self, value, decision):
        c = self.projection
        r = deepcopy(_exact(value, {'version', 'decision_ref', 'request_id',
            'actual_action_ref', 'expected_portfolio_revision'}))
        if (len(_json(r)) > c['max_request_bytes'] or r['version'] != c['version']
                or r['decision_ref'] != decision
                or not isinstance(r['actual_action_ref'], str)
                or re.fullmatch(r'sha256:[0-9a-f]{64}', r['actual_action_ref']) is None
                or not isinstance(r['request_id'], str)
                or re.fullmatch(r'[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}', r['request_id']) is None
                or type(r['expected_portfolio_revision']) is not int
                or not 0 <= r['expected_portfolio_revision'] < c['max_revision']):
            raise ValueError('exact explicit correction/current decision required')
        return r

    def _identity(self, ctx, request):
        return _ref([self.config['purpose'], self.config['version'], ctx.original.account,
            ctx.original.consent, request['decision_ref'], request['request_id']])

    def _binding(self, row):
        return _issue_server_loop_record_binding(scope='frequency_correction', record_ref=row['record_ref'],
            kind=self.projection['purpose'], references=(row['decision_ref'], row['actual_action_ref'],
                row['before_portfolio_ref'], row['after_portfolio_ref']))

    def _saved(self, ctx, captured):
        o = ctx.original
        rows = o.query(f'''SELECT r.record_ref,r.first_collected_at::text AS first_collected_at,
            r.delete_after::text AS delete_after,m.decision_ref,m.actual_action_ref,
            m.before_revision,m.after_revision,m.product_id,m.confirmed_frequency,
            m.before_portfolio_ref,m.after_portfolio_ref
            FROM care_sensitive.app_history_record r
            JOIN care_sensitive.app_loop_envelope_record e USING(record_ref)
            LEFT JOIN {self._metadata_table()} m USING(record_ref)
            WHERE r.account_ref=:account AND r.consent_ref=:consent AND e.scope='frequency_correction'
              AND (m.decision_ref=:decision OR m.record_ref IS NULL)
            ORDER BY r.first_collected_at,r.record_ref LIMIT :limit''',
            dict(account=o.account, consent=o.consent, decision=captured['head'],
                limit=self.projection['max_metadata_rows'] + 1))
        if len(rows) > self.projection['max_metadata_rows'] or any(r['decision_ref'] is None for r in rows):
            raise PermissionError('bounded intact original correction metadata required')
        result = []
        for row in rows:
            action = next((a for a in captured['episode']['actual_actions']
                if a['ref'] == row['actual_action_ref']), None)
            if action is None:
                raise PermissionError('correction parent must be current original actual use')
            plain = o.read(binding=self._binding(row))
            if len(plain) > self.projection['max_plaintext_bytes']:
                raise ValueError('bounded original correction audit required')
            data = _exact(parse_auth_json(plain.decode()), {'version', 'request', 'original_target_ref',
                'before_portfolio', 'after_portfolio', 'after_revision'})
            request = self._request(data['request'], captured['head'])
            before = validate_portfolio(data['before_portfolio'])
            after = validate_portfolio(data['after_portfolio'])
            actual = action['payload']['after']
            expected = deepcopy(before)
            products = [p for p in expected['products'] if actual and p['id'] == actual['product_id']]
            if (actual is None or actual['frequency'] not in self.projection['frequency_values']
                    or len(products) != 1 or products[0]['frequency'] == actual['frequency']):
                raise ValueError('original known frequency mismatch required')
            products[0]['frequency'] = actual['frequency']
            if (data['version'] != self.config['version'] or self._identity(ctx, request) != row['record_ref']
                    or request['actual_action_ref'] != action['ref'] or expected != after
                    or row['product_id'] != actual['product_id'] or row['confirmed_frequency'] != actual['frequency']
                    or row['before_portfolio_ref'] != _ref(before) or row['after_portfolio_ref'] != _ref(after)
                    or type(data['after_revision']) is not int
                    or data['after_revision'] != request['expected_portfolio_revision'] + 1
                    or row['before_revision'] != request['expected_portfolio_revision']
                    or row['after_revision'] != data['after_revision']
                    or row['after_revision'] > captured['current']['portfolio_revision']
                    or not isinstance(data['original_target_ref'], str)
                    or re.fullmatch(r'sha256:[0-9a-f]{64}', data['original_target_ref']) is None):
                raise ValueError('immutable original correction provenance differs')
            collected = _time(_text(row['first_collected_at']))
            for parent in (captured['episode']['state'], captured['episode']['decision'], action):
                if (_time(parent['collected_at']) > collected or (parent['delete_after']
                        and (row['delete_after'] is None or _time(_text(row['delete_after'])) > _time(parent['delete_after'])))):
                    raise PermissionError('correction cannot precede or extend original parents')
            result.append(dict(row=row, data=data))
        return result

    def _inspect(self, ctx, worker, auth):
        captured = self.state._capture(ctx, worker, auth)
        e = captured['episode']
        if e is None:
            raise PermissionError('current server-selected original episode required')
        current = captured['current']
        if not 0 <= current['portfolio_revision'] <= self.projection['max_revision']:
            raise ValueError('bounded current revision required')
        instances = project_usage_instances(e, current['portfolio'])
        saved = self._saved(ctx, captured)
        used = {s['row']['actual_action_ref'] for s in saved}
        conflicts = []
        for action in e['actual_actions']:
            after = action['payload']['after']
            product = next((p for p in current['portfolio']['products'] if after and p['id'] == after['product_id']), None)
            if after is None or product is None or product['frequency'] == after['frequency']:
                continue
            if after['frequency'] not in self.projection['frequency_values'] or instances[product['id']] != after['usage_instance_ref']:
                raise PermissionError('original known frequency/instance required')
            conflicts.append(dict(actual_action_ref=action['ref'], product_id=product['id'], product_name=product['name'],
                declared_frequency=product['frequency'], confirmed_frequency=after['frequency'],
                effective_from=action['payload']['effective_from'], confirmed_at=action['collected_at'],
                correctable=not e['followups'] and action['ref'] not in used
                    and current['portfolio_revision'] < self.projection['max_revision']))
        # Old version/scope describe a pure UI projection only. This new outer
        # envelope and original AEAD/SQL authority remain explicit and held.
        view = dict(version=self.projection['version'], decision_ref=captured['head'],
            portfolio_revision=current['portfolio_revision'], followup_completed=bool(e['followups']),
            conflicts=conflicts, corrections=[dict(record_ref=s['row']['record_ref'],
                actual_action_ref=s['row']['actual_action_ref'], before_revision=s['row']['before_revision'],
                after_revision=s['row']['after_revision'], collected_at=_text(s['row']['first_collected_at'])) for s in saved],
            evaluation_scope=self.projection['evaluation_scope'])
        return captured, saved, view

    def _confirm(self, ctx, captured, saved, view, payload):
        request = self._request(payload['request'], captured['head'])
        record = self._identity(ctx, request)
        prior = next((s for s in saved if s['row']['record_ref'] == record), None)
        if prior:
            if prior['data']['request'] != request or prior['data']['original_target_ref'] != payload['target_ref']:
                raise ValueError('original correction cannot be overwritten')
            return record  # Immutable ACK recovery; never repeat portfolio UPDATE.
        conflict = next((c for c in view['conflicts'] if c['actual_action_ref'] == request['actual_action_ref']), None)
        if (payload['target_ref'] != captured['context']['target_ref'] or conflict is None
                or not conflict['correctable'] or request['expected_portfolio_revision'] != view['portfolio_revision']):
            raise ValueError('reread unresolved original conflict before explicit confirmation')
        before = captured['current']['portfolio']; after = deepcopy(before)
        next(p for p in after['products'] if p['id'] == conflict['product_id'])['frequency'] = conflict['confirmed_frequency']
        after = validate_portfolio(after)
        row = dict(record_ref=record, decision_ref=captured['head'], actual_action_ref=request['actual_action_ref'],
            before_revision=view['portfolio_revision'], after_revision=view['portfolio_revision'] + 1,
            product_id=conflict['product_id'], confirmed_frequency=conflict['confirmed_frequency'],
            before_portfolio_ref=_ref(before), after_portfolio_ref=_ref(after))
        data = dict(version=self.config['version'], request=request, original_target_ref=payload['target_ref'],
            before_portfolio=before, after_portfolio=after, after_revision=row['after_revision'])
        plain = _json(data)
        if len(plain) > self.projection['max_plaintext_bytes']:
            raise ValueError('bounded original correction audit required')
        action = next(a for a in captured['episode']['actual_actions'] if a['ref'] == request['actual_action_ref'])
        deadline = min((_time(p['delete_after']) for p in (captured['episode']['state'], captured['episode']['decision'], action)
            if p['delete_after']), default=None)
        o = ctx.original
        o.append(binding=self._binding(row), plaintext=plain, existing_expires_at=deadline)
        ctx._insert(f'''INSERT INTO {self._metadata_table()}
            (record_ref,decision_ref,actual_action_ref,before_revision,after_revision,product_id,confirmed_frequency,before_portfolio_ref,after_portfolio_ref)
            VALUES(:record_ref,:decision_ref,:actual_action_ref,:before_revision,:after_revision,:product_id,:confirmed_frequency,:before_portfolio_ref,:after_portfolio_ref)''', row)
        n = load('beta_privacy')['notices']
        result = o.query(f'''SELECT {self._correction_function()}(:account,CAST(:participant AS uuid),
            :consent,:record,:revision,CAST(:before AS jsonb),CAST(:after AS jsonb),:version,:digest,
            :notice,:terms,:general,:sensitive) AS applied''', dict(account=o.account, participant=o.participant,
                consent=o.consent, record=record, revision=row['before_revision'], before=_json(before).decode(),
                after=_json(after).decode(), version=CONTRACT_VERSION, digest=o.store.digest,
                notice=load('app_history_consent')['notice']['version'], terms=n['service_terms']['version'],
                general=n['general_personal_information']['version'], sensitive=n['sensitive_information']['version']))
        if result != [dict(applied=True)] or self.state._portfolio(ctx) != dict(portfolio_revision=row['after_revision'], portfolio=after):
            raise RuntimeError('exact bounded correction acknowledgement/readback required')
        return record

    def handle(self, event):
        try: self._gate()
        except Exception: return _response(503, {'code': 'route_not_available'})
        if not isinstance(event, dict): return _response(400, {'code': 'invalid_request'})
        rc = event.get('requestContext'); http = rc.get('http') if isinstance(rc, dict) else None
        action = next((k for k,r in self.config['routes'].items() if isinstance(http, dict)
            and http.get('method') == r['method'] and event.get('rawPath') == r['path']), None)
        if (action is None or event.get('rawQueryString', '') or event.get('queryStringParameters') not in (None,{})
                or event.get('isBase64Encoded', False) is not False): return _response(404, {'code': 'not_found'})
        headers = event.get('headers')
        def header(name): return [v for k,v in headers.items() if str(k).lower()==name] if isinstance(headers,dict) else []
        tokens = header('authorization')
        token = tokens[0][7:] if len(tokens)==1 and isinstance(tokens[0],str) and tokens[0].startswith('Bearer ') else ''
        if re.fullmatch(r'[A-Za-z0-9_-]{32,200}',token) is None: return _response(401, {'code': 'session_required'})
        body=event.get('body'); payload=None
        if action=='read':
            if body not in (None,''): return _response(400, {'code': 'invalid_request'})
        else:
            try:
                if header('content-type')!=['application/json'] or not isinstance(body,str): raise ValueError('JSON required')
                if not 0<len(body.encode())<=self.config['max_request_bytes']: return _response(413, {'code':'invalid_request'})
                payload=parse_auth_json(body);_exact(payload,{'version','target_ref','request'})
                if payload['version']!=self.config['version'] or re.fullmatch(r'sha256:[0-9a-f]{64}',payload['target_ref']) is None: raise ValueError('exact original correction required')
            except (ValueError,TypeError,UnicodeError): return _response(400, {'code':'invalid_request'})
        try: participant=require_server_participant_context(self.state.http.verify_session(token))
        except (PermissionError,ValueError): return _response(401, {'code':'session_required'})
        except Exception: return _response(503, {'code':'temporarily_unavailable'})
        try:
            def guard():
                self._gate()
                try: current=require_server_participant_context(self.state.http.verify_session(token))
                except (PermissionError,ValueError) as exc: raise _SessionEnded('original bearer ended') from exc
                if current.participant_id!=participant.participant_id: raise _SessionEnded('original bearer changed')
                return True
            auth=dict(participant=participant,sensitive_consent=self.state.http.verify_sensitive_consent(participant))
            worker=self.state.http._request_worker(guard)
            def work(ctx):
                captured,saved,view=self._inspect(ctx,worker,auth);record=None
                if payload is not None: record=self._confirm(ctx,captured,saved,view,payload)
                captured,saved,view=self._inspect(ctx,worker,auth)
                if record is not None and record not in {s['row']['record_ref'] for s in saved}: raise PermissionError('original correction readback required')
                return dict(version=self.config['version'],context=captured['context'],view=view,
                    saved_correction_ref=record,evaluation_scope=self.config['scope'],execution_attested=False)
            value=worker._tx(auth,work)
            def release(ctx):
                captured,_,view=self._inspect(ctx,worker,auth)
                return {**value,'context':captured['context'],'view':view}
            final=worker._tx(auth,release)
            if final!=value: raise PermissionError('original correction advanced before delivery')
            guard();self._gate()
            if len(_json(final))>self.config['max_response_bytes']: raise ValueError('bounded correction response required')
        except _SessionEnded: return _response(401, {'code':'session_required'})
        except PermissionError:
            try: guard()
            except _SessionEnded: return _response(401, {'code':'session_required'})
            except Exception: return _response(503, {'code':'temporarily_unavailable'})
            return _response(403, {'code':'consent_or_selection_required'})
        except (ValueError,TypeError): return _response(400, {'code':'invalid_request'})
        except Exception: return _response(503, {'code':'temporarily_unavailable'})
        return _response(200,final)


class TestLoopFrequencyHttpRoute(_LoopFrequencyHttpRoute):
    def __init__(self, state_route, *, deployment_context):
        if type(state_route) is not TestLoopStateHttpRoute or deployment_context != 'aws_test':
            raise PermissionError('original TEST state composition required')
        self.state = state_route
        self.config = deepcopy(load('miray_closed_loop_frequency_test'))
        self.projection = deepcopy(load('miray_closed_loop_frequency_review'))
        self.digest = contract_sha256()
        self._gate()

    def _gate(self):
        self.state._gate()
        c = self.config
        if (load('miray_closed_loop_frequency_test') != c or contract_sha256() != self.digest
                or c['scope'] != 'aws_test_candidate_not_applied'
                or any(c[k] is not False for k in ('runtime_enabled', 'runtime_registered',
                    'automatic_correction', 'automatic_retry', 'automatic_poll', 'correction_confirms_new_actual_use'))
                or any(self.state.http.worker.domain.records.environment.get(k) != v
                    for k, v in c['required_environment'].items())
                or self.state.http.worker.domain.records.environment.get(c['contract_environment_variable']) != self.digest):
            raise PermissionError('exact original frequency TEST attestation required')

    def _metadata_table(self):return 'care_sensitive.app_loop_test_frequency_correction'

    def _correction_function(self):return 'service.apply_app_loop_test_frequency_correction'
