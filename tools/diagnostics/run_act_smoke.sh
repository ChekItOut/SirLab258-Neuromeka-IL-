#!/usr/bin/env bash
set -euo pipefail

source "$(dirname "${BASH_SOURCE[0]}")/../../scripts/act/workspace.sh"
act_check_commit
python="$ACT_VENV/bin/python"
diagnostics="$ACT_ROOT/tools/diagnostics/act_smoke.py"
if [[ ! -x "$python" ]]; then
    printf 'Run bash scripts/setup_act_env.sh first.\n' >&2
    exit 1
fi

ACT_COPY_DEST="$(mktemp -d "$ACT_WORK/runs/$(date -u +%Y%m%dT%H%M%SZ).XXXXXXXX")"
exec > >(tee "$ACT_COPY_DEST/run.log") 2>&1
printf 'Run directory %s\nNeuromeka IL %s\n' "$ACT_COPY_DEST" "$ACT_IL_COMMIT"

export PYTHONHASHSEED=0 OMP_NUM_THREADS=2 OPENBLAS_NUM_THREADS=2
export PYTHONDONTWRITEBYTECODE=1
uv pip check --python "$python"
"$ACT_ROOT/.venv/bin/python" -I -B -c 'from importlib.metadata import version; from importlib.util import find_spec; import sys; print("Base", sys.executable, sys.version.split()[0], version("neuromeka"), version("numpy"), "torch", find_spec("torch"), "nrmk_il", find_spec("nrmk_il"))'
"$python" "$diagnostics" gpu

act_copy_official train/nrmk_il train/imitate.py train/preprocess.py \
    train/unit_test/generate_synthetic_data.py \
    train/config/fake_data_example/single_robot_gripper_task.yaml
export PYTHONPATH="$ACT_COPY_DEST/train/nrmk_il/src"
cd "$ACT_COPY_DEST/train"
"$python" "$diagnostics" generate
"$python" preprocess.py --task test_single_robot_gripper
"$python" "$diagnostics" data
"$python" "$diagnostics" train |& tee "$ACT_COPY_DEST/train.log"
"$python" "$diagnostics" infer
