# IL 60회 손잡이 보조 학습 · left-center-60datasets-v3 / v4

두 모델 모두 학습과 CPU 자동 검사를 마쳤다. 아래 별칭은 v2와 같은 방식으로 각 실행 폴더 안에서 최종 체크포인트를 가리킨다. 공용 `act train`은 기존 `optimized` 설정을 유지하며 공용 추론에는 보조 헤드가 필요 없다.

| 모델 | 최종 체크포인트 | 완료 시각(KST) | 기록 |
|---|---|---|---|
| A · [left-center-60datasets-v3](../../tmp/act/runs/left-center-60datasets-v3-d8972519492c-9gh3xhwh/left-center-60datasets-v3) | epoch 150 | 2026-12-23 18:15 | [실행](../../tmp/act/runs/left-center-60datasets-v3-d8972519492c-9gh3xhwh/run.json) · [검사](../../tmp/act/runs/left-center-60datasets-v3-d8972519492c-9gh3xhwh/completion.json) · [로그](../../tmp/act/runs/left-center-60datasets-v3-d8972519492c-9gh3xhwh/train.log) |
| B · [left-center-60datasets-v4](../../tmp/act/runs/left-center-60datasets-v4-d8972519492c-gqmo6y8u/left-center-60datasets-v4) | epoch 120 | 2026-12-24 05:42 | [실행](../../tmp/act/runs/left-center-60datasets-v4-d8972519492c-gqmo6y8u/run.json) · [검사](../../tmp/act/runs/left-center-60datasets-v4-d8972519492c-gqmo6y8u/completion.json) · [로그](../../tmp/act/runs/left-center-60datasets-v4-d8972519492c-gqmo6y8u/train.log) |

`source scripts/act/workspace.sh` 실행 후 사용할 수 있는 체크포인트 경로다.

```bash
CKPT_V3="$ACT_WORK/runs/left-center-60datasets-v3-d8972519492c-9gh3xhwh/left-center-60datasets-v3"
CKPT_V4="$ACT_WORK/runs/left-center-60datasets-v4-d8972519492c-gqmo6y8u/left-center-60datasets-v4"
```

초기 실행 이름 `il-60-both-a`와 `il-60-both-b`가 들어간 기존 경로는 호환 링크로 유지한다. 최초 실행 로그와 저장된 학습 상태에는 이전 이름이 남아 있다. 실험 전용 실행기는 재개할 때 해당 모델의 이전 ID도 허용하며 라벨 해시와 다른 학습 설정은 그대로 대조한다.

## 비교 조건

[기존 60회](../../tmp/act/runs/left-center-60datasets-d8972519492c-kTX4lgt9/run.json)의 IL-version1 에피소드 0–59를 고정한다. 왼쪽 30회와 가운데 30회, 총 91,079프레임이다. 전체 ACT 손실은 모든 기존 학습 표본에 적용한다. 배치 128, 711스텝/에폭, 청크 20, 기존 L1 + 10 × KL, AdamW, 기존 정밀도·증강·가속 경로를 유지한다.

| 실험 | 초기화 | 에폭 | 추가 업데이트 | ACT·백본 학습률 | 저장 간격 |
|---|---|---:|---:|---:|---:|
| A · `left-center-60datasets-v3` | [기존 epoch 120](../../tmp/act/runs/left-center-60datasets-d8972519492c-kTX4lgt9/train/weights/capstone_act_rgb/left-center-60datasets/epoch-120/checkpoint.json) 가중치, 새 AdamW | 30 추가 | 21,330 | 3e-6 | 5에폭 |
| B · `left-center-60datasets-v4` | 기존과 같은 ImageNet ResNet-18, ACT 초기화 | 120 | 85,320 | 1e-5 | 10에폭 |

A는 기존 정책의 변화를 제한하면서 새 감독 신호를 학습하도록 기존 학습량의 1/4과 낮은 학습률을 선택했다. 두 모델의 디코더 드롭아웃을 0.1로 맞추기 위해 v2 이전 모델을 A의 부모로 골랐다. B는 기존 120에폭 전체를 유지한다. 초기화와 학습 예산이 모두 다르므로 결과에서 초기화만의 효과를 분리할 수는 없다.

[라벨 생성기](../../scripts/act/handle_labels.py)는 원본 cam2에서 빨간 손잡이 표시와 가시적인 네 손가락 끝 중심을 찾는다. 화면 너비·높이에 맞춰 정규화한 손잡이 좌표와 손잡이에서 손가락 중심을 뺀 부호 있는 2D 변위를 저장한다. 실제 3D 접촉점이나 TCP 거리로 해석할 수 없다. 시작부터 첫 닫힘 명령 관측까지 20,905프레임이 후보이며 가림·미검출은 보조 손실에서 제외한다. 미래 TCP 또는 정답 좌표를 추론 입력으로 쓰지 않는다.

