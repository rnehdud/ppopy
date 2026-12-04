"""Reviewed product discovery entry; original KB implementation remains byte pinned."""
import os
from pathlib import Path
from time import perf_counter
from threading import RLock

from .app_public_dispatch import PublicAuthDispatcher, _routes
from .app_request_timing import request_timing, timed_call, record

ROOT = Path(__file__).resolve().parents[1]
_RESOURCE_LOCK=RLock()
_RESOURCES=None


def _load_resources():
    from public_app_lambda import _engine
    from .kb_preview.release_catalog import SignupScopedReleaseBridge
    from .kb_preview.member_editorial import package_version
    from .member_catalog import connect
    catalog,manifest,pin=_engine()
    bridge=connect(SignupScopedReleaseBridge.from_package_resources(ROOT))
    if not bridge.matches_catalog(catalog):
        raise ValueError('The member KB must match the packaged app catalog')
    return catalog,manifest,pin,bridge,package_version(bridge,ROOT)


def _package_resources(runtime):
    """Reuse only static code-package products, rules and reviewed wording.

    Bootstrap has independently verified this version's source manifest. A
    writable workspace is rebuilt each time. Request authority, SDK clients,
    routes, answers and documents are never retained here.
    """
    global _RESOURCES
    from .app_public_package_cache import _immutable_lambda_package
    from .config_loader import load
    runtime.check()
    if not _immutable_lambda_package(ROOT,runtime._environment,runtime._function_arn):
        return _load_resources()
    key=(runtime._function_arn,load('app_public_runtime_review')['deployment']['source_manifest_sha256'])
    with _RESOURCE_LOCK:
        if _RESOURCES is None or _RESOURCES[0]!=key:
            value=_load_resources()
            runtime.check()
            _RESOURCES=(key,value)
        return _RESOURCES[1]


SESSION = ('GET', '/api/v1/app/auth/session')
MEMBER_READS = frozenset((SESSION, ('GET', '/api/v1/app/portfolio'),
    ('GET', '/api/v1/app/quota-status'), ('GET', '/api/v1/app/saved-candidates'),
    ('GET', '/api/v1/app/history-consent')))


class MemberReadDispatcher(PublicAuthDispatcher):
    members = MEMBER_READS

    @classmethod
    def _route_contract(cls):
        routes, fingerprint = _routes()
        if any(routes.get(key) != 'member_read' for key in cls.members):
            raise ValueError('Unexpected member read authority')
        return {key: routes[key] for key in cls.members}, fingerprint


class SessionReadDispatcher(MemberReadDispatcher):
    members = frozenset((SESSION,))


KB_REQUESTS=frozenset((('POST','/api/v1/app/kb/read'),('POST','/api/v1/app/kb/intake')))


def _compose_kb_request(runtime,clients,bridge,editorial_version):
    from .kb_preview.member_http import KbMemberCandidateDispatcher,compose_kb_member_routes
    from .kb_preview.dialogue import CodePolicyChoice
    class KbRequestDispatcher(KbMemberCandidateDispatcher):
        @staticmethod
        def _route_contract():
            routes,fingerprint=KbMemberCandidateDispatcher._route_contract()
            if {key:routes.get(key) for key in KB_REQUESTS}!={
                    ('POST','/api/v1/app/kb/read'):'member_read',
                    ('POST','/api/v1/app/kb/intake'):'member_intake'}:
                raise PermissionError('Original KB operation routes required')
            return {key:routes[key] for key in KB_REQUESTS},fingerprint
    return KbRequestDispatcher(context=runtime,routes=compose_kb_member_routes(
        context=runtime,client_factory=clients,bridge=bridge,
        model=CodePolicyChoice(),editorial_version=editorial_version))


@request_timing
def auth_handler(event, context):
    started = perf_counter()
    clients = None
    try:
        from .app_public_bootstrap import bootstrap_public_context
        runtime = timed_call("bootstrap", bootstrap_public_context, package_root=ROOT,
            source_manifest=(ROOT / 'public-source-manifest.json').read_bytes(),
            environment=os.environ, invoked_function_arn=context.invoked_function_arn)
        from .app_public_sdk import PublicSDKClients
        clients = PublicSDKClients(context=runtime)
        if (isinstance(event, dict) and isinstance(event.get('rawPath'), str)
                and (event.get('requestContext') or {}).get('http', {}).get('method') == 'GET'
                and ('GET', event['rawPath']) in MEMBER_READS):
            if event['rawPath'] == SESSION[1]:
                from .app_public_session_restore import public_session_handler
                dispatcher = SessionReadDispatcher(context=runtime, routes={SESSION: public_session_handler(runtime, clients)})
            else:
                from .app_public_member_composition import compose_public_member_routes
                member = compose_public_member_routes(context=runtime, client_factory=clients)
                dispatcher = MemberReadDispatcher(context=runtime, routes={key: member[key] for key in MEMBER_READS})
            ready = perf_counter()
            result = dispatcher.dispatch(event)
            record('prepare', ready-started)
            record('read', perf_counter()-ready)
            return result
        from .app_public_worker_wakeup import PublicPostCommitWakeup
        from .app_product_discovery_composition import compose_discovery_app
        preparation_started = perf_counter()
        catalog, manifest, pin, bridge, editorial_version = _package_resources(runtime)
        key=((event.get('requestContext') or {}).get('http',{}).get('method'),event.get('rawPath'))
        if key in KB_REQUESTS:
            # This route needs neither product discovery nor signup/withdrawal
            # composition. All dispatch, notice, SDK and member guards remain
            # request-owned; only immutable KB resources are reused.
            app=_compose_kb_request(runtime,clients,bridge,editorial_version)
            runtime.check()
            record('prepare',perf_counter()-preparation_started)
            return app.dispatch(event)
        wake = PublicPostCommitWakeup(context=runtime, clients=clients)
        app = compose_discovery_app(context=runtime, client_factory=clients,
            after_commit_wakeup=wake, catalog=catalog, manifest=manifest,
            expected_manifest_digest=pin, bridge=bridge, editorial_version=editorial_version)
        runtime.check()
        record("prepare", perf_counter()-preparation_started)
        return app.dispatch(event)
    except Exception:
        return dict(statusCode=503, headers={'Cache-Control': 'no-store', 'Content-Type': 'application/json'},
                    body='{"error":"service_unavailable"}')
    finally:
        if clients is not None:
            clients.close()
