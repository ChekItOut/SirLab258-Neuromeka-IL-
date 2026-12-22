# ACT 기능 및 실험 레지스트리

현재 운용 조합, 선택 기능, 미채택 실험과 후보를 이 문서에서 찾을 수 있다. 설치·조작 절차와 상세 측정은 연결된 기존 문서와 결과 파일에 둔다.

## 현재 사용하는 조합

| 단계 | 현재 선택과 실행 조건 |
|---|---|
| 수집 | 팀 native QP, SDK Joint Relative 30 Hz·0.8/1.0, Xbox 초기 병진 100 mm/s, RGB D435 두 대, Mark7. `./scripts/bin/act record --gui`로 실행한다. Home MoveJ는 40/10 시험 설정이다. |
| 데이터·학습 | Dataset `95842424b6c1`의 15 Episode·22,361프레임. Train 0–12·14, 검증 13. 공식 TCP Pose Action 전처리를 사용한다. 전체 작업 우선 운용 후보는 v4-a epoch 260이고, 접근 구간 비교 기준은 v3 epoch 250이다. 두 모델의 Chunk는 20이고 Baseline의 `n_action_steps`는 10이다. |
| 추론 | 전체 작업의 현장 비교 조합은 Temporal Ensembling 0.01과 공식 Task Absolute 30 Hz·0.10/0.5다. v4-a는 선반 왼쪽 구역 내 9회 중 6회 성공했으며 반복 움직임과 정체가 남아 있다. v5-b는 초기 후진이 줄고 운반 실패 2회가 보고됐다. Baseline 비교는 `act infer … --vel-ratio 0.10`을 사용한다. CLI 기본 속도 비율은 0.05다. |

