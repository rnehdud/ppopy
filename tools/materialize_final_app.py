"""Compose explicitly reviewed public app layers into a new, local directory.

This is source inspection and offline verification, not a deployment builder.
Never overwrite a working tree or the historical imported preview.
"""
import argparse
import hashlib
import json
from pathlib import Path
import shutil

ROOT = Path(__file__).resolve().parents[1]
LAYERS = (
    "2026-12-04",
    "2026-12-04-review-latency",
    "2026-12-04-mirror-canonical",
    "2026-12-04-final-kb062",
    "2026-12-04-app-support",
    "2026-12-04-catalog-data",
    "2026-12-04-app-tooling",
    "2026-12-04-app-design-docs",
)


def compose(destination):
    destination = Path(destination).resolve()
    if destination.exists() or destination == ROOT or ROOT in destination.parents and "outputs" not in destination.relative_to(ROOT).parts:
        raise ValueError("Use a new directory outside source paths, e.g. outputs/final-app")
    sources = {}
    # Reuse the public development baseline; never copy the private workspace.
    for name in ("skin_engine", "KB", "tests"):
        for path in (ROOT / name).rglob("*"):
            if path.is_file() and not path.is_symlink() and "__pycache__" not in path.parts and path.suffix != ".pyc":
                sources[path.relative_to(ROOT).as_posix()] = path
    for layer in LAYERS:
        directory = ROOT / "app-integration" / "snapshots" / layer
        manifest = json.loads((directory / "source-manifest.json").read_text())
        if manifest["production_enabled"] is not False or manifest["standalone_application"] is not False:
            raise ValueError("An inactive reviewed layer is required")
        for name, digest in manifest.get("reused_frozen_kb", {}).items():
            if hashlib.sha256((ROOT / name).read_bytes()).hexdigest() != digest:
                raise ValueError("Frozen KB changed: " + name)
        for name, record in manifest["files"].items():
            path = directory / name
            if path.is_symlink() or directory not in path.resolve().parents:
                raise ValueError("Unsafe reviewed source path")
            data = path.read_bytes()
            if len(data) != record["bytes"] or hashlib.sha256(data).hexdigest() != record["sha256"]:
                raise ValueError("Reviewed source changed: " + name)
            if name.startswith("source/"):
                relative = record["source_path"]
                if Path(relative).is_absolute() or ".." in Path(relative).parts:
                    raise ValueError("Unsafe output path")
                sources[relative] = path
    destination.mkdir(parents=True)
    entries = {}
    for name, source in sorted(sources.items()):
        target = destination / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
        entries[name] = {"sha256": hashlib.sha256(target.read_bytes()).hexdigest(),
                         "public_source": source.relative_to(ROOT).as_posix()}
    (destination / "review-source-index.json").write_text(json.dumps({
        "production_enabled": False, "standalone_application": False,
        "kb_version": "0.6.2-draft", "layers": LAYERS, "files": entries,
    }, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps({"files": len(entries), "kb_version": "0.6.2-draft", "production_enabled": False}))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    compose(parser.parse_args().output)
