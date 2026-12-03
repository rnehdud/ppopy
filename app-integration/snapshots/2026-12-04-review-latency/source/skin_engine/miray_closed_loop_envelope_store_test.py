"""Held TEST encrypted byte storage with original SQL authority; no HTTP registration.

This is not a domain loop store. Internal issuers must validate full domain
payloads and original operation/parent references before issuing bindings.
KMS permissions, role activation and runtime composition remain separate reviews.
"""
from __future__ import annotations

from datetime import datetime, timezone
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass
import hashlib
import json
import math
import time

from .app_account_access import _require_server_sensitive_consent_context
from .app_account_postgres import _rows
from .app_auth_json import parse_auth_json
from .app_history import _ref
from .app_history_lock import lock_active_history_participant
from .app_history_notice import history_notice_test_enabled
from .app_participant_context import require_server_participant_context
from .app_sensitive_retention import plan_sensitive_expiry
from .app_server_verifiers import PostgresBearerSessionVerifier
from .config_loader import load
from .miray_closed_loop_kms_test import build_kms_loop_test_cipher, contract_sha256 as crypto_contract_sha256, _json

_ISSUER=object()

LOCKED_CLOCK_SQL = '''SELECT EXTRACT(EPOCH FROM (expires_at-clock_timestamp()))::double precision AS remaining_seconds
            FROM service.participant_session WHERE participant_id=CAST(:participant AS uuid)'''

ACTIVE_ACCOUNT_SQL = '''SELECT a.account_ref FROM identity.app_account a
                JOIN service.app_account_participant m USING(account_ref)
                WHERE m.participant_id=CAST(:participant AS uuid) AND a.state='ACTIVE' '''

def _time(value):
    if isinstance(value,str):value=datetime.fromisoformat(value.replace('Z','+00:00'))
    if not isinstance(value,datetime) or value.tzinfo is None:raise ValueError('aware original timestamp required')
    return value.astimezone(timezone.utc)

def _text(value):return _time(value).isoformat() if value is not None else None

def contract_sha256():
    c=load('miray_closed_loop_envelope_store_test')
    domains={s:load(n) for s,n in c['binding_kind_config'].items()}
    return hashlib.sha256(_json([c,crypto_contract_sha256(),domains,load('beta_privacy'),
        load('app_sensitive_retention'),load('app_history_consent')])).hexdigest()

def record_binding_contract():
    c=load('app_loop_record_binding_contract')
    expected=dict(version='1.0.0-server-loop-record-binding',scope='server_record_binding_wire_no_runtime_admission',
        binding_max_references=8,ciphertext_read_chunk_bytes=16384,ciphertext_read_batch_chunks=8,binding_kind_config=dict(loop_event='miray_closed_loop',routine_result='app_routine_result',
            admission='miray_closed_loop_admission',next_decision='miray_closed_loop_next_review',next_intake='miray_closed_loop_intake_review',
            entry_intake='miray_closed_loop_entry_intake_review',terminal_fresh='miray_closed_loop_terminal_fresh_review',frequency_correction='miray_closed_loop_frequency_review'))
    if c!=expected or _json(c)!=_json(expected):raise ValueError('fixed server record binding wire contract required')
    return c


class ServerLoopRecordBinding:
    """Opaque, immutable original server references; a client dictionary is rejected."""
    __slots__=('scope','record_ref','category','kind','references','digest')
    def __init__(self,*,scope,record_ref,kind,references,_issuer=None):
        if _issuer is not _ISSUER:raise TypeError('original server record binding required')
        c=record_binding_contract()
        if scope not in c['binding_kind_config']:raise ValueError('reviewed record scope required')
        d=load(c['binding_kind_config'][scope])
        if scope=='loop_event':
            if kind not in d['categories']:raise ValueError('reviewed loop event kind required')
            category=d['categories'][kind]
        else:
            if kind!=d['purpose']:raise ValueError('exact original record purpose required')
            category=d['category']
        _ref(record_ref,'record_ref')
        if type(references) is not tuple or not 1<=len(references)<=c['binding_max_references']:
            raise ValueError('bounded original server references required')
        for ref in references:_ref(ref,'original reference')
        for k,v in dict(scope=scope,record_ref=record_ref,category=category,kind=kind,references=references,
            digest=hashlib.sha256(_json([scope,record_ref,kind,references])).hexdigest()).items():object.__setattr__(self,k,v)
    def __setattr__(self,*_):raise AttributeError('server record binding is immutable')

def _issue_server_loop_record_binding(**kwargs):
    """Internal domain worker only, after validation; never wrap HTTP JSON directly."""
    return ServerLoopRecordBinding(**kwargs,_issuer=_ISSUER)


