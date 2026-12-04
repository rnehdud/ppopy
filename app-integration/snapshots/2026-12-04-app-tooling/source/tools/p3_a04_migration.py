"""CloudFormation migration handler for the P3-A04 Aurora database.

The cluster master credential is used only while provisioning. The handler then
enables the generated least-privilege runtime login and verifies that the
runtime secret works. Secret values and SQL text are never logged or returned.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import time
from typing import Any, Mapping
from urllib import request


ROOT = Path(__file__).resolve().parents[1]
MIGRATIONS = (
    ROOT / "db" / "migrations" / "0001_soft_launch_privacy.sql",
    ROOT / "db" / "migrations" / "0002_payment_and_in_app_cs.sql",
    ROOT / "db" / "migrations" / "0003_persistent_catalog.sql",
    ROOT / "db" / "migrations" / "0004_product_data_pipeline.sql",
    ROOT / "db" / "migrations" / "0005_ingredient_annotation.sql",
    ROOT / "db" / "migrations" / "0006_ingredient_alias_provenance.sql",
)
RUNTIME_ROLE = "miray_service_app"


def split_sql_statements(sql: str) -> list[str]:
    """Split PostgreSQL SQL while preserving quoted and dollar-quoted bodies."""

    statements: list[str] = []
    start = 0
    index = 0
    single = False
    double = False
    line_comment = False
    block_depth = 0
    dollar_tag: str | None = None
    while index < len(sql):
        pair = sql[index : index + 2]
        char = sql[index]
        if line_comment:
            if char == "\n":
                line_comment = False
            index += 1
            continue
        if block_depth:
            if pair == "/*":
                block_depth += 1
                index += 2
            elif pair == "*/":
                block_depth -= 1
                index += 2
            else:
                index += 1
            continue
        if dollar_tag:
            if sql.startswith(dollar_tag, index):
                index += len(dollar_tag)
                dollar_tag = None
            else:
                index += 1
            continue
        if single:
            if char == "'" and sql[index + 1 : index + 2] == "'":
                index += 2
            elif char == "'":
                single = False
                index += 1
            else:
                index += 1
            continue
        if double:
            if char == '"' and sql[index + 1 : index + 2] == '"':
                index += 2
            elif char == '"':
                double = False
                index += 1
            else:
                index += 1
            continue
        if pair == "--":
            line_comment = True
            index += 2
            continue
        if pair == "/*":
            block_depth = 1
            index += 2
            continue
        if char == "'":
            single = True
            index += 1
            continue
        if char == '"':
            double = True
            index += 1
            continue
        if char == "$":
            match = re.match(r"\$[A-Za-z_][A-Za-z0-9_]*\$|\$\$", sql[index:])
            if match:
                dollar_tag = match.group(0)
                index += len(dollar_tag)
                continue
        if char == ";":
            statement = sql[start:index].strip()
            if statement:
                statements.append(statement)
            start = index + 1
        index += 1
    tail = sql[start:].strip()
    if tail:
        statements.append(tail)
    if single or double or dollar_tag or block_depth:
        raise ValueError("unterminated SQL quote or comment")
    return statements


def _parameter(name: str, value: str) -> dict[str, Any]:
    return {"name": name, "value": {"stringValue": value}}


def apply_migrations(rds_data: Any, secrets: Any) -> dict[str, int]:
    cluster_arn = os.environ["DATABASE_ARN"]
    master_secret_arn = os.environ["DATABASE_MASTER_SECRET_ARN"]
    app_secret_arn = os.environ["APPLICATION_DATABASE_SECRET_ARN"]
    database = os.environ.get("DATABASE_NAME", "skinanalysis")
    runtime_secret = json.loads(
        secrets.get_secret_value(SecretId=app_secret_arn)["SecretString"]
    )
    if runtime_secret.get("username") != RUNTIME_ROLE or not runtime_secret.get("password"):
        raise RuntimeError("runtime database secret has an invalid contract")
    publisher_secret_arn = os.environ.get("CATALOG_DATABASE_SECRET_ARN")
    publisher_secret = None
    if publisher_secret_arn:
        publisher_secret = json.loads(secrets.get_secret_value(SecretId=publisher_secret_arn)['SecretString'])
        if publisher_secret.get('username') != 'miray_catalog_operator' or not publisher_secret.get('password'):
            raise RuntimeError('catalog publisher secret has an invalid contract')

    transaction = rds_data.begin_transaction(
        resourceArn=cluster_arn,
        secretArn=master_secret_arn,
        database=database,
    )["transactionId"]
    count = 0
    try:
        for path in MIGRATIONS:
            for statement in split_sql_statements(path.read_text(encoding="utf-8")):
                rds_data.execute_statement(
                    resourceArn=cluster_arn,
                    secretArn=master_secret_arn,
                    database=database,
                    transactionId=transaction,
                    sql=statement,
                )
                count += 1
        rds_data.execute_statement(
            resourceArn=cluster_arn,
            secretArn=master_secret_arn,
            database=database,
            transactionId=transaction,
            sql="""CREATE OR REPLACE FUNCTION pg_temp.configure_runtime_role(p_password text)
                   RETURNS void LANGUAGE plpgsql AS $$
                   BEGIN
                     EXECUTE format('ALTER ROLE miray_service_app LOGIN PASSWORD %L', p_password);
                   END
                   $$""",
        )
        rds_data.execute_statement(
            resourceArn=cluster_arn,
            secretArn=master_secret_arn,
            database=database,
            transactionId=transaction,
            sql="SELECT pg_temp.configure_runtime_role(:runtime_password)",
            parameters=[_parameter("runtime_password", runtime_secret["password"])],
        )
        if publisher_secret:
            rds_data.execute_statement(
                resourceArn=cluster_arn, secretArn=master_secret_arn, database=database, transactionId=transaction,
                sql="""CREATE OR REPLACE FUNCTION pg_temp.configure_catalog_role(p_password text)
                       RETURNS void LANGUAGE plpgsql AS $$ BEGIN
                         EXECUTE format('ALTER ROLE miray_catalog_operator LOGIN PASSWORD %L',p_password);
                       END $$""")
            rds_data.execute_statement(
                resourceArn=cluster_arn, secretArn=master_secret_arn, database=database, transactionId=transaction,
                sql="SELECT pg_temp.configure_catalog_role(:publisher_password)",
                parameters=[_parameter('publisher_password',publisher_secret['password'])])
        rds_data.commit_transaction(
            resourceArn=cluster_arn,
            secretArn=master_secret_arn,
            transactionId=transaction,
        )
    except Exception:
        rds_data.rollback_transaction(
            resourceArn=cluster_arn,
            secretArn=master_secret_arn,
            transactionId=transaction,
        )
        raise

    rds_data.execute_statement(
        resourceArn=cluster_arn,
        secretArn=app_secret_arn,
        database=database,
        sql="SELECT order_id FROM service.purchase_order LIMIT 0",
    )
    return {"migration_files": len(MIGRATIONS), "statements": count}


def _respond(event: Mapping[str, Any], status: str, reason: str) -> None:
    body = json.dumps(
        {
            "Status": status,
            "Reason": reason[:512],
            "PhysicalResourceId": event.get("PhysicalResourceId")
            or f"p3-a04-migrations-{event.get('StackId', 'stack').split('/')[-1]}",
            "StackId": event["StackId"],
            "RequestId": event["RequestId"],
            "LogicalResourceId": event["LogicalResourceId"],
            "NoEcho": True,
        },
        separators=(",", ":"),
    ).encode("utf-8")
    req = request.Request(
        event["ResponseURL"],
        data=body,
        method="PUT",
        headers={"content-type": "", "content-length": str(len(body))},
    )
    with request.urlopen(req, timeout=10):
        pass


def handler(event: Mapping[str, Any], _context: Any) -> None:
    try:
        if event.get("RequestType") != "Delete":
            import boto3

            deadline = time.monotonic() + 240
            while True:
                try:
                    result = apply_migrations(
                        boto3.client("rds-data"), boto3.client("secretsmanager")
                    )
                    _respond(
                        event,
                        "SUCCESS",
                        f"Applied {result['migration_files']} reviewed migration files.",
                    )
                    return
                except Exception as exc:
                    if time.monotonic() >= deadline:
                        raise RuntimeError("database migration did not become ready") from exc
                    time.sleep(15)
        _respond(event, "SUCCESS", "Delete is intentionally a no-op.")
    except Exception as exc:
        _respond(event, "FAILED", f"Migration failed: {type(exc).__name__}")
