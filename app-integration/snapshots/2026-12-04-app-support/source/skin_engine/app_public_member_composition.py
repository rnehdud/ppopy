"""Public member handlers using the existing session and transaction protocols.

Returns nine real handlers, to be joined with login, skin-state, account closure
and loop composition before the full dispatcher can be constructed. It never
fills missing routes with success stubs or calls a TEST composer.
"""
from .app_account_access import AccountAccessService, _require_server_sensitive_consent_context
from .app_account_postgres import PostgresAccountRepository
from .app_authenticated_freemium import AuthenticatedFreemiumService
from .app_freemium_postgres import PostgresFreemiumQuotaRepository
from .app_history_postgres import PostgresAppHistoryLifecycle
from .app_public_data_api import PublicRequestDataApi
from .app_public_dispatch import PublicRequestOperation
from .app_public_history_route import AppPublicHistoryConsentRoute
from .app_public_runtime_context import require_public_runtime_context
from .app_quota_status_route import AppQuotaStatusRoute
from .app_routine_portfolio import PostgresRoutinePortfolioRepository
from .app_routine_portfolio_route import AppRoutinePortfolioRoute
from .app_saved_candidates import PostgresSavedCandidatesRepository
from .app_saved_candidates_route import AppSavedCandidatesRoute
from .app_server_verifiers import PostgresBearerSessionVerifier,PostgresBearerSessionRevoker,PostgresSensitiveConsentVerifier
from .app_session_route import AppSessionRestoreRoute,AppSessionLogoutRoute
from .app_public_session_restore import public_session_handler
from .config_loader import load
from .app_participant_context import require_server_participant_context


def public_catalog_account(accounts, participant):
    # Only the ordinary member action: a future sensitive/public reclassification
    # must not silently inherit this fast path. No authority survives this call.
    policy = load("app_login_plan")
    if ("catalog_browse" not in policy["member_actions"] or "catalog_browse" in policy["sensitive_actions"]
            or "catalog_browse" in policy["public_actions"]):
        raise PermissionError("ordinary catalog member access required")
    session = require_server_participant_context(participant)
    return accounts.current_member_account(session.participant_id)


class _CatalogMemberBinding:
    def _account(self, participant):
        return public_catalog_account(self.accounts, participant)


class _PublicPortfolio(_CatalogMemberBinding, PostgresRoutinePortfolioRepository):
    pass


class _PublicSavedCandidates(_CatalogMemberBinding, PostgresSavedCandidatesRepository):
    pass


class _PublicSessionAccess(AccountAccessService):
    def verify_notice_acceptance(self, *, participant, sensitive_consent):
        # Only a receipt; the route still reverifies the bearer and consent capability.
        session = require_server_participant_context(participant)
        _require_server_sensitive_consent_context(sensitive_consent).require_participant(session.participant_id)
        self.accounts.current_member_account(session.participant_id, include_sensitive_notice=True)


class _PublicQuotaDisplay(AuthenticatedFreemiumService):
    def _display_account(self, session):
        return self.accounts.current_member_account(session.participant_id)



class _PublicSessionRevoker:
    """The shared compare-and-swap logout runs inside an explicit transaction."""
    def __init__(self, db):
        self.db=db

    def revoke(self, token):
        tx=self.db.begin()
        try:
            revoker=PostgresBearerSessionRevoker(
                lambda sql,parameters: self.db.execute(sql,parameters,transaction_id=tx))
            revoker.revoke(token)
            self.db.commit(tx)
        except Exception:
            # The adapter itself suppresses all SDK work after an unknown ACK.
            self.db.rollback(tx)
            raise


def _member_display_route(kind, db, execute, quota=None):
    accounts = PostgresAccountRepository(execute, db.begin, db.commit, db.rollback)
    args = dict(accounts=accounts, access=AccountAccessService(accounts))
    verify = PostgresBearerSessionVerifier(execute).verify_for_member_access
    if kind == 'quota':
        return AppQuotaStatusRoute(verify_session=verify, service=_PublicQuotaDisplay(accounts,
            PostgresFreemiumQuotaRepository(quota.execute, quota.begin, quota.commit, quota.rollback)))
    if kind == 'portfolio':
        repository = _PublicPortfolio(execute, db.begin, db.commit, db.rollback, **args)
        return AppRoutinePortfolioRoute(verify_session=verify, repository=repository)
    repository = _PublicSavedCandidates(execute, db.begin, db.commit, db.rollback, **args)
    return AppSavedCandidatesRoute(verify_session=verify, repository=repository)


