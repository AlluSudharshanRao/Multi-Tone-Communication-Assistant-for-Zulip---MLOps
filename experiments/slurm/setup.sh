#!/bin/bash
# Runs once, as the first job started by submit.sh. Needs internet access.
# Builds the Python environment, then downloads the datasets and models.
set -euo pipefail
cd "$(dirname "$0")/.."
source slurm/env.sh
[ -f "$IMAGE" ] || { echo "No image at $IMAGE. Pick one from: ls /share/apps/images, then: export IMAGE=..."; exit 1; }
mkdir -p "$WORK" logs
if [ ! -f "$OVERLAY" ]; then
  gunzip -c "$OVERLAY_GZ" > "$OVERLAY.tmp" && mv "$OVERLAY.tmp" "$OVERLAY"
fi
# Files unpack slowly into the overlay while they download, so the default 30 s timeout is too short.
export UV_HTTP_TIMEOUT=1200 UV_LINK_MODE=copy
export UV_CACHE_DIR="$WORK/uv-cache" UV_PYTHON_INSTALL_DIR=/ext3/python UV_INSTALL_DIR=/ext3/uv UV_NO_MODIFY_PATH=1
apptainer exec --fakeroot --overlay "$OVERLAY:rw" "$IMAGE" /bin/bash -euo pipefail -c '
  [ -x /ext3/uv/uv ] || curl -LsSf https://astral.sh/uv/install.sh | sh
  /ext3/venv/bin/python -c "" 2>/dev/null || /ext3/uv/uv venv --clear --python 3.11 /ext3/venv
  export VIRTUAL_ENV=/ext3/venv
  /ext3/uv/uv pip install torch==2.7.1 --index-url https://download.pytorch.org/whl/cu128
  /ext3/uv/uv pip install -r requirements.txt'
apptainer exec --overlay "$OVERLAY:ro" "$IMAGE" /ext3/venv/bin/python prepare_data.py
apptainer exec --overlay "$OVERLAY:ro" "$IMAGE" /ext3/venv/bin/python -c '
import sys
from huggingface_hub import snapshot_download
for name in sys.argv[1:]:
    print("Downloading", name)
    snapshot_download(name, allow_patterns=["*.json", "*.txt", "model*.safetensors"])
' distilbert-base-uncased sentence-transformers/all-MiniLM-L6-v2 "${GENERATORS[@]}"
echo "Setup finished."
