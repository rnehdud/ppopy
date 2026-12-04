"""Internal-worker-only fixed SDK transport; adapters own per-call budgets."""
from .app_public_sdk import _FixedPublicSDKClients
from .app_public_worker_context import PublicInternalWorkerOperation


class PublicWorkerSDKClients(_FixedPublicSDKClients):
    _services=frozenset(('rds-data','kms','secretsmanager'))

    def __init__(self,*,operation,session_factory=None):
        if type(operation) is not PublicInternalWorkerOperation or operation._operation not in ('provider_revoke','hourly_expiry','daily_retention','closure_cleanup'):
            raise TypeError('original internal public worker required')
        self._services=self._services if operation._operation in ('provider_revoke','closure_cleanup') else frozenset(('rds-data',))
        self._operation=operation;self._initialize(session_factory)

    def _check(self):self._operation.check()

    def __repr__(self):return '<PublicWorkerSDKClients bounded>'