class LockBoundLoopBearerVerifier(PostgresBearerSessionVerifier):
    """Reuse only a bearer verified AFTER the original participant row lock.

    The envelope transaction holds FOR SHARE on account, mapping and session.
    Token rotation, notice changes and account termination cannot commit while
    those locks are held. Clock expiry is independent: use a conservative
    monotonic deadline as well as the unchanged fresh SQL checks in ctx.live().
    Release this scope BEFORE commit/rollback; post-commit and new requests use
    the original verifier again. This verifier is composed only with a reviewed original loop store.
    """
    def __init__(self, execute, *, member_session_resolver=None):
        super().__init__(execute,member_session_resolver=member_session_resolver)
        self._verified=None;self._locked=None

    def verify_for_member_login(self, token):
        if self._locked is not None:
            ctx,original_token,participant,deadline=self._locked
            if (token!=original_token or not ctx.open
                    or ctx.store.locked_session_verifier is not self
                    or time.monotonic()>=deadline):
                raise ValueError('original locked bearer lifetime ended')
            # A delegated device has its own shorter expiry/revocation clock.
            # Parent session locks alone cannot cache that device authority.
            if self._member_session_resolver is not None:
                current=super().verify_for_member_login(token)
                if current.participant_id!=participant.participant_id:
                    raise ValueError('original delegated participant changed')
            return participant
        self._verified=None
        participant=super().verify_for_member_login(token)
        self._verified=(token,participant)
        return participant

    @contextmanager
    def _hold_original_history_lock(self, ctx, *, deadline=None):
        # Called only after lock_active_history_participant succeeds in this
        # exact live envelope transaction. A stale pre-lock result is not used.
        if (self._locked is not None or self._verified is None or type(ctx) is not _Transaction
                or not ctx.open or ctx.store.locked_session_verifier is not self):
            raise PermissionError('fresh original locked session required')
        token,previous=self._verified
        if require_server_participant_context(previous).participant_id!=ctx.participant:
            raise PermissionError('same locked participant required')
        if deadline is None:
            started=time.monotonic()
            rows=ctx.query(LOCKED_CLOCK_SQL,{'participant':ctx.participant})
            remaining=rows[0].get('remaining_seconds') if len(rows)==1 else None
            if type(remaining) not in (int,float) or not math.isfinite(remaining) or remaining<=0:
                raise PermissionError('live locked session clock required')
            deadline=started+remaining
        elif type(deadline) not in (int,float) or not math.isfinite(deadline) or deadline<=time.monotonic():
            raise PermissionError('original lock snapshot expired')
        try:participant=super().verify_for_member_login(token)
        except (ValueError,PermissionError) as exc:
            raise PermissionError('original locked bearer ended') from exc
        if (require_server_participant_context(participant).participant_id!=ctx.participant
                or time.monotonic()>=deadline):
            raise PermissionError('original locked bearer changed or expired')
        self._locked=(ctx,token,participant,deadline)
        try:yield
        finally:
            self._locked=None;self._verified=None

class _LoopEnvelopeRecordStore:
    def __init__(self,execute,begin,commit,rollback,*,deployment_context,environment,client_factory,mode,
                 request_authority=None,locked_session_verifier=None):
        if deployment_context!='aws_test' or mode not in ('read','write') or not callable(client_factory):
            raise PermissionError('explicit held TEST store composition required')
        if request_authority is not None and not callable(request_authority):
            raise TypeError('trusted per-request authority callback required')
        if locked_session_verifier is not None and type(locked_session_verifier) is not LockBoundLoopBearerVerifier:
            raise TypeError('original loop bearer verifier required')
        self.execute=execute;self.begin=begin;self.commit=commit;self.rollback=rollback
        self.environment=environment;self.client_factory=client_factory;self.mode=mode
        self.request_authority=request_authority;self._initial_request_authority=request_authority
        self.locked_session_verifier=locked_session_verifier
        self._initial_locked_session_verifier=locked_session_verifier
        self.config=load('miray_closed_loop_envelope_store_test');self.digest=contract_sha256();self._gate()

    def _gate(self):
        if (self.locked_session_verifier is not self._initial_locked_session_verifier
                or self.request_authority is not self._initial_request_authority
                or (self.request_authority is not None and self.request_authority() is not True)):
            raise PermissionError('original per-request authority ended')
        c=self.config;crypto=load('miray_closed_loop_crypto_test')
        if (load('miray_closed_loop_envelope_store_test')!=c or contract_sha256()!=self.digest
                or c['runtime_enabled'] is not False or c['runtime_registered'] is not False
                or any(self.environment.get(k)!=v for k,v in {**crypto['required_environment'],**c['required_environment']}.items())
                or self.environment.get(c['contract_environment_variable'])!=self.digest
                or self.environment.get(crypto['contract_environment_variable'])!=crypto_contract_sha256()
                or self.environment.get(crypto['key_ref_environment_variable'])!=crypto['key_ref_prefix']+crypto['key_id']
                or not history_notice_test_enabled(self.environment)):
            raise PermissionError('exact TEST store and notice attestation unavailable')

    def _crypto_policy(self):return load('miray_closed_loop_crypto_test')

    def _crypto_digest(self):return crypto_contract_sha256()

    def _cipher_for(self,scope,authorize):
        return build_kms_loop_test_cipher(environment=self.environment,scope=scope,
            authorize=authorize,client_factory=self.client_factory)

    def _transaction_gate(self):
        self._gate()

    def transaction(self,*,participant,sensitive_consent,work):
        session=require_server_participant_context(participant)
        _require_server_sensitive_consent_context(sensitive_consent).require_participant(session.participant_id)
        if not callable(work):raise ValueError('trusted domain work callback required')
        # Public transactions verify the bearer AFTER acquiring the original
        # row locks and current consent before work. A pre-lock SQL check would
        # immediately be repeated and cannot authorize anything inside the lock.
        if getattr(self,'transaction_authority',None) is not None:self._gate()
        else:self._transaction_gate()
        tx=self.begin();ctx=None;committed=False;commit_started=False
        try:
            deadline=None
            if getattr(self,'transaction_authority',None) is not None:
                started=time.monotonic()
                rows=_rows(self.execute(LOCKED_ACCOUNT_SNAPSHOT_SQL,{'participant':session.participant_id},
                    transaction_id=tx,formatted=True))
                if len(rows)!=1:raise PermissionError('original active locked account required')
                remaining=rows[0]['remaining_seconds']
                if type(remaining) not in (int,float) or not math.isfinite(remaining) or remaining<=0:
                    raise PermissionError('live original locked clock required')
                # Start before the entire lock request, including any wait.
                deadline=started+remaining
                account=rows[0]['account_ref'];_ref(account,'original account')
            else:
                rows=_rows(self.execute(ACTIVE_ACCOUNT_SQL,
                    {'participant':session.participant_id},transaction_id=tx,formatted=True))
                if len(rows)!=1:raise PermissionError('original active account required')
                account=rows[0]['account_ref'];_ref(account,'original account')
                lock_active_history_participant(self.execute,account_ref=account,participant_id=session.participant_id,transaction_id=tx)
                self.execute('SELECT pg_advisory_xact_lock(hashtextextended(:lock_key,0))',
                    {'lock_key':'app-history-end:'+account},transaction_id=tx)
            ctx=_Transaction(self,tx,session.participant_id,account)
            scope=(self.locked_session_verifier._hold_original_history_lock(ctx,deadline=deadline)
                if self.locked_session_verifier is not None else nullcontext())
            with scope:
                ctx.live();value=work(ctx);ctx.live()
            commit_started=True;self.commit(tx);committed=True
            self._transaction_gate() # A notice ending while commit blocks withholds delivery.
            return value
        except Exception:
            if not commit_started:self.rollback(tx)
            raise
        finally:
            if ctx is not None:
                ctx.open=False;ctx._read_cache.clear();ctx._written.clear();ctx._delivery_views.clear();ctx._pending_reads.clear();ctx._ciphertext_hashes.clear()

