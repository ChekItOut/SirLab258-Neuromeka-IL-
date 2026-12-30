#!/usr/bin/env bash
# Run the frozen training queue via systemd --user, independent of the interactive terminal.
set -euo pipefail
queue="$(cd "$(dirname "$0")" && pwd -P)"
root="$(cd "$queue/../../.." && pwd -P)"
exec >>"$queue/queue.log" 2>&1
source "$root/scripts/act/workspace.sh"
export PYTHONPATH="$queue/code:$queue/code/train:$queue/code/train/nrmk_il/src"
export OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1
export PYTHONUNBUFFERED=1 PYTHONHASHSEED=0 HYDRA_FULL_ERROR=1
cd "$queue/code"
exec "$ACT_VENV/bin/python" -Bu -m scripts.act.series_queue run "$queue"
