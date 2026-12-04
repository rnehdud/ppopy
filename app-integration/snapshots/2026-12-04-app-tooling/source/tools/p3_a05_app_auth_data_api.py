"""Dedicated RDS Data API adapter for a future, separately approved TEST auth runtime.

Unlike the M01 adapter, this binding never falls back to the stack's database
owner secret.  Construction requires a distinct auth-service secret reference.
No AWS resource or route is created by importing this module.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any
import time

from skin_engine.config_loader import load


class AppAuthDataApi:
    def __init__(
        self, client: Any, *, cluster_arn: str, auth_secret_arn: str,
        owner_secret_arn: str, database: str,
    ) -> None:
        if not callable(getattr(client, "execute_statement", None)):
            raise ValueError("RDS Data API client required")
        if not all(isinstance(value, str) and value.strip() for value in (
            cluster_arn, auth_secret_arn, owner_secret_arn, database,
        )):
            raise ValueError("complete auth database binding required")
        if auth_secret_arn == owner_secret_arn:
            raise ValueError("auth runtime cannot use the database owner secret")
        if database != "skinanalysis":
            raise ValueError("unreviewed auth database")
        self._client = client
        self._cluster_arn = cluster_arn
        self._secret_arn = auth_secret_arn
        self._database = database

    @property
    def secret_arn(self) -> str:
        """Non-secret reference for preventing credential reuse across auth roles."""
        return self._secret_arn

    @staticmethod
    def _parameter(name: str, value: Any) -> dict[str, Any]:
        if not isinstance(name, str) or not name or not name.replace("_", "").isalnum():
            raise ValueError("invalid SQL parameter name")
        if value is None:
            encoded = {"isNull": True}
        elif isinstance(value, bytes):
            encoded = {"blobValue": value}
        elif isinstance(value, bool):
            encoded = {"booleanValue": value}
        elif isinstance(value, int):
            encoded = {"longValue": value}
        elif isinstance(value, str):
            encoded = {"stringValue": value}
        else:
            raise ValueError("unsupported SQL parameter type")
        return {"name": name, "value": encoded}

    def _binding(self) -> dict[str, str]:
        return {
            "resourceArn": self._cluster_arn,
            "secretArn": self._secret_arn,
            "database": self._database,
        }

    def _resume_call(self, operation: Any, **kwargs: Any) -> dict[str, Any]:
        """Retry only AWS's explicitly cancelled, pre-transaction resume request.

        No timeout, ambiguous write, commit or existing transaction is replayed.
        AWS documents DatabaseResumingException as a cancelled request.
        """
        policy = load("app_login_plan")["database_resume_retry"]
        attempts, delay = policy["max_attempts"], policy["delay_seconds"]
        retry_code = policy["retryable_error_code"]
        if (type(attempts) is not int or not 1 <= attempts <= 3 or type(delay) is not int or not 0 <= delay <= 2
                or retry_code != "DatabaseResumingException"
                or policy["existing_transaction_or_commit_retry"] is not False):
            raise ValueError("invalid bounded database resume policy")
        for attempt in range(attempts):
            try:
                return operation(**kwargs)
            except Exception as error:
                response = getattr(error, "response", {})
                detail = response.get("Error", {}) if isinstance(response, dict) else {}
                if (not isinstance(detail, dict) or detail.get("Code") != retry_code
                        or attempt + 1 == attempts):
                    raise
                time.sleep(delay)
        raise RuntimeError("database resume attempts exhausted")

    def execute(
        self, sql: str, parameters: Mapping[str, Any] | None = None, *,
        transaction_id: str | None = None, formatted: bool = False,
    ) -> dict[str, Any]:
        if not isinstance(sql, str) or not sql.strip():
            raise ValueError("SQL statement required")
        if parameters is not None and not isinstance(parameters, Mapping):
            raise ValueError("SQL parameters must be named")
        kwargs: dict[str, Any] = {
            **self._binding(), "sql": sql,
            "parameters": [self._parameter(name, value) for name, value in (parameters or {}).items()],
        }
        if transaction_id is not None:
            if not isinstance(transaction_id, str) or not transaction_id:
                raise ValueError("valid transaction ID required")
            kwargs["transactionId"] = transaction_id
        if formatted:
            kwargs["formatRecordsAs"] = "JSON"
        if transaction_id is None:
            return self._resume_call(self._client.execute_statement, **kwargs)
        return self._client.execute_statement(**kwargs)

    def begin(self) -> str:
        response = self._resume_call(self._client.begin_transaction, **self._binding())
        transaction_id = response.get("transactionId")
        if not isinstance(transaction_id, str) or not transaction_id:
            raise RuntimeError("auth transaction was not started")
        return transaction_id

    def commit(self, transaction_id: str) -> None:
        if not isinstance(transaction_id, str) or not transaction_id:
            raise ValueError("valid transaction ID required")
        self._client.commit_transaction(
            resourceArn=self._cluster_arn, secretArn=self._secret_arn,
            transactionId=transaction_id,
        )

    def rollback(self, transaction_id: str) -> None:
        if not isinstance(transaction_id, str) or not transaction_id:
            raise ValueError("valid transaction ID required")
        self._client.rollback_transaction(
            resourceArn=self._cluster_arn, secretArn=self._secret_arn,
            transactionId=transaction_id,
        )
