"""Cold public Lambda entries: verify all package files before business imports.

Source package initializers must be empty. Runtime/public/research/GO and actual
source/credential bindings remain independent; no defaults manufacture approval.
"""
import hashlib
import json
import os
from pathlib import Path
from skin_engine.config_loader import load
from skin_engine.app_public_source_manifest import verify_public_source_manifest

ROOT=Path(__file__).resolve().parent


def _manifest():
    return (ROOT/'public-source-manifest.json').read_bytes()


def _engine():
    p=load('app_public_package_review')
    if (set(p)!={'version','scope','catalog_sha256','engine_review_sha256','maximum_catalog_bytes','maximum_engine_review_bytes'}
            or p['version']!='1.0.0-public-frozen-engine-package-20261021'
            or p['scope']!='source_package_engine_catalog_pins_not_live_deployment'
            or type(p['maximum_catalog_bytes']) is not int or p['maximum_catalog_bytes']!=16777216
            or type(p['maximum_engine_review_bytes']) is not int or p['maximum_engine_review_bytes']!=262144):
        raise PermissionError('exact frozen public engine resources required')
    values=[]
    for name,pin,limit in [('public-engine-catalog.json',p['catalog_sha256'],p['maximum_catalog_bytes']),
                           ('public-engine-review.json',p['engine_review_sha256'],p['maximum_engine_review_bytes'])]:
        path=ROOT/name
        if type(pin) is not str or len(pin)!=64 or path.stat().st_size>limit:raise PermissionError('reviewed public engine resource required')
        raw=path.read_bytes()
        if hashlib.sha256(raw).hexdigest()!=pin:raise PermissionError('frozen public engine resource changed')
        values.append(json.loads(raw))
    # Review digest is the canonical JSON digest, not the file-format digest.
    from tools.consumer_engine_review import review_digest
    from skin_engine.member_catalog_identity import formula_catalog
    return formula_catalog(values[0]),values[1],review_digest(values[1])


def auth_handler(event,context):
    clients=None
    try:
        from skin_engine.app_public_bootstrap import bootstrap_public_auth
        def compose(runtime):
            nonlocal clients
            # Only called after manifest/environment/GO/notice admission.
            from skin_engine.app_public_sdk import PublicSDKClients
            from skin_engine.app_public_worker_wakeup import PublicPostCommitWakeup
            from skin_engine.app_public_auth_composition import compose_public_auth_routes
            catalog,manifest,digest=_engine()
            clients=PublicSDKClients(context=runtime,reuse_transport=True)
            wake=PublicPostCommitWakeup(context=runtime,clients=clients)
            return compose_public_auth_routes(context=runtime,client_factory=clients,after_commit_wakeup=wake,
                catalog=catalog,manifest=manifest,expected_manifest_digest=digest)
        app=bootstrap_public_auth(package_root=ROOT,source_manifest=_manifest(),environment=os.environ,
            invoked_function_arn=context.invoked_function_arn,compose_routes=compose)
        from skin_engine.app_request_timing import request_timing
        if type(event) is dict and event.get('source')=='ppopy-member-agent-job-v1':
            from skin_engine.kb_preview.member_agent_jobs import dispatch
            return dispatch(event,app.dispatch)
        return request_timing(app.dispatch)(event)
    except Exception:
        return dict(statusCode=503,headers={'Cache-Control':'no-store','Content-Type':'application/json'},
            body='{"error":"service_unavailable"}')
    finally:
        if clients is not None:clients.close()


def worker_handler(event,context):
    # Worker admission is independent of auth intake/public pauses. Disabled
    # worker configuration is an explicit failure, never a successful no-op.
    p=load('app_public_runtime_review');binding=p.get('internal_worker')
    if type(binding) is not dict:raise PermissionError('reviewed public worker not bound')
    verified=verify_public_source_manifest(ROOT,_manifest(),expected_sha256=binding['source_manifest_sha256'])
    from skin_engine.app_public_worker_context import public_worker_operation
    with public_worker_operation(event=event,environment=os.environ,invoked_function_arn=context.invoked_function_arn,
                                 verified_source=verified) as operation:
        from skin_engine.app_public_worker_sdk import PublicWorkerSDKClients
        clients=PublicWorkerSDKClients(operation=operation)
        try:
            if operation._operation=='closure_cleanup':
                from skin_engine.app_public_closure_cleanup import run_public_closure_cleanup as run
            elif operation._operation=='provider_revoke':
                from skin_engine.app_public_provider_worker import run_public_provider_worker as run
            elif operation._operation=='hourly_expiry':
                from skin_engine.app_public_provider_expiry import run_public_hourly_expiry as run
            elif operation._operation=='daily_retention':
                from skin_engine.app_public_terminal import run_public_daily_retention as run
            else:raise PermissionError('fixed original public worker job required')
            return run(operation=operation,clients=clients)
        finally:clients.close()
