"""Public age/notice-gated bearer issuance and original Apple nonce preparation.

These are prerequisites for the three provider login adapters, not a provider
login fallback. The full dispatcher still requires those real adapters.
"""
from .app_apple_login_route import AppAppleChallengeRoute
from .app_apple_nonce import PostgresAppleLoginNonce
from .app_protection_issue_limit import PostgresAppProtectionIssueGate
from .app_protection_session import PostgresAppProtectionSessionIssuer
from .app_protection_session_route import AppProtectionSessionRoute
from .app_public_data_api import PublicRequestDataApi
from .app_public_dispatch import PublicRequestOperation
from .app_public_runtime_context import require_public_runtime_context
from .app_server_verifiers import PostgresBearerSessionVerifier
from .config_loader import load


class PublicAppleLoginNonce(PostgresAppleLoginNonce):
    """Issue the original nonce atomically; verification remains a read."""
    def __init__(self, db):
        if type(db) is not PublicRequestDataApi or db._operation._operation!='new_login':
            raise TypeError('public login request-bound database required')
        super().__init__(db.execute)
        self.db=db

    def issue(self, *, participant, current_token):
        tx=self.db.begin()
        try:
            original=PostgresAppleLoginNonce(
                lambda sql,parameters=None,**kwargs: self.db.execute(
                    sql,parameters,transaction_id=tx,**kwargs))
            result=original.issue(participant=participant,current_token=current_token)
            self.db.commit(tx)
            return result
        except Exception:
            self.db.rollback(tx)
            raise


def compose_public_login_entry_routes(*, context, client_factory, rate_key=None, rate_key_loader=None):
    require_public_runtime_context(context,'member_read')
    if (not callable(client_factory) or (rate_key is None)==(rate_key_loader is None)
            or (rate_key is not None and (type(rate_key) is not bytes or len(rate_key)<32))
            or (rate_key_loader is not None and not callable(rate_key_loader))):
        raise ValueError('trusted lazy Data API factory and existing rate HMAC key required')
    plan=load('app_login_plan')
    keys=(('POST','/api/v1/app/auth/protection-session'),('POST','/api/v1/app/auth/apple/challenge'))
    if (plan['protection_session']['path']!=keys[0][1] or plan['protection_session']['method']!='POST'
            or plan['apple_login']['challenge_path']!=keys[1][1] or plan['apple_login']['method']!='POST'):
        raise ValueError('exact public login preparation paths required')

    def make(challenge):
        def handle(event,operation):
            if type(operation) is not PublicRequestOperation or operation._context is not context:
                raise TypeError('same public dispatch request required')
            operation.check()
            client=client_factory('rds-data')
            operation.check()
            db=PublicRequestDataApi(client,operation=operation,purpose='account')
            if challenge:
                route=AppAppleChallengeRoute(session_verifier=PostgresBearerSessionVerifier(db.execute),
                    challenges=PublicAppleLoginNonce(db))
            else:
                key=rate_key if rate_key_loader is None else rate_key_loader(operation)
                operation.check()
                if type(key) is not bytes or not 32<=len(key)<=64:
                    raise ValueError('original bounded request rate key required')
                gate=PublicRequestDataApi(client,operation=operation,purpose='issue_gate')
                route=AppProtectionSessionRoute(
                    issuer=PostgresAppProtectionSessionIssuer(db.execute,db.begin,db.commit,db.rollback),
                    rate_gate=PostgresAppProtectionIssueGate(gate.execute,gate.begin,gate.commit,gate.rollback,
                        hmac_key=key))
            return route.handle(event)
        return handle
    return {keys[0]:make(False),keys[1]:make(True)}
