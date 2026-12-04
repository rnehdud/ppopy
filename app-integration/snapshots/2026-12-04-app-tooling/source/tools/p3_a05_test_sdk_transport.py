"""Bound RDS transport waits without replaying an ambiguous TEST write.

The Data API adapter alone owns the separately reviewed, explicitly cancelled
DatabaseResumingException policy. SDK retries must not bypass that boundary.
"""
from skin_engine.config_loader import load


def rds_transport_policy():
    policy = load("app_test_sdk_transport")
    if (set(policy) != {
            "version", "scope", "region", "service", "connect_timeout_seconds",
            "read_timeout_seconds", "total_max_attempts", "retry_mode",
            "timeout_is_cancelled_request", "ambiguous_write_retry"}
            or policy["version"] != "1.0.0-test-single-attempt-20261011"
            or policy["scope"] != "existing_seoul_test_runtime_only"
            or policy["region"] != "ap-northeast-2"
            or policy["service"] != "rds-data"
            or type(policy["connect_timeout_seconds"]) is not int
            or not 1 <= policy["connect_timeout_seconds"] <= 2
            or type(policy["read_timeout_seconds"]) is not int
            or not 1 <= policy["read_timeout_seconds"] <= 5
            or type(policy["total_max_attempts"]) is not int
            or policy["total_max_attempts"] != 1
            or policy["retry_mode"] != "standard"
            or policy["timeout_is_cancelled_request"] is not False
            or policy["ambiguous_write_retry"] is not False):
        raise PermissionError("exact single-attempt TEST RDS transport required")
    return policy


def rds_transport_config():
    policy = rds_transport_policy()
    from botocore.config import Config
    return Config(
        connect_timeout=policy["connect_timeout_seconds"],
        read_timeout=policy["read_timeout_seconds"],
        retries={"total_max_attempts": policy["total_max_attempts"],
                 "mode": policy["retry_mode"]},
    )
