#!/usr/bin/env bash
# Prepare first, then launch the pinned worker as an independent user service.
set -euo pipefail
if [[ $# != 2 || ( "$1" != prepare && "$1" != start ) ]]; then
    printf 'Usage: %s {prepare|start} QUEUE\n' "$0" >&2
    exit 2
fi
queue="$(cd "$2" && pwd -P)"
source "$(dirname "${BASH_SOURCE[0]}")/workspace.sh"
act_check_commit
cd "$ACT_ROOT"
base="$ACT_WORK/act-v8-20261228.m4vrpe9v"
export PYTHONPATH="$ACT_ROOT:$base/code/train:$base/code/train/nrmk_il/src"
export OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 PYTHONHASHSEED=0
if [[ "$1" == prepare ]]; then
    exec "$ACT_VENV/bin/python" -B -m scripts.act.v9_plan "$queue"
fi
"$ACT_VENV/bin/python" -B -m scripts.act.v9_plan --check "$queue"
unit="${queue##*/}"
unit="${unit//./-}.service"
systemd-run --user --collect --unit="$unit" --service-type=exec \
    --working-directory="$ACT_ROOT" /bin/bash "$queue/start.sh"
printf '%s\n' "$unit" > "$queue/service-unit.txt"
printf 'Progress: %s/model1/step.json\n' "$queue"