class TestLoopEnvelopeRecordStore(_LoopEnvelopeRecordStore):
    """Existing exact TEST admission; public stores own separate gates."""


LOCKED_ACCOUNT_SNAPSHOT_SQL = ('WITH candidate AS MATERIALIZED ('+ACTIVE_ACCOUNT_SQL+'''),
    locked AS MATERIALIZED (
        SELECT account_ref FROM candidate
        WHERE service.lock_active_app_history_participant(account_ref,CAST(:participant AS uuid)) IS TRUE
    ), history_lock AS MATERIALIZED (
        SELECT account_ref,pg_advisory_xact_lock(hashtextextended('app-history-end:'||account_ref,0))
        FROM locked
    ) SELECT h.account_ref,EXTRACT(EPOCH FROM (p.expires_at-clock_timestamp()))::double precision AS remaining_seconds
        FROM history_lock h CROSS JOIN service.participant_session p
        WHERE p.participant_id=CAST(:participant AS uuid)''')


LIVE_RECORD_AUTHORITY_SQL = '''WITH current_authority AS MATERIALIZED (
            SELECT service.lock_active_app_routine_result_consent(:account,
                CAST(:participant AS uuid),:notice,:terms,:general,:sensitive) AS consent_ref
            ), current_context AS MATERIALIZED (
                SELECT c.consent_ref,c.policy,c.granted_at::text AS granted_at,p.age_gate,
                    clock_timestamp()::text AS observed_at
                FROM current_authority authority
                JOIN service.app_history_consent c ON c.consent_ref=authority.consent_ref
                JOIN service.app_account_participant m USING(account_ref)
                JOIN service.participant_session p USING(participant_id)
                WHERE c.account_ref=:account AND c.status='ACTIVE'
                  AND c.notice_version=:notice AND p.participant_id=CAST(:participant AS uuid)
                  AND p.expires_at>clock_timestamp() AND c.granted_at<=clock_timestamp()
            ) SELECT context.*,
                CASE WHEN metadata.record_ref IS NULL THEN 'null'
                    ELSE to_jsonb(metadata)::text END AS touched_metadata
            FROM current_context context LEFT JOIN LATERAL (
                SELECT r.record_ref,r.account_ref,r.consent_ref,r.category,
                    r.first_collected_at::text AS first_collected_at,r.delete_after::text AS delete_after,
                    r.state,r.encryption_key_ref,e.scope,e.kind,e.binding_sha256,
                    encode(sha256(r.payload_ciphertext),'hex') AS ciphertext_sha256,
                    e.crypto_contract_sha256,e.store_contract_sha256,
                    e.sealed_collected_at::text AS sealed_collected_at,e.sealed_delete_after::text AS sealed_delete_after
                FROM care_sensitive.app_history_record r
                    JOIN care_sensitive.app_loop_envelope_record e USING(record_ref)
                WHERE r.record_ref IN (SELECT jsonb_array_elements_text(CAST(:refs AS jsonb)))
                    AND r.account_ref=:account AND r.consent_ref=context.consent_ref
            ) metadata ON true'''

def record_metadata_sql(include_ciphertext, *, from_authority=False):
    inline=record_binding_contract()['ciphertext_read_chunk_bytes']
    cipher=(",octet_length(r.payload_ciphertext) AS ciphertext_size,CASE WHEN octet_length(r.payload_ciphertext)<="+str(inline)+
            " THEN encode(r.payload_ciphertext,'hex') ELSE NULL END AS ciphertext") if include_ciphertext else ''
    refs=':read_refs' if from_authority else ':refs'
    consent=' IN (SELECT consent_ref FROM authority)' if from_authority else '=:consent'
    return ('''SELECT r.record_ref,r.account_ref,r.consent_ref,r.category,
            r.first_collected_at::text AS first_collected_at,r.delete_after::text AS delete_after,
            r.state,r.encryption_key_ref,e.scope,e.kind,e.binding_sha256,
            e.crypto_contract_sha256,e.store_contract_sha256,
            e.sealed_collected_at::text AS sealed_collected_at,e.sealed_delete_after::text AS sealed_delete_after''' + cipher + f'''
            FROM care_sensitive.app_history_record r JOIN care_sensitive.app_loop_envelope_record e USING(record_ref)
            WHERE r.record_ref IN (SELECT jsonb_array_elements_text(CAST({refs} AS jsonb)))
              AND r.account_ref=:account AND r.consent_ref{consent}''')

def record_read_snapshot_sql():
    # Each row remains independently bounded: do not multiply the ciphertext
    # by the number of touched descriptors or aggregate it into one large row.
    # The requested record can only be read under the observed consent.
    metadata=record_metadata_sql(True,from_authority=True)
    return ("WITH authority AS MATERIALIZED (" + LIVE_RECORD_AUTHORITY_SQL + "), "
            "requested AS MATERIALIZED (" + metadata + ") "
            "SELECT 'authority' AS part,to_jsonb(a)::text AS payload FROM authority a "
            "UNION ALL SELECT 'record',to_jsonb(r)::text FROM requested r")


RECORD_EXISTS_SQL = 'SELECT record_ref FROM care_sensitive.app_history_record WHERE record_ref=:ref'
QUOTA_STATUS_SQL = '''SELECT account_ref,feature,status,
            created_at::text AS created_at,settled_at::text AS settled_at
            FROM service.app_quota_usage WHERE operation_ref=:operation'''

