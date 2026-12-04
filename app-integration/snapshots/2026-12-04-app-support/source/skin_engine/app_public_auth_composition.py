"""All 26 original public auth/member/loop handlers, no operating activation.

No SDK is constructed at composition. Version-pinned private login material
is read within the exact admitted login request, never cached across users.
Worker wakeup and bounded SDK clients remain explicit trusted server inputs.
"""
from .app_public_product_lookup import compose_public_product_lookup_route
from .app_public_catalog_search import compose_public_catalog_search_route
from .app_public_account_withdrawal import compose_public_account_withdrawal_route
from .app_public_apple_capture import compose_public_apple_login_route
from .app_public_google_capture import compose_public_google_login_route
from .app_public_kakao_login import compose_public_kakao_login_route
from .app_public_login_entry import compose_public_login_entry_routes
from .app_public_login_material import PublicLoginMaterial
from .app_public_loop_http import compose_public_loop_routes
from .app_public_member_composition import compose_public_member_routes
from .app_public_skin_state import compose_public_skin_state_route
from .app_public_dispatch import PublicAuthDispatcher,PublicRequestOperation
from .app_public_runtime_context import require_public_runtime_context


def compose_public_auth_routes(*,context,client_factory,after_commit_wakeup,
                               catalog,manifest,expected_manifest_digest,after_history_ended=None):
    require_public_runtime_context(context,'member_read')
    if not callable(client_factory) or not callable(after_commit_wakeup):
        raise TypeError('trusted lazy clients and acknowledged-closure worker wakeup required')

    def material(operation):
        if (type(operation) is not PublicRequestOperation or operation._context is not context
                or operation._operation!='new_login'):
            raise TypeError('same original public login operation required')
        operation.check();client=client_factory('secretsmanager');operation.check()
        return PublicLoginMaterial(client,operation=operation)

    def rate_key(operation):return material(operation).identity_keys()[0]

    def login(provider):
        def handle(event,operation):
            loader=material(operation)
            subject_key=loader.identity_keys()[1]
            def bound(method):
                def read(original):
                    if original is not operation:raise PermissionError('same original material request required')
                    operation.check();return method()
                return read
            shared=dict(context=context,client_factory=client_factory,subject_key=subject_key)
            if provider=='apple':
                routes=compose_public_apple_login_route(**shared,client_secret_loader=bound(loader.apple_client_secret))
            elif provider=='google':
                routes=compose_public_google_login_route(**shared,client_secret_loader=bound(loader.google_client_secret),
                    signing_key_loader=bound(loader.google_owner_signing_key))
            else:
                routes=compose_public_kakao_login_route(**shared,signing_key_loader=bound(loader.kakao_owner_signing_key))
            return routes[('POST','/api/v1/app/auth/'+provider)](event,operation)
        return handle

    routes={}
    def add(values):
        if any(key in routes for key in values):raise ValueError('duplicate public handler composition')
        routes.update(values)
    add(compose_public_member_routes(context=context,client_factory=client_factory,after_history_ended=after_history_ended))
    add(compose_public_product_lookup_route(context=context,client_factory=client_factory))
    add(compose_public_catalog_search_route(context=context,client_factory=client_factory,catalog=catalog,manifest=manifest,expected_manifest_digest=expected_manifest_digest))
    add(compose_public_login_entry_routes(context=context,client_factory=client_factory,rate_key_loader=rate_key))
    for provider in ('apple','google','kakao'):add({('POST','/api/v1/app/auth/'+provider):login(provider)})
    add(compose_public_skin_state_route(context=context,client_factory=client_factory))
    add(compose_public_account_withdrawal_route(context=context,client_factory=client_factory,after_commit_wakeup=after_commit_wakeup,after_history_ended=after_history_ended))
    add(compose_public_loop_routes(context=context,client_factory=client_factory,catalog=catalog,
        manifest=manifest,expected_manifest_digest=expected_manifest_digest))
    # Uses the same exact route contract as bootstrap, never fills placeholders.
    PublicAuthDispatcher(context=context,routes=routes)
    if len(routes)!=26:raise ValueError('all original public auth/member/loop handlers required')
    return routes
