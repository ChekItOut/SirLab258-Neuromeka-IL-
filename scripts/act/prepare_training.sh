#!/usr/bin/env bash
set -euo pipefail

source "$(dirname "${BASH_SOURCE[0]}")/workspace.sh"
act_check_commit

dataset_root=()
if [[ "${1:-}" == --dataset-root && $# -ge 2 ]]; then
    dataset_root=(--root "$2")
    shift 2
fi
if [[ "${1:-}" == --help || "${1:-}" == -h ]]; then
    printf 'Usage: act preprocess [--dataset-root DIR] TRAIN [VALIDATION [TEST]]\n'
    exit 0
fi
if (( $# < 1 || $# > 3 )); then
    printf 'Usage: act preprocess [--dataset-root DIR] TRAIN [VALIDATION [TEST]]\n' >&2
    exit 2
fi

task=capstone_act_rgb
splits=("$task" "${task}_validation" "${task}_test")
inputs=()
export PYTHONPATH="$ACT_ROOT"
for source_run in "$@"; do
    source_run="$("$ACT_VENV/bin/python" -B -m scripts.act.dataset "${dataset_root[@]}" resolve "$source_run")"
    for prior in "${inputs[@]}"; do
        if [[ "$prior" == "$source_run" ]]; then
            printf 'Use distinct capture runs for each split.\n' >&2
            exit 2
        fi
    done
    if [[ -f "$source_run/manifest.json" ]]; then
        exec {dataset_lock}>>"$source_run/.record.lock"
        if ! flock -sn "$dataset_lock"; then
            printf 'Dataset is open for recording: %s\n' "$source_run" >&2
            exit 2
        fi
    fi
    "$ACT_VENV/bin/python" -B -m scripts.act.dataset "$source_run"
    inputs+=("$source_run")
done

ACT_COPY_DEST="$(mktemp -d "$ACT_WORK/runs/step12-XXXXXXXX")"
work="$ACT_COPY_DEST/train"
act_copy_official train/nrmk_il train/preprocess.py train/imitate.py
mkdir "$work/config"
cp "$ACT_ROOT/scripts/act/capstone_act_rgb.yaml" "$work/config/"
export PYTHONPATH="$work/nrmk_il/src"
printf 'split\tstaged_episode\tinput_episode\n' > "$ACT_COPY_DEST/splits.tsv"
for index in "${!inputs[@]}"; do
    split="${splits[index]}"
    staging="$work/data/$split"
    mkdir -p "$staging"
    episode_id=0
    for episode in "${inputs[index]}/data/$task/"*.h5; do
        ln -s -- "$episode" "$staging/$episode_id.h5"
        printf '%s\t%d\t%s\n' "$split" "$episode_id" "$episode" >> "$ACT_COPY_DEST/splits.tsv"
        episode_id=$((episode_id + 1))
    done
    "$ACT_VENV/bin/python" -B "$work/preprocess.py" --task "$split"
done
printf 'STEP 12 training workspace: %s\n' "$work"
