"""Read-only package verification before importing public route implementations."""
import hashlib
import json
import os
import stat
from pathlib import Path, PurePosixPath
import re
from .config_loader import load

_ISSUER = object()
_HEX = re.compile(r"[a-f0-9]{64}\Z")
_EXCLUDED = ("public-source-manifest.json", "skin_engine/config/app_public_runtime_review.json")


class VerifiedPublicSourceManifest:
    __slots__ = ("_sha256", "_files")

    def __init__(self, *, sha256, files, _issuer=None):
        if _issuer is not _ISSUER:
            raise TypeError("verified source manifest must be issued by file verification")
        object.__setattr__(self, "_sha256", sha256)
        object.__setattr__(self, "_files", tuple(files))

    def __setattr__(self, name, value):
        raise AttributeError("verified source manifest is immutable")

    @property
    def sha256(self):
        return self._sha256

    def __repr__(self):
        return "<VerifiedPublicSourceManifest>"


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate manifest key")
        result[key] = value
    return result


def verify_public_source_manifest(root, raw, *, expected_sha256):
    """root/raw are package resources, not request fields. No code is executed."""
    policy = load("app_public_runtime_review")["source_verification"]
    if (policy.get("excluded_files") != list(_EXCLUDED)
            or any(type(policy.get(key)) is not int or policy[key] <= 0 for key in (
                "manifest_max_bytes", "maximum_files", "maximum_file_bytes"))):
        raise ValueError("exact source verification bounds required")
    if (type(raw) is not bytes or not 0 < len(raw) <= policy["manifest_max_bytes"]
            or not isinstance(expected_sha256, str) or not _HEX.fullmatch(expected_sha256)
            or hashlib.sha256(raw).hexdigest() != expected_sha256):
        raise ValueError("pinned source manifest bytes required")
    manifest = json.loads(raw, object_pairs_hook=_unique)
    if (not isinstance(manifest, dict) or set(manifest) != {"schema_version", "files", "excluded_files"}
            or manifest["schema_version"] != "1.0.0" or manifest["excluded_files"] != list(_EXCLUDED)
            or not isinstance(manifest["files"], dict)
            or not 0 < len(manifest["files"]) <= policy["maximum_files"]):
        raise ValueError("exact package source manifest required")
    base = Path(root).resolve(strict=True)
    if not base.is_dir():
        raise ValueError("package directory required")
    for name, expected in manifest["files"].items():
        if (not isinstance(name, str) or "\\" in name or PurePosixPath(name).is_absolute()
                or any(part in ("", ".", "..") for part in name.split("/"))
                or name in _EXCLUDED or not isinstance(expected, str) or not _HEX.fullmatch(expected)):
            raise ValueError("safe exact package paths required")
        # Check every parent before opening the file, including on mutable
        # development trees. One lstat per component is sufficient here.
        path = str(base)
        for part in name.split("/"):
            path = os.path.join(path, part)
            try:
                info = os.lstat(path)
            except (FileNotFoundError, NotADirectoryError) as exc:
                raise ValueError("bounded regular package file required") from exc
            if stat.S_ISLNK(info.st_mode):
                raise ValueError("package symlinks are not admitted")
        if not stat.S_ISREG(info.st_mode) or info.st_size > policy["maximum_file_bytes"]:
            raise ValueError("bounded regular package file required")
        digest = hashlib.sha256()
        total = 0
        with open(path, "rb") as file:
            for chunk in iter(lambda: file.read(262144), b""):
                total += len(chunk)
                if total > policy["maximum_file_bytes"]:
                    raise ValueError("package file exceeded verification bound")
                digest.update(chunk)
        if digest.hexdigest() != expected:
            raise ValueError("package source hash mismatch")
    # Check the inventory again after reading the bytes. DirEntry can answer
    # file type from the directory enumeration on Lambda without another stat.
    actual = set()
    pending = [(str(base), "")]
    while pending:
        directory, prefix = pending.pop()
        with os.scandir(directory) as entries:
            for entry in entries:
                name = prefix + entry.name
                if entry.is_symlink():
                    raise ValueError("package symlinks are not admitted")
                if entry.is_dir(follow_symlinks=False):
                    pending.append((entry.path, name + "/"))
                elif entry.is_file(follow_symlinks=False) and name not in _EXCLUDED:
                    if name not in manifest["files"]:
                        raise ValueError("unlisted package file or missing source")
                    actual.add(name)
    if actual != set(manifest["files"]):
        raise ValueError("unlisted package file or missing source")
    return VerifiedPublicSourceManifest(sha256=expected_sha256, files=sorted(actual), _issuer=_ISSUER)