CIPHERTEXT_CHUNKS_SQL = """SELECT piece_offset AS chunk_offset,
    encode(substring(r.payload_ciphertext FROM CAST(piece_offset AS integer) FOR CAST(:chunk_bytes AS integer)),'hex') AS ciphertext
    FROM care_sensitive.app_history_record r
    CROSS JOIN generate_series(CAST(:first_offset AS integer),CAST(:last_offset AS integer),CAST(:chunk_bytes AS integer)) AS piece_offset
    WHERE r.record_ref=:ref AND r.account_ref=:record_account AND r.consent_ref=:record_consent
    ORDER BY piece_offset"""


def live_query_sql(sql):
    if sql not in (RECORD_EXISTS_SQL, QUOTA_STATUS_SQL, CIPHERTEXT_CHUNKS_SQL):
        raise ValueError('reviewed live read required')
    return ('WITH authority AS MATERIALIZED ('+LIVE_RECORD_AUTHORITY_SQL+'), '
            'requested AS MATERIALIZED ('+sql+') '
            "SELECT 'authority' AS part,to_jsonb(a)::text AS payload FROM authority a "
            "UNION ALL SELECT 'record',to_jsonb(r)::text FROM requested r "
            'WHERE EXISTS (SELECT 1 FROM authority)')


def record_append_snapshot_sql(*, origin_probe=None):
    # All tentative writes stay in the caller's original transaction. Python
    # validates the complete fresh authority/touched-record proof before it
    # can commit. Missing/expired consent produces no writes at all.
    origin = ('origin_snapshot AS MATERIALIZED (' + origin_probe + '), ' if origin_probe else '')
    guard = (' AND EXISTS (SELECT 1 FROM origin_snapshot o WHERE to_jsonb(o)=CAST(:poppy_expected_origin AS jsonb))'
             if origin_probe else '')
    proof = (" UNION ALL SELECT 'origin',to_jsonb(o)::text FROM origin_snapshot o" if origin_probe else '')
    return ('WITH '+origin+'authority AS MATERIALIZED ('+LIVE_RECORD_AUTHORITY_SQL+'''),
        admitted AS MATERIALIZED (
            SELECT DISTINCT consent_ref FROM authority
            WHERE consent_ref=:consent''' + guard + ''' AND age_gate=:age AND policy=:policy
              AND (CAST(:expiry AS timestamptz) IS NULL OR CAST(:expiry AS timestamptz)>CAST(observed_at AS timestamptz))
        ), saved_parent AS (
            INSERT INTO care_sensitive.app_history_record(record_ref,account_ref,consent_ref,
                category,payload_ciphertext,encryption_key_ref,first_collected_at,delete_after,state)
            SELECT :ref,:account,consent_ref,:category,:ciphertext,:key,CAST(:collected AS timestamptz),CAST(:expiry AS timestamptz),:state
            FROM admitted RETURNING record_ref
        ), saved_descriptor AS (
            INSERT INTO care_sensitive.app_loop_envelope_record(record_ref,scope,kind,binding_sha256,
                crypto_contract_sha256,store_contract_sha256,sealed_collected_at,sealed_delete_after)
            SELECT record_ref,:scope,:kind,:binding,:crypto,:store,CAST(:collected AS timestamptz),CAST(:expiry AS timestamptz)
            FROM saved_parent RETURNING record_ref
        ) SELECT 'authority' AS part,to_jsonb(a)::text AS payload FROM authority a
        UNION ALL SELECT 'ack',jsonb_build_object('parents',(SELECT count(*) FROM saved_parent),
            'descriptors',(SELECT count(*) FROM saved_descriptor))::text''' + proof)


@dataclass(frozen=True,slots=True,repr=False)
class _LocalCryptoAuthority:
    """Held-transaction CPU steps only, never permission for KMS or delivery."""
    transaction:object
    aad:bytes
    fresh:object
    def __post_init__(self):
        if type(self.transaction) is not _Transaction or type(self.aad) is not bytes or not callable(self.fresh):
            raise TypeError('original transaction and record authorization required')
    def __call__(self,candidate):
        if candidate!=self.aad or not self.transaction.open:return False
        self.transaction.store._gate()
        return True
    def __repr__(self):return '<LocalCryptoAuthority redacted>'
    def __reduce_ex__(self,protocol):raise TypeError('transaction authority serialization prohibited')


