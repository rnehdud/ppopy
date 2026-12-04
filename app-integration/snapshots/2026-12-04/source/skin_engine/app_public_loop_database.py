"""Four distinct request-owned public DB roles, no TEST adapter conversion.

Auth checks use READ COMMITTED/READ ONLY and requery current authority. Reader,
writer and quota transactions are tracked separately. An unknown DB outcome
stops every adapter in this request; no cleanup SDK follows it.
"""
from .app_public_data_api import PublicRequestDataApi
from .app_public_dispatch import PublicRequestOperation
from .config_loader import load


class PublicLoopRequestDatabase:
    member_sql_batches = True
    def __init__(self,*,operation,auth,reader,writer,reserver,dispose):
        values=dict(auth=auth,reader=reader,writer=writer,reserver=reserver)
        if (type(operation) is not PublicRequestOperation or operation._operation not in ('member_read','member_intake')
                or not callable(dispose) or any(type(db) is not PublicRequestDataApi or db._operation is not operation for db in values.values())
                or {k:db._purpose for k,db in values.items()}!={'auth':'account','reader':'loop_read','writer':'loop_write','reserver':'loop_reserve'}
                or len({id(db) for db in values.values()})!=4
                or len({db._binding()['secretArn'] for db in values.values()})!=4
                or len({(db._binding()['resourceArn'],db._binding()['database']) for db in values.values()})!=1):
            raise TypeError('four distinct same-request public loop credentials required')
        operation.check()
        self._operation=operation;self._adapters=values;self._dispose=dispose
        self._mode='read' if operation._operation=='member_read' else 'write'
        self._open=True;self._uncertain=False;self._transactions={};self._settled=set();self._auth_tx=None;self._count=0;self._quota_projection_tx=None
        # Plaintext is reusable only during this exact authenticated HTTP request.
        # Every reuse still reads current metadata AND exact ciphertext under a
        # fresh account/consent lock. This never stores an authorization or key.
        self._record_plaintexts={}

    def __repr__(self):return '<PublicLoopRequestDatabase redacted>'

    def _live(self):
        if not self._open or self._uncertain:raise PermissionError('original loop database request ended')
        self._operation.check()
        # All four roles share this exact request operation. Validate it once
        # per synchronous boundary, then retain each adapter's separate binding
        # and poison checks. Every actual SDK call also checks its own operation.
        for db in self._adapters.values():
            if type(db) is not PublicRequestDataApi or db._operation is not self._operation:
                raise PermissionError('same original request adapters required')
            db._check_binding()
        return True

    def _call(self,db,name,*args,**kwargs):
        try:return getattr(db,name)(*args,**kwargs)
        except Exception:
            if db._poisoned:self._uncertain=True
            raise

    def _bound_wait(self,db,tx):
        c=load('app_public_loop_store_review')
        if c.get('lock_timeout_ms')!=2000 or c.get('statement_timeout_ms')!=10000:
            raise PermissionError('reviewed bounded public SQL wait required')
        # Transaction-local limits also cover a fresh request blocked behind an
        # abandoned unknown transaction. Never clean up or replay that prior
        # request. A statement timeout still quarantines this request's ports.
        self._call(db,'execute',"SELECT set_config('lock_timeout',:lock_wait,true),set_config('statement_timeout',:statement_wait,true)",
            dict(lock_wait='2000ms',statement_wait='10000ms'),transaction_id=tx)

    def verify_execute(self,*args,**kwargs):
        self._live()
        if kwargs.get('transaction_id') is not None:raise PermissionError('auth cannot borrow a loop transaction')
        auth=self._adapters['auth']
        if self._auth_tx is None:
            self._auth_tx=self._call(auth,'begin_read_only')
            self._bound_wait(auth,self._auth_tx)
        kwargs.pop('transaction_id',None)
        result=self._call(auth,'execute',*args,**kwargs,transaction_id=self._auth_tx)
        self._live();return result

    def execute(self,sql,parameters=None,*,transaction_id=None,formatted=False):
        self._live()
        role='reserver' if transaction_id is None else self._transactions.get(transaction_id)
        if role is None:raise PermissionError('owned loop transaction required')
        projection=transaction_id is not None and transaction_id is self._quota_projection_tx
        if projection and (sql!='SET TRANSACTION ISOLATION LEVEL REPEATABLE READ' or parameters is not None or formatted):
            raise PermissionError('quota projection requires repeatable read first')
        result=self._call(self._adapters[role],'execute',sql,parameters,transaction_id=transaction_id,formatted=formatted)
        if projection:
            self._quota_projection_tx=None
            self._bound_wait(self._adapters[role],transaction_id)
        self._live();return result

    def _begin(self,role,*,quota_projection=False):
        self._live()
        c=load('app_public_loop_store_review')
        maximum=c['max_request_transactions']
        if type(maximum) is not int or not 1<=maximum<=64 or self._count>=maximum:
            raise PermissionError('bounded original loop transactions required')
        if role in self._transactions.values():raise PermissionError('one live transaction per role required')
        if self._mode=='read' and role!='reader':raise PermissionError('read request cannot reserve or write')
        db=self._adapters[role];tx=self._call(db,'begin');self._count+=1
        if tx in self._transactions or tx in self._settled or tx is self._auth_tx:
            raise PermissionError('unique original transaction required')
        self._transactions[tx]=role
        if quota_projection:
            self._quota_projection_tx=tx
        else:
            self._bound_wait(db,tx)
        return tx

    def begin(self):return self._begin('reader' if self._mode=='read' else 'writer')
    def reserve_begin(self):return self._begin('reserver')
    def quota_projection_begin(self):
        # PostgreSQL requires the isolation statement before the timeout query.
        return self._begin('reserver',quota_projection=True)

    def commit(self,tx):
        self._live();role=self._transactions.pop(tx,None)
        if role is None:raise PermissionError('owned loop transaction required')
        self._settled.add(tx);db=self._adapters[role]
        try:self._call(db,'commit',tx)
        except Exception:
            # A local denial before commit dispatch leaves a known transaction.
            # Unknown SDK results instead quarantine all request adapters.
            if not self._uncertain and db._active is tx:self._call(db,'rollback',tx)
            raise
        self._live()

    def rollback(self,tx):
        role=self._transactions.pop(tx,None)
        if role is None:
            if tx in self._settled:return
            raise PermissionError('owned loop transaction required')
        self._settled.add(tx)
        if not self._uncertain:self._call(self._adapters[role],'rollback',tx)

    def release_before_inference(self):
        """End the request's read-only auth transaction before running the model."""
        self._live()
        if self._transactions or self._quota_projection_tx is not None:
            raise PermissionError('Cannot infer during an active member transaction')
        if self._auth_tx is not None:
            self._call(self._adapters['auth'],'rollback',self._auth_tx)
            self._auth_tx=None
        self._live()

    def close(self):
        if not self._open:return
        self._record_plaintexts.clear()
        self._open=False;failed=False
        if not self._uncertain:
            for tx,role in tuple(self._transactions.items()):
                self._transactions.pop(tx);self._settled.add(tx)
                try:self._call(self._adapters[role],'rollback',tx)
                except Exception:failed=True
                if self._uncertain:break
            if not self._uncertain and self._auth_tx is not None:
                try:self._call(self._adapters['auth'],'rollback',self._auth_tx)
                except Exception:failed=True
        self._transactions.clear();self._auth_tx=None
        try:self._dispose()
        except Exception:failed=True
        if failed:raise RuntimeError('public loop resource cleanup unconfirmed')
