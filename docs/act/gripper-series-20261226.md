# ACT 150개 시연 · 그리퍼 명령 이력과 전환 학습

2026-12-26 KST · [실험 레지스트리](experiment_registry.md) · [진단](act-review-20261226.md) · [연구 근거](act-review-20261226-design.md) · [실행 계획](../../tmp/act/act-gripper-20261226.v6Tjxi51/queue.json)

2026-12-26 19시 03분 KST에 v4의 [10번째 업데이트](../../tmp/act/act-gripper-20261226.v6Tjxi51/model1/started.json)까지 확인했다. 총손실 13.71717, 첫 업데이트의 시간 입력층 기울기 노름 0.003248이었다. v3와 초기화·통계 해시가 일치했고 기존 가속 경로가 활성화됐다. v5·v6는 순차 대기 상태였다. 이후 진행 및 종료 여부는 [상태 기록](../../tmp/act/act-gripper-20261226.v6Tjxi51/status.json)에서 확인한다. 실물 평가와 성능 개선 여부는 미확인이다.

| 모델 | 경과 시간 A | 전환 손실 B | 실행 기록 |
|---|---|---|---|
| il-150datasets-v3 | 꺼짐 | 꺼짐 | [기존 대조군](../../tmp/act/act-series-20261224.ZfXtbx6W/model3/run.json) |
| il-150datasets-v4 | 켜짐 | 꺼짐 | [model1](../../tmp/act/act-gripper-20261226.v6Tjxi51/model1/run.json) |
| il-150datasets-v5 | 꺼짐 | 켜짐 | [model2](../../tmp/act/act-gripper-20261226.v6Tjxi51/model2/run.json) |
| il-150datasets-v6 | 켜짐 | 켜짐 | [model3](../../tmp/act/act-gripper-20261226.v6Tjxi51/model3/run.json) |

## 설계 근거

[기존 현장 기록](act-review-20261226-trials.md)에서 첫 슬롯은 40,045틱 동안 이전 명령을 유지했다. 누적 출력에서는 46회 전환됐다. 가운데 구역의 닫기 후 1초 이동 중앙값은 시연 0.53 mm, v3 실물 30.42 mm였다. 유지와 인양을 구별할 시간 정보 부족, 전환 표본 희소성을 따로 시험한다. 인과관계나 성능 개선은 아직 확정할 수 없다.

[정렬 검사](../../tmp/act/act-gripper-20261226.v6Tjxi51/alignment.json)를 구현 전에 실시했다. 150개 시연 231,136프레임에서 관절 위치·속도는 현재 틱 실측값, 목표 위치는 같은 틱 절대 TCP 명령과 일치한다. 이전 명령은 첫 프레임에서 열림 1, 이후 g[t−1]이다. 첫 정답 슬롯은 g[t]이며 이어서 t+19까지 읽는다. 실제 학습 로더에서 135개 시연의 시작·끝과 두 전환 주변 1,350표본을 대조했다. 두 RGB, 상태, 행동 묶음과 끝 패딩이 일치했다. 닫기 150회와 열기 150회 모두 관측 이후 다음 관측 전에 쓰기가 끝났다. 관측부터 쓰기 완료까지 1.35~10.41 ms, 중앙값 2.15 ms다. 정렬 변경은 없다.

