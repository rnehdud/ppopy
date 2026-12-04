"""Opt-in pause boundary for the existing TEST auth composer.

This neither authorizes a public runtime nor enforces a signup cohort cap.
Returning None only delegates to the original authentication/consent handler.
No SDK, identity, database, credential or activation work occurs here.
"""
from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass

from .config_loader import load


_ENVIRONMENT_ALIASES = {
    "LE": "APP_LOOP_ENVELOPE_STORE_TEST_CONTRACT_SHA256",
    "LJ": "APP_LOOP_JOINED_REQUEST_TEST_CONTRACT_SHA256",
}


class _EnvironmentView(Mapping):
    """Read original logical names without changing their contract or values.

    The backing mapping stays live so a late flag or digest change still closes
    the existing per-operation and pre-COMMIT guards. Never mutate os.environ.
    """

    def __init__(self, source, identity):
        self.source, self.identity = source, identity

    def _check(self):
        if pause_policy_identity() != self.identity or not _policy()["selected"]:
            raise PermissionError("environment binding policy changed")
        for short, original in _ENVIRONMENT_ALIASES.items():
            if short in self.source:
                value = self.source[short]
                if original in self.source or type(value) is not str or re.fullmatch("[0-9a-f]{64}", value) is None:
                    raise PermissionError("one exact environment contract binding required")

    def __getitem__(self, key):
        self._check()
        if key in _ENVIRONMENT_ALIASES:
            raise KeyError(key)
        short = next((s for s, original in _ENVIRONMENT_ALIASES.items() if original == key), None)
        if short is not None and short in self.source:
            return self.source[short]
        return self.source[key]

    def __iter__(self):
        self._check()
        return iter(tuple(_ENVIRONMENT_ALIASES.get(k, k) for k in self.source))

    def __len__(self):
        self._check()
        return len(self.source)


def runtime_environment(environment: Mapping[str, str]) -> Mapping[str, str]:
    if not _policy()["selected"]:
        return environment
    if isinstance(environment, _EnvironmentView):
        environment._check()
        return environment
    view = _EnvironmentView(environment, pause_policy_identity())
    view._check()
    return view


@dataclass(frozen=True)
class PauseDecision:
    status: int
    code: str


def _policy():
    p = load("app_current_request_pause_review")
    if (type(p.get("selected")) is not bool or p.get("public_enabled") is not False or p != {
        "version": "1.0.0", "scope": "current_TEST_auth_request_pause_review",
        "selected": p.get("selected"), "public_enabled": False,
        "new_login_pause_environment": "APP_NEW_LOGIN_PAUSED",
        "member_intake_pause_environment": "APP_MEMBER_INTAKE_PAUSED",
        "missing_or_invalid_pause_flag": "paused",
        "environment_contract_aliases": _ENVIRONMENT_ALIASES,
    }):
        raise ValueError("exact TEST-only pause policy required")
    return p


def _paused(environment, name):
    # Only the exact trusted server value opens new work; request data cannot.
    return environment.get(name) != "false"


def pause_policy_identity() -> str:
    return json.dumps(_policy(), sort_keys=True, separators=(",", ":"))


def member_intake_paused(environment: Mapping[str, str], *, expected_policy: str | None = None) -> bool:
    try:
        p = _policy()
        if expected_policy is not None and json.dumps(p, sort_keys=True, separators=(",", ":")) != expected_policy:
            return True
        return p["selected"] and _paused(environment, p["member_intake_pause_environment"])
    except Exception:
        return True


def new_history_grants_paused(environment: Mapping[str, str], *, expected_policy: str | None = None) -> bool:
    return member_intake_paused(environment, expected_policy=expected_policy)


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate choice field")
        result[key] = value
    return result


def _history_choice(event, config):
    body = event.get("body")
    if (event.get("isBase64Encoded", False) is not False or type(body) is not str
            or not 0 < len(body.encode("utf-8")) <= config["http"]["max_request_bytes"]):
        raise ValueError("bounded original JSON choice required")
    choice = json.loads(body, object_pairs_hook=_unique)
    if (type(choice) is not dict or set(choice) != {"choice", "notice_version", "revision"}
            or choice["choice"] not in ("grant", "withdraw")):
        raise ValueError("original choice fields required")
    # Notice version, revision, bearer and participant remain the route's job.
    return choice["choice"]


def request_pause_decision(event: object, environment: Mapping[str, str]) -> PauseDecision | None:
    try:
        p = _policy()
        if not p["selected"]:
            return None
        if type(event) is not dict:
            return PauseDecision(400, "invalid_request")
        context = event.get("requestContext")
        http = context.get("http") if type(context) is dict else None
        method = http.get("method") if type(http) is dict else None
        path = event.get("rawPath")
        if type(method) is not str or type(path) is not str:
            return PauseDecision(400, "invalid_request")
        route = (method, path)
        plan, nav = load("app_login_plan"), load("miray_navigation")
        history, withdrawal = load("app_history_consent"), load("app_account_withdrawal")
        reads_and_leaving = {
            ("GET", plan["session_restore"]["path"]),
            ("DELETE", plan["session_logout"]["path"]),
            (withdrawal["http"]["method"], withdrawal["http"]["path"]),
            ("GET", nav["portfolio_http"]["path"]),
            ("GET", nav["saved_candidates_http"]["path"]),
            (nav["quota_status_http"]["method"], nav["quota_status_http"]["path"]),
            (history["http"]["read_method"], history["http"]["path"]),
        }
        if route in reads_and_leaving:
            return None
        if route == (history["http"]["choice_method"], history["http"]["path"]):
            try:
                choice = _history_choice(event, history)
            except (ValueError, TypeError, UnicodeError):
                return PauseDecision(400, "invalid_choice")
            if choice == "withdraw":
                return None
            return PauseDecision(503, "member_intake_paused") if _paused(
                environment, p["member_intake_pause_environment"]) else None
        login = {("POST", plan[key]["path"]) for key in (
            "protection_session", "google_login", "apple_login", "kakao_login", "naver_login")}
        login.add(("POST", plan["apple_login"]["challenge_path"]))
        login.update(("POST", plan["email_login"][key]) for key in ("issue_path", "verify_path"))
        if route in login:
            return PauseDecision(503, "new_login_paused") if _paused(
                environment, p["new_login_pause_environment"]) else None
        state = load("miray_skin_state")["http"]
        writes = {("PUT", nav["portfolio_http"]["path"]),
                  ("PUT", nav["saved_candidates_http"]["path"]),
                  (state["method"], state["path"])}
        if route in writes:
            return PauseDecision(503, "member_intake_paused") if _paused(
                environment, p["member_intake_pause_environment"]) else None
        # These routes are dispatched by the joined loop composer before the
        # original auth composer. Their current gateway target is the same
        # outer sealed entry, so they must participate in its pause boundary.
        loop_routes = {}
        for name in ("miray_closed_loop_state_http_test", "miray_closed_loop_worker_http_test",
                     "miray_closed_loop_frequency_test"):
            for spec in load(name)["routes"].values():
                key = (spec["method"], spec["path"])
                if key in loop_routes or key[0] not in ("GET", "POST"):
                    raise ValueError("distinct reviewed loop method/path required")
                loop_routes[key] = key[0]
        if route in loop_routes:
            if loop_routes[route] == "GET":
                return None
            return PauseDecision(503, "member_intake_paused") if _paused(
                environment, p["member_intake_pause_environment"]) else None
        return PauseDecision(404, "not_found")
    except Exception:
        return PauseDecision(503, "pause_policy_unavailable")
