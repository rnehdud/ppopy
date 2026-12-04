"""Separate, inactive public-runtime admission; never translates a TEST context.

No SDK or route composition here. Production adapters must check this live
context at dispatch and before committing work. The checked-in profile is OFF.
Source-manifest identity is supplied by trusted deployment settings. Issuance
also requires the typed receipt of independent package-file verification; the
bootstrap must obtain it before importing route implementations.
The manifest excludes its own bytes and this admission profile to avoid a
self-referential archive hash. This admission does not probe DB permissions.
"""
from collections.abc import Mapping
import hashlib
import json
import re

from .config_loader import load
from .app_signup_notices import MEMBER_NOTICE_KEYS, history_signup_binding, required_signup_versions
from .app_public_source_manifest import VerifiedPublicSourceManifest

_ISSUER = object()
_HEX = re.compile(r"[a-f0-9]{64}\Z")
_BINDING_KEYS = {"function_arn", "source_manifest_sha256", "database_origin_sha256", "credential_policy_sha256"}
_PAUSES = {"new_login": "APP_NEW_LOGIN_PAUSED", "member_intake": "APP_MEMBER_INTAKE_PAUSED", "history_grant": "APP_MEMBER_INTAKE_PAUSED"}
_EXISTING = ("member_read", "member_logout", "sensitive_withdrawal", "account_withdrawal")


def _require_basic_research_off():
    """Release admission only; never used as a service-deletion dependency.

    Research activation needs a separately reviewed runtime, not a flag flip in
    a research draft. Existing TEST deletion workers do not call this guard.
    """
    p = load("app_data_use_release_policy")
    if (p.get("version") != "1.0.0-basic-service-research-off-20261020"
            or p.get("first_release") != "basic_core"
            or any(p.get(key) is not False for key in (
                "research_runtime_enabled", "research_export_enabled",
                "research_signup_consent_enabled", "service_consent_grants_research",
                "legacy_consent_automatically_upgraded", "existing_record_expiry_extended",
                "research_failure_blocks_service_deletion", "research_copy_on_account_closure"))):
        raise PermissionError("basic release requires research OFF and original expiry preservation")
    for name in ("app_recommendation_research_retention_draft",
                 "app_pseudonymous_scientific_research_review"):
        research = load(name)
        if any(research.get(key) is not False for key in ("runtime_enabled", "export_enabled", "published")):
            raise PermissionError("research activation is outside basic release")


