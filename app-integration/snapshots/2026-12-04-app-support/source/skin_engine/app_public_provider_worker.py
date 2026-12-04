"""One eligible closed credential -> reservation -> revoke ACK -> deletion.

No event account parameters, code exchange, fresh login or whole-erasure claim.
The deployment/package entry and actual production resources remain separate.
"""
from .app_public_worker_context import PublicInternalWorkerOperation
from .app_public_worker_data_api import PublicWorkerDataApi
from .app_public_worker_sdk import PublicWorkerSDKClients
from .app_public_stored_provider_repository import PublicStoredProviderRepository
from .app_public_worker_token_cipher import PublicReservedTokenCipher
from .app_public_worker_material import PublicWorkerMaterial
from .app_public_worker_provider_http import PublicReservedProviderHTTP


def run_public_provider_worker(*,operation,clients):
    if (type(operation) is not PublicInternalWorkerOperation or operation._operation not in ('provider_revoke','closure_cleanup')
            or type(clients) is not PublicWorkerSDKClients or clients._operation is not operation):
        raise TypeError('same original internal worker and bounded clients required')
    operation.check();db=PublicWorkerDataApi(clients('rds-data'),operation=operation,purpose='provider')
    result=dict(candidate_found=False,provider_acknowledged=False,credential_deleted=False,whole_deletion_completed=False)
    for provider in ('apple','google','kakao'):
        repo=PublicStoredProviderRepository(db,operation=operation,provider=provider)
        pending=repo.pending()
        if not pending:continue
        result['candidate_found']=True
        reserved=repo.reserve_for_revoke(**pending[0])
        plain=PublicReservedTokenCipher(reservation=reserved,clients=clients).decrypt_reserved()
        material=None if provider=='google' else PublicWorkerMaterial(reservation=reserved,clients=clients)
        if not PublicReservedProviderHTTP(reservation=reserved).revoke(plain,material=material):return result
        result['provider_acknowledged']=True
        reserved.settle();result['credential_deleted']=True
        return result  # At most one provider request across all providers.
    return result