- **A**는 [경과 시간 모듈](../../scripts/act/gripper_features.py)에서 현재 관측 시각과 직전까지 성공한 마지막 명령 전환의 쓰기 완료 시각을 뺀다. 녹화 시계는 `robot_observed_host_s`와 `gripper_done_host_s`다. 초기 열림, 반복 전송 및 예측만 한 명령은 전환으로 세지 않는다. 첫 전환 전 입력은 모두 0이다. 이후 초 단위 t에서 [1, log(1+t), t/(1+t)]를 만들고 0으로 초기화한 선형층으로 512개 값으로 변환해 v3 상태 토큰에 더한다. 짧은 구간의 변화와 긴 구간의 경과를 함께 나타내며 초기 공통 가중치와 난수 흐름을 유지한다. [추론](../../scripts/act/infer_guided.py)에서는 [실제 쓰기 성공 후](../../scripts/act/infer.py) 다음 관측부터 반영한다. 일반 추론은 새 청크를 생성할 때, 누적은 매 틱 새 관측을 쓴다. 기계적 닫힘 완료나 접촉·파지 성공은 측정하지 않는다. 고정 대기·강제 개방은 없다. 첫 닫기 전까지 A 자체로 출발 후 경과를 구분할 수 없다.
- **B**는 [학습 루프](../../scripts/act/guided_experiment.py)에서 그리퍼 출력의 L1만 추가한다. 각 청크에서 첫 슬롯은 직전 관측 명령과 비교하고 이후는 연속된 두 정답 슬롯을 비교한다. 전환에는 1, 청크 안에서 양옆의 유효한 한 슬롯에는 0.5, 나머지와 패딩에는 0을 준다. 추가 항은 `32 × mean(가중치 × |그리퍼 예측 − 정답|) / 13`이다. 기존 13성분 L1과 합하면 전환은 33배, 인접 슬롯은 17배다. 원래 패딩 처리와 위치·회전·KL 항은 그대로다. 훈련 207,784프레임 중 270회 전환은 약 0.13%다. 이 계수는 청크 가장자리를 고려하면 그리퍼 성분의 전체 가중치 합을 약 8% 높이는 실험값이다. 오버샘플링으로 위치·회전 표본까지 바꾸거나 별도 미래 분류기를 추가하지 않고 실제 명령 출력에 직접 기울기를 준다. 앞뒤 한 슬롯도 함께 강조해 너무 이른 전환과 지연을 모두 벌점화한다. 오동작 증가 가능성은 남아 있다.
- 입력은 과거 명령 이력과 관측만 사용한다. 미래 정보는 기존 ACT 학습용 posterior와 감독 목표에만 쓰인다. B는 배포 파라미터나 추가 입력이 없다. 오프라인 평가는 실제 기록의 과거 명령을 재생하므로 폐루프 성공을 보장하지 않는다. 배포 시 A는 체크포인트 키로 자동 식별한다. 기본 IL과 기존 v3는 두 기능 모두 비활성 상태를 유지한다.

## 고정 조건과 기록

[기존 스냅샷](../../tmp/act/act-series-20261224.ZfXtbx6W/snapshot/150/split.json)과 [기존 라벨](../../tmp/act/act-series-20261224.ZfXtbx6W/snapshot/150/labels/coverage.json)을 읽기 전용으로 재사용한다. 5구역별 27개 학습, 3개 검증이다. 검증 15개는 12, 24, 27, 31, 43, 58, 68, 75, 76, 102, 115, 119, 124, 141, 145로 총 23,352프레임이다. 학습 135개는 전체 길이를 쓰며 기존 전역 셔플과 마지막 미완성 배치 제외를 유지한다.

부모 체크포인트 없이 seed 0으로 ACT와 ResNet18을 처음부터 초기화한다. 각 시작 때 공통 학습 파라미터 및 데이터 통계 해시를 v3와 대조한다. 317·844 RGB, FK 검증 라벨과 손잡이 좌표·상대 위치의 상태 토큰 연결, 보조 계수 0.002·0.002·0.0001을 유지한다. Absolute TCP Pose, Rotation 6D, L1 + 10×KL, AdamW, 전체 학습률 1e−5, weight decay 1e−4, 양쪽 dropout 0.1, 청크 20, batch 128, 120 epoch × 1,623 = 194,760 업데이트다. mmap, 비동기 복사, 기존 백본 컴파일, 지표 지연 수집을 유지한다. 누적은 추론에서만 적용하고 WACO와 출력 보정은 쓰지 않는다.

[예약기](../../scripts/act/series_plan.py)의 `--gripper` 옵션으로만 이번 세 조합을 구성한다. [학습 코드 사본 및 해시](../../tmp/act/act-gripper-20261226.v6Tjxi51/code-sha256.json)와 [공통 설정](../../tmp/act/act-gripper-20261226.v6Tjxi51/config/config.yaml)을 고정했다. [학습](../../scripts/act/series_train.py)과 [검증](../../scripts/act/series_eval.py)은 [백그라운드 대기열](../../scripts/act/series_queue.py)에서 모델별로 순차 진행한다. 기존 v3의 학습 23,167초와 검증 263초 기준으로 세 모델 합계 약 20시간을 예상한다. 자원 경합과 실험별 부하에 따라 달라진다.

