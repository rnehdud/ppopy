"""Post-closure core purge, one provider attempt, then terminal metadata.

One admitted operation owns the entire 180s/200 SDK budget; no capability cast,
recursive Lambda invocation, event member fields, retry or whole-erasure claim.
Daily/hourly fallback jobs keep their narrower original authority.
"""
import json
from .app_public_worker_context import PublicInternalWorkerOperation
from .app_public_worker_sdk import PublicWorkerSDKClients
from .app_public_worker_data_api import PublicWorkerDataApi
from .app_public_daily_records import policy as record_policy,purge_public_daily_records
from .app_public_terminal import policy as terminal_policy,purge_public_terminal
from .app_public_stored_provider_repository import _policy as provider_policy
from .app_public_provider_worker import run_public_provider_worker


class PublicClosureCleanupIncomplete(RuntimeError):
    """Counts-only operational alarm; acknowledged phases must not be replayed."""


def run_public_closure_cleanup(*,operation,clients):
    if (type(operation) is not PublicInternalWorkerOperation or operation._operation!='closure_cleanup'
            or type(clients) is not PublicWorkerSDKClients or clients._operation is not operation):
        raise TypeError('same original post-closure worker and bounded clients required')
    operation.check();record_policy();terminal_policy();provider_policy()
    # Reject missing/mismatched credential-purpose bindings before any phase
    # can commit. Construction is lazy; these do not issue database requests.
    client=clients('rds-data')
    for purpose in ('history_expiry','session_expiry','terminal_expiry','provider'):
        PublicWorkerDataApi(client,operation=operation,purpose=purpose)
    history=purge_public_daily_records(operation=operation,clients=clients,phase='history')
    sessions=purge_public_daily_records(operation=operation,clients=clients,phase='sessions')
    service=purge_public_terminal(operation=operation,clients=clients,phase='service')
    provider=run_public_provider_worker(operation=operation,clients=clients)
    if operation._uncertain:
        # Original service erasure ACKs remain valid. No further SDK from any
        # credential follows a provider response whose success was not proved.
        raise PublicClosureCleanupIncomplete(json.dumps(dict(kind='PUBLIC_CLOSURE_PROVIDER_UNCONFIRMED',
            core_phase_COMMIT_ACKs=3,provider_acknowledged=False,whole_deletion_completed=False),sort_keys=True))
    identity=purge_public_terminal(operation=operation,clients=clients,phase='identity')
    remaining=dict(history=history['remaining_due_rows'],sessions=sessions['remaining_due_rows'],
        closed_accounts=identity['remaining_closed_accounts'])
    if any(remaining.values()):
        raise PublicClosureCleanupIncomplete(json.dumps(dict(kind='PUBLIC_CLOSURE_CLEANUP_BACKLOG',remaining=remaining,
            core_phase_COMMIT_ACKs=4,blocked_sessions=sessions['blocked_due_rows'],
            blocked_accounts=identity['blocked_closed_accounts'],provider_acknowledged=provider['provider_acknowledged'],
            whole_deletion_completed=False),sort_keys=True))
    return dict(completed=True,core_phase_COMMIT_ACKs=4,provider=provider,history=history,sessions=sessions,
        service=service,identity=identity,whole_deletion_completed=False)
