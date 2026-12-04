"""Verify package files, issue public context, then call trusted lazy composition.

Final packages must use the isolated empty package initializer. No route module,
SDK factory or network client is imported or constructed by this module itself.
"""
from .app_public_package_cache import verify_package
from .app_public_runtime_context import issue_public_runtime_context
from .app_public_dispatch import PublicAuthDispatcher
from .config_loader import load


def bootstrap_public_context(*,package_root,source_manifest,environment,invoked_function_arn):
    """Admit a verified package before importing its trusted business composition."""
    policy=load("app_public_runtime_review")
    if policy.get("selected") is not True or policy.get("public_enabled") is not True:
        raise PermissionError("public runtime not selected")
    deployment=policy.get("deployment")
    if type(deployment)is not dict:raise PermissionError("reviewed deployment required")
    verified=verify_package(package_root,source_manifest,expected_sha256=deployment["source_manifest_sha256"],
        environment=environment,invoked_function_arn=invoked_function_arn)
    context=issue_public_runtime_context(environment=environment,invoked_function_arn=invoked_function_arn,verified_source=verified)
    context.check()
    return context


def bootstrap_public_auth(*,package_root,source_manifest,environment,invoked_function_arn,compose_routes):
    if not callable(compose_routes):raise TypeError("trusted lazy route composition required")
    context=bootstrap_public_context(package_root=package_root,source_manifest=source_manifest,
        environment=environment,invoked_function_arn=invoked_function_arn)
    routes=compose_routes(context)
    context.check()
    return PublicAuthDispatcher(context=context,routes=routes)
