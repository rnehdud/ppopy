"""Return a session receipt, never a grant for history or sensitive processing."""
import hashlib
import json

from .app_account_postgres import _participant_id
from .app_identity import _ref
from .app_public_data_api import DatabaseResumePending, PublicRequestDataApi
from .app_session_route import SessionDatabaseResuming, checked_session_response
from .config_loader import load

from .app_member_read_queries import SESSION_RESTORE_SQL, SESSION_HISTORY_CLAUSE


def public_session_handler(context, client_factory):
    from .app_public_dispatch import PublicRequestOperation

    def handle(event, operation):
        if type(operation) is not PublicRequestOperation or operation._context is not context:
            raise TypeError('same public dispatch request required')
        def open_account_db():
            operation.check()
            client = client_factory('rds-data')
            operation.check()
            return PublicRequestDataApi(client, operation=operation, purpose='account')
        return restore_public_session(event, open_account_db)
    return handle


def restore_public_session(event, open_account_db):

    def verify(token, contract, require_contract):
        db = open_account_db()
        if type(db) is not PublicRequestDataApi:
            raise TypeError('original request database required')
        plan = load('app_login_plan')
        if ('catalog_browse' not in plan['member_actions'] or 'catalog_browse' in plan['sensitive_actions']
                or 'catalog_browse' in plan['public_actions']):
            raise RuntimeError('session receipt action contract changed')
        notices = contract['notices']
        params = dict(digest=hashlib.sha256(token.encode()).hexdigest(), age_gate=contract['age_gate'],
                      terms=notices['service_terms'], general=notices['general_personal_information'],
                      sensitive=notices['sensitive_information'])
        sql = SESSION_RESTORE_SQL
        if 'history_storage' in contract['required_notice_keys']:
            sql += SESSION_HISTORY_CLAUSE
            params['history'] = contract['signup_history_binding'][1]
        try:
            tx = db.begin_read_only()
        except DatabaseResumePending as exc:
            raise SessionDatabaseResuming() from exc
        try:
            def read():
                rows = json.loads(db.execute(sql, params, transaction_id=tx, formatted=True)['formattedRecords'])
                if type(rows) is not list:
                    raise RuntimeError('unconfirmed receipt rows')
                if len(rows) != 1:
                    raise ValueError('session unavailable')
                row = rows[0]
                if (row['transaction_isolation'] != 'read committed' or row['notice_version'] != params['sensitive']):
                    raise RuntimeError('fresh session receipt required')
                return _participant_id(row['participant_id']), _ref(row['account_ref'], 'account_ref')
            original = read()
            require_contract()
            if read() != original:
                raise ValueError('member binding changed')
            require_contract()
        finally:
            if not db._poisoned and not db._operation._uncertain:
                db.rollback(tx)
        if db._poisoned or db._operation._uncertain:
            raise RuntimeError('unconfirmed receipt')

    return checked_session_response(event, verify)
