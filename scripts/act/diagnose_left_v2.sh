#!/usr/bin/env bash
# Collect one operator-controlled V2 trial with the standard task-space controller.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/../.."
source scripts/act/workspace.sh
act_check_commit
exp="$ACT_ROOT/tmp/act/runs/left-center-60datasets-v2-d8972519492c-lju2v1pd"
ckpt="$exp/left-center-60datasets-v2"
session="$ACT_ROOT/tmp/act/left-center-60-v2-diagnosis"
export PYTHONPATH="$ACT_ROOT:$ACT_IL_REPO/deploy:$ACT_IL_REPO/train/nrmk_il/src"
python="$ACT_ROOT/.venv_deploy/bin/python"
"$python" -B - "$exp" "$ckpt" <<'PY'
import hashlib, json, sys
from pathlib import Path
exp, alias = map(Path, sys.argv[1:])
c = json.loads((exp / 'completion.json').read_text())
weights = alias / 'policy_last.ckpt'
if c["status"] != "complete" or alias.resolve(strict=True) != Path(c["checkpoint"]) or alias.resolve().name != 'epoch-130':
    sys.exit('Expected the completed V2 epoch-130 checkpoint.')
if hashlib.sha256(weights.read_bytes()).hexdigest() != c['weights_sha256']:
    sys.exit('V2 checkpoint checksum mismatch.')
print('V2 epoch 130 verified. Left basket, temporal 0.01, velocity 0.10, up to 70 seconds.')
PY
if [[ "${1:-}" == "--check" ]]; then
    "$python" -B -m scripts.act.infer_temporal --help
    exit 0
fi
if (( $# != 0 )) || [[ ! -t 0 ]]; then
    echo "Run bash scripts/act/diagnose_left_v2.sh in the operator terminal." >&2
    exit 2
fi
mkdir -p "$session"
exec 9>"$session/capture.lock"
flock -n 9 || { echo "기존 수집 또는 오프라인 검사가 끝난 뒤 실행해 주세요." >&2; exit 1; }
run=$(mktemp -d "$session/left.XXXXXXXX")
printf 'V2 진단 기록 경로  %s\n종료 후 성공 여부와 중단 사유를 입력해 주세요. 저장이 끝날 때까지 터미널을 유지하세요.\n' "$run"
status=0
"$python" -B -m scripts.act.infer_temporal "$ckpt" --vel-ratio 0.10 --duration 70 \
    --basket-position left --trace-policy-inputs --trace "$run/action-tcp.json" || status=$?
printf '%s\n' "$status" > "$run/exit-code"
exec 9>&-
if [[ -s "$run/action-tcp.json" && -s "$run/action-tcp-inputs/cam1.npy" && -s "$run/action-tcp-inputs/cam2.npy" ]]; then
    printf '기록 저장 완료  %s\n' "$run"
    if [[ -f "$ACT_ROOT/tools/diagnostics/act_left_v2_trace.py" ]]; then
        "$python" -B -m tools.diagnostics.act_left_v2_trace "$run/action-tcp.json"
    fi
else
    echo "양쪽 영상과 정책 입력을 모두 저장하지 못했습니다. 기록 경로를 확인해 주세요." >&2
    if (( status == 0 )); then status=1; fi
fi
exit "$status"
