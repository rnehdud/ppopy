"""Prepared KMS adapter for Miray skin-state records.

Constructing this adapter does not create a key, grant IAM permissions, attach a
route or enable the feature.  Deployment must explicitly grant ``kms:Encrypt``
for the exact encryption context in ``miray_skin_state.json``.
"""

from __future__ import annotations

import os
import re
from collections.abc import Callable, Mapping
from typing import Any

from . import config_loader


class KmsSkinStateEncryptor:
    def __init__(
        self,
        client: object,
        *,
        key_id: str,
        max_plaintext_bytes: int,
        algorithm: str,
        encryption_context: Mapping[str, str],
    ) -> None:
        if not isinstance(key_id, str) or not key_id.strip():
            raise ValueError("KMS key id is required")
        if not isinstance(max_plaintext_bytes, int) or not 1 <= max_plaintext_bytes <= 4096:
            raise ValueError("invalid KMS plaintext limit")
        if algorithm != "SYMMETRIC_DEFAULT":
            raise ValueError("unsupported KMS encryption algorithm")
        if not encryption_context or any(
            not isinstance(key, str) or not key or not isinstance(value, str) or not value
            for key, value in encryption_context.items()
        ):
            raise ValueError("invalid KMS encryption context")
        if not callable(getattr(client, "encrypt", None)):
            raise ValueError("KMS client must provide encrypt")
        self._client = client
        self._key_id = key_id.strip()
        self._max_plaintext_bytes = max_plaintext_bytes
        self._algorithm = algorithm
        self._encryption_context = dict(encryption_context)

    def __call__(self, plaintext: bytes) -> tuple[bytes, str]:
        if not isinstance(plaintext, bytes) or not plaintext:
            raise ValueError("plaintext must be non-empty bytes")
        if len(plaintext) > self._max_plaintext_bytes:
            raise ValueError("protected payload exceeds KMS plaintext limit")
        result = self._client.encrypt(
            KeyId=self._key_id,
            Plaintext=plaintext,
            EncryptionContext=dict(self._encryption_context),
            EncryptionAlgorithm=self._algorithm,
        )
        if not isinstance(result, dict):
            raise RuntimeError("KMS encryption returned an invalid response")
        ciphertext = result.get("CiphertextBlob")
        key_ref = result.get("KeyId")
        if not isinstance(ciphertext, bytes) or not ciphertext:
            raise RuntimeError("KMS encryption returned no ciphertext")
        if not isinstance(key_ref, str) or not key_ref:
            raise RuntimeError("KMS encryption returned no key reference")
        if key_ref != self._key_id:
            raise RuntimeError("KMS encryption returned an unexpected key reference")
        return ciphertext, key_ref


def build_kms_skin_state_encryptor(
    *,
    environ: Mapping[str, str] = os.environ,
    client_factory: Callable[..., object] | None = None,
) -> KmsSkinStateEncryptor:
    config: dict[str, Any] = config_loader.load("miray_skin_state")["encryption"]
    key_variable = config["key_environment_variable"]
    key_id = environ.get(key_variable, "").strip()
    region = environ.get("AWS_REGION", "").strip()
    if not key_id:
        raise RuntimeError(f"{key_variable} is required")
    if not region:
        raise RuntimeError("AWS_REGION is required")
    # The field is an ARN contract, not an alias that can later resolve to a
    # different key. Reject a wrong region before constructing a KMS client.
    if not re.fullmatch(
        rf"arn:aws:kms:{re.escape(region)}:[0-9]{{12}}:key/[A-Za-z0-9-]+", key_id,
    ):
        raise RuntimeError("APPLICATION_DATA_KEY_ARN must be an exact regional key ARN")
    if client_factory is None:
        import boto3  # Lambda runtime dependency; intentionally lazy for tests.

        client_factory = boto3.client
    client = client_factory("kms", region_name=region)
    return KmsSkinStateEncryptor(
        client,
        key_id=key_id,
        max_plaintext_bytes=config["max_plaintext_bytes"],
        algorithm=config["algorithm"],
        encryption_context=config["context"],
    )
