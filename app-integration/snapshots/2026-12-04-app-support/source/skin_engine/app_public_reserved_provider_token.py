"""In-memory custody issued only after the original reservation COMMIT ACK."""
from types import MappingProxyType

_ISSUER=object()


class PublicReservedProviderToken:
    __slots__=('_repo','_operation','_provider','_account','_token','_original','_decryption_started',
               '_plaintext_sha256','_dispatch_started','_acknowledged','_settlement_started')

    def __init__(self,repo,account,token,original,*,_issuer=None):
        from .app_public_stored_provider_repository import PublicStoredProviderRepository
        if _issuer is not _ISSUER or type(repo) is not PublicStoredProviderRepository:
            raise TypeError('committed original public reservation required')
        repo.check()
        for k,v in dict(_repo=repo,_operation=repo._context,_provider=repo._provider,_account=account,_token=token,
            _original=MappingProxyType(dict(original)),_decryption_started=False,_plaintext_sha256=None,
            _dispatch_started=False,_acknowledged=False,_settlement_started=False).items():object.__setattr__(self,k,v)

    def __setattr__(self,*_):raise AttributeError('reservation custody is immutable')
    def __repr__(self):return '<PublicReservedProviderToken redacted>'
    def __reduce_ex__(self,protocol):raise TypeError('reserved credential serialization prohibited')

    def check(self):
        self._operation.check();self._repo.check()
        if self._repo._context is not self._operation or self._repo._provider!=self._provider:
            raise PermissionError('original provider reservation changed')

    def _once(self,field):
        self.check()
        if getattr(self,field):raise PermissionError('reservation phase already attempted; no replay')
        object.__setattr__(self,field,True)

    def settle(self):
        self.check()
        if self._acknowledged is not True:raise PermissionError('exact provider acknowledgement required')
        self._once('_settlement_started')
        self._repo._transaction(lambda tx:self._repo.settle(tx,account_ref=self._account,
            token_ref=self._token,original=self._original))