class _Transaction:
    """Per-call authority, invalid after completion; no participant/data-key cache."""
    def __init__(self,store,tx,participant,account):
        self.store=store;self.tx=tx;self.participant=participant;self.account=account
        self.open=True;self.consent=None;self.granted=None;self.now=None;self.touched={}
        self._read_cache={}
        self._written=set()
        self._delivery_views=set()
        self._ciphertext_hashes={}
        self._pending_reads={}
    def query(self,sql,params):
        if not self.open:raise PermissionError('record transaction ended')
        return _rows(self.store.execute(sql,params,transaction_id=self.tx,formatted=True))
    def live(self):
        self._live_metadata()
        return True

    def live_query(self,sql,params):
        """One fresh authority/record snapshot; no authority reuse between calls."""
        if getattr(self.store,'transaction_authority',None) is None:
            self.live()
            return self.query(sql,params)
        self.store._gate()
        authority=self._authority_parameters(load('beta_privacy')['notices'],load('app_history_consent')['notice']['version'])
        if set(params)&set(authority):raise ValueError('distinct live read parameters required')
        batch=self.query(live_query_sql(sql),{**authority,**params})
        if any(set(row)!={'part','payload'} or row['part'] not in ('authority','record') for row in batch):
            raise PermissionError('exact live query snapshot required')
        self._validate_live([parse_auth_json(row['payload']) for row in batch if row['part']=='authority'])
        return [parse_auth_json(row['payload']) for row in batch if row['part']=='record']

    def _live_metadata(self):
        if not self.open:raise PermissionError('record transaction ended')
        self.store._gate();n=load('beta_privacy')['notices'];notice=load('app_history_consent')['notice']['version']
        # Every boundary still executes a fresh authority lock, session/clock
        # check and complete touched-record check. Combine their network round
        # trips into one statement; retain no authorization result between calls.
        # Data API's raw timestamptz wire value omits its offset. Text keeps
        # PostgreSQL's explicit zone, including inside the metadata JSON text.
        rows=self.query(LIVE_RECORD_AUTHORITY_SQL,self._authority_parameters(n,notice))
        return self._validate_live(rows)

    def _authority_parameters(self,n,notice):
        return dict(account=self.account,notice=notice,participant=self.participant,
                terms=n['service_terms']['version'],general=n['general_personal_information']['version'],
                sensitive=n['sensitive_information']['version'],refs=json.dumps(sorted(self.touched)))
    def _validate_live(self,rows):
        if (not 1<=len(rows)<=max(1,len(self.touched))
                or rows[0]['age_gate']!=load('beta_privacy')['age_gate']['allowed_value']
                or rows[0]['policy']!=load('app_sensitive_retention')['launch_policy']):
            raise PermissionError('current original notices/session/retention required')
        authority_fields=('consent_ref','policy','granted_at','age_gate','observed_at')
        if any(any(row[k]!=rows[0][k] for k in authority_fields) for row in rows):
            raise PermissionError('one current original authority required')
        row=rows[0];consent=row['consent_ref'];_ref(consent,'original consent')
        if self.consent is not None and self.consent!=consent:raise PermissionError('original consent changed')
        self.consent=consent;self.granted=_time(row['granted_at']);self.now=_time(row['observed_at'])
        # One bounded metadata object per row avoids Data API's per-row size
        # limit without weakening the existing maximum touched-record count.
        metadata=[parse_auth_json(r['touched_metadata']) for r in rows]
        if not self.touched:
            if metadata!=[None]:raise PermissionError('unexpected protected record metadata')
            metadata=[]
        if (len(metadata)!=len(self.touched)
                or any(type(r) is not dict for r in metadata)
                or {r['record_ref'] for r in metadata}!=set(self.touched)):
            raise PermissionError('original protected record changed or ended')
        if self.touched:
            for row in metadata:
                if self._descriptor(row)!=self.touched[row['record_ref']]:
                    raise PermissionError('original protected record changed or ended')
                cached=self._read_cache.get(row['record_ref'])
                expected=self._ciphertext_hashes.get(row['record_ref'])
                if expected is None and cached is not None:
                    expected=hashlib.sha256(cached[0][2]).hexdigest()
                if expected is not None:
                    if row.get('ciphertext_sha256')!=expected:
                        raise PermissionError('original protected ciphertext changed')
        self.store._gate()
        return metadata
    def _binding(self,binding):
        if type(binding) is not ServerLoopRecordBinding:raise ValueError('original server binding capability required')
        if len(self.touched)>=self.store.config['max_transaction_records'] and binding.record_ref not in self.touched:
            raise ValueError('bounded transaction records required')
        return binding

    def _fetch_uncached(self, bindings):
        missing = {}
        for binding in bindings:
            self._binding(binding)
            if binding.record_ref not in self._read_cache:
                missing[binding.record_ref] = binding
        batch_size = record_binding_contract()['ciphertext_read_batch_chunks']
        pending = list(missing.values())
        for offset in range(0, len(pending), batch_size):
            self.read_many(pending[offset:offset + batch_size])

    def validate_read_records(self,bindings):
        """Freshly validate a bounded set of already-read records in one statement.

        Only plaintext from this held transaction is reused. The final fresh
        authority snapshot checks every touched descriptor and ciphertext hash,
        and returns current deadlines; it is never an authorization cache.
        """
        if getattr(self.store,'transaction_authority',None) is None:
            raise TypeError('original public transaction authority required')
        if type(bindings) is not list or not 1<=len(bindings)<=self.store.config['max_transaction_records']:
            raise ValueError('bounded original bindings required')
        self._fetch_uncached(bindings)
        refs=set()
        for binding in bindings:
            self._binding(binding);refs.add(binding.record_ref)
            cached=self._read_cache[binding.record_ref]
            if parse_auth_json(cached[0][0])[4:8]!=[binding.category,binding.scope,binding.kind,binding.digest]:
                raise ValueError('original cached record binding differs')
        rows=[row for row in self._live_metadata() if row['record_ref'] in refs]
        if {row['record_ref'] for row in rows}!=refs:
            raise PermissionError('original protected sources required')
        return rows
    def _metadata(self,ref):
        return self._metadata_many([ref],include_ciphertext=True)

    def read_many(self,bindings,*,allow_missing=False):
        """Fetch ciphertext in one bounded query; keep fresh checks around EACH KMS call."""
        if type(bindings) is not list or not 1<=len(bindings)<=record_binding_contract()['ciphertext_read_batch_chunks']:
            raise ValueError('bounded original read bindings required')
        if getattr(self.store,'transaction_authority',None) is None:
            existing={r['record_ref'] for r in self._metadata_many([b.record_ref for b in bindings])} if allow_missing else None
            return {b.record_ref:self.read(binding=b) for b in bindings if existing is None or b.record_ref in existing}
        refs=[self._binding(b).record_ref for b in bindings]
        if len(set(refs))!=len(refs) or self._pending_reads:raise ValueError('distinct original reads required')
        params=self._authority_parameters(load('beta_privacy')['notices'],load('app_history_consent')['notice']['version'])
        batch=self.query(record_read_snapshot_sql(),{**params,'read_refs':json.dumps(refs)})
        if any(set(r)!={'part','payload'} or r['part'] not in ('authority','record') for r in batch):
            raise PermissionError('exact protected read snapshot required')
        self._validate_live([parse_auth_json(r['payload']) for r in batch if r['part']=='authority'])
        rows=[parse_auth_json(r['payload']) for r in batch if r['part']=='record']
        if (len({r['record_ref'] for r in rows})!=len(rows) or
                any(r['record_ref'] not in refs or r['account_ref']!=self.account or r['consent_ref']!=self.consent for r in rows)
                or (not allow_missing and len(rows)!=len(refs))):
            raise PermissionError('original protected read set required')
        self._pending_reads={r['record_ref']:r for r in rows}
        try:return {b.record_ref:self.read(binding=b) for b in bindings if b.record_ref in self._pending_reads}
        finally:self._pending_reads.clear()

    def original_deadline(self, binding):
        """Reuse only the authenticated source deadline inside this transaction.

        Append and final commit independently check every touched source against
        its descriptor, ciphertext and current expiry before releasing the turn.
        """
        self._binding(binding)
        cached = self._read_cache.get(binding.record_ref)
        if cached is not None and binding.record_ref in self.touched:
            aad = parse_auth_json(cached[0][0])
            if aad[4:8] != [binding.category, binding.scope, binding.kind, binding.digest]:
                raise PermissionError('Original source binding required')
            return aad[9]
        metadata = self._metadata_many([binding.record_ref])
        if len(metadata) != 1:
            raise PermissionError('Original live intake required')
        return metadata[0]['delete_after']

    def written_bytes(self,binding):
        """Own acknowledged writes only, never a read/authority cache.

        The transaction's final fresh check compares every descriptor/hash;
        an unknown write/commit ACK still poisons the underlying adapter.
        """
        if not self.open:raise PermissionError('record transaction ended')
        self._binding(binding)
        if binding.record_ref not in self._written:return None
        identity,plaintext=self._read_cache[binding.record_ref]
        if parse_auth_json(identity[0])[4:8]!=[binding.category,binding.scope,binding.kind,binding.digest]:
            raise ValueError('original written binding required')
        return plaintext

    def record_proofs(self,bindings):
        """Pin already authenticated bytes for an encrypted display projection."""
        self._fetch_uncached(bindings)
        proofs=[]
        for binding in bindings:
            self._binding(binding)
            cached=self._read_cache[binding.record_ref]
            aad=parse_auth_json(cached[0][0])
            if aad[4:8]!=[binding.category,binding.scope,binding.kind,binding.digest]:
                raise ValueError('original projection source binding required')
            proofs.append(dict(aad=aad,ciphertext_sha256=hashlib.sha256(cached[0][2]).hexdigest()))
        return proofs

    def validate_record_proofs(self,proofs):
        """Validate pinned source descriptors/hashes together, without decrypting bodies."""
        if type(proofs) is not list or not 1<=len(proofs)<=self.store.config['max_transaction_records']:
            raise ValueError('bounded protected projection sources required')
        for proof in proofs:
            if type(proof) is not dict or set(proof)!={'aad','ciphertext_sha256'}:
                raise ValueError('exact protected projection proof required')
            aad=proof['aad'];sha=proof['ciphertext_sha256']
            if (type(aad) is not list or len(aad)!=10 or aad[0]!=self.store.config['version']
                    or aad[2:4]!=[self.account,self.consent] or type(sha) is not str
                    or len(sha)!=64 or any(c not in '0123456789abcdef' for c in sha)):
                raise PermissionError('same-account same-consent projection required')
            ref=_ref(aad[1],'projection source');encoded=_json(aad)
            if ref not in self.touched and len(self.touched)>=self.store.config['max_transaction_records']:
                raise ValueError('bounded projection dependencies required')
            if ((ref in self.touched and self.touched[ref]!=encoded) or
                    (ref in self._ciphertext_hashes and self._ciphertext_hashes[ref]!=sha)):
                raise PermissionError('conflicting original projection sources')
            self.touched[ref]=encoded;self._ciphertext_hashes[ref]=sha
        return self._live_metadata()
    def _metadata_many(self,refs,*,include_ciphertext=False):
        return self.query(record_metadata_sql(include_ciphertext),
            dict(refs=json.dumps(refs),account=self.account,consent=self.consent))
    def _read_ciphertext(self,binding,row):
        # Never return a full hex ciphertext as one Data API row. Batches stay
        # below its response limit while keeping account/consent/expiry checks.
        c=record_binding_contract();crypto=self.store._crypto_policy()
        scope_name,limit_name=crypto['plaintext_scopes'][binding.scope]
        maximum=(load(scope_name)[limit_name]+len(crypto['header_magic'])+2+
            crypto['max_wrapped_key_bytes']+crypto['nonce_bytes']+crypto['authentication_tag_bytes'])
        size=row['ciphertext_size']
        if type(size) is not int or not 0<size<=maximum:raise ValueError('bounded retained ciphertext required')
        chunk=c['ciphertext_read_chunk_bytes'];batch=c['ciphertext_read_batch_chunks'];parts=[]
        inline=row.get('ciphertext')
        if inline is not None:
            if type(inline) is not str or size>chunk or len(inline)!=2*size:
                raise ValueError('exact bounded inline ciphertext required')
            result=bytes.fromhex(inline)
            if len(result)!=size:raise ValueError('complete inline ciphertext required')
            return result
        for start in range(1,size+1,chunk*batch):
            last=min(start+chunk*(batch-1),size)
            # Fresh authority/descriptor proof and bounded chunks share one
            # statement. The post-read validation and per-row size limits stay.
            rows=self.live_query(CIPHERTEXT_CHUNKS_SQL,dict(chunk_bytes=chunk,first_offset=start,last_offset=last,
                    ref=binding.record_ref,record_account=self.account,record_consent=self.consent))
            if any(type(item.get('chunk_offset')) is not int for item in rows):
                raise ValueError('exact ciphertext chunk offsets required')
            rows.sort(key=lambda item:item['chunk_offset'])
            expected=list(range(start,last+1,chunk))
            if len(rows)!=len(expected):raise PermissionError('complete original ciphertext batch required')
            for item,offset in zip(rows,expected):
                count=min(chunk,size-offset+1)
                if (set(item)!={'chunk_offset','ciphertext'} or type(item['chunk_offset']) is not int
                        or item['chunk_offset']!=offset or type(item['ciphertext']) is not str or len(item['ciphertext'])!=2*count):
                    raise ValueError('exact bounded ciphertext chunks required')
                part=bytes.fromhex(item['ciphertext'])
                if len(part)!=count:raise ValueError('complete ciphertext chunk required')
                parts.append(part)
            self.live()
        result=b''.join(parts)
        if len(result)!=size:raise ValueError('complete retained ciphertext required')
        return result

    def _descriptor(self,row):
        crypto=self.store._crypto_policy()
        collected=_time(row['first_collected_at']);sealed=_time(row['sealed_collected_at'])
        expiry=_time(row['delete_after']) if row['delete_after'] else None
        original_expiry=_time(row['sealed_delete_after']) if row['sealed_delete_after'] else None
        if (collected!=sealed or collected>self.now or self.granted>collected
                or row['crypto_contract_sha256']!=self.store._crypto_digest() or row['store_contract_sha256']!=self.store.digest
                or row['encryption_key_ref']!=crypto['key_ref_prefix']+crypto['key_id']
                or row['state']!=('PENDING_DELETE' if expiry else 'ACTIVE')
                or (expiry is not None and expiry<=self.now)
                or (original_expiry is not None and (expiry is None or expiry>original_expiry or original_expiry<=self.now))):
            raise PermissionError('live original versioned protected record required')
        return _json([self.store.config['version'],row['record_ref'],row['account_ref'],row['consent_ref'],
            row['category'],row['scope'],row['kind'],row['binding_sha256'],_text(collected),_text(original_expiry)])
    def _cipher(self,binding,aad,expiry=None):
        def authorize(candidate):
            if candidate!=aad:return False
            self.live()
            return expiry is None or expiry>self.now
        public_factory=getattr(self.store,'_cipher_for_local_steps',None)
        if public_factory is not None:
            return public_factory(binding.scope,authorize,_LocalCryptoAuthority(self,aad,authorize))
        return self.store._cipher_for(binding.scope,authorize)
    def _seal_record(self,binding,plaintext,existing_expires_at):
        binding=self._binding(binding)
        if self.store.mode!='write':raise PermissionError('reader cannot write protected records')
        if self.live_query(RECORD_EXISTS_SQL,{'ref':binding.record_ref}):
            raise ValueError('record identity cannot overwrite or recollect history')
        expiry=plan_sensitive_expiry(category=binding.category,first_collected_at=self.now,
            consent_policy=load('app_sensitive_retention')['launch_policy'],consent_granted_at=self.granted,
            existing_expires_at=_time(existing_expires_at) if existing_expires_at is not None else None)
        collected=self.now
        if expiry is not None and expiry<=self.now:raise PermissionError('expired original record cannot be stored')
        aad=_json([self.store.config['version'],binding.record_ref,self.account,self.consent,binding.category,
            binding.scope,binding.kind,binding.digest,_text(collected),_text(expiry)])
        cipher=self._cipher(binding,aad,expiry);encrypted=cipher.encrypt(plaintext,aad)
        batched=getattr(self.store,'transaction_authority',None) is not None
        # The public cipher already performs fresh SQL authorization before
        # returning. The next boundary is the combined authority/write below.
        if not batched:self.live()
        if expiry is not None and expiry<=self.now:raise PermissionError('record expired before insert')
        return cipher, encrypted, collected, expiry, aad

    def seal_review_session(self,binding,plaintext,original_expiry):
        if binding.scope!='admission' or len(binding.references)!=1:
            raise ValueError('Original review session required')
        cipher, encrypted, collected, expiry, _ = self._seal_record(binding,plaintext,original_expiry)
        return dict(key=cipher.key_ref, encrypted=encrypted, collected=_text(collected),
                    expiry=_text(expiry), binding=binding.digest, crypto=self.store._crypto_digest())

    def append(self,*,binding,plaintext,existing_expires_at=None):
        cipher, encrypted, collected, expiry, aad = self._seal_record(binding,plaintext,existing_expires_at)
        batched=getattr(self.store,'transaction_authority',None) is not None
        inserts=[('''INSERT INTO care_sensitive.app_history_record(record_ref,account_ref,consent_ref,
                category,payload_ciphertext,encryption_key_ref,first_collected_at,delete_after,state)
                VALUES(:ref,:account,:consent,:category,:ciphertext,:key,CAST(:collected AS timestamptz),CAST(:expiry AS timestamptz),:state)''',
                dict(ref=binding.record_ref,account=self.account,consent=self.consent,category=binding.category,
                    ciphertext=encrypted,key=cipher.key_ref,collected=_text(collected),expiry=_text(expiry),state='PENDING_DELETE' if expiry else 'ACTIVE')),
            ('''INSERT INTO care_sensitive.app_loop_envelope_record(record_ref,scope,kind,binding_sha256,
                crypto_contract_sha256,store_contract_sha256,sealed_collected_at,sealed_delete_after)
                VALUES(:ref,:scope,:kind,:binding,:crypto,:store,CAST(:collected AS timestamptz),CAST(:expiry AS timestamptz))''',
                dict(ref=binding.record_ref,scope=binding.scope,kind=binding.kind,binding=binding.digest,
                    crypto=self.store._crypto_digest(),store=self.store.digest,collected=_text(collected),expiry=_text(expiry)))]
        if batched:
            self.store._gate()
            authority=self._authority_parameters(load('beta_privacy')['notices'],load('app_history_consent')['notice']['version'])
            batch=self.query(record_append_snapshot_sql(),{**authority,**inserts[0][1],**inserts[1][1],
                'age':load('beta_privacy')['age_gate']['allowed_value'],
                'policy':load('app_sensitive_retention')['launch_policy']})
            if any(set(row)!={'part','payload'} or row['part'] not in ('authority','ack') for row in batch):
                raise RuntimeError('exact protected write snapshot required')
            self._validate_live([parse_auth_json(row['payload']) for row in batch if row['part']=='authority'])
            if [parse_auth_json(row['payload']) for row in batch if row['part']=='ack']!=[{'parents':1,'descriptors':1}]:
                raise RuntimeError('protected record pair acknowledgement invalid')
        elif getattr(self.store,'_request_plaintexts',None) is not None:
            # One atomic statement inserts the same immutable parent/descriptor
            # pair. Existing PK/FK/permission checks remain in PostgreSQL; a
            # failure in either write aborts the statement and its transaction.
            parent,descriptor=inserts
            sql=('WITH saved_parent AS ('+parent[0]+' RETURNING record_ref), '
                 'saved_descriptor AS ('+descriptor[0]+' RETURNING record_ref) '
                 'SELECT (SELECT count(*)::integer FROM saved_parent) AS parents, '
                 '(SELECT count(*)::integer FROM saved_descriptor) AS descriptors')
            self.store._gate()
            rows=self.query(sql,{**parent[1],**descriptor[1]})
            if rows!=[{'parents':1,'descriptors':1}]:
                raise RuntimeError('protected record pair acknowledgement invalid')
        else:
            for sql,params in inserts:
                self.store._gate();ack=self.store.execute(sql,params,transaction_id=self.tx).get('numberOfRecordsUpdated')
                if type(ack) is not int or ack!=1:raise RuntimeError('protected record insert acknowledgement invalid')
        self.touched[binding.record_ref]=aad
        request_cache_factory=getattr(self.store,'_request_plaintexts',None)
        if request_cache_factory is not None:
            self._read_cache[binding.record_ref]=((aad,cipher.key_ref,encrypted),plaintext)
            self._ciphertext_hashes[binding.record_ref]=hashlib.sha256(encrypted).hexdigest()
            self._written.add(binding.record_ref)
        # The atomic write returned exact row ACKs. The mandatory transaction
        # release check validates its new descriptor/hash before commit.
        if not batched:self.live()
        if request_cache_factory is not None:
            request_cache=request_cache_factory()
            key=(self.account,self.consent,binding.record_ref,binding.digest)
            if key in request_cache or len(request_cache)<self.store.config['max_transaction_records']:
                request_cache[key]=self._read_cache[binding.record_ref]
        return {'saved':True,'record_ref':binding.record_ref}
    def read(self,*,binding):
        binding=self._binding(binding)
        cached=self._read_cache.get(binding.record_ref)
        if cached is not None and getattr(self.store,'transaction_authority',None) is not None:
            # Request-owned plaintext only, while the original SQL locks are
            # held. Fresh authority + complete descriptors + SHA256 of the
            # retained ciphertext are checked together on every reuse. There
            # is no cross-transaction, cross-account or TTL authorization cache.
            aad=parse_auth_json(cached[0][0])
            if aad[4:8]!=[binding.category,binding.scope,binding.kind,binding.digest]:
                raise ValueError('original cached record binding differs')
            self.live()
            self.store._gate()
            return cached[1]
        if binding.record_ref in self._pending_reads:
            self.store._gate()
            rows=[self._pending_reads.pop(binding.record_ref)]
        elif getattr(self.store,'transaction_authority',None) is not None:
            self.store._gate()
            params=self._authority_parameters(load('beta_privacy')['notices'],load('app_history_consent')['notice']['version'])
            batch=self.query(record_read_snapshot_sql(),{**params,'read_refs':json.dumps([binding.record_ref])})
            if any(row.get('part') not in ('authority','record') for row in batch):
                raise PermissionError('unexpected protected snapshot')
            self._validate_live([parse_auth_json(row['payload']) for row in batch if row['part']=='authority'])
            rows=[parse_auth_json(row['payload']) for row in batch if row['part']=='record']
            if any(row['record_ref']!=binding.record_ref or row['account_ref']!=self.account
                   or row['consent_ref']!=self.consent for row in rows):
                raise PermissionError('original protected record required')
        else:
            self.live();rows=self._metadata(binding.record_ref)
        if len(rows)!=1:raise PermissionError('live same-account same-consent versioned record required')
        row=rows[0]
        if (row['scope'],row['kind'],row['category'],row['binding_sha256'])!=(binding.scope,binding.kind,binding.category,binding.digest):
            raise ValueError('original server record binding differs')
        aad=self._descriptor(row);self.touched[binding.record_ref]=aad
        ciphertext=self._read_ciphertext(binding,row)
        self._ciphertext_hashes[binding.record_ref]=hashlib.sha256(ciphertext).hexdigest()
        identity=(aad, row['encryption_key_ref'], ciphertext)
        cached=self._read_cache.get(binding.record_ref)
        request_cache=None
        request_cache_key=None
        request_cache_factory=getattr(self.store,'_request_plaintexts',None)
        if request_cache_factory is not None:
            request_cache=request_cache_factory()
            request_cache_key=(self.account,self.consent,binding.record_ref,binding.digest)
            if cached is None:
                cached=request_cache.get(request_cache_key)
        if cached is not None and cached[0]==identity:
            # Same transaction only; fresh metadata, exact ciphertext and all
            # original lifetime/authority checks above and below remain.
            plaintext=cached[1]
        else:
            cipher=self._cipher(binding,aad)
            plaintext=cipher.decrypt(ciphertext,aad,key_ref=row['encryption_key_ref'])
        self._read_cache[binding.record_ref]=(identity,plaintext)
        # Include this ciphertext in the final live comparison before release.
        # KMS decrypt already checks fresh authority, descriptor AND the hash
        # pinned above after its response. A plaintext reuse has no KMS boundary.
        if cached is not None and cached[0]==identity:self.live()
        if request_cache is not None:
            # Bound memory to the existing per-transaction record ceiling. A
            # different ciphertext/contract/consent can never reuse plaintext.
            if request_cache_key in request_cache or len(request_cache)<self.store.config['max_transaction_records']:
                request_cache[request_cache_key]=(identity,plaintext)
        return plaintext
