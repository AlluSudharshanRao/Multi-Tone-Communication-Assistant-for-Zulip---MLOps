#!/bin/bash
#SBATCH --job-name=tone-gpu
#SBATCH --nodes=1
#SBATCH --ntasks=1
#SBATCH --cpus-per-task=4
#SBATCH --mem=32GB
#SBATCH --gres=gpu:1
#SBATCH --constraint="a100|l40s"
#SBATCH --time=02:00:00
#SBATCH --output=logs/%x_%j.out
# Finished runs are skipped, so if this is stopped early just submit it again.
set -euo pipefail
source slurm/env.sh
run --nv train_classifier.py --task formality --model distilbert --seed 0 --save-model
for seed in 1 2 3 4; do run --nv train_classifier.py --task formality --model distilbert --seed $seed; done
for seed in 0 1 2 3 4; do run --nv train_classifier.py --task politeness --model distilbert --seed $seed; done
for model in "${GENERATORS[@]}"; do
  for seed in 0 1 2; do run --nv train_generator.py --base-model "$model" --seed $seed; done
done
run --nv score_rewrites.py