def _identity(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def _verified_policy(environment, invoked_function_arn):
    p = load("app_public_runtime_review")
    if (p.get("version") != "1.0.0-public-runtime-admission-review-20261020"
            or p.get("scope") != "separate_public_app_context_not_TEST_gate_override"
            or p.get("selected") is not True or p.get("public_enabled") is not True
            or p.get("region") != "ap-northeast-2" or p.get("account_id") != "000000000000"
            or p.get("paused_unless_exact_false") != _PAUSES
            or p.get("unpaused_existing_operations") != list(_EXISTING)
            or any(p.get(key) is not False for key in ("test_contexts_accepted", "test_environment_translation_allowed",
                "admission_creates_credentials_or_calls_SDK", "paid_subscription_enabled", "research_enabled"))):
        raise PermissionError("reviewed public runtime is not selected")
    binding = p.get("deployment")
    if (not isinstance(binding, dict) or set(binding) != _BINDING_KEYS
            or not isinstance(invoked_function_arn, str)
            or not re.fullmatch(r"arn:aws:lambda:ap-northeast-2:000000000000:function:[A-Za-z0-9_-]+(?::[A-Za-z0-9_-]+)?", invoked_function_arn)
            or binding["function_arn"] != invoked_function_arn
            or any(not isinstance(binding[key], str) or not _HEX.fullmatch(binding[key]) for key in _BINDING_KEYS - {"function_arn"})
            or any(not isinstance(p.get(key), str) or not _HEX.fullmatch(p[key]) for key in ("notice_publication_sha256", "owner_go_receipt_sha256"))):
        raise PermissionError("exact public deployment and approval bindings required")
    expected = {"SKINANALYSIS_ENVIRONMENT": "production", "AWS_REGION": p["region"],
                "APP_PUBLIC_RUNTIME_ENABLED": "true", "PUBLIC_PILOT_ENABLED": "true",
                "APP_AUTH_TEST_ENABLED": "false", "APP_PURCHASE_OPEN": "false", "LOG_PAYLOADS_ALLOWED": "false",
                "APP_PUBLIC_SOURCE_MANIFEST_SHA256": binding["source_manifest_sha256"],
                "APP_PUBLIC_DATABASE_ORIGIN_SHA256": binding["database_origin_sha256"],
                "APP_PUBLIC_CREDENTIAL_POLICY_SHA256": binding["credential_policy_sha256"],
                "APP_PUBLIC_NOTICE_PUBLICATION_SHA256": p["notice_publication_sha256"],
                "APP_PUBLIC_GO_RECEIPT_SHA256": p["owner_go_receipt_sha256"]}
    if not isinstance(environment, Mapping) or any(environment.get(key) != value for key, value in expected.items()):
        raise PermissionError("public environment does not match reviewed deployment")
    disclosure = load("app_public_disclosure")
    if disclosure.get("publication_status") != "FINAL" or disclosure.get("owner_publication_review") != "RECORDED":
        raise PermissionError("final published disclosure required")
    privacy=load("beta_privacy")
    plan=load("app_login_plan")
    identity=plan.get("identity_assertion_contract",{})
    if (identity.get("environment")!="production"
            or identity.get("version")!="1.0.0-public-app-identity-20261020"
            or identity.get("provider_subject_ref_derivation")!="server_keyed_hmac_sha256"
            or identity.get("verification_source")!={key:"server_token_validation" for key in ("apple","google","kakao")}):
        raise PermissionError("public identity namespace and provider allowlist required")
    keys=plan["protection_session"]["required_notice_keys"]
    required=required_signup_versions(privacy,keys)
    binding=history_signup_binding(load("app_history_consent"),privacy,keys)
    if (keys!=list(MEMBER_NOTICE_KEYS) or p.get("notice_versions")!=required
            or any(disclosure.get("required_notice_versions",{}).get(key)!=version for key,version in required.items())
            or binding is None or binding[0]!="sensitive_information"):
        raise PermissionError("exact published merged signup notices required")
    return p


class PublicAppRuntimeContext:
    __slots__ = ("_environment", "_function_arn", "_identity")

    def __init__(self, *, environment, function_arn, policy_identity, _issuer=None):
        if _issuer is not _ISSUER:
            raise TypeError("public context must be issued by reviewed composition")
        object.__setattr__(self, "_environment", environment)
        object.__setattr__(self, "_function_arn", function_arn)
        object.__setattr__(self, "_identity", policy_identity)

    def __setattr__(self, name, value):
        raise AttributeError("public context is immutable")

    def __repr__(self):
        return "<PublicAppRuntimeContext redacted>"

    def check(self):
        if _identity(_verified_policy(self._environment, self._function_arn)) != self._identity:
            raise PermissionError("public runtime policy changed")

    def require_operation(self, operation):
        self.check()
        if operation in _EXISTING:
            return
        if operation not in _PAUSES:
            raise PermissionError("unreviewed public operation")
        _require_basic_research_off()
        if self._environment.get(_PAUSES[operation]) != "false":
            raise PermissionError("new public work is paused")


def issue_public_runtime_context(*, environment, invoked_function_arn, verified_source=None):
    """Inputs come from the Lambda environment/context, never HTTP request data."""
    _require_basic_research_off()
    p = _verified_policy(environment, invoked_function_arn)
    if (type(verified_source) is not VerifiedPublicSourceManifest
            or verified_source.sha256 != p["deployment"]["source_manifest_sha256"]):
        raise PermissionError("independently verified package sources required")
    return PublicAppRuntimeContext(environment=environment, function_arn=invoked_function_arn,
                                   policy_identity=_identity(p), _issuer=_ISSUER)


def require_public_runtime_context(value, operation):
    if type(value) is not PublicAppRuntimeContext:
        raise TypeError("issued public runtime context required")
    value.require_operation(operation)
    return value
