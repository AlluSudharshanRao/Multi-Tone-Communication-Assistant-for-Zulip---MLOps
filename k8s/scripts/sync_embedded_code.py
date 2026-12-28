#!/usr/bin/env python3
"""Keep the code embedded in k8s/ identical to its source files.

Several workloads mount code from a ConfigMap instead of using the copy in their image, so
an edit to the source alone never reaches the cluster. After editing a source file run:

  python k8s/scripts/sync_embedded_code.py          # rewrite the k8s copies
  python k8s/scripts/sync_embedded_code.py --check  # exit 1 if any copy is stale (CI)
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]

# source -> plain file copy (packed by a kustomize configMapGenerator)
COPIES = {
    "serving/generator/model.py": "k8s/inference/base/generator-model.py",
    "training_proj15-main/training/prepare_training_data.py": "k8s/training/prepare_training_data.py",
}
_DQ = "monitoring/data_quality"
_DQ_RUNTIME = "k8s/platform/observability/data-quality-runtime"

# source -> ConfigMap manifest whose last data key embeds the file
CONFIGMAPS = {
    "data/ingest/ingest.py": "k8s/data/data-ingest-configmap.yaml",
    "data/batch/batch_pipeline.py": "k8s/data/data-batch-configmap.yaml",
    "data/retrain_trigger/retrain_trigger.py": "k8s/data/retrain-trigger-configmap.yaml",
}


def _read(path: Path) -> str:
    return path.read_bytes().decode("utf-8").replace("\r\n", "\n")


def _write(path: Path, text: str) -> None:
    crlf = path.exists() and b"\r\n" in path.read_bytes()
    path.write_bytes((text.replace("\n", "\r\n") if crlf else text).encode("utf-8"))


def _embed(manifest: str, filename: str, code: str) -> str:
    header = f"  {filename}: |\n"
    start = manifest.index(header) + len(header)
    if any(line and not line.startswith("    ") for line in manifest[start:].split("\n")):
        raise ValueError(f"{filename} must be the last key in its ConfigMap")
    body = "".join(f"    {line}\n" if line.strip() else "\n" for line in code.rstrip("\n").split("\n"))
    return manifest[:start] + body


def expected() -> dict[Path, str]:
    """Every generated file and the content it should have."""
    out = {REPO / dst: _read(REPO / src) for src, dst in COPIES.items()}
    for src in sorted((REPO / _DQ).rglob("*")):
        dst = REPO / _DQ_RUNTIME / src.relative_to(REPO / _DQ)
        if src.suffix in {".py", ".yaml", ".toml"}:
            out[dst] = _read(src)
    for src, dst in CONFIGMAPS.items():
        out[REPO / dst] = _embed(_read(REPO / dst), Path(src).name, _read(REPO / src))
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--check", action="store_true", help="report stale copies without writing")
    args = parser.parse_args()

    stale = [(p, text) for p, text in expected().items() if not p.exists() or _read(p) != text]
    for path, text in stale:
        print(f"{'stale' if args.check else 'updated'}: {path.relative_to(REPO).as_posix()}")
        if not args.check:
            path.parent.mkdir(parents=True, exist_ok=True)
            _write(path, text)
    if args.check and stale:
        print("Run: python k8s/scripts/sync_embedded_code.py", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
