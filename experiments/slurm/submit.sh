#!/bin/bash
# Usage:  bash slurm/submit.sh <slurm account>      (list yours with: my_slurm_accounts)
set -euo pipefail
cd "$(dirname "$0")/.."
account="${1:?Usage: bash slurm/submit.sh <slurm account>}"
mkdir -p logs
after=()
if [ "${SKIP_SETUP:-0}" != 1 ]; then
  setup=$(sbatch --parsable --account="$account" --job-name=tone-setup --cpus-per-task=2 --mem=10GB --time=01:00:00 \
    --output=logs/%x_%j.out --wrap "bash slurm/setup.sh")
  after=(--dependency="afterok:$setup" --kill-on-invalid-dep=yes)
  echo "Submitted setup job $setup"
fi
gpu=$(sbatch --parsable --account="$account" "${after[@]}" slurm/gpu.sbatch)
cpu=$(sbatch --parsable --account="$account" --dependency="afterok:$gpu" --kill-on-invalid-dep=yes slurm/cpu.sbatch)
echo "Submitted GPU job $gpu, then CPU job $cpu. Check them with: squeue --me"
