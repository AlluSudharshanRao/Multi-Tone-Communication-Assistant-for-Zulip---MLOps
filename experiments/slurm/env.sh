# Settings shared by the setup script and every job. Override any of them from your shell.
export WORK="${WORK:-/scratch/$USER/zulip-tone}"
export IMAGE="${IMAGE:-/share/apps/images/cuda-13.3.1-ubuntu-26.04.sif}"          # ls /share/apps/images
export OVERLAY_GZ="${OVERLAY_GZ:-/share/apps/overlay-fs-ext3/overlay-15GB-500K.ext3.gz}"
export OVERLAY="$WORK/env.ext3"
export HF_HOME="$WORK/hf" EXP_DATA="$WORK/data" EXP_RESULTS="$WORK/results" EXP_MODELS="$WORK/models"
export TOKENIZERS_PARALLELISM=false
GENERATORS=(HuggingFaceTB/SmolLM2-135M-Instruct HuggingFaceTB/SmolLM2-360M-Instruct HuggingFaceTB/SmolLM2-1.7B-Instruct)

# run [--nv] script.py args...   runs Python inside the container, with no internet access expected
run() {
  local gpu=()
  if [ "$1" = "--nv" ]; then gpu=(--nv); shift; fi
  HF_HUB_OFFLINE=1 apptainer exec "${gpu[@]}" --overlay "$OVERLAY:ro" "$IMAGE" /ext3/venv/bin/python -u "$@"
}
