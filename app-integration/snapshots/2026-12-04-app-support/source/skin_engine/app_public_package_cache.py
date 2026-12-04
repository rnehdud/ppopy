"""Cache only a verified immutable Lambda code package, never member authority.

Mutable development folders and writable filesystems always use full source
verification. A new published version/manifest gets an independent verification.
"""
from hashlib import sha256
from pathlib import Path
import os,re
from threading import RLock
from .app_public_source_manifest import verify_public_source_manifest

_LOCK=RLock()
_VERIFIED=None


def _immutable_lambda_package(root,environment,arn):
    try:
        base=Path(root).resolve(strict=True)
        return (base==Path('/var/task') and not Path(root).is_symlink()
            and environment.get('LAMBDA_TASK_ROOT')=='/var/task'
            and str(environment.get('AWS_EXECUTION_ENV','')).startswith('AWS_Lambda_python')
            and isinstance(arn,str) and re.fullmatch(r'arn:aws:lambda:ap-northeast-2:000000000000:function:skinanalysis-public-[a-z0-9-]+:[1-9][0-9]*',arn) is not None
            and bool(os.statvfs(base).f_flag & os.ST_RDONLY))
    except (OSError,ValueError):return False


def verify_package(root,raw,*,expected_sha256,environment,invoked_function_arn):
    global _VERIFIED
    if type(raw) is not bytes or sha256(raw).hexdigest()!=expected_sha256:
        raise ValueError('pinned immutable package manifest required')
    if not _immutable_lambda_package(root,environment,invoked_function_arn):
        return verify_public_source_manifest(root,raw,expected_sha256=expected_sha256)
    key=(str(Path(root).resolve()),invoked_function_arn,expected_sha256)
    with _LOCK:
        if _VERIFIED is not None and _VERIFIED[0]==key:return _VERIFIED[1]
        proof=verify_public_source_manifest(root,raw,expected_sha256=expected_sha256)
        _VERIFIED=(key,proof)
        return proof
