# Source from the ACT setup and diagnostics scripts.
ACT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd -P)"
ACT_WORK="$ACT_ROOT/tmp/act"
ACT_IL_REPO="$ACT_ROOT/external/neuromeka-il"
ACT_IL_COMMIT=6d3e1bb9bfe7e4886f83141c443df39f7078fad0
ACT_VENV="$ACT_ROOT/.venv_act"

export UV_PYTHON_INSTALL_DIR="$ACT_WORK/python"
export UV_CACHE_DIR="$ACT_WORK/uv-cache"
export UV_PROJECT_ENVIRONMENT="$ACT_VENV"
export XDG_CACHE_HOME="$ACT_WORK/cache"
export XDG_CONFIG_HOME="$ACT_WORK/config"
export XDG_DATA_HOME="$ACT_WORK/share"
export XDG_STATE_HOME="$ACT_WORK/state"
export TMPDIR="$ACT_WORK/tmp"
export TORCH_HOME="$ACT_WORK/torch"
export CUDA_CACHE_PATH="$ACT_WORK/cuda-cache"
export PYTHONNOUSERSITE=1
export WANDB_MODE=disabled
unset PYTHONPATH PYTHONHOME

mkdir -p "$TMPDIR" "$TORCH_HOME" "$XDG_CACHE_HOME/torch/kernels" "$ACT_WORK/runs"

act_check_commit() {
    if [[ "$(git -C "$ACT_IL_REPO" rev-parse HEAD)" != "$ACT_IL_COMMIT" ]]; then
        printf 'Neuromeka IL commit must be %s\n' "$ACT_IL_COMMIT" >&2
        return 1
    fi
}

act_copy_official() {
    git -C "$ACT_IL_REPO" archive "$ACT_IL_COMMIT" "$@" | tar -x -C "$ACT_COPY_DEST"
}