- [시작 스크립트](../../tmp/act/act-gripper-20261226.v6Tjxi51/start.sh)는 사용자 서비스 `act-gripper-20261226-v6tjxi51.service`에서 실행한다. 터미널 및 Codex 종료와 독립적이다. 재부팅 후 자동 재개는 설정하지 않았다. 기존 실행 경로에 중복 실행하지 않는다.
- 각 모델의 `run.json`, `split.json`, `initialization.json`, `checkpoints/training-runtime.json`에는 조건과 입력 검증을 남긴다. `started.json`은 10번째 업데이트, `step.json`, `progress.json`, `epoch-timing.jsonl`, `train.log`는 진행 상황이다. `checkpoints/train-metrics.csv`와 `checkpoints/guided-metrics.csv`는 기본 및 총손실, 보조 손실과 활성화된 전환 항을 기록한다.
- 10 epoch마다 `checkpoints/epoch-N`을 저장한다. 120 epoch 후 12개 모두 공통 검증 손실과 회전 오차를 `validation.json`, `validation.log`에 쓴다. 최저 공통 검증 손실의 1% 이내에서 평균 회전 오차가 가장 작은 후보를 고른다. 선정 기준에 보조 손실을 포함하지 않는다.
- [실행 차단](../../scripts/act/series_gate.py)은 시작 150개와 검증 시연에서 일반 청크와 누적 회전을 검사한다. 170° 이상은 179° 재발 의심으로 처리한다. 90° 이상 회전 오차, 시작 회전 또는 검증 첫 슬롯 p95가 15° 초과, 시작 위치 30 mm 초과, 시작 닫힘, SO(3) 오차 0.001 초과, 비유한 값도 차단한다. 이번 세 모델은 저장 시점 중 하나라도 안전 검사를 통과하지 못하면 모델 전체의 별칭을 만들지 않는다. 통과 시에만 선정 파일과 해시를 등록한다. `selection.json`, `series-gate.json`, `completion.json`, `exit-code`로 확인한다.
- 개별 실패는 `error.log`와 상태에 남기고 다음 모델로 넘어간다. 공통 데이터·코드·초기화 불일치, 저장 공간 부족 등 공유 오류가 확인되면 후속 작업도 차단한다.

## 확인 방법

```bash
cd /home/sirlab2/minseo/capstone_act
source scripts/act/workspace.sh
QUEUE="$ACT_WORK/act-gripper-20261226.v6Tjxi51"
cat "$QUEUE/status.json"
cat "$QUEUE/model1/step.json" "$QUEUE/model1/progress.json"
tail -n 8 "$QUEUE/queue.log"
```

v5는 `model2`, v6는 `model3`를 사용한다. 시작 전 모델에는 단계 기록이 아직 없다.

## 통과 후 실물 추론 명령

아래 공통 설정은 실행 함수를 정의한다. 실물에서 사용할 때만 표에서 하나를 골라 실행한다. 실험 구역은 실행 전에 입력한다. 일반은 기존 10개 행동 큐, 누적은 기존 계수 0.01이다.

```bash
cd /home/sirlab2/minseo/capstone_act
source scripts/act/workspace.sh
QUEUE="$ACT_WORK/act-gripper-20261226.v6Tjxi51"
run_gripper_act() {
    local n="$1" name="il-150datasets-v$1"
    case "$n" in 4|5|6) shift ;; *) return 2 ;; esac
    act_check_commit &&
    PYTHONPATH="$ACT_ROOT:$ACT_IL_REPO/deploy:$ACT_IL_REPO/train/nrmk_il/src" \
    .venv_deploy/bin/python -B -m scripts.act.infer_guided \
      "$QUEUE/model$((n-3))/$name" --vel-ratio 0.10 --duration 70 --experiment "$@"
}
```

| 모델 | 일반 | 누적 |
|---|---|---|
| v4 | `run_gripper_act 4` | `run_gripper_act 4 --temporal` |
| v5 | `run_gripper_act 5` | `run_gripper_act 5 --temporal` |
| v6 | `run_gripper_act 6` | `run_gripper_act 6 --temporal` |

## 사전 검증

[경과 시간·경계 기울기](../../tests/test_gripper_features.py), [명령 성공·실패와 추론](../../tests/test_gripper_deploy.py), 기존 가이드·큐·게이트와 배포 회귀 검사를 수행했다. 학습 환경은 18개 통과 및 배포 전용 1개 건너뜀, 장비 접근을 막은 배포 환경은 해당 검사를 포함해 34개 통과했다. 실제 시연의 전환 전후 표본 7개로 세 조합의 순전파와 역전파가 유한하고 A에서 시간 입력 기울기가 발생함을 확인했다. 검사 중 optimizer 업데이트는 하지 않았다. 두 가중치 형식 모두 임시 저장 후 strict 로드와 첫 관측 추론을 통과했다. 실행 전 코드·데이터·분할·라벨과 세 모델 모두 미승인 상태에서의 실행 차단을 확인했다. 실물 구동은 하지 않았다.
