"""Separate mirror-only entry; ordinary application stays on its pinned version."""
import os
from pathlib import Path
from .app_public_dispatch import PublicAuthDispatcher, _identity
from .app_session_route import _response
from .app_mirror_connection import policy

ROOT=Path(__file__).resolve().parents[1]
CLEANUP_EVENT={'source':'ppopy-mirror-metadata-expiry-v1'}

def cleanup(runtime,clients):
    # Only the exact private scheduled envelope reaches here. HTTP bodies are
    # never parsed into dispatch envelopes; no public cleanup route exists.
    from .app_public_dispatch import PublicRequestOperation, _ISSUER
    from .app_public_data_api import PublicRequestDataApi
    from .app_mirror_retention import purge_mirror_metadata
    operation=PublicRequestOperation(runtime,'member_logout',_issuer=_ISSUER)
    try:
        return purge_mirror_metadata(PublicRequestDataApi(clients('rds-data'),operation=operation,purpose='account'))
    finally:
        operation._retire(_issuer=_ISSUER)

class MirrorOnlyDispatcher(PublicAuthDispatcher):
    @staticmethod
    def _route_contract():
        p=policy()
        return {(r['method'],r['path']):r['operation'] for r in p['routes']},_identity(p)

def auth_handler(event, context):
    clients=None
    try:
        from .app_public_bootstrap import bootstrap_public_context
        from .app_public_sdk import PublicSDKClients
        from .app_public_login_material import PublicLoginMaterial
        from .app_product_discovery_entry import _package_resources
        from .app_mirror_http import compose_mirror_routes
        runtime=bootstrap_public_context(package_root=ROOT,source_manifest=(ROOT/'public-source-manifest.json').read_bytes(),
            environment=os.environ,invoked_function_arn=context.invoked_function_arn)
        clients=PublicSDKClients(context=runtime)
        if event==CLEANUP_EVENT:
            return cleanup(runtime,clients)
        *_,bridge,editorial=_package_resources(runtime)
        def rate_key(operation):
            return PublicLoginMaterial(clients('secretsmanager'),operation=operation).identity_keys()[0]
        routes=compose_mirror_routes(context=runtime,client_factory=clients,bridge=bridge,rate_key_loader=rate_key)
        return MirrorOnlyDispatcher(context=runtime,routes=routes).dispatch(event)
    except Exception:
        return _response(503,{'error':'mirror_unavailable'})
    finally:
        if clients is not None:clients.close()
