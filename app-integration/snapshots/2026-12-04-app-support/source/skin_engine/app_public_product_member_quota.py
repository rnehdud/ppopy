"""Original member allocation and narrow settlement, under one request capability.

The random client delivery ID is scoped to the authenticated account on the
server. It is never a quota assertion, provider parameter or stored search text.
"""
import hashlib
import json
from .app_freemium_postgres import PostgresFreemiumQuotaRepository
from .app_public_data_api import PublicRequestDataApi


class PublicProductMemberQuota:
    def __init__(self, *, client, operation, account_ref, participant, request_id, clock):
        self.db=PublicRequestDataApi(client,operation=operation,purpose='loop_reserve')
        self.operation=operation;self.account=account_ref;self.participant=participant;self.clock=clock
        self.ref='sha256:'+hashlib.sha256(('public-product-workflow-v1\x1f'+account_ref+'\x1f'+request_id).encode()).hexdigest()
        self.repo=PostgresFreemiumQuotaRepository(self.db.execute,self.db.begin,self.db.commit,self.db.rollback)
        self.owned=False

    def preflight(self):
        rows=json.loads(self.db.execute('SELECT status FROM service.app_quota_usage WHERE operation_ref=:ref',
            {'ref':self.ref},formatted=True)['formattedRecords'])
        if rows:return 'existing_operation'
        status=self.repo.read_status(account_ref=self.account,participant=self.participant,now=self.clock())
        feature=next(row for row in status['features'] if row['feature']=='ai_product_lookup')
        return 'allocation_limit' if feature['remaining']==0 else None

    def reserve(self):
        result=self.repo.reserve(account_ref=self.account,operation_ref=self.ref,feature='ai_product_lookup',
            participant=self.participant,resolve_bound_subscription=True,now=self.clock())
        self.owned=result['dispatch'] is True
        return result

    def record_transfer(self,version):
        if not self.owned:raise PermissionError('original reserved workflow required')
        self._ack('SELECT app_public_product_control.record_member_transfer(:account,:ref,:version)',
            dict(account=self.account,ref=self.ref,version=version),{'notice_version':version})

    def settle(self,outcome):
        if not self.owned or outcome not in ('completed','failed','cancelled'):raise PermissionError('owned product quota required')
        self.operation.check();self.owned=False
        self._ack('SELECT app_public_product_control.settle_member(:account,:ref,:outcome)',
            dict(account=self.account,ref=self.ref,outcome=outcome),{'status':outcome})

    def _ack(self,sql,parameters,expected):
        self.operation.check();tx=self.db.begin()
        try:
            reply=self.db.execute(sql,parameters,transaction_id=tx)
            try:
                rows=reply['records']
                if len(rows)!=1 or len(rows[0])!=1 or set(rows[0][0])!={'stringValue'}:raise ValueError()
                if json.loads(rows[0][0]['stringValue'])!=expected:raise ValueError()
            except (KeyError,TypeError,ValueError):
                self.operation._quarantine();raise RuntimeError('member product settlement unconfirmed') from None
            self.db.commit(tx)
        except Exception:
            if not self.operation._uncertain:self.db.rollback(tx)
            raise
