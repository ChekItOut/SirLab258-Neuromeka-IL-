# left-center-60datasets-v2 추론 명령

Epoch 130 저장과 오프라인 검증을 마치면 실행 폴더에 `left-center-60datasets-v2`라는 체크포인트 링크가 생깁니다. [출발·접근 비교](../../tmp/act/runs/left-center-60datasets-v2-d8972519492c-lju2v1pd/result.md)를 먼저 확인하세요. 링크는 학습과 검증이 끝났다는 의미입니다. 실물 동작은 검증하지 않았습니다.

두 방식 모두 [현장 실행 전 확인과 정지 절차](../project/act.md#현장-실행-전)를 따릅니다. 아래 명령은 사용자가 직접 ARM하면 실제 로봇을 움직입니다. 초기 접근 비교를 위해 최대 5초, 속도 비율 0.10으로 설정했습니다. 각 실행은 별도 폴더에 Trace를 저장합니다.

## 공통 설정

```bash
cd /home/sirlab2/minseo/capstone_act
source scripts/act/workspace.sh
EXP="$ACT_WORK/runs/left-center-60datasets-v2-d8972519492c-lju2v1pd"
CKPT="$EXP/left-center-60datasets-v2"
cat "$EXP/result.md"
```

## 일반 추론

예측한 20개 중 앞 10개 목표를 차례로 사용합니다.

```bash
test -s "$EXP/completion.json" && test -f "$CKPT/policy_last.ckpt" &&
  RUN=$(mktemp -d "$ACT_WORK/field-infer-lc60-v2-base.XXXXXXXX") &&
  ./scripts/bin/act infer "$CKPT" --vel-ratio 0.10 --duration 5 \
    --trace "$RUN/action-tcp.json"
```

## 누적 추론

매 틱 새로 예측하고 같은 시점에 해당하는 목표를 계수 0.01로 누적합니다.

```bash
test -s "$EXP/completion.json" && test -f "$CKPT/policy_last.ckpt" &&
  RUN=$(mktemp -d "$ACT_WORK/field-infer-lc60-v2-temporal.XXXXXXXX") &&
  act_check_commit &&
  PYTHONPATH="$ACT_ROOT:$ACT_IL_REPO/deploy:$ACT_IL_REPO/train/nrmk_il/src" \
    .venv_deploy/bin/python -B -m scripts.act.infer_temporal "$CKPT" \
    --vel-ratio 0.10 --duration 5 --trace "$RUN/action-tcp.json"
```
