#!/bin/bash
#SBATCH --job-name=tone-cpu
#SBATCH --nodes=1
#SBATCH --ntasks=1
#SBATCH --cpus-per-task=4
#SBATCH --mem=16GB
#SBATCH --time=02:00:00
#SBATCH --output=logs/%x_%j.out
# Simple baselines, serving speed and the final table. Runs after gpu.sbatch.
set -euo pipefail
source slurm/env.sh
for task in formality politeness; do
  for model in majority tfidf_lr; do run train_classifier.py --task $task --model $model; done
done
run benchmark_serving.py
run summarize.py
