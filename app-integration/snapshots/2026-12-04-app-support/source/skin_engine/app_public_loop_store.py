"""Public record transactions over separate SQL credentials and public crypto.

Shares locked account/consent/expiry/descriptor SQL, never TEST admission or
TEST ciphertext. Domain validation must issue opaque server record bindings;
this storage adapter does not accept HTTP JSON as a record capability.
"""
from copy import deepcopy
import hashlib

from .app_public_loop_crypto import PublicLoopEnvelopeCipher,_policy as crypto_policy
from .app_public_loop_database import PublicLoopRequestDatabase
from .miray_closed_loop_envelope_store_test import (
    _LoopEnvelopeRecordStore,LockBoundLoopBearerVerifier,record_binding_contract,_json)
from .config_loader import load


def _policy():
    p=load('app_public_loop_store_review');binding=record_binding_contract()
    expected=dict(version='1.0.1-public-loop-store-20261020',scope='public_service_loop_store_not_TEST_or_research',
        max_transaction_records=168,max_request_transactions=64,lock_timeout_ms=2000,statement_timeout_ms=10000,
        binding_max_references=binding['binding_max_references'],binding_kind_config=binding['binding_kind_config'])
    if p!=expected or _json(p)!=_json(expected):raise PermissionError('reviewed public store bounds required')
    crypto,bounds=crypto_policy()
    domains={scope:load(name) for scope,name in p['binding_kind_config'].items()}
    snapshot=_json([p,binding,crypto,bounds,domains,load('beta_privacy'),load('app_sensitive_retention'),load('app_history_consent')])
    return p,snapshot


class PublicLoopEnvelopeRecordStore(_LoopEnvelopeRecordStore):
    def __init__(self,*,database,client_factory,locked_session_verifier,request_authority=None,transaction_authority=None):
        if (type(database) is not PublicLoopRequestDatabase or not callable(client_factory)
                or type(locked_session_verifier) is not LockBoundLoopBearerVerifier
                or locked_session_verifier.execute!=database.verify_execute):
            raise TypeError('same original public database and lock-bound bearer verifier required')
        if request_authority is not None and not callable(request_authority):
            raise TypeError('trusted original request authority callback required')
        if transaction_authority is not None and not callable(transaction_authority):
            raise TypeError('trusted original transaction authority callback required')
        database._live();p,snapshot=_policy()
        self._database=database;self._operation=database._operation;self._snapshot=snapshot
        self.execute,self.begin,self.commit,self.rollback=database.execute,database.begin,database.commit,database.rollback
        self.mode=database._mode;self.client_factory=client_factory;self._original_factory=client_factory
        self.locked_session_verifier=locked_session_verifier;self._initial_locked_session_verifier=locked_session_verifier
        self.request_authority=request_authority;self._initial_request_authority=request_authority
        self.transaction_authority=transaction_authority;self._initial_transaction_authority=transaction_authority
        self.config=deepcopy(p);self.digest=hashlib.sha256(snapshot).hexdigest()
        self._gate()

    def __repr__(self):return '<PublicLoopEnvelopeRecordStore redacted>'

    def _gate(self):
        self._database._live()
        if (self.request_authority is not self._initial_request_authority
                or self.transaction_authority is not self._initial_transaction_authority
                or (self.request_authority is not None and self.request_authority() is not True)):
            raise PermissionError('original public request authority ended')
        # Inside the original locked transaction this is a local identity and
        # monotonic-expiry check, not another SQL bearer lookup. Never skip it.
        p,snapshot=_policy()
        if (snapshot!=self._snapshot or _json(self.config)!=_json(p) or self.digest!=hashlib.sha256(snapshot).hexdigest()
                or self.client_factory is not self._original_factory
                or self.locked_session_verifier is not self._initial_locked_session_verifier
                or self.execute!=self._database.execute or self.begin!=self._database.begin
                or self.commit!=self._database.commit or self.rollback!=self._database.rollback
                or self.mode!=self._database._mode):
            raise PermissionError('original public loop store authority ended')
        if self.transaction_authority is not None and self.locked_session_verifier._locked is not None:
            # _live() already checked this exact database/runtime above. The
            # locked verifier additionally checks the original token, store,
            # transaction and monotonic deadline without repeating _live().
            self.locked_session_verifier.verify_for_member_login(self.locked_session_verifier._locked[1])

    def bind_first_intake_context(self):
        # One request-owned store. Pin identity for equality only; each
        # transaction still locks the account and verifies live authority.
        if self.mode!='write' or hasattr(self,'_intake_identity'):
            raise PermissionError('fresh member intake store required')
        self._intake_identity=None

    def transaction(self,*,participant,sensitive_consent,work):
        if not hasattr(self,'_intake_identity'):
            return super().transaction(participant=participant,sensitive_consent=sensitive_consent,work=work)
        def same_context(ctx):
            identity=(ctx.account,ctx.consent)
            if self._intake_identity is None:self._intake_identity=identity
            if self._intake_identity!=identity:raise PermissionError('original intake context changed')
            return work(ctx)
        return super().transaction(participant=participant,sensitive_consent=sensitive_consent,work=same_context)

    def _transaction_gate(self):
        self._gate()
        if self.transaction_authority is not None and self.transaction_authority() is not True:
            raise PermissionError('current transaction member authority ended')

    def _crypto_policy(self):self._gate();return crypto_policy()[0]

    def _request_plaintexts(self):
        self._gate()
        return self._database._record_plaintexts

    def _crypto_digest(self):
        self._gate();p,bounds=crypto_policy();return hashlib.sha256(_json([p,bounds])).hexdigest()

    def _cipher_for(self,scope,authorize):
        self._gate();client=self.client_factory('kms');self._gate()
        return PublicLoopEnvelopeCipher(client,operation=self._operation,scope=scope,authorize=authorize)

    def _cipher_for_local_steps(self,scope,authorize,local_authorize):
        self._gate();client=self.client_factory('kms');self._gate()
        return PublicLoopEnvelopeCipher(client,operation=self._operation,scope=scope,
            authorize=authorize,local_authorize=local_authorize)