[학습 전용 헤드](../../scripts/act/handle_heads.py)는 ACT에 이미 들어가는 cam2 투영 특징을 사용한다. 새 헤드의 AdamW 학습률은 1e-4이며 두 좌표 손실은 각각 유효 표본의 Smooth L1 평균에 0.002를 곱해 더한다. 초기 가중치는 기존 ACT 손실을 압도하지 않도록 작게 잡은 실험값이다. 보조 헤드와 별도 AdamW는 실험의 `training_state.pt`에만 추가하며 `policy_last.ckpt`와 추론 계약은 유지한다.

## 실행과 분리

프로젝트 루트에서 아래 명령은 **계획만 출력**한다. [실험 전용 진입점](../../scripts/act/handle_experiment.py)의 `--aux`는 생략 시 `off`, 손잡이만 `handle`, 상대 위치만 `relative`, 둘 다 `both`다. `--execute`가 없으면 학습을 시작하지 않는다.

```bash
cd /home/sirlab2/minseo/capstone_act
source scripts/act/workspace.sh
act_check_commit
BASE="$ACT_WORK/runs/left-center-60datasets-d8972519492c-kTX4lgt9"
export PYTHONPATH="$ACT_ROOT:$BASE/train:$BASE/train/nrmk_il/src"
export OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1
"$ACT_VENV/bin/python" -B -m scripts.act.handle_experiment A --aux both
"$ACT_VENV/bin/python" -B -m scripts.act.handle_experiment B --aux both
```

이미 [공유 라벨](../../tmp/act/handle-ab/labels-60.npz)을 생성했다. 아래 첫 번째 명령은 새 출력 경로에 처음 생성할 때만 사용한다. 두 번째 명령은 시연과 프레임 순서, 범위, 유효성 마스크를 확인하는 미리보기다.

```bash
LABELS="$ACT_WORK/handle-ab/labels-60.npz"
if [[ ! -e "$LABELS" ]]; then
  "$ACT_VENV/bin/python" -B -m scripts.act.handle_labels "$BASE" "$LABELS"
fi
"$ACT_VENV/bin/python" -B -m scripts.act.handle_experiment A --aux both --labels "$LABELS"
```

라벨 검수 후 실제 학습을 요청받으면 위 미리보기에서 모델을 선택하고 `--execute`를 명시한다. 새 실행은 `tmp/act/runs/<모델 ID>-d8972519492c-<고유 ID>`에 기록한다. 재개 시 같은 실험 모드와 라벨로 실험 전용 명령에 `--resume <중간 epoch 경로>`를 추가한다. 일반 학습으로 돌아가려면 기존 `act train`을 사용한다. 실험의 정책만 활용할 때는 기존 가중치 기반 파인튜닝을 사용할 수 있다.

## 시간과 검증 범위

[기존 GPU 실측](speed-study-20261223.md)을 사용했다. 라벨 생성과 표본 검수에 약 20~30분, A는 약 1시간, B는 약 3~3시간 반, 저장과 최소 검증은 두 모델 합쳐 약 10분을 예상한다. 준비와 검증까지 대략 4시간 반~5시간이다. 한 장에서 병렬 실행하면 전체 처리량이 약 4% 늘었던 짧은 GPU 상주 실험만 있어 총시간은 순차 실행과 비슷하거나 더 길 수 있다. A를 먼저 마치고 B를 온전히 학습하는 순서를 권한다. 가림으로 라벨을 보완해야 하는 경우와 별도 실물 평가는 예상에서 제외했다.

[전체 라벨 검사](../../tmp/act/handle-ab/coverage.json)에서 첫 닫힘 관측까지 후보 20,905개 중 손잡이 20,874개, 상대 변위 13,941개가 유효했다. X 580~650mm에서는 상대 변위 7,708/7,722개가 유효했다. 닫힘 직전 30틱은 60개 모두 상대 변위 라벨이 없었으며 손잡이 좌표는 1,800개 전부 유효했다. [CPU 모의 검사](../../tmp/act/handle-ab-plan-20261223/checked.json)를 거쳐 가속 학습을 시작했다. 자동 검사 대상은 지표와 체크포인트, 두 AdamW 상태, 기존 정책 로드 및 왼쪽·가운데 학습 관측 6개의 추론 출력과 회전이다. 별도 일반화·실물 파지 성능은 확인하지 않았다.
