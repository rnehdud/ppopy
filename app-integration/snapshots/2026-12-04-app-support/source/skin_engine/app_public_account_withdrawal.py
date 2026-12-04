"""Ordinary public account closure using the current bearer, no reauthentication.

Acknowledged closure schedules service deletion. It never certifies provider,
physical purge, device or backup completion. The final factory supplies the
separately reviewed best-effort worker wakeup; no worker is registered here.
"""
from .app_account_withdrawal import PostgresAppAccountWithdrawalRepository
from .app_account_withdrawal_route import AppAccountWithdrawalRoute
from .app_public_data_api import PublicRequestDataApi
from .app_public_dispatch import PublicRequestOperation
from .app_public_runtime_context import require_public_runtime_context
from .app_server_verifiers import PostgresBearerSessionVerifier
from .config_loader import load


def _policy():
    p=load('app_public_account_withdrawal_contract')
    expected=dict(version='1.0.0-public-account-withdrawal-20261020',
        scope='ordinary_public_account_closure_acceptance_not_erasure_receipt',
        http=dict(path='/api/v1/app/account/withdrawal',method='DELETE',authorization_scheme='Bearer'),
        response_fields=['schema_version','account_closed','history_deletion_scheduled','deletion_completed'])
    if p!=expected:raise ValueError('exact ordinary public closure contract required')
    return p


class PublicAccountWithdrawalRoute(AppAccountWithdrawalRoute):
    def __init__(self,*,operation,verify_session,repository,after_commit):
        if type(operation) is not PublicRequestOperation or operation._operation!='account_withdrawal':
            raise TypeError('original public account-withdrawal request required')
        operation.check();self._operation=operation
        super().__init__(verify_session=verify_session,repository=repository,after_commit=after_commit)

    def _policy(self):
        self._operation.check()
        return _policy()

    def _route_available(self,policy):
        self._operation.check()
        return True


def compose_public_account_withdrawal_route(*,context,client_factory,after_commit_wakeup,after_history_ended=None):
    require_public_runtime_context(context,'member_read')
    _policy()
    if not callable(client_factory) or not callable(after_commit_wakeup):
        raise TypeError('trusted client factory and reviewed worker wakeup required')
    def handle(event,operation):
        if (type(operation) is not PublicRequestOperation or operation._context is not context
                or operation._operation!='account_withdrawal'):
            raise TypeError('same original public closure dispatch required')
        operation.check()
        db=PublicRequestDataApi(client_factory('rds-data'),operation=operation,purpose='account')
        verifier=PostgresBearerSessionVerifier(db.execute)
        repository=PostgresAppAccountWithdrawalRepository(db.execute,db.begin,db.commit,db.rollback,after_history_ended=after_history_ended)
        return PublicAccountWithdrawalRoute(operation=operation,verify_session=verifier.verify,
            repository=repository,after_commit=lambda:after_commit_wakeup(operation)).handle(event)
    return {('DELETE','/api/v1/app/account/withdrawal'):handle}
