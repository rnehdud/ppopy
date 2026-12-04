"""Pinned token helpers behind the existing source/role/version DB guard."""
import re

from .app_account_postgres import _rows
from .app_apple_login_token_local import _transaction,require_token_context,_policy
from .app_identity import _ref
from .app_withdrawal_restore import _parse_authoritative_withdrawals,_check_withdrawal_freshness

_PROFILE='''SELECT p.proname AS name,encode(sha256(convert_to(p.prosrc,'UTF8')),'hex') AS body,
 p.prosecdef AS definer,p.proconfig AS config,l.lanname AS language,
 o.rolname AS owner,o.rolcanlogin OR o.rolinherit OR o.rolsuper OR o.rolcreatedb OR o.rolcreaterole
   OR o.rolreplication OR o.rolbypassrls AS unsafe_owner,
 has_function_privilege(current_user,p.oid,'EXECUTE') AS allowed,
 (SELECT count(*)::int FROM aclexplode(COALESCE(p.proacl,acldefault('f',p.proowner))) a
   WHERE a.privilege_type='EXECUTE' AND (a.is_grantable OR a.grantee NOT IN
     (p.proowner,(SELECT oid FROM pg_roles WHERE rolname='miray_app_withdrawal_account_capability')))) AS unexpected_acl
 FROM pg_proc p JOIN pg_roles o ON o.oid=p.proowner JOIN pg_language l ON l.oid=p.prolang
 WHERE p.oid IN ('service.app_stored_apple_token_pending(integer)'::regprocedure,
   'service.app_stored_apple_token_reserve(text,text)'::regprocedure,
   'service.app_stored_apple_token_settle(text,text,text,timestamptz,text,text,text,text)'::regprocedure)
 ORDER BY p.proname'''

_AUTHORITY_CLOCK="SELECT to_char(clock_timestamp() AT TIME ZONE 'UTC','YYYY-MM-DD\"T\"HH24:MI:SS.US\"Z\"') AS authority_checked_at"