[Recorder 운용](../project/act.md#기본-recorder--팀-qp-native) · [Dataset manifest](../../tmp/act/datasets/95842424b6c1/manifest.json) · [학습 실행·split](../../tmp/act/runs/v3-95842424b6c1-YOndjsjn/run.json) · [epoch 250](../../tmp/act/runs/v3-95842424b6c1-YOndjsjn/checkpoints/epoch-250/checkpoint.json) · [추론 실행 명령](../project/act.md#v3-temporal-ensembling-비교)

**2026-12-21 Recorder 유선 통신 비교 · 읽기 전용 검증 완료.** 기존 `enp11s0` 경로에서는 수집 중 gRPC 타임아웃과 Xbox 표본 만료가 관측됐다. Idle에서 `GetControlData`, `GetTeleOpState`, `GetServoData`를 30 Hz로 20초 조회했을 때 100 ms 초과 응답 58건, 타임아웃 1건, PC NIC 수신 오류 증가 62건, 로봇 연결 TCP 재전송 40건이 기록됐다. Realtek USB LAN 임시 공유 프로필과 Conty 표시 주소 `10.42.0.52`로 같은 조회를 40초 수행했을 때 3,594건의 최대 응답은 9.8 ms였고 타임아웃, 수신 오류 증가, TCP 재전송은 모두 0건이었다. 두 경로에서 관측한 로봇 쪽 MAC 주소가 달라 장애 부품은 미확정이다. USB 경로의 새 녹화는 미검증이며, 기존 팀 QP와 수집 Dataset은 `./scripts/bin/act record --gui --ip 10.42.0.52 --dataset d8972519492c`로 이어 사용할 수 있다. [RPC·정지 타임아웃 Trace](../../tmp/act/tracking-stall.zh300veq/trace.json) · [Xbox 표본 만료 Trace](../../tmp/act/tracking-stall.z0m0swa8/trace.json) · [수집 Dataset](../../tmp/act/datasets/d8972519492c/manifest.json)

## Baseline에 포함된 기능

| 기능과 상태 | 목적·결과·호환성 |
|---|---|
| **팀 QP 수집 · 채택** | 기존 Task Absolute의 자세별 정체 및 조작성 문제를 해결하기 위해 현장에서 사용하던 팀 QP와 Joint Relative를 이식했다. 접근 실측 약 100 mm/s, 시연 평균 약 49.8초로 기존 약 150초보다 짧아졌다. 마지막 ACK의 절대 관절 목표 FK를 TCP Action에 기록하므로 공식 Task Space 정책과 호환된다. 저장 중 텔레오프는 확정된 Episode와 제어를 분리한다. [제어 코드](../../scripts/act/team_joint.py) · [데이터 계약과 이식 출처](../project/act.md#팀-qp-원본과-act-데이터-계약) · [Git `45f7099`, `7bda984`, `f45a9a3`](../../scripts/act/task_absolute.py) |
| **공식 ACT 학습과 표준 샘플링 · 채택** | 공식 전처리·L1/KL 학습과 전역 프레임 셔플을 사용한다. `act preprocess`, `act train`으로 실행한다. 가중치만 이어받은 v2·v3에서는 AdamW를 새로 초기화했다. 현재 학습 실행기는 epoch 경계에서 optimizer 상태도 저장할 수 있다. [학습·재개](../project/act.md#act-학습-재개) · [학습 실행기](../../scripts/act/train.py) · [공식 로더](../../external/neuromeka-il/train/nrmk_il/src/nrmk_il/dataset/imitation_dataset.py) |
| **공식 Task Absolute Baseline · 채택 및 비교 기준** | `act infer`는 앞 10개 목표를 실행한 후 새 Chunk를 계산한다. RGB·Mark7과 공식 Action 디코더·정지 절차를 사용한다. 0.10/0.5의 5초 실물 시험에서 접근 구간 목표가 Chunk 경계에서 되밀려 연속 감속이 6회 관측됐다. 기존 비교와 복구에 사용한다. [Baseline 실행기](../../scripts/act/infer.py) · [실물 Trace](../../tmp/act/field-infer-B.uglnMKsG/action-tcp.json) · [Temporal 도입 전 복구 자료](../../tmp/act/baseline-before-temporal.bgqu01l3/manifest.json) |

## Baseline에 선택적으로 연결되는 기능

| 기능과 상태 | 목적·비교·결과 |
|---|---|
| **Temporal Ensembling · 실물 접근에서 채택** | 별도 실행기가 매 tick의 Chunk에서 같은 실행 시각 예측을 계수 0.01로 평균한 뒤 공식 디코더를 호출한다. 재학습 없이 기존 체크포인트와 호환된다. epoch 250·30 Hz·0.10/0.5의 공통 X=300–395 mm 구간에서 연속 감속 6→0회, 최대 목표 스텝 14.36→2.93 mm, 통과 1.80→1.19초, 실측 속도 중앙값 54.10→81.20 mm/s였다. 접근 중 덜컹거림은 사라졌고 실행 주기 29.94 Hz를 기록했다. 초기 실측 후진은 Baseline 3.69 mm, Temporal 8.12 mm였다. START 편향과 전체 작업 성공은 별도 검증 대상이다. [코드](../../scripts/act/infer_temporal.py) · [실행](../project/act.md#v3-temporal-ensembling-비교) · [실물 Trace](../../tmp/act/field-infer-B-temporal.3wf8F3Kk/action-tcp.json) |
| **SDK 0.10/0.5 · 비교 설정으로 사용** | Episode 14의 같은 34개 TCP 목표를 30 Hz에서 재생했을 때 0.05/0.5→0.10/0.5로 바꾸면 실측 속도 35.89→76.69 mm/s, 위치 추종 오차 42.08→20.94 mm, X=320 mm 통과 지연 592→199 ms였다. 고정 목표 재생은 두 설정 모두 반복 덜컹거림 없이 진행됐다. Baseline에서는 비율 상향 뒤에도 Chunk 불연속이 남아 Temporal과 함께 비교했다. TeleOp 필터 설정은 그대로 사용했다. [0.05 재생](../../tmp/act/task-follow-ep14.Af4EYU8X/action-tcp.json) · [0.10 재생](../../tmp/act/task-follow-ep14-B.gxQBKMaT/action-tcp.json) · [실행 옵션](../project/act.md#v3-temporal-ensembling-비교) |
| **출발 구간 샘플링 A/B · 오프라인 평가 완료** | 부모는 v3 epoch 250, Dataset은 `95842424b6c1`이다. `v4-a`는 공식 전역 셔플, `v4-b`는 각 Train Episode 앞 10개 시작 인덱스를 5회씩 사용하는 별도 모델이다. 각각 10 epoch·1,630 step을 완료했고 split·통계·시드·학습률·AdamW 초기화와 공식 손실을 공유했다. 기존 샘플러 검사에서 A 140회(0.67%), B 700회(3.36%)였다. Baseline과 Temporal에서 같은 체크포인트를 읽을 수 있다. [샘플러 코드](../../scripts/act/startup_training.py) · [기존 검사](../../tmp/act/startup-sampling-20261207/sampler-check.json) · [A/B 실행 기록](../../tmp/act/runs/startup-sampling.3iNqMUnf/pair.json) · [학습과 평가](../project/act.md#출발-구간-샘플링-ab) |

실행 `3iNqMUnf`는 2026-12-07 KST에 `v4-a` 20:37, `v4-b` 20:41에 성공 종료했다. 두 체크포인트 모두 누적 epoch 260·42,380 step이며 저장된 정규화 통계가 부모와 일치한다. 마지막 epoch 학습 L1은 각각 0.005923, 0.005912였다. [완료 기록](../../tmp/act/runs/startup-sampling.3iNqMUnf/completed.json)

같은 Temporal Ensembling 설정과 저장 관측으로 비교했다. 검증 Episode 13에서 v3 → v4-a → v4-b 순으로 첫 위치 오차는 **19.28 → 14.40 → 16.07 mm**, 초기 XYZ 편향은 **(−17.95, −7.00, −0.87) → (−13.31, −5.45, −0.64) → (−16.04, −1.03, +0.26) mm**였다. 편향은 예측에서 기록된 첫 ACK 목표를 뺀 값이다. 실측 출발 X 뒤쪽의 최대 목표 깊이와 지속은 **17.67 mm·7 tick → 13.03 mm·5 tick → 15.76 mm·6 tick**이었다. 첫 20 tick 위치 오차 중앙값은 **15.40 → 10.29 → 13.62 mm**, 회전 오차 중앙값은 **0.685 → 0.548 → 0.827°**였다. Train Episode 6·14에서도 v4-a의 첫 위치 오차와 뒤쪽 목표 지속이 세 모델 중 가장 작았다.

검증 Episode 1,474프레임에서 정답 닫힘·열림은 tick 363·1252였다. 예측은 v3 **368·1243**, v4-a **369·1244**, v4-b **368·1242**로 모두 추가·누락 전환 0회였다. **v4-a를 다음 실물 시험 후보로 선정하고 운영 채택은 보류한다.** 공식 샘플링 추가 학습으로 X 편향과 회전 오차가 줄었다. 5배 샘플링은 v4-a보다 Y·Z 편향을 줄였으나 X 후방 편향과 자세 오차가 커져 v4-b는 이번 실물 시험에서 미채택이다. 기존 v3는 현장 비교 기준으로 유지한다. [v3 평가](../../tmp/act/runs/startup-sampling.3iNqMUnf/v3-temporal-eval.json) · [v4-a 평가](../../tmp/act/runs/v4-a-95842424b6c1-3iNqMUnf/eval.json) · [v4-b 평가](../../tmp/act/runs/v4-b-95842424b6c1-3iNqMUnf/eval.json)

### 동일 관측에서의 초기 역방향 목표

epoch 250에서 Episode별 첫 20개의 저장 관측과 기록된 직전 그리퍼 명령을 고정했다. 세 방식에 같은 모델 출력을 사용했다. 아래 수치는 실측 시작 X보다 뒤인 목표가 처음 연속된 tick 수다.

| Episode | 최신 예측 첫 목표 | Temporal | Baseline 10개 소비 |
|---|---:|---:|---:|
| 6 (Train) | 7 | 8 | 7 |
| 13 (검증) | 5 | 7 | 7 |
| 14 (Train) | 6 | 7 | 7 |

첫 목표는 모든 방식에서 같았다. Temporal은 최신 예측 단독 대비 1–2 tick(33–67 ms) 더 뒤쪽을 유지했고, 뒤쪽 목표 오프셋의 시간 적분은 8–18% 늘었다. 10개 소비 Baseline과 비교한 연장은 0–1 tick이었다. 저장 관측 재생은 목표의 차이를 분리하며, 실제 로봇의 후진 거리까지 예측하지는 않는다. [결과 JSON](../../tmp/act/startup-sampling-20261207/epoch-250-startup.json) · [재생 코드](../../tools/diagnostics/act_startup.py)

### 출발 구간 TCP 위치 손실

**선택 실험. 오프라인 평가와 5초 실물 비교 완료, 운영 기본 채택 보류.** `v5-a`와 `v5-b`는 Dataset `95842424b6c1`의 기존 split에서 v4-a epoch 260의 가중치와 정규화 통계를 사용해 공식 셔플로 각각 10 epoch·1,630 step을 학습했다. `v5-a`는 공식 손실을 사용했고, `v5-b`는 같은 공식 손실에 출발 구간 정규화 TCP XYZ L1을 더했다. 시드 0, 배치 128, 학습률·백본 학습률 `1e-5`와 새 AdamW를 공유했다. 실행 `WHdFarDk`는 두 모델 모두 성공 종료해 독립 경로에 epoch 270·44,010 step을 저장했다. Baseline과 Temporal이 두 체크포인트를 읽을 수 있다. [실행 기록](../../tmp/act/runs/startup-loss.WHdFarDk/pair.json) · [완료 기록 및 학습 지표](../../tmp/act/runs/startup-loss.WHdFarDk/completed.json) · [공통 부모](../../tmp/act/runs/v4-a-95842424b6c1-3iNqMUnf/checkpoints/epoch-260/checkpoint.json) · [실행과 평가](../project/act.md#출발-구간-tcp-위치-손실-ab)

`t`를 Episode 내 관측 시작 인덱스, `j`를 Chunk 슬롯으로 둔다. 유효하고 `t+j<10`인 위치만 선택한다. 선택 목표가 `K`개이면 세 XYZ 성분 절대오차의 합을 `3K`로 나누며, `K=0`이면 추가 항은 0이다. **λ=0.02**는 v4-a의 저장 Train 관측으로 구성한 1회 CPU 확인에서 정했다. 15개 위치 목표의 정규화 L1은 0.03182였고, 가중 항 0.000636은 같은 배치 공식 손실 0.009341의 약 6.8%였다. 공식 셔플에서 출발 관측을 포함할 배치 비율은 약 58%이므로 학습 CSV에 적용 배치 비율과 가중 항을 기록한다. 이 수치는 한 소배치의 규모 측정이며 실제 학습 손실 비율은 실행 후 확인한다. 마스크 경계와 패딩 처리, XYZ 외 gradient 0, ACT Action 헤드의 gradient 전달, 빈 배치의 공식 손실 일치를 확인했다. [추가 손실](../../scripts/act/startup_loss.py) · [실험 연결](../../scripts/act/startup_training.py)

추가 손실은 공식 VAE posterior 학습 forward의 예측에 적용했다. 배포의 `z=0`과 Temporal Ensembling을 사용한 검증 Episode 13에서 v4-a → v5-a → v5-b 순으로 첫 위치 오차는 **14.40 → 15.01 → 8.93 mm**, 실측 출발 X 뒤쪽의 최대 목표 깊이와 지속은 **13.03 mm·5 tick → 13.53 mm·6 tick → 1.38 mm·2 tick**이었다. 첫 20 tick 위치·자세 오차 중앙값은 **10.29 mm·0.548° → 10.61 mm·0.543° → 5.47 mm·0.217°**였다. 공식 손실만 추가 학습한 v5-a는 시작 오차가 소폭 증가했다. Startup Loss를 적용한 v5-b는 검증 첫 X 편향을 **−13.80 → −1.65 mm**로 줄였고, Train Episode 6·14에서도 첫 위치 오차와 뒤쪽 목표 지속이 줄었다. 검증 첫 Y 편향은 **−5.88 → −8.75 mm**로 커졌다. [v4-a 평가](../../tmp/act/runs/startup-loss.WHdFarDk/v4-a.eval.json) · [v5-a 평가](../../tmp/act/runs/startup-loss.WHdFarDk/v5-a.eval.json) · [v5-b 평가](../../tmp/act/runs/startup-loss.WHdFarDk/v5-b.eval.json)

전체 검증 Episode의 v5-a → v5-b 위치·자세 오차 중앙값은 **7.15 mm·0.411° → 6.64 mm·0.385°**, P95는 **20.45 mm·1.218° → 21.14 mm·1.370°**였다. 그리퍼 추가·누락 전환은 두 모델 모두 0회였고, v5-b는 정답 대비 닫힘 +7 tick, 열림 −9 tick을 기록했다. 이 결과로 v5-b와 v4-a를 실물 비교에 선정했다. v5-a는 추가 학습 대조군으로 보존한다. 기존 v3의 시작·그리퍼 Temporal 결과는 재사용했다. v3 전체 위치·자세 수치는 기존 10개 소비 Baseline 기록으로 별도 해석한다. [기존 v3 Temporal 평가](../../tmp/act/runs/startup-sampling.3iNqMUnf/v3-temporal-eval.json) · [기존 v3 Baseline 평가](../../tmp/act/runs/v3-95842424b6c1-YOndjsjn/comparison-RPMRelEA/epoch-250.json)

#### 5초 실물 비교

세 모델 모두 Temporal 0.01·Chunk 20·30 Hz·SDK 0.10/0.5를 사용했다. 각각 ACK된 정책 목표 145개를 비교했고 `soft_stop` 행은 제외했다. 이전 v4-a Trace 두 건은 정책 행이 비어 있어 비교에서 제외했다. 좌표는 로봇 베이스 기준이고 시간 원점은 첫 SDK 송신이다. 초기 최저점은 첫 1초에서 구했으며, 접근 통과 시간은 실측 X=300·395 mm 교차 시각을 선형보간했다. 추종 간격은 같은 주기의 관측 TCP와 송신 목표 TCP를 비교한 값이다. [v3 Trace](../../tmp/act/field-infer-B-temporal.3wf8F3Kk/action-tcp.json) · [v4-a Trace](../../tmp/act/field-infer-v4-a-temporal.iuZoehVU/action-tcp.json) · [v5-b Trace](../../tmp/act/field-infer-v5-b-temporal.xkK1YZxM/action-tcp.json)

| 지표 | v3 | v4-a | v5-b |
|---|---:|---:|---:|
| 첫 목표 XYZ − 실측 시작 XYZ (mm) | −16.43 / −9.53 / −0.79 | −10.44 / −7.19 / −0.52 | +0.24 / −9.35 / −0.56 |
| 0.50초 실측 XYZ 변위 (mm) | −1.97 / −10.64 / −1.20 | +6.54 / −7.25 / −0.67 | +25.25 / −8.60 / +0.02 |
| 실측 X 후진 깊이 · 최저점 시각 | 8.12 mm · 0.30 s | 4.68 mm · 0.24 s | <0.001 mm |
| 초기 실측 −Y 최대 변위 · 최저점 시각 | 10.76 mm · 0.47 s | 7.85 mm · 0.40 s | 9.90 mm · 0.87 s |
| 접근 통과 시간 · 실측 3D 속도 중앙값 | 1.19 s · 81.20 mm/s | 1.17 s · 81.52 mm/s | 1.18 s · 79.60 mm/s |
| 접근 최대 연속 목표 변화 · 속도 20 mm/s 이상 연속 하락 | 2.93 mm · 0회 | 3.22 mm · 0회 | 3.08 mm · 0회 |
| 접근 목표–실측 3D 간격 중앙값 / P95 (mm) | 6.37 / 13.45 | 10.84 / 15.11 | 18.06 / 18.89 |

**v5-b는 시작 후진 완화 후보로 유지하고 운영 기본 채택은 보류한다.** v4-a 대비 음의 X 첫 목표가 사라지고 실측 후진도 4.68 mm에서 0.001 mm 미만으로 줄어, 오프라인에서 관찰한 X 편향 개선 방향이 실물에서도 나타났다. 오프라인에서 커졌던 음의 Y 목표가 실물에서도 나타났고, 측면 최저점은 v4-a보다 2.06 mm 깊고 0.47초 늦었다. 공통 접근 구간의 속도와 목표 연속성은 비슷했으나 v5-b의 목표–실측 간격은 더 컸다. 세 경로는 같은 X 구간에서도 측면 위치가 달랐다. v5-a 실물 대조군은 없으며 전체 작업 결과는 아래에 별도로 기록한다.

#### 전체 작업 실물 비교

현장 보고 기준으로 **v4-a는 선반 왼쪽 구역 내 전체 6/9회(66.7%) 성공**했다. 바구니 위치별로 왼쪽 2/3, 가운데 3/3, 오른쪽 1/3이다. 일부 실행에서 관절 자세가 꼬여 보이는 구간의 반복 움직임 또는 정체가 보고됐다. **v4-a는 우선 운용 후보이며 전체 작업 안정성은 미확보**다. v5-b는 초기 후진이 거의 사라졌으나 운반 실패가 2회 보고됐다. v5-b의 전체 시도 수와 위치별 성적은 보고되지 않았다.

저장된 전체 작업 Trace는 v4-a 9개(정책 기록 8개, 정책 행 0개인 기록 1개), v5-b 2개다. 성공 여부와 바구니 위치, 중단 사유를 개별 Trace와 연결할 기록은 없다. v4-a 네 Trace에서 시연의 배치 위치 부근까지 진행해 그리퍼 열림 명령이 기록됐다. 정책 기록이 있는 나머지에는 선반 이탈 전 반복, 회전 중 목표 정체·되돌림, ACK 이후 실측 정체가 각각 있었다. v5-b 두 Trace는 선반 이탈 후 파지 자세 기준 회전량이 최대 11–12°에 그쳤고, 목표와 실측이 작은 회전을 반복하면서 배치 방향으로 진행하지 않았다. 이 구간의 위치·자세 추종 오차 P95는 0.5–0.6 mm 및 약 0.2°였다. [경로·회전 비교](../../tmp/act/full-task-trace-comparison.G6zfEaOR/full-task-traces.pdf) · [배치 위치 도달 예](../../tmp/act/field-infer-v4-a-full.dxLYIe7H/action-tcp.json) · [실측 정체 예](../../tmp/act/field-infer-v4-a-full.8Z6dGHbb/action-tcp.json) · [v5-b Trace 1](../../tmp/act/field-infer-v5-b-full.7vLzNcQT/action-tcp.json) · [v5-b Trace 2](../../tmp/act/field-infer-v5-b-full.4QuvUqFU/action-tcp.json)

두 체크포인트는 동일한 Train 14개를 사용했다. 파지 명령 시 실측 TCP의 베이스 Y는 321.8–397.9 mm에 분포했으나 시연에 왼쪽·가운데·오른쪽 위치 라벨은 없다. 전체 작업 Trace에는 실측 관절과 제조사 내부 목표·제한 상태가 없으며, 두 모델 모두 같은 Temporal 설정으로 실행했다. 관절 특이점·IK 분기·한계 접근 및 앙상블의 독립 영향은 미확인이다. [Dataset manifest](../../tmp/act/datasets/95842424b6c1/manifest.json) · [기존 Task Absolute 관절 기록](../project/teleop-path-comparison.md)

**선택형 전체 작업 관절 Trace · 구현, 실물 미검증.** `--basket-position`은 기존 관측의 `q`·`qdot`과 모드 확인 결과를 TCP·Action 행에 붙이고 DISARM 확인 후 작업자 결과와 중단 사유를 받는다. Temporal에서는 최신 슬롯 0과 실제 송신 목표를 같은 tick으로 비교할 수 있다. `--trace-controller-state`는 별도로 SDK의 내부 `qdes`와 보호 상태를 저빈도로 읽는다. 성공·실패 기록을 시연의 J5 0° 통과, 동일 GA12 MDH의 Jacobian 최소 특이값, 관절 한계 여유와 비교한다. **v4-a 우선 후보와 Startup Loss 채택 보류를 유지한다.** [실행·비교 절차](../project/act.md#v4-a-전체-작업-관절-trace) · [Trace](../../scripts/act/infer.py) · [SDK 옵션](../../scripts/act/infer_field_trace.py) · [Temporal 최신 예측](../../scripts/act/infer_temporal.py)

**Grasp 이후 행동 분기 · 기존 실물 Trace 및 오프라인 분석 완료.** v4-a epoch 260 실물 8회와 Dataset `95842424b6c1` 시연 15개, 저장 관측 Episode 13·14를 비교했다. 같은 관측과 이전 그리퍼 명령으로 반복한 CPU raw Chunk는 일치했다. 고정 관측에서 Temporal과 Baseline은 최신 슬롯 대비 닫힘 시점을 바꿨다. 가까운 실물 실행 쌍은 닫힘 약 +2.4–3.7초 인양 구간에서 목표·실측이 벌어졌고, 이후 목표 정체와 ACK 후 실측 정체가 각각 관측됐다. 기존 실물 기록에는 raw 예측, 실제 파지 및 제어기 내부 상태가 없어 최초 원인은 미확인이다. **단일 ACT 유지, 관절 Trace와 물체 상태 검증 우선, 단계·모델 분리 보류.** Baseline·Temporal 호환성과 체크포인트는 기존과 같다. [상세 분석·다음 실행](../project/act.md#v4-a-grasp-이후-행동-분기-분석) · [기록된 제어 추종 정체](../../tmp/act/field-infer-v4-a-full.8Z6dGHbb/action-tcp.json) · [Dataset](../../tmp/act/datasets/95842424b6c1/manifest.json) · [체크포인트](../../tmp/act/runs/v4-a-95842424b6c1-3iNqMUnf/checkpoints/epoch-260/checkpoint.json)

## 구현했으나 현재 조합에 채택하지 않은 실험

### left-15datasets

**학습과 오프라인 호환성 검사 완료, 5초 실물 실행에서 출발 왕복 보고.** 선반 왼쪽 구역의 바구니 세 위치에 대응하는 단일 ACT 정책에 `IL-version1` (`d8972519492c`)의 직접 수집 시연 15개·23,690프레임을 사용했다. 카메라 첫 프레임과 파지 시 실측 TCP를 사용해 왼쪽 5–9, 가운데 0–4, 오른쪽 10–14로 확인했다. 위치별 실측 Y 중앙에 해당하는 6·1·12번을 검증에 보류하고 각 위치에서 나머지 4개씩으로 최적화와 정규화 통계를 계산했다. 부모 ACT 체크포인트 없이 ImageNet ResNet18에서 시작했고 공식 전처리·전역 셔플·L1/KL 손실, AdamW, 시드 0, 배치 128, 학습률과 백본 학습률 `1e-5`, Chunk 20·소비 10을 사용했다. [Dataset 스냅샷](../../tmp/act/runs/left-15datasets-d8972519492c-lBMp7A8v/dataset-manifest.json) · [실행 설정](../../tmp/act/runs/left-15datasets-d8972519492c-lBMp7A8v/run.json) · [실행 명령](../../tmp/act/runs/left-15datasets-d8972519492c-lBMp7A8v/run.sh) · [split](../../tmp/act/runs/left-15datasets-d8972519492c-lBMp7A8v/splits.tsv)

100 epoch·14,700스텝을 완료했고, 학습 손실은 첫 epoch 6.83044에서 마지막 epoch 0.01449로 감소했다. 25·50·75·100 epoch의 가중치와 재개 상태를 저장했다. 최종 체크포인트는 세 검증 시연의 처음 11스텝에서 공식 TCP Action 청크 생성, 정책 리셋, 두 RGB 입력의 전처리 일치를 통과했다. 전체 시연 성능과 실물 작업 성공률은 미검증이며 운영 채택은 보류한다. [완료 기록](../../tmp/act/runs/left-15datasets-d8972519492c-lBMp7A8v/completed.json) · [최종 체크포인트](../../tmp/act/runs/left-15datasets-d8972519492c-lBMp7A8v/left-15datasets/checkpoint.json) · [학습 지표](../../tmp/act/runs/left-15datasets-d8972519492c-lBMp7A8v/train/weights/capstone_act_rgb/2026-12-21-15-11-38/train-metrics.csv) · [검증 로그](../../tmp/act/runs/left-15datasets-d8972519492c-lBMp7A8v/offline/)

**출발 왕복 현장 보고 및 오프라인 비교 완료.** 새 모델은 Baseline 10개 소비·SDK 0.05/0.5의 5초 실행에서 제자리 왕복이 보고됐다. v4-a의 기존 실물 전진 기록은 Temporal 0.01·SDK 0.10/0.5다. 동일한 신규 검증 Home 세 관측의 첫 X 목표는 정답이 Home 대비 +0.2–0.8 mm, 새 정책이 −32.6~−25.3 mm, v4-a가 −11.3~−7.7 mm였다. Home 관측을 고정하면 새 Baseline 목표가 10틱마다 X로 22–24 mm 뒤로 되돌아갔다. 새 Temporal의 고정 관측 정상상태 X는 중앙값 −5.0 mm였고 v4-a Temporal은 +23.0 mm였다. 사용자 실행의 SDK 송신·실측 TCP Trace가 없어 실제 왕복의 기여도는 미확정이다. [오프라인 반복 비교](../../tmp/act/runs/left-15datasets-d8972519492c-lBMp7A8v/startup-comparison-3XdsKrRq/metrics.json) · [원인 비교 그래프](../../tmp/act/runs/left-15datasets-d8972519492c-lBMp7A8v/startup-comparison-3XdsKrRq/startup-x.png) · [v4-a 실물 Trace](../../tmp/act/field-infer-v4-a-temporal.iuZoehVU/action-tcp.json)

Home 관절값·관절 속도 0·개방 그리퍼와 새 `cam1`을 고정하고 `cam2`만 교차하면 새 `cam2`가 새 모델의 첫 X를 기존 `cam2` 대비 16–22 mm 더 뒤로 이동시켰다. 모델 구조는 동일하다. 기존 Dataset에서 학습한 v1 epoch 100·16,300스텝은 기존 관측 세 개의 첫 X 후방 편향 중앙값이 24.6 mm였고, 같은 Dataset에서 이어 학습한 v4-a epoch 260·42,380스텝은 11.7 mm였다. 신규 25·50·75·100 epoch의 신규 관측 중앙값은 각각 27.0·37.0·36.3·31.7 mm로 비단조였다. 누적 스텝과 영상 조건의 영향이 관측됐으며, 영상의 세부 원인과 새 모델의 실물 비교는 보류한다. [카메라 교차 비교](../../tmp/act/runs/left-15datasets-d8972519492c-lBMp7A8v/startup-comparison-3XdsKrRq/vision.json) · [v4-a 학습 계보](../../tmp/act/runs/v4-a-95842424b6c1-3iNqMUnf/checkpoints/epoch-260/checkpoint.json)

### left-30datasets · IL-version1

선반 왼쪽 구역에서 새로 수집한 `IL-version1`(`d8972519492c`)으로 Neuromeka IL ACT를 학습한다. Home에서 시작한 30회·48,161프레임을 모두 Train에 사용한다. 30회 모두 열린 상태에서 시작해 한 번 닫고 한 번 열었다. 명목 30 Hz, 두 RGB, 관절 자세·속도와 직전 그리퍼 명령을 관측하고, 절대 TCP 위치·회전과 이진 그리퍼 목표를 출력한다. 공식 전처리와 동일한 수치 변환을 적용했고 RGB는 기존 로더의 OpenCV 리사이즈를 미리 적용해 224×224로 저장한다. [원본 목록](../../tmp/act/runs/left-30datasets-d8972519492c-aeXmmACI/source_manifest.json) · [학습 설정](../../tmp/act/runs/left-30datasets-d8972519492c-aeXmmACI/run.json)

부모 정책 가중치 없이 ImageNet ResNet18, 공식 전역 셔플 및 ACT L1·KL 손실을 사용한다. 시드 0, 배치 128, 청크 20, 소비 10, 학습률과 백본 학습률 각 `1e-5`, 새 AdamW로 120에폭·45,120스텝을 계획했다. Baseline과 Temporal Ensembling의 기존 TCP 입출력 계약을 사용한다. 120에폭·45,120스텝을 완료했다. 마지막 에폭 평균 손실은 0.00679917이다. 최종 체크포인트를 재로딩해 Train Episode 0에서 공식 추론을 확인했다. 가운데 위치 실물 Trace 10개 중 6개에 Temporal 0.01·SDK 0.10/0.5의 정책 행과 관절 관측이 있다. 그중 2개는 작업자 성공, 2개는 unknown, 2개는 결과 공란이다. [성공 기록 1](../../tmp/act/field-infer-left-30datasets.Y1bHshTG/action-tcp.json) · [성공 기록 2](../../tmp/act/field-infer-left-30datasets.po4Jh5s6/action-tcp.json) [실행 명령](../../tmp/act/runs/left-30datasets-d8972519492c-aeXmmACI/start.sh) · [학습 진행](../../tmp/act/runs/left-30datasets-d8972519492c-aeXmmACI/progress.json) · [종료 검증 로그](../../tmp/act/runs/left-30datasets-d8972519492c-aeXmmACI/completion.log)

### left-60datasets · IL-version1 60회

`IL-version1`(`d8972519492c`)에서 저장 완료된 원본 에피소드 0–59를 고정해 Neuromeka IL ACT의 새 학습에 사용한다. 총 60회·91,079프레임이며, 모두 Home에서 열린 그리퍼로 시작해 닫힘과 열림을 한 번씩 기록했다. 전편을 Train에 포함한다. 수집기는 별도 세션에서 계속 사용할 수 있도록 등록이 끝난 파일을 읽고, 전처리 전후에 목록과 파일을 대조한다. [원본 목록](../../tmp/act/runs/left-60datasets-d8972519492c-kTX4lgt9/source_manifest.json) · [검증 로그](../../tmp/act/runs/left-60datasets-d8972519492c-kTX4lgt9/dataset-validation.log)

부모 정책 가중치 없이 `left-30datasets`와 같은 ImageNet ResNet18·공식 ACT를 사용한다. 두 RGB·관절 자세와 속도·직전 그리퍼 명령을 입력하고 절대 TCP 목표와 이진 그리퍼를 예측한다. 배치 128, 시드 0, 학습률과 백본 학습률 각 `1e-5`, AdamW, 전역 셔플, 청크 20·소비 10으로 120에폭·85,320스텝을 계획했다. 기존 Baseline 및 Temporal Ensembling의 입출력 계약을 사용한다. 학습 종료 후 최종 체크포인트의 오프라인 재로딩과 추론을 확인한다. 보류 시연과 실물 평가는 미실시다. [학습 설정](../../tmp/act/runs/left-60datasets-d8972519492c-kTX4lgt9/run.json) · [실행 명령](../../tmp/act/runs/left-60datasets-d8972519492c-kTX4lgt9/start.sh) · [종료 검증 로그](../../tmp/act/runs/left-60datasets-d8972519492c-kTX4lgt9/completion.log)

### v6 movedesk_variation 시연 이식

**10에폭 완료, 실물 Trace 확인.** Dataset `3e7eeb786713`은 sirlab258의 성공 시연 167회·502,702프레임을 영수증 해시로 고정한 스냅샷에서 파생했다. 같은 스냅샷을 쓴 LeRobot ACT와 학습 134회·검증 33회를 공유한다. 기존 30 Hz Baseline의 접근 실측 약 100 mm/s에 맞추기 위해 파지 전 자유공간 접근을 약 3.3배 시간 압축했다. 파지 3초 전 또는 남은 경로가 80 mm에 들어서는 시점 중 이른 시점부터 원래 속도를 유지했다. 양쪽 RGB와 관절을 동일 시간축에 맞췄고, 실측·목표 관절은 저장된 Indy7 MDH로 각각 TCP 관측·절대 TCP 목표로 변환했다. 그리퍼 명령은 열림 1·닫힘 0으로 변환하고 관절 속도는 새 시간축에서 계산했다. 기존 공식 로더가 HDF5의 두 RGB와 관절·Action을 읽는 것을 확인했다. [변환 요약](../../tmp/act/runs/v6-3e7eeb786713-20261208T102644Z/conversion_summary.json) · [TCP·이벤트 검증](../../tmp/act/runs/v6-3e7eeb786713-20261208T102644Z/numeric_audit.json)

변환 결과는 651,828프레임이고, 시연별 접근 구간 TCP 목표 속도 중앙값의 전체 중앙값은 100.01 mm/s다. 양쪽 RGB 프레임의 명목 시간 오차는 최대 25 ms이고, 모든 그리퍼 전환은 순서대로 30 Hz 한 틱 이내에 옮겼다. 부모 정책 가중치 없이 기존 ImageNet 초기화 ResNet18과 공식 ACT L1·KL 손실을 사용한다. 시드 0, 배치 64, 청크 20, 소비 길이 10, 학습률과 백본 학습률 각 `1e-5`, AdamW 10 epoch로 설정했다. 10에폭·81,280스텝을 완료했으며 에폭마다 학습 재개 상태를 저장했다. 기존 Baseline 및 Temporal과 입출력 계약을 공유한다. epoch 10으로 Temporal 0.01·SDK 0.05/0.5의 추론을 실행했다. 5초 Trace 중 6개와 전체 작업 Trace 5개에 정책 행이 있다. 전체 작업 2개에 닫힘 전환이 있고 이후 개방 명령은 없다. 운영자 결과 라벨이 없어 실물 성능과 보류 시연 성능은 미확정이다. [학습 완료](../../tmp/act/runs/v6-3e7eeb786713-20261208T102644Z/train/weights/capstone_act_rgb/v6/epoch-10/checkpoint.json) · [전체 작업 Trace 예](../../tmp/act/field-infer-v6-full.J9hoMjhH/action-tcp.json) [실행 설정](../../tmp/act/runs/v6-3e7eeb786713-20261208T102644Z/run.json) · [변환 코드](../../tmp/act/runs/v6-3e7eeb786713-20261208T102644Z/convert_movedesk.py) · [학습 명령](../../tmp/act/runs/v6-3e7eeb786713-20261208T102644Z/start.sh) · [시작 확인](../../tmp/act/runs/v6-3e7eeb786713-20261208T102644Z/startup.json)

### 채택하지 않은 추론 및 수집 방식

| 기능과 상태 | 목적·조건·결과 및 제외 이유 |
|---|---|
| **`n_action_steps=5` · 미채택** | Chunk를 더 빨리 갱신해 어긋남을 줄이려 했으나 실물에서 앞뒤 진동으로 접근하지 못했다. 5·10·20 오프라인 비교는 보존한다. Temporal은 별도 1-tick 소비 경로를 사용한다. [오프라인 비교](../../tmp/act/horizon-v3-250.AgxSM7wl/metrics.json) · [5개 소비 실물 Trace](../../tmp/act/field-infer-n5.bKrhrQtJ/action-tcp.json) |
| **epoch 275·300 · 미채택** | 모델 구조와 데이터를 유지하고 가중치만 이어서 학습했다. Train 첫 위치 오차 중앙값은 epoch 100·200·250·275·300에서 30.88·19.99·19.30·17.23·15.39 mm였다. 275·300의 검증 시연에서 각각 불필요한 닫힘·열림 2회씩이 관측돼 250을 선택했다. [체크포인트별 비교](../../tmp/act/runs/v3-95842424b6c1-YOndjsjn/comparison-RPMRelEA/milestones.csv) |
| **Task Absolute 텔레오프, 실측 기준 병진 · 수집 운영 미채택** | ACK 누적과 measured TCP 기준을 비교했다. 실측 기준에서 정체 종료는 완화됐으나 필요한 방향의 접근 제한이 남았다. 제조사 Task Absolute 자체는 공식 추론 경로에서 사용한다. [병진 시험과 명령](../project/act.md#실측-tcp-기준-병진-비교-시험) · [정체 분석](../project/teleop-path-comparison.md) |
| **J4 IK 사전 검사·감속, 작업 시작 분기, PC IK 및 자체 QP · 수집 운영 미채택** | J4 반복 정체의 제한 방향을 다뤘다. 사전 검사·감속은 연산과 조작 제약이 늘었고, 별도 시작 관절 자세는 현장 준비가 필요했다. PC IK와 자체 QP는 일부 경로 개선을 오프라인에서 보였으나 현장 이동성 또는 비요청 방향 변위가 문제였다. 작업 시작 자세 기능은 현재 키맵에서 제외됐다. 기존 시험 코드·프로필과 Git 이력을 보존했다. [J4 사전 검사](../project/teleop-online-avoidance.md#보존된-j4-실험) · [작업 시작 자세](../project/act.md#현장-수집-시험--파지-방향을-유지하는-작업-시작-자세) · [Joint Absolute IK](../project/act.md#전체-자세-ik-관절-제어-시험과-데이터-수집) · [QP 비교](../project/act.md#오프라인-이동-비교) |

## 미구현 또는 미검증 후보

| 후보 | 상태와 판단 기준 |
|---|---|
| v5-b 운영 채택 | 초기 후진 감소를 실물에서 확인했다. 전체 작업에서 운반 실패 2회가 보고돼 기본 채택을 보류한다. |
| 전체 Pick & Place 반복 안정성 | v4-a의 작업 완료와 위치별 성공 편차가 보고됐다. 실행별 위치·성공 여부·중단 사유, 정체 시 실측 관절과 제어기 상태를 연결해 차이를 확인해야 한다. |
| 첫 목표 제거·역방향 차단·Home 고정·`z=0` 경로 직접 학습 | 미구현·보류. 출발 위치 손실 실험은 공식 posterior forward를 사용한다. |
