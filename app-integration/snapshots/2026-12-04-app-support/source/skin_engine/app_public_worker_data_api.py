"""Worker-only source/credential transport; no member or TEST capability cast."""
from .app_public_data_api import _PublicDataApiTransport
from .app_public_worker_context import PublicInternalWorkerOperation,worker_policy
from .config_loader import load


class PublicWorkerDataApi(_PublicDataApiTransport):
    def __repr__(self):return '<PublicWorkerDataApi redacted>'

    def __init__(self,client,*,operation,purpose):
        if type(operation) is not PublicInternalWorkerOperation:
            raise TypeError('original internal public worker operation required')
        operation.check()
        super().__init__(client,operation=operation,purpose=purpose)

    def _binding_contract(self):
        return (load('app_public_worker_database_binding_review'),load('app_public_runtime_review')['internal_worker'],
            '1.0.0-public-worker-database-binding-20261020',
            'internal_public_worker_source_and_nonowner_credential_review',set(worker_policy()['jobs']))

    def _resume_policy(self):return worker_policy()['database_resume_retry']

    def _begin(self,*,read_only=False):
        tx=super()._begin(read_only=read_only)
        # SET LOCAL is permitted before the caller's first isolation statement;
        # SELECT set_config would start a query and prevent REPEATABLE READ.
        try:
            self._check();self._execute("SET LOCAL lock_timeout='2000ms'")
            self._check();self._execute("SET LOCAL statement_timeout='10000ms'")
        except Exception:
            if not self._poisoned:self.rollback(tx)
            raise
        return tx

    @property
    def _poisoned(self):return self._worker_poisoned

    @_poisoned.setter
    def _poisoned(self,value):
        self._worker_poisoned=value
        if value:self._operation._quarantine()

    def _call(self,name,**kwargs):
        if name!='rollback_transaction':self._operation.check()
        self._operation._count_sdk('rds-data',name)
        return super()._call(name,**kwargs)