def _read_member_display(kind, event, db, quota=None):
    # Each SELECT sees the latest committed state. Start only after the route
    # validates the request. Never share this transaction with another request.
    tx = None
    def execute(sql, parameters, *, formatted):
        nonlocal tx
        if tx is None:
            tx = db._begin(read_only=True, probe_on_open=False, read_committed=True)
        return db.execute(sql, parameters, transaction_id=tx, formatted=formatted)
    try:
        response = _member_display_route(kind, db, execute, quota).handle(event)
        if tx is not None and response['statusCode'] == 200:
            db._probe()
        return response
    finally:
        if tx is not None and not db._poisoned and not db._operation._uncertain:
            db.rollback(tx)


def compose_public_member_routes(*, context, client_factory, after_history_ended=None):
    require_public_runtime_context(context,'member_read')
    if not callable(client_factory):
        raise TypeError('trusted lazy Data API client factory required')
    expected={('GET','/api/v1/app/auth/session'):'session',
              ('DELETE','/api/v1/app/auth/session'):'logout',
              ('GET','/api/v1/app/portfolio'):'portfolio',('PUT','/api/v1/app/portfolio'):'portfolio',
              ('GET','/api/v1/app/saved-candidates'):'candidates',('PUT','/api/v1/app/saved-candidates'):'candidates',
              ('GET','/api/v1/app/history-consent'):'history',('POST','/api/v1/app/history-consent'):'history',
              ('GET','/api/v1/app/quota-status'):'quota'}
    plan=load('app_login_plan');nav=load('miray_navigation');history=load('app_history_consent')['http']
    paths={'session':plan['session_restore']['path'],'logout':plan['session_logout']['path'],
           'portfolio':nav['portfolio_http']['path'],'candidates':nav['saved_candidates_http']['path'],
           'history':history['path'],'quota':nav['quota_status_http']['path']}
    if any(path!=paths[kind] for (_,path),kind in expected.items()):
        raise ValueError('shared member route paths differ from public route contract')

    def callback(kind, method):
        if kind == 'session':
            return public_session_handler(context, client_factory)
        def handle(event,operation):
            if type(operation) is not PublicRequestOperation or operation._context is not context:
                raise TypeError('same public dispatch request required')
            operation.check()
            client=client_factory('rds-data')
            operation.check()
            db=PublicRequestDataApi(client,operation=operation,purpose='account')
            if kind in ('portfolio','candidates'):
                if method == 'GET':
                    return _read_member_display(kind, event, db)
                return _member_display_route(kind, db, db.execute).handle(event)
            if kind == 'quota':
                quota = PublicRequestDataApi(client, operation=operation, purpose='quota_read')
                return _read_member_display(kind, event, db, quota)
            accounts=PostgresAccountRepository(db.execute,db.begin,db.commit,db.rollback)
            access=AccountAccessService(accounts)
            verifier=PostgresBearerSessionVerifier(db.execute)
            sensitive=PostgresSensitiveConsentVerifier(accounts)
            if kind=='logout':
                route=AppSessionLogoutRoute(revoker=_PublicSessionRevoker(db))
            elif kind=='history':
                route=AppPublicHistoryConsentRoute(context=context,verify_session=verifier.verify,
                    verify_sensitive_consent=sensitive.verify,
                    lifecycle=PostgresAppHistoryLifecycle(db.execute,db.begin,db.commit,db.rollback,
                        accounts=accounts,history_notice_version=load('app_history_consent')['notice']['version'],after_history_ended=after_history_ended))
            return route.handle(event)
        return handle
    return {key:callback(kind,key[0]) for key,kind in expected.items()}
