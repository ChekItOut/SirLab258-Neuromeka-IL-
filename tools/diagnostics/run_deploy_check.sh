#!/usr/bin/env bash
set -euo pipefail

source "$(dirname "${BASH_SOURCE[0]}")/../../scripts/act/workspace.sh"
act_check_commit
deploy="$ACT_ROOT/.venv_deploy/bin/python"
train="$ACT_VENV/bin/python"
diagnostic="$ACT_ROOT/tools/diagnostics/deploy_check.py"
fixture="$ACT_WORK/runs/20261128T181410Z.VNTE6fC5/train"
checkpoint="$fixture/weights/test_single_robot_gripper/2026-11-29-03-14-24"
episode="$fixture/processed_data/test_single_robot_gripper/0.h5"
weights="$TORCH_HOME/hub/checkpoints/resnet18-f37072fd.pth"
for path in "$checkpoint"/{policy_last.ckpt,dataset_stats.pkl,config.yaml} "$episode" "$weights"; do
    test -f "$path" || { printf 'Missing existing STEP 06 artifact %s\n' "$path" >&2; exit 1; }
done
result="$(mktemp -d "$ACT_WORK/runs/deploy-$(date -u +%Y%m%dT%H%M%SZ).XXXXXXXX")"
printf 'Deploy verification artifacts %s\n' "$result"
uv pip check --python "$deploy"
"$deploy" -I -B -c 'import sys, nrmk_il; from importlib.metadata import version; print(sys.executable, sys.version, nrmk_il.__file__, version("nrmk_il")); assert nrmk_il.__file__.startswith(sys.prefix + "/")'
export PYTHONPATH="$ACT_ROOT:$ACT_IL_REPO/deploy:$ACT_IL_REPO/train/nrmk_il/src"
export MPLCONFIGDIR="$ACT_WORK/cache/matplotlib" OMP_NUM_THREADS=2 OPENBLAS_NUM_THREADS=2

sha256sum "$checkpoint"/{policy_last.ckpt,dataset_stats.pkl,config.yaml} "$episode" > "$result/inputs.sha256"
"$deploy" -B "$diagnostic" imports |& tee "$result/imports.log"
"$train" -B "$diagnostic" infer train "$checkpoint" "$episode" "$result/train.npz" |& tee "$result/train.log"
"$deploy" -B "$diagnostic" infer deploy "$checkpoint" "$episode" "$result/deploy.npz" |& tee "$result/deploy.log"
"$deploy" -B "$diagnostic" compare "$result/train.npz" "$result/deploy.npz" |& tee "$result/compare.log"
sha256sum -c "$result/inputs.sha256"