class _StoredTokenRepository:
    """Shared closed-token SQL algorithm; subclasses own capability admission."""
    def _transaction(self,work):return _transaction(self,work)

    def _rollback_known(self,tx):self.rollback(tx)

    def reserve(self,*,account_ref,token_ref,client_id):
        self.check();_ref(account_ref,'account');_ref(token_ref,'token')
        def work(tx):
            self._profile(tx)
            rows=_rows(self.execute(f'SELECT * FROM {self._function("reserve")}(:account,:token)',
                dict(account=account_ref,token=token_ref),transaction_id=tx,formatted=True))
            fields={'provider_subject_ref','client_id','ciphertext','key_ref','withdrawn_at','event_hash','observed_at'}
            if len(rows)!=1 or set(rows[0])!=fields:raise RuntimeError('stored token reservation unconfirmed')
            row=rows[0];_ref(row['provider_subject_ref'],'subject')
            if (row['client_id']!=client_id or type(row['ciphertext']) is not str
                    or not re.fullmatch(r'(?:[0-9a-f]{2}){29,8192}',row['ciphertext'])
                    or type(row['key_ref']) is not str or not 1<=len(row['key_ref'])<=256):
                raise ValueError('same authenticated stored token binding required')
            evidence=_parse_authoritative_withdrawals([dict(account_ref=account_ref,
                **{k:row[k] for k in ('withdrawn_at','event_hash','observed_at')})],limit=1)
            _check_withdrawal_freshness(self._authority_clock,evidence,transaction_id=tx)
            return row
        return self._transaction(work)

    def _authority_clock(self,sql,*,transaction_id,formatted):
        # Preserve the shared freshness guard. Data API drops timestamptz
        # offsets, so this exact clock alone is projected to explicit UTC text.
        if sql!='SELECT clock_timestamp() AS authority_checked_at' or formatted is not True:
            raise ValueError('exact authority clock required')
        return self.execute(_AUTHORITY_CLOCK,transaction_id=transaction_id,formatted=True)

    def pending(self):
        self.check();limit=self._helper_policy()['maximum_revoke_tokens_per_run'];tx=self.begin()
        try:
            self.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY',transaction_id=tx)
            self._profile(tx)
            rows=_rows(self.execute(f'SELECT * FROM {self._function("pending")}(CAST(:limit AS integer))',
                {'limit':limit},transaction_id=tx,formatted=True))
            if len(rows)>limit:raise RuntimeError('bounded token metadata required')
            seen=set()
            for row in rows:
                if set(row)!={'account_ref','token_ref'}:raise RuntimeError('token metadata only required')
                _ref(row['account_ref'],'account');_ref(row['token_ref'],'token')
                pair=(row['account_ref'],row['token_ref'])
                if pair in seen:raise RuntimeError('unique token metadata required')
                seen.add(pair)
        except Exception:
            self._rollback_known(tx);raise
        self._rollback_known(tx)
        self.check()
        return rows

    def settle(self,tx,*,account_ref,token_ref,original):
        self.check()
        self._profile(tx)
        rows=_rows(self.execute(f'''SELECT * FROM {self._function("settle")}(:account,:token,:event,
            CAST(:withdrawn AS timestamptz),:subject,:client,:key,:cipher)''',dict(account=account_ref,token=token_ref,
            event=original['event_hash'],withdrawn=original['withdrawn_at'],subject=original['provider_subject_ref'],
            client=original['client_id'],key=original['key_ref'],cipher=original['ciphertext']),transaction_id=tx,formatted=True))
        if rows!=[dict(token_ref=token_ref)]:raise RuntimeError('original stored credential deletion unconfirmed')

    def _profile(self,tx):
        rows=_rows(self.execute(self._profile_query(),transaction_id=tx,formatted=True))
        expected=[]
        pins=self._helper_policy()['stored_token_helpers']
        for name in ('pending','reserve','settle'):
            expected.append(dict(name=self._function(name).split('.',1)[1],body=pins[name],definer=True,
                config=['search_path=pg_catalog'],language='plpgsql',owner=self._helper_owner(),
                unsafe_owner=False,allowed=True,unexpected_acl=0))
        # Aurora formattedRecords can encode a PostgreSQL array as JSON text.
        import json
        for row in rows:
            if type(row.get('config')) is str:row['config']=json.loads(row['config'])
        if rows!=expected or any(type(row[k]) is not type(want[k]) for row,want in zip(rows,expected) for k in want):
            raise RuntimeError('stored token helper profile changed')


class StoredAppleTokenRepository(_StoredTokenRepository):
    _provider = "apple"

    def _helper_policy(self):
        return _policy()

    def __init__(self,db,*,context):
        self._context=require_token_context(context)
        self.db=db
        if not all(callable(getattr(db,n,None)) for n in ('execute','begin','commit','rollback')):
            raise ValueError('owned original source DB required')
        self.execute,self.begin,self.commit,self.rollback=(getattr(db,n) for n in ('execute','begin','commit','rollback'))
        self.check()

    def check(self):
        if self._context is None:return
        from .app_withdrawal_data_api_origin_local import DataApiWithdrawalRequestDBLocal
        from tools.app_withdrawal_reader_context_capture import SOURCE
        require_token_context(self._context,active=True)
        if (type(self.db) is not DataApiWithdrawalRequestDBLocal or self.db._context is not self._context
                or self.db._role!='miray_app_account_service' or self.db._role_profile!='separated_account'
                or self.db._source[0]!=SOURCE or self.db._source[2]!='skinanalysis'
                or self.db._owner is None or self.db._owner.live is not True):
            raise ValueError('existing separated TEST source account capability required')
        self.db._live()

    def _function(self,name):return f'service.app_stored_{self._provider}_token_'+name

    def _profile_query(self):return _PROFILE.replace('app_stored_apple_token_',f'app_stored_{self._provider}_token_')

    def _helper_owner(self):return 'miray_app_stored_apple_token_service'
