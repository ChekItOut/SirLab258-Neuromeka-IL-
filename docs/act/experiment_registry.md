# ACT 기능 및 실험 레지스트리

현재 운용 조합, 선택 기능, 미채택 실험과 후보를 이 문서에서 찾을 수 있다. 설치·조작 절차와 상세 측정은 연결된 기존 문서와 결과 파일에 둔다.

[Indy7 ACT 개발 연혁 · 최초 15개 시연부터 150개 V9까지](Indy7_ACT_IL_Development_History.md)에서 모델별 학습 데이터와 변경 이유, 실물 결과, 위치별 성적, 선택한 체크포인트를 시간순으로 비교할 수 있다.

## 2026-12-30 · Recorder의 틱당 병진 입력 표시와 시작 속도

[기본 수집](../project/act.md#기본-recorder--팀-qp-native)에서 100 mm/s로 덮어쓰던 초기 설정을 제거했다. [Xbox 입력](../../scripts/act/xbox.py)은 [팀 QP 설정](../../scripts/act/team_qp/indy7.yaml)을 따라 1.00 mm/tick으로 시작한다. View+LB/RB를 누를 때마다 0.25 mm/tick씩 조절한다. [GUI](../../scripts/act/recorder_gui.py)는 mm/tick, mm/s, rad/s를 함께 표시한다. 30 Hz에서 시작값은 30 mm/s와 0.06 rad/s, 기존 병진 상한은 5.00 mm/tick (150 mm/s)이다. 재실행한 Recorder부터 적용된다. Home, SDK 비율, 녹화 주기와 기존 시연·모델은 유지했다.

요청한 IL 수집 속도 확인을 위해 [IL-version1 원본 150개](../../tmp/act/act-series-20261224.ZfXtbx6W/snapshot/raw/)의 첫 실측 X 300~395 mm 접근 구간을 비교했다. 연속 TCP XYZ 거리와 시각 차이를 이용해 시연별 중앙값을 구하고 다시 중앙값을 취했다. 목표 약 3.34 mm/tick (99.92 mm/s), 실측 약 3.32 mm/tick (99.46 mm/s)이었다. 과거 초기 설정 100/30 mm/tick은 현재 0.25 간격에서 정확히 선택할 수 없다. Xbox·팀 QP·모의 제어 경계 검사 154개를 통과했고, Tk에서 20단계의 표시 폭을 확인했다. 실물 구동은 하지 않았다.

## 2026-12-30 · V9 구역별 성공 집계 정정

사용자가 지정한 L4·L5·L6·LC4의 5/5를 [집계 정정 내역](../../experiments/score_adjustments.json)에 저장했다. [보고서](../../EXPERIMENT_RECORD.md)는 정정 당시 V9 원본 74/75와 구분해 성공률 계산에 76/77을 반영한다. N 8건과 원본 Trace를 유지했다. [보고서 생성기](../../scripts/act/experiment_report.py)는 지정한 원본 성공 시도 묶음에만 정정을 적용하며 이후 평가를 별도로 더한다. 보고서·저장소 검사 29개 통과, 반복 생성 결과와 원본 기록 해시 일치.

## 2026-12-30 · il-150datasets-v9 · 학습 완료 및 체크포인트 선정

**120에폭 완료, 110에폭 선정, 실물 성능 미검증.** [선정 및 복구 내역](v9-20261229.md) · [검증 결과](../../tmp/act/act-v9-20261229.R1tGqGI6/model1/selection.json) · [등록된 별칭](../../tmp/act/act-v9-20261229.R1tGqGI6/model1/il-150datasets-v9/). 첫 검증에서 작업 단계 지표가 V9 지표를 덮어썼다. [결과 병합](../../scripts/act/series_eval.py)을 수정하고 [회귀 검사](../../tests/test_act_series_eval.py)를 추가했다. 기존 가중치로 12개 체크포인트와 선정 모델의 경로 입력 제한 2조건을 다시 검사해 모두 통과했다. 누적 추론 로딩과 저장 시연 2프레임만 확인했다. 추가 학습이나 로봇 구동은 없었다.

## 2026-12-29 · il-150datasets-v9 · 파지 목표와 접근·정지 학습

**독립 서비스에서 10스텝 진입 확인, 성능·실물 미검증.** [설계와 검사 결과](v9-20261229.md) · [실행 설정과 분할](../../tmp/act/act-v9-20261229.R1tGqGI6/model1/run.json) · [시작 기록](../../tmp/act/act-v9-20261229.R1tGqGI6/model1/started.json) · [상태·선정 결과](../../tmp/act/act-v9-20261229.R1tGqGI6/model1/status.json). 데이터 d8972519492c, 실행 1f1jx511, 부모 체크포인트 없음. V8-a와 같은 135/15개 시연, 시드 0, 120에폭, 최적화와 안전 검사를 유지한다. [파지 목표 예측](../../scripts/act/grasp_refinement.py)을 ACT 상태 입력에 연결하고 시연의 감속과 [닫기 전후 정지 구간](../../scripts/act/grasp_labels.py)을 함께 학습한다. V8-b 잔차와 병용하지 않는다. 추가 손실의 영향은 결합 조건에서 평가하며 물리적 접촉 여부는 별도 확인이 필요하다. [실행 스크립트](../../scripts/act/run_v9.sh)로 한 모델만 시작했다. 기본 IL과 기존 모델의 사용 방식은 유지했다.

## 2026-12-29 · V8-a 최종 접근과 닫기 동작 진단

[실물 평가·시연 비교와 검증 시연 재생](approach-v8a-20261229.md) · [이동 그래프](approach-v8a-20261229.png). M8 epoch 120은 75/82 성공했지만 닫기 명령 뒤 12틱의 수평 순변위가 5 mm를 넘은 성공 사례가 52/75였다. 같은 기준에서 시연은 0/150, R4~6 실물은 15/15였다. 누적 전·후 목표도 함께 변했다. 파지 전 정렬과 감속, 닫기 전후 정지 재현을 다음 실험의 우선 과제로 제안한다. 실제 선반 접촉은 로그만으로 확정할 수 없다. 학습과 실물 구동을 추가로 하지 않았고 기존 모델과 판정은 유지했다.

## 2026-12-29 · RC4 접근 편차 진단

[V7·V8-a 현장 근거와 오프라인 재생](rc4-20261229.md) · [접근 궤적](rc4-20261229.png). V7 084는 누적 전부터 가로 감속이 늦어 과거 R4 경로와 겹쳤다. 같은 RC4 시연 영상에서 084의 현재 관절 속도를 082의 값으로 바꾸면 두 모델의 첫 목표가 오른쪽으로 나가는 거리가 줄었다. 844의 바구니 영역을 교체하면 두 모델 모두 장기 이동 방향과 거리에 민감하게 반응했다. 현장 RGB와 최근 제외된 V8-a 궤적이 없어 최초 오판은 미확정이다. 084는 S로 입력됐으나 닫기 명령이 없었다. 기존 판정·모델·제어 코드는 유지했으며 재학습과 실물 구동은 하지 않았다.

## 2026-12-29 · 일반·누적 추론의 체크포인트 로딩 수정

[L4 첫 시도](../../experiments/trials/e5a6dd7c3a0246b3a44dbe0937bf71e3.json)와 [두 번째 시도](../../experiments/trials/055ccf57f5684fe89b1c7e0f5da316d4.json)는 기본 ACT에 V8의 추가 모듈이 없어 가중치 로딩 중 종료됐다. 장비 연결 전 오류이며 성공률 집계에 들어가지 않는다. [기본 명령](experiment-record.md#기본-실물-추론-명령어)은 유지한다. [일반](../../scripts/act/infer.py)과 [누적](../../scripts/act/infer_temporal.py) 명령이 승인 검사 후 [기존 전용 로더](../../scripts/act/infer_guided.py)로 키를 먼저 확인한다. 기본 IL은 기존 정책을, 손잡이 보조 학습 모델은 해당 가중치의 모듈을 구성해 엄격하게 로드한다. 전용 명령의 기본 IL 거부, 기존 승인 조건과 제어 방식은 유지한다. 모델 ID와 가중치는 그대로이며 코드 해시 변경으로 추론 설정 ID는 달라질 수 있다.

**오프라인 통과, 실물 미구동.** V8-a epoch 120, V8-b epoch 70, 기본 V2 epoch 120을 두 명령의 `--experiment` 경로에서 각각 로드했다. L4 입력과 저장된 시연 17의 두 관측으로 장비 연결 및 평가 저장 전에 검사했다. 여섯 경우 모두 출력이 유한했고 모델별 일반·누적 첫 출력이 일치했다. [명령 진입점 회귀 검사](../../tests/test_reference_deploy.py)와 [미승인 차단 검사](../../tests/test_series_gate.py) 등 80개 통과. 실제 작업 성공 여부는 미검증이다.

## 2026-12-29 · il-150datasets-v8-b 시연 기준 잔차 ACT

**독립 학습 10스텝 정상 진입 확인 · 최종 성능 및 실물 미검증.** [설계·구현·검사 및 사용법](v8b-20261229.md) · [실행 설정과 데이터 분할](../../tmp/act/act-v8b-20261229.vuSHSxGw/model1/run.json) · [시작 기록](../../tmp/act/act-v8b-20261229.vuSHSxGw/model1/started.json) · [진행과 선정 결과](../../tmp/act/act-v8b-20261229.vuSHSxGw/status.json). v8-a와 같은 135/15 분할, 시드 0, 무작위 초기화와 120 epoch를 유지했다. 부모 체크포인트 없이 위치와 회전 잔차를 학습해 시연 경로 재현성을 비교한다. v8-a의 입력에 더해 현재 자세와 참조 시연의 짧은 상대 이동을 기준으로 절대 목표를 복원하고 기존 손실과 누적 추론을 유지한다. 위치·회전 역변환 및 기존 모델 호환성 검사를 통과했다. 진행도 추정 오차가 목표에 전달될 수 있어 변화량도 기록한다. 기존 모델과 기본 IL은 유지한다.

## 2026-12-28 · il-150datasets-v8 시연 경로 조건 입력

**v8-a 단일 실험, 오프라인 연결 검사 통과, 실물 미검증.** [설계·구현 및 사용법](v8-20261228.md) · [학습 조건](../../tmp/act/act-v8-20261228.m4vrpe9v/model1/run.json) · [학습 시작](../../tmp/act/act-v8-20261228.m4vrpe9v/model1/started.json) · [실행과 선정 결과](../../tmp/act/act-v8-20261228.m4vrpe9v/status.json). v7의 파지 편차와 배치 과정의 오류를 줄이기 위해 같은 분할과 초기화로 부모 가중치 없이 120에폭을 학습한다. 첫 영상으로 고른 다른 학습 시연의 상대 이동과 장기 목표 자세를 작업 진행도에 맞춰 ACT 입력에 반영한다. 배치가 다르면 절대 자세를 제외하고 검출 실패 시 경로 없이 동작하도록 학습한다. 잘못된 최초 선택과 진행도 오차는 남을 수 있다. 기존 IL과 v7은 보존하며 잔차 방식과 팔·그리퍼 분리는 적용하지 않는다.

## 2026-12-28 · 실물 평가에 LC·RC 구역 추가

**기록 기능 적용, 새 구역 실물 미검증.** 왼쪽과 가운데 사이(LC), 가운데와 오른쪽 사이(RC)를 각각 1~9번으로 입력한다. 모든 모델의 일반·누적 추론에 공통으로 적용한다. [구역 정의](../../scripts/act/experiment_zones.py)와 [입력 및 저장](../../scripts/act/experiment_record.py)을 공유하고 [보고서](../../scripts/act/experiment_report.py)는 다섯 대구역 및 총 45개 세부 구역으로 집계한다. [입력 예시](experiment-record.md#구역-입력과-결과-판정) · [집계 기준](experiment-metrics.md) · [실험 기록](../../EXPERIMENT_RECORD.md). [입력·저장](../../tests/test_act_experiment_record.py), [구역 간 분리](../../tests/test_act_experiment_report.py) 등 오프라인 검사 64개 통과. 갱신 시점의 원본 83건과 확정 72건의 개별 결과·성공률을 보존했다. 이전 시도는 재분류하지 않는다. 기록 코드 해시가 달라 추론 설정 ID가 별도로 생성될 수 있다. 위치 코드는 정책 입력이나 제어에 사용하지 않는다.

## 2026-12-27 · il-150datasets-v7 작업 상태 조건부 ACT

**오프라인 연결 검사 통과 · 단일 모델 실험 · 실물 미검증.** [설계·구현·검사와 사용법](v7-20261227.md) · [학습 설정](../../tmp/act/act-v7-20261227.qV0BjcW0/model1/run.json) · [시작 기록](../../tmp/act/act-v7-20261227.qV0BjcW0/model1/started.json) · [실행·선정 결과](../../tmp/act/act-v7-20261227.qV0BjcW0/status.json). 인양 부족과 조기 후퇴를 줄이기 위해 v3 공간 모듈에 관측·명령 이력으로 추정한 단계, 구간 진행도, 이탈 완료를 연결한다. 불확실할 때 상태 토큰에 추가하는 신호를 줄인다. 부모 가중치 없이 120 epoch, 학습량은 v3와 동일하다. 영상 위치 구간을 고르게 검증하도록 4개를 교체하고 FK를 다시 적합했다. [공통 11개 v3 기준](../../tmp/act/act-v7-20261227.qV0BjcW0/v3-common.json)을 분리했다. 잘못된 단계 확신, 실제 파지와 배치 성공 판정, 실패 복구에는 한계가 있다. 기존 IL은 그대로 유지하고 성능 확인 전까지 선택 실험으로 둔다.

## 2026-12-27 · STEP 0 시연 구조 분석과 기준 궤적 후보 비교

**저장 시연 분석 완료, 모델 변경·학습·실물 구동 없음.** [분석과 설계 결정](step0-20261227.md) · [측정 그래프](step0-20261227.png) · [시연별 경계](../../tmp/act/step0-20261227.HkajEvQg/events.csv). 150개 모두 인양 후 후퇴했다. 양 끝 20개는 먼저 안쪽으로 옮겼고 L 30개는 회전 전 긴 횡이동을 생략했다. 기존 검증 15개에는 L5와 R6로 추정되는 위치가 빠져 있다. 첫 프레임 표식과 촬영 배치로 과거 훈련 시연을 고르고 동작 지점에서 시간축을 맞춘 상대 이동은 19틱 뒤 목표를 설명하는 데 유용했으나 경계에서 참조가 크게 바뀌었다. v7 작업 상태·이력과 v8-a의 참조 조건 입력을 우선 후보로 둔다. 잔차 학습 및 그리퍼 분리는 미채택 상태다. 손가락 개방과 물체 접촉은 별도 확인이 필요하다.

## 2026-12-27 · il-150datasets-v4·v5·v6 실물 비교

세 모델의 학습과 오프라인 검증이 끝났다. [실물 22회와 v3 18회 비교, 궤적 그래프 및 다음 검증안](field-v456-20261227.md) · [공식 판정](../../EXPERIMENT_RECORD.md) · [선정 가중치와 학습 이력](../../tmp/act/act-gripper-20261226.v6Tjxi51/status.json). v4는 3/13, v5는 0/6, v6는 0/3이었다. v4 R5와 v6 C5·R5에서 초기 좌측 편향이 지속됐다. 왼쪽에서 닫기 후 50 mm 후퇴 시 상승 중앙값은 v4 143 mm, v5 10 mm, v6 16 mm였다. 전환 집중은 시연 재생에서 첫 슬롯의 전환 예측을 늘렸고 전환 외 변경과 상대 좌표 오차도 늘었다. 경과 시간과 전환 집중은 선택 실험으로 유지한다. 위치별 표본 수와 중단 시점 차이, 실물 영상·물체 접촉 정보 부재로 일반화와 최초 원인은 미확정이다.

## 2026-12-26 · il-150datasets-v4·v5·v6 그리퍼 전환 비교

**선택 기능 구현 및 사전 검사 완료, 실물 미검증.** [v3 진단](act-review-20261226.md)에서 관측한 닫기 이후 이른 이동과 첫 슬롯의 명령 유지 문제를 분리한다. [v4](../../tmp/act/act-gripper-20261226.v6Tjxi51/model1/run.json)는 성공한 전환 명령 이후 경과 시간을 상태 토큰에 추가한다. [v5](../../tmp/act/act-gripper-20261226.v6Tjxi51/model2/run.json)는 전환과 인접 슬롯의 그리퍼 L1만 높인다. [v6](../../tmp/act/act-gripper-20261226.v6Tjxi51/model3/run.json)는 둘을 함께 쓴다. [정렬 검사](../../tmp/act/act-gripper-20261226.v6Tjxi51/alignment.json)에서 300회 전환의 정렬 오류는 없었다. 부모 체크포인트 없이 v3의 150개 시연·135/15 분할, 시드 0, 좌표 연결, 가속, 120 epoch와 추론 방식을 유지한다. [모듈](../../scripts/act/gripper_features.py)은 기본 IL에서는 꺼져 있다. 세 조합의 역전파, 두 체크포인트 형식의 재로딩, 미승인 실행 차단을 확인했다. 명령 시간만으로 접촉 성공을 판정할 수 없고 조기 개방·닫힘이 늘 수 있어 기본 채택은 보류한다. [설계·구현·실행 방법](gripper-series-20261226.md) · [실행 및 선정 결과](../../tmp/act/act-gripper-20261226.v6Tjxi51/status.json)

## 2026-12-26 · 위치별 실물 평가와 다음 ACT 실험

**상태는 저장 기록 분석 및 설계 완료, 새 기능 미구현·미학습·실물 미검증이다.** [39회 진단](act-review-20261226.md) · [시도별 판정·궤적 근거](act-review-20261226-trials.md) · [연구 출처·후보 비교·검증 계획](act-review-20261226-design.md). 2026-12-24 순차 학습 3건을 모두 완료했다. [선정 기록](../../tmp/act/act-series-20261224.ZfXtbx6W/status.json)과 후속 [공식 평가](../../EXPERIMENT_RECORD.md)를 연결했다. 60-v5 3/12, 150-v2 0/9, 150-v3 2/18이다. 배치·중단 시각과 표본 수가 달라 단순 순위로 학습 요소의 효과를 결정하지 않는다.

150-v3는 17/18회 해당 방향으로 진입했지만 C에서는 닫기 1초 후 실측 이동 중앙값이 시연 0.53 mm에서 30.42 mm로 커졌다. 첫 슬롯은 40,045틱 모두 직전 이진 명령을 유지했고 명령 전환 46건은 누적 출력에서 일어났다. 150-v3의 좌표 연결과 기존 가속·절대 TCP·누적 추론을 기준으로 명령 경과 시간과 유지·인양·개방 감독을 분리해 비교하는 선택 실험을 우선 제안한다. 이후 단계별 장기 목표 및 복귀 완료 판별을 검토한다. 실제 접촉은 미측정이며 과도한 대기와 조기 종료가 주요 위험이다. 기존 정책과 평가 판정은 유지하고 WACO는 향후 과제로 둔다.

## 현재 사용하는 조합

실물 추론을 요청하면 [기본 실물 추론 명령어](experiment-record.md#기본-실물-추론-명령어)를 안내한다. Temporal Ensembling 0.01과 `--vel-ratio 0.10 --duration 70 --experiment`를 함께 사용해 [통합 실험 기록](../../EXPERIMENT_RECORD.md)에 결과를 누적한다.

| 단계 | 현재 선택과 실행 조건 |
|---|---|
| 수집 | 팀 native QP, SDK Joint Relative 30 Hz·0.8/1.0, Xbox 초기 병진 1.00 mm/tick (30 mm/s), RGB D435 두 대, Mark7. `./scripts/bin/act record --gui`로 실행한다. Home MoveJ는 40/10 시험 설정이다. |
| 데이터·학습 | Dataset `95842424b6c1`의 15 Episode·22,361프레임. Train 0–12·14, 검증 13. 공식 TCP Pose Action 전처리를 사용한다. 전체 작업 우선 운용 후보는 v4-a epoch 260이고, 접근 구간 비교 기준은 v3 epoch 250이다. 두 모델의 Chunk는 20이고 Baseline의 `n_action_steps`는 10이다. |
| 추론 | 전체 작업의 현장 비교 조합은 Temporal Ensembling 0.01과 공식 Task Absolute 30 Hz·0.10/0.5다. v4-a는 선반 왼쪽 구역 내 9회 중 6회 성공했으며 반복 움직임과 정체가 남아 있다. v5-b는 초기 후진이 줄고 운반 실패 2회가 보고됐다. Baseline 비교는 `act infer … --vel-ratio 0.10`을 사용한다. CLI 기본 속도 비율은 0.05다. |

[Recorder 운용](../project/act.md#기본-recorder--팀-qp-native) · [Dataset manifest](../../tmp/act/datasets/95842424b6c1/manifest.json) · [학습 실행·split](../../tmp/act/runs/v3-95842424b6c1-YOndjsjn/run.json) · [epoch 250](../../tmp/act/runs/v3-95842424b6c1-YOndjsjn/checkpoints/epoch-250/checkpoint.json) · [v3 앙상블 비교 명령](../project/act.md#v3-temporal-ensembling-비교)

**2026-12-21 Recorder 유선 통신 비교 · 읽기 전용 검증 완료.** 기존 `enp11s0` 경로에서는 수집 중 gRPC 타임아웃과 Xbox 표본 만료가 관측됐다. Idle에서 `GetControlData`, `GetTeleOpState`, `GetServoData`를 30 Hz로 20초 조회했을 때 100 ms 초과 응답 58건, 타임아웃 1건, PC NIC 수신 오류 증가 62건, 로봇 연결 TCP 재전송 40건이 기록됐다. Realtek USB LAN 임시 공유 프로필과 Conty 표시 주소 `10.42.0.52`로 같은 조회를 40초 수행했을 때 3,594건의 최대 응답은 9.8 ms였고 타임아웃, 수신 오류 증가, TCP 재전송은 모두 0건이었다. 두 경로에서 관측한 로봇 쪽 MAC 주소가 달라 장애 부품은 미확정이다. USB 경로의 새 녹화는 미검증이며, 기존 팀 QP와 수집 Dataset은 `./scripts/bin/act record --gui --ip 10.42.0.52 --dataset d8972519492c`로 이어 사용할 수 있다. [RPC·정지 타임아웃 Trace](../../tmp/act/tracking-stall.zh300veq/trace.json) · [Xbox 표본 만료 Trace](../../tmp/act/tracking-stall.z0m0swa8/trace.json) · [수집 Dataset](../../tmp/act/datasets/d8972519492c/manifest.json)

**2026-12-24 · 데이터셋 없이 Home 1회 요청 · 선택 기능, 모의 검증 완료.** [homepos](../../scripts/bin/homepos)는 USB LAN `10.42.0.52`에서 [전용 진입점](../../scripts/act/homepos.py)으로 기존 [Recorder Home](../../scripts/act/task_absolute.py)을 한 번 호출한다. [사용 전 확인과 중단 방법](../project/act.md#데이터셋-선택-없이-home으로-이동)을 따른다. 데이터셋 선택, 카메라, Mark7 제어, 녹화 및 도착 후 자동 ARM을 생략한다. 기존 유선 Xbox 중립·Share 중단, 제어권 잠금, 금지 경로, MoveJ 40/10, 정지 확인은 유지한다. [모의 SDK와 가상 터미널 검사](../../tests/test_act_control_boundary.py)에서 단일 이동, 제어권 경합·비중립·금지 자세·사전 숫자 입력 시 이동 차단, 이동 중 0~9 각각의 CAT2 요청을 확인했다. 최초 검사에서 모의 클라이언트 재사용으로 RPC 시간 제한 인수가 중복되어 실행마다 별도 클라이언트를 사용하도록 검사 코드를 수정했다. 정상 도착과 중단 모두 Mark7에 연결하지 않음을 확인했다. 터미널 입력에는 포커스가 필요하고 RPC 대기 중 정지 요청이 지연될 수 있다. 실물 이동과 제동 성능은 미검증이다. 공용 녹화·추론 코드는 변경하지 않았다.

**2026-12-24 · [gripopen](../../scripts/bin/gripopen) 별도 개방 · 선택 기능, 모의 검증 완료.** Home 도착 후 자동 개방은 모의 검증을 통과했지만 사용자가 개방 시점을 직접 선택하기 위해 미채택했다. [독립 명령](../../scripts/act/gripopen.py)은 [Mark7Client](../../scripts/act/mark7.py)의 기존 개방 프리셋을 사용한다. 팔 상태를 조회하지 않으며 Xbox나 카메라가 필요 없다. [사용 전 확인](../project/act.md#그리퍼만-열기) 후 `gripopen`을 실행한다. [제어 경계 테스트](../../tests/test_act_control_boundary.py) 116개가 통과했다. 개방 1회 요청, Home·Recorder·추론과 공유하는 잠금 경합 시 전송 차단, 쓰기 실패 시 포트 해제를 확인했다. 시리얼 쓰기 성공만 표시하며 실물 개방은 미검증이다.

## Baseline에 포함된 기능

| 기능과 상태 | 목적·결과·호환성 |
|---|---|
| **팀 QP 수집 · 채택** | 기존 Task Absolute의 자세별 정체 및 조작성 문제를 해결하기 위해 현장에서 사용하던 팀 QP와 Joint Relative를 이식했다. 당시 100 mm/s 설정에서는 접근 실측 약 100 mm/s, 시연 평균 약 49.8초로 기존 약 150초보다 짧아졌다. 마지막 ACK의 절대 관절 목표 FK를 TCP Action에 기록하므로 공식 Task Space 정책과 호환된다. 저장 중 텔레오프는 확정된 Episode와 제어를 분리한다. [제어 코드](../../scripts/act/team_joint.py) · [데이터 계약과 이식 출처](../project/act.md#팀-qp-원본과-act-데이터-계약) · [Git `45f7099`, `7bda984`, `f45a9a3`](../../scripts/act/task_absolute.py) |
| **공식 ACT 학습과 표준 샘플링 · 채택** | 공식 전처리·L1/KL 학습과 전역 프레임 셔플을 사용한다. `act preprocess`, `act train`으로 실행한다. 가중치만 이어받은 v2·v3에서는 AdamW를 새로 초기화했다. 현재 학습 실행기는 epoch 경계에서 optimizer 상태도 저장할 수 있다. [학습·재개](../project/act.md#act-학습-재개) · [학습 실행기](../../scripts/act/train.py) · [공식 로더](../../external/neuromeka-il/train/nrmk_il/src/nrmk_il/dataset/imitation_dataset.py) |
| **표준 IL ACT 실행 최적화 · 기본 채택** | 신규·파인튜닝·재개에서 `optimized`가 기본이다. 설정·모델·손실은 유지한다. `--training-mode original`로 기존 방식을 선택한다. [사용·복귀 절차](../project/act.md#act-학습-실행-방식) · [측정과 한계](#2026-12-23--act-학습-속도-비교) |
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

### il-150datasets · IL-version1 150회

`IL-version1`(`d8972519492c`)의 원본 에피소드 0–149번, 총 150회·231,136프레임으로 Neuromeka IL ACT를 새로 학습한다. 844 카메라의 시작 영상에서 왼쪽(0–29), 가운데(30–59), 오른쪽(60–89), 왼쪽과 가운데 사이(90–119), 오른쪽과 가운데 사이(120–149)를 각각 30회 확인했다. 150회 모두 Home에서 열린 그리퍼로 시작해 한 번 닫고 한 번 열었다. 이번 실행의 Train은 150회 전체다. [원본 목록](../../tmp/act/runs/il-150datasets-d8972519492c-ITTZrV34/source_manifest.json) · [배치 확인](../../tmp/act/runs/il-150datasets-d8972519492c-ITTZrV34/placement_audit.json)

부모 정책 가중치 없이 `left-center-60datasets`와 같은 ImageNet ResNet18 및 공식 ACT 학습을 사용한다. 명목 30 Hz, 두 RGB·관절 자세와 속도·직전 그리퍼 명령으로 절대 TCP 목표와 이진 그리퍼를 예측한다. 배치 128, 시드 0, AdamW, 학습률과 백본 학습률 각 `1e-5`, 전역 셔플, 청크 20·소비 10으로 120에폭·216,600스텝을 계획했다. Baseline과 Temporal Ensembling의 입출력 계약을 사용한다. 최종 체크포인트의 재로딩과 저장 시연 추론을 학습 종료 후 확인한다. 보류 시연과 실물 성능은 미평가다. [학습 설정](../../tmp/act/runs/il-150datasets-d8972519492c-ITTZrV34/run.json) · [전처리 로그](../../tmp/act/runs/il-150datasets-d8972519492c-ITTZrV34/preparation.log) · [학습 로그](../../tmp/act/runs/il-150datasets-d8972519492c-ITTZrV34/train.log)

150회 모델은 120에폭·216,600스텝으로 학습을 완료했다. 현장 실행용 Temporal Ensembling `0.01`을 준비했으나, 첫 TCP 목표 회전이 다섯 배치에서 시연 목표와 약 179° 차이 나 실물 검증을 보류했다. 기본 추론에서도 10–120에폭의 저장 체크포인트 12개 모두 178.8–179.2°의 차이를 보였다. 이 실행의 전용 실행기는 장비 연결 전에 이 결과를 표시하고 종료한다. [기본 추론 회전 비교](../../tmp/act/runs/il-150datasets-d8972519492c-ITTZrV34/offline-first-rotation-checkpoints.json) · [앙상블 구간 평가](../../tmp/act/runs/il-150datasets-d8972519492c-ITTZrV34/offline-field-preflight.json) · [실행 설정](../../tmp/act/runs/il-150datasets-d8972519492c-ITTZrV34/run.json)

최종 체크포인트는 원본 시연 150개의 첫 관측으로 다시 검사했다. 첫 회전 오차는 179.04–179.12°였으며, 회전행렬 비교에서 시연 목표의 TCP Z축을 중심으로 한 반회전에 가까웠다. [150회 재검사](../../tmp/act/runs/il-150datasets-d8972519492c-ITTZrV34/offline-first-rotation-all-150.json)

**2026-12-24 재확인 · 실물 검증 보류 유지.** 현재 추론 코드와 같은 epoch 120 가중치로 150개 원본 시연의 첫 관측마다 정책을 초기화해 CPU에서 재검사했다. 기본 추론과 Temporal Ensembling 0.01의 첫 TCP 목표 회전 오차는 모두 최소 179.0394°, 중앙값 179.0935°, 최대 179.1228°였다. 전날 대비 시연별 오차 변화는 최대 0.00028°였다. 첫 목표만 비교했으며 실물에 연결하지 않았다. [검사 코드](../../tmp/act/runs/il-150datasets-d8972519492c-ITTZrV34/rotation-path-audit.eF67LHGh/recheck_20261224.py) · [시연별 결과](../../tmp/act/runs/il-150datasets-d8972519492c-ITTZrV34/rotation-path-audit.eF67LHGh/recheck_20261224.json)

정답 Action을 모델 출력 자리에 넣은 48개 검사에서 원본 회전은 기본 추론·Temporal Ensembling과 모의 SDK 요청을 거쳐 최대 0.000025° 오차로 복원됐다. 실제 모델의 Home 6D 출력은 정답 회전의 첫 두 열을 반대로 예측했다. 학습 손실을 재현한 표본에서 전체 L1 0.34846 중 회전 성분이 0.33146을 차지했다. 원본 Home 세 자세에서 회전행렬 원소별 L1을 TCP Z축 각도로 평가하면 179.085° 부근에 국소 최솟값이 나타났고 모델의 첫 출력 179.084–179.106°와 일치했다. VAE 입력은 정답 행렬의 앞 두 행을 쓰지만 Action 헤드의 6D 디코더는 앞 두 열을 구성하며, 학습에서는 복원한 전체 회전행렬을 정답 전체 행렬과 비교한다. 두 벡터의 부호를 바꾼 오프라인 대조에는 운반 중 큰 오차가 남았다. [정답 왕복](../../tmp/act/runs/il-150datasets-d8972519492c-ITTZrV34/rotation-path-audit.eF67LHGh/ground_truth.json) · [모델 출력과 손실](../../tmp/act/runs/il-150datasets-d8972519492c-ITTZrV34/rotation-path-audit.eF67LHGh/model_rotation.json) · [회전 손실 국소 최솟값](../../tmp/act/runs/il-150datasets-d8972519492c-ITTZrV34/rotation-path-audit.eF67LHGh/rotation_l1_local_minima.json)

**2026-12-24 · 60회와 150회 모델의 회전 학습 대조.** 두 실행의 epoch 120 설정 파일과 공통 시연 0–59번의 전처리 회전 정답 91,079개가 각각 동일했다. 같은 60개 첫 관측을 기본 추론에 넣었을 때 회전 오차 중앙값은 60회 모델 0.481°, 150회 모델 179.088°였다. 전체 231,136프레임의 원본 목표와 전처리 회전행렬의 원소별 최대 절대 차이는 8.94×10⁻⁷이었다. 150개 시작 목표 각각에 대해 TCP Z축 회전을 176–182°에서 0.005° 간격으로 바꾸면 [학습 L1](../../external/neuromeka-il/train/nrmk_il/src/nrmk_il/policies/ACT/modeling_act.py#L185)의 회전 성분이 179.070–179.115°에서 양옆 1°보다 낮았다. 회전 예측이 잘못 수렴했다는 해석을 지지한다. 한 축의 단면 검사로 전체 가중치 공간의 국소 최솟값이나 추가 시연이 수렴에 미친 영향까지 확정할 수 없다. 60회 모델도 추가 90개에서 첫 오차 최대 22.78°로 실물 대체 검증은 별도다. [오프라인 비교 코드](../../tmp/act/runs/il-150datasets-d8972519492c-ITTZrV34/rotation-path-audit.eF67LHGh/compare_labels_20261224.py) · [시연별 결과](../../tmp/act/runs/il-150datasets-d8972519492c-ITTZrV34/rotation-path-audit.eF67LHGh/compare_labels_20261224.json)

### left-center-60datasets · IL-version1 60회

`IL-version1`(`d8972519492c`)에서 저장 완료된 원본 에피소드 0–59를 고정해 Neuromeka IL ACT의 새 학습에 사용한다. 선반 왼쪽 30회·가운데 30회, 총 91,079프레임이며, 모두 Home에서 열린 그리퍼로 시작해 닫힘과 열림을 한 번씩 기록했다. 전편을 Train에 포함한다. 수집기는 별도 세션에서 계속 사용할 수 있도록 등록이 끝난 파일을 읽고, 전처리 전후에 목록과 파일을 대조한다. [원본 목록](../../tmp/act/runs/left-center-60datasets-d8972519492c-kTX4lgt9/source_manifest.json) · [검증 로그](../../tmp/act/runs/left-center-60datasets-d8972519492c-kTX4lgt9/dataset-validation.log)

부모 정책 가중치 없이 `left-30datasets`와 같은 ImageNet ResNet18·공식 ACT를 사용한다. 두 RGB·관절 자세와 속도·직전 그리퍼 명령을 입력하고 절대 TCP 목표와 이진 그리퍼를 예측한다. 배치 128, 시드 0, 학습률과 백본 학습률 각 `1e-5`, AdamW, 전역 셔플, 청크 20·소비 10으로 120에폭·85,320스텝을 완료했다. 기존 Baseline 및 Temporal Ensembling의 입출력 계약을 사용한다. 저장 시연으로 최종 체크포인트의 오프라인 재로딩과 추론을 확인했다. 이 학습의 동일 세션 보류 분할은 없다. 이후 저장된 실물 Trace와 이전 수집 세션의 보류 시연은 아래 진단에 연결했다. [학습 설정](../../tmp/act/runs/left-center-60datasets-d8972519492c-kTX4lgt9/run.json) · [실행 명령](../../tmp/act/runs/left-center-60datasets-d8972519492c-kTX4lgt9/start.sh) · [종료 검증 로그](../../tmp/act/runs/left-center-60datasets-d8972519492c-kTX4lgt9/completion.log)

### IL-version1 30회·60회 통합 실패 진단

**오프라인 대조 및 기존 실물 Trace 분석 완료.** 30회 45,120 step, 60회 85,320 step을 확인했다. 두 실행은 같은 공식 ACT 계약을 사용한다. 60회가 정상 시연의 초기 TCP 목표를 더 정확하게 예측했지만, 실물 정체 구간에서는 최종 SDK 목표부터 왕복했다. 시연이 전진으로만 지나는 접근 상태에서 관절 속도를 0으로 대조하면 통합 정책의 첫 목표가 전방에서 후방으로 바뀌었다. 동일 가중치의 실물 Trace에는 배치 및 raw Chunk가 없어 최초 발화 시점과 위치별 성공률은 미확정이다. 150회 최종 모델, 제어 변경 및 재학습은 이번 진단 비교 범위 밖이다. [원인·검증 우선순위·재현](multiplacement-diagnosis.md) · [실물·데이터 지표](../../tmp/act/multiplacement-diagnosis/data-field.json) · [관측 개입](../../tmp/act/multiplacement-diagnosis/feedback.json)

`left-center-60datasets` epoch 120의 실물 재현을 위해 선택형 `--trace-policy-inputs`를 추가했다. 로봇 관측·카메라 타임스탬프, 모델과 동일한 224×224 RGB, 이전 그리퍼 명령, Temporal 적용 전 20슬롯과 적용 후 action, SDK 송신·ACK를 같은 tick에 연결해 정지 후 내보낸다. 오프라인 시연 재생으로 수집 여부에 따른 목표 동일성과 저장 입력을 확인했다. [기록 구현](../../scripts/act/infer_field_trace.py) · [Temporal 기록 지점](../../scripts/act/infer_temporal.py) · [실행 세션](../../tmp/act/left-center-60-field-diagnosis.rmZeJFWW/run-trial.sh)

**추가 실물 진단 5회 완료 · 작업 완료 0회.** 가운데 3회·왼쪽 2회를 같은 epoch 120, Temporal 0.01, 속도 비율 0.10에서 비교했다. 총 8,037개 SDK 송신 모두 ACK가 있었고, 8,040개 정책 입력과 원본 예측을 저장했다. 가운데 1·2번은 유사한 초기 RGB 손잡이 위치의 시연 #30–39보다 X=845 mm 부근에서 Y가 약 45 mm 작았고, 원본 추론부터 같은 방향에 치우쳤다. 왼쪽 4·5번은 X=315–345 mm 구간에서 원본과 송신 목표가 함께 후퇴했다. 가운데 3번은 바구니를 놓는 구역까지 옮겼으나 높은 자세에서 열린 그리퍼 명령을 예측하지 않았다. 1·5번의 후반 영상에는 사람 개입이 있어 자율 동작 판정에는 개입 전을 사용했다. [전체 Trace 지표](../../tmp/act/left-center-60-field-diagnosis.rmZeJFWW/trials-summary.json) · [배치별 시연 대조](../../tmp/act/left-center-60-field-diagnosis.rmZeJFWW/placement-summary.json) · [입력 교차 재생](../../tmp/act/left-center-60-field-diagnosis.rmZeJFWW/center-input-comparison.json)

5번의 30.5–34.0초에는 손잡이 표시가 cam2 입력에서 오른쪽으로 약 17픽셀 이동했다. 같은 관절 관측에서 바구니 영역만 교체하자 X 목표는 8–12 mm 변했고 첫 슬롯은 열린 그리퍼를 유지했다. 표시 위치가 고정된 43–46초 구간에서는 cam2의 어두운 팔 전경만 추가하면 첫 목표 Y가 41–46 mm 작아졌고, 닫힘 직전 이 전경을 제거하면 첫 그리퍼 출력이 0.373에서 0.743으로 바뀌어 닫힘 임계값을 넘었다. 동일 표본에서 cam1 교체 영향은 작았다. 팔의 위치·형태·어두운 픽셀을 함께 조작한 결과다. [영역 교체 재생](../../tmp/act/left-center-60-field-diagnosis.rmZeJFWW/intervention-replay.json) · [바구니 이동 영상](../../tmp/act/left-center-60-field-diagnosis.rmZeJFWW/trial-5-left.Jf3deAKo/basket-movement-review.jpg)

왼쪽 끝 배치 #5–9·#20–24의 접근 시연은 X=315–345 mm에서 실측 X속도 중앙값 +98.8 mm/s였다. 실물 5번은 같은 구간에서 −1.6 mm/s였다. 정상 시연 관절 속도를 0으로 바꾸면 첫 목표 중앙값이 현재 TCP 기준 +3.1 mm에서 −19.8 mm로 바뀌었다. 실물 5번의 저속·후진 관측에서 빨간 표시가 17픽셀 이동한 바구니 영역 교체는 첫 X 목표를 중앙값 1.2–1.8 mm 옮겼고, 관절 속도만 정상 시연으로 교체하면 19.1–39.4 mm 전진 방향으로 옮겼다. 관절 자세만 교체한 효과는 작았으며, 정상 관절 속도만 넣었을 때도 첫 목표는 실측 뒤에 남았다. 이는 첫 이탈의 유발 조건과 구분되는 저속 상태의 폐루프 증폭 근거다. [왼쪽 접근 재생](../../tmp/act/left-center-60-field-diagnosis.rmZeJFWW/left-startup-replay.json) · [목표 및 실측 비교](../../tmp/act/left-center-60-field-diagnosis.rmZeJFWW/left-startup-comparison.png)

5회 실물에서 최초 원본 목표가 Home TCP보다 X 방향으로 7.8–11.4 mm 뒤였고, 동일 배치 시연 10회의 첫 목표는 0.08–0.76 mm 앞이었다. 5번은 전진 속도 +74.4 mm/s에서 원본 첫 슬롯이 이미 18.7 mm 뒤였고, 이후 누적 목표가 TCP를 따라잡지 못해 1.37초에 뒤로 넘어갔다. 실측 후진은 1.51초에 관측됐다. 원본 청크에서 누적 X 목표를 0.001 mm 이내로 재현했다. 전진 중 X≈315 mm에서 cam2 하단 그리퍼 영역만 정상 시연으로 교체하니 첫 목표가 왼쪽 4·5번에서 각각 중앙값 18.8·22.8 mm 앞쪽으로 이동했다. 바구니 영역만 교체했을 때는 두 실행 모두 1 mm 이하였다. 첫 Home 목표의 편향은 시연 입력 재생에서도 남았다. [최초 반전과 카메라 영역 교체](../../tmp/act/left-center-60-field-diagnosis.rmZeJFWW/first-reversal-replay.json) · [카메라 비교](../../tmp/act/left-center-60-field-diagnosis.rmZeJFWW/first-reversal-camera-comparison.jpg)

Home 목표 학습 오차를 별도로 대조했다. 원본 첫 Action 60개는 전부 TCP보다 0.085–0.764 mm 앞이었고, 관절 각도 ±0.1° 및 관절 속도 ±2°/s로 고른 Home 근처 관측 205개에도 뒤쪽 목표가 없었다. 120에폭 모델은 같은 60개 첫 관측에서 모두 뒤를 예측했다. 첫 X 중앙값은 정답 288.952 mm 대비 277.362 mm였고, 20번째 슬롯의 오차 중앙값은 −2.527 mm였다. 고정 12개 표본에서 첫 목표의 현재 TCP 대비 오차 중앙값은 10·60·120에폭에서 −32.630·−17.977·−11.415 mm로 줄었다. 정답 Action을 VAE에 넣은 posterior 평균과 배포의 z=0을 비교해도 이 표본의 첫 목표 차이는 0.001 mm 미만이었다. 관측 분포와 재구성 손실의 영향은 독립 학습 대조 전이다. [Home 목표 감사](../../tmp/act/left-center-60-field-diagnosis.rmZeJFWW/home-target-audit.json)

**2026-12-23 · 첫 후방 목표의 디코더 대조 완료.** `left-center-60datasets` epoch 120의 가중치와 시연 60개·현장 5회 입력을 고정했다. 첫 목표의 실측 대비 X 중앙값은 정답 +0.22 mm, 배포 −11.37 mm였다. 디코더 드롭아웃만 켠 64회 평균은 +1.52 mm였고 교차 어텐션 직후 dropout2의 기여가 컸다. 개별 출력의 38.1%가 후방이라 실물 드롭아웃은 채택하지 않았다. 전 구간에 11.37 mm를 더하면 X≈800에서 절대오차 중앙값이 2.77 → 14.14 mm로 커졌다. 현재 Baseline·Temporal과 가중치는 그대로 유지한다. 디코더 드롭아웃을 끈 추가 학습과 배포 조건의 초기 X 손실은 미검증 후보이며 이번에 재학습·실물 구동은 하지 않았다. [근거와 재현 방법](startup-decoder-diagnosis.md) · [시연·현장 재생](../../tmp/act/left-center-60-field-diagnosis.rmZeJFWW/dropout-startup-audit.json) · [연산·위치 대조](../../tmp/act/left-center-60-field-diagnosis.rmZeJFWW/decoder-scale-audit.json)

### left-center-60datasets-v2 · 디코더 드롭아웃 제거

**2026-12-23 15:28 KST · 독립 백그라운드 실행 시작 확인.** [부모 epoch 120](../../tmp/act/runs/left-center-60datasets-d8972519492c-kTX4lgt9/train/weights/capstone_act_rgb/left-center-60datasets/epoch-120/checkpoint.json)의 85,320스텝에서 가중치, AdamW, 난수 상태, 정규화와 카메라 순서를 복원했다. 동일한 IL-version1 `d8972519492c` 0–59번과 공식 L1·KL, 배치 128, 두 학습률 `1e-5`를 유지하고 10에폭·7,110스텝을 추가해 epoch 130·92,430스텝을 목표로 한다. [실행 설정](../../tmp/act/runs/left-center-60datasets-v2-d8972519492c-lju2v1pd/run.json) · [시작 스크립트](../../tmp/act/runs/left-center-60datasets-v2-d8972519492c-lju2v1pd/start.sh) · [에폭별 기록](../../tmp/act/runs/left-center-60datasets-v2-d8972519492c-lju2v1pd/train/weights/capstone_act_rgb/left-center-60datasets-v2/train-metrics.csv)

공식 설정의 공용 dropout은 0.1이다. [추가 학습 코드](../../tmp/act/runs/left-center-60datasets-v2-d8972519492c-lju2v1pd/train_decoder.py)가 상태 복원 후 디코더의 Dropout 4곳과 Attention 2곳만 0으로 바꾼다. [변경 전후 점검](../../tmp/act/runs/left-center-60datasets-v2-d8972519492c-lju2v1pd/dropout-audit.json)에서 Encoder·VAE Encoder는 0.1을 유지했다. 추후 이 조건으로 학습할 때도 디코더 설정을 적용해야 한다. 전용 손실과 출력 보정은 사용하지 않았다.

[오프라인 비교](../../tools/diagnostics/act_decoder_dropout_check.py)는 부모와 자식의 같은 60개 학습 시연에서 첫 후방 목표 수와 X=315·340 mm 첫 통과 시의 첫 슬롯 편향만 확인한다. [종료 처리](../../tmp/act/runs/left-center-60datasets-v2-d8972519492c-lju2v1pd/complete.py)가 체크포인트, 지표와 비교 결과를 확인하고 별칭을 등록한다. [최신 비교 결과](../../tmp/act/runs/left-center-60datasets-v2-d8972519492c-lju2v1pd/result.md) · [일반·누적 추론 명령](left-center-60datasets-v2.md). 실물 구동은 하지 않는다.

**2026-12-23 15:46:59 KST · epoch 130 완료, 별칭 등록 확인.** 누적 92,430스텝, 종료 코드 0. 학습 시연 60개 재생에서 첫 목표의 실측 대비 X 중앙값은 −11.37 → −4.03 mm로 개선됐지만 60개 모두 후방이었다. X=315·340 mm 첫 통과 시 정답 대비 편향 중앙값은 각각 −10.53 → −3.37 mm, −8.83 → −2.01 mm였다. 추가 학습만 진행한 대조군이 없어 드롭아웃 제거의 독립 효과는 미확정이다. [종료 기록](../../tmp/act/runs/left-center-60datasets-v2-d8972519492c-lju2v1pd/completion.json) · [별칭](../../tmp/act/runs/left-center-60datasets-v2-d8972519492c-lju2v1pd/left-center-60datasets-v2) · [비교 지표](../../tmp/act/runs/left-center-60datasets-v2-d8972519492c-lju2v1pd/verification.json)

**2026-12-23 16:02 · 사용자 실물 구동 분석.** 왼쪽 바구니, epoch 130, Temporal 0.01, SDK 0.10/0.5. [마지막 실행](../../tmp/act/field-infer-lc60-v2-temporal.Tr13V4gi/action-tcp.json)은 처음 2.11 mm 후퇴한 뒤 2.18초에 X=400 mm를 통과했다. X=580→650에 27.78초가 걸렸다. 왼쪽 30개 시연 중앙값은 6.09초다. 실측 X=650→825 동안 68틱 모두 송신 Y가 현재 Y보다 작았고, 실측 Y는 284.82→183.46 mm로 감소했다. 37.78초간 1,133회 모두 ACK, 닫힘 명령은 없었다. 종료 당시 가장 가까운 왼쪽 시연 첫 닫힘 지점과의 거리는 24.80 mm다. 사용자 확인 결과 파지에 실패했다. 실제 손잡이 좌표와 영상·관절 입력·누적 전 예측은 기록되지 않았다. [경로 그래프](../../tmp/act/runs/left-center-60datasets-v2-d8972519492c-lju2v1pd/field-20261223/trajectory.png) · [지표](../../tmp/act/runs/left-center-60datasets-v2-d8972519492c-lju2v1pd/field-20261223/summary.json)

같은 모델로 학습 시연의 관측 20틱을 재생했다. 정상 왼쪽 30개에서 실측 X=650→825에 해당하는 누적 목표 Y 변화는 −17.68~+19.45 mm, 이번 실물 기록은 −97.80 mm였다. 시연의 첫 닫힘 시각에 직전 그리퍼 명령이 열림인 입력으로 29/30회 닫힘을 예측했다. 정상 시연 재생과 실물 입력 간 차이의 원인 및 실제 손잡이 오차는 미확정이다. 저장된 입력만 다루는 [경로 분석](../../tmp/act/runs/left-center-60datasets-v2-d8972519492c-lju2v1pd/field-20261223/review.py)과 [시연 재생](../../tmp/act/runs/left-center-60datasets-v2-d8972519492c-lju2v1pd/field-20261223/replay_left.py)은 프로젝트 루트에서 배포용 PYTHONPATH와 .venv_deploy로 실행한다. [누적 재생 결과](../../tmp/act/runs/left-center-60datasets-v2-d8972519492c-lju2v1pd/field-20261223/replay_left.json)

**V2 왼쪽 정밀 진단 수집 및 재생.** 프로젝트 루트에서 `bash scripts/act/diagnose_left_v2.sh --check`로 가중치와 진입점을 확인한다. 현장 수집은 같은 명령에서 `--check`를 빼고 운전자가 직접 ARM한다. 기존 70초 상한, 속도 비율 0.10, 누적 0.01을 유지하고 `--basket-position left --trace-policy-inputs`로 두 카메라 정책 입력과 각 관절 위치·속도, 직전 그리퍼, 20개 원본 예측, 누적 목표 및 ACK를 남긴다. 영상은 정지 후 결과 입력을 거쳐 로컬 실행별 폴더에 저장한다. 추가 제어기 조회나 모델 변경은 없다. [실행 코드](../../scripts/act/diagnose_left_v2.sh) · [정지 후 자동 분석](../../tools/diagnostics/act_left_v2_trace.py) · [부모 모델의 과거 2,091개 송신 재현 검사](../../tmp/act/left-center-60-v2-diagnosis/parent-selftest.json)

왼쪽 시연 중 직전 20틱의 TCP 위치가 가까운 세 시연에서 입력별로 값을 가져와 누적 전후 목표 변화를 비교한다. 관측 조합과 실제 상황에 차이가 있어 입력별 민감도로 해석한다. 별도 참고 실험으로 epoch 120의 이전 현장 4·5번에 V2를 적용했다. cam2의 선반 영역을 동일한 왼쪽·가운데 영상으로 교체했을 때 두 관측에서 누적 Y 변화의 부호가 달랐다. [이전 기록 대조](../../tmp/act/runs/left-center-60datasets-v2-d8972519492c-lju2v1pd/field-20261223/history-audit/results.json) · [재현 코드](../../tmp/act/runs/left-center-60datasets-v2-d8972519492c-lju2v1pd/field-20261223/history-audit/offline.py)

**2026-12-23 16:13 · 사용자 V2 왼쪽 정밀 진단 1회 실패.** 37.68초, 1,123건 전부 ACK. 영상·관절 입력 재생으로 SDK XYZ를 축별 0.015 mm 이내로 재현했다. 7초 이후 919틱 중 875틱에서 같은 시각의 오래된 10개 목표와 최신 10개 목표가 서로 반대인 좌우 방향을 가리켰다. 카메라 2에서 손 주변만 왼쪽 시연으로 교체하면 21개 구간 모두 누적 Y가 증가했다. 이전 모델 재생 작업이 초반과 겹쳐 진입 속도에 영향을 줬을 수 있다. 지연 해소 후 30초 이상 정체가 이어졌다. 이후 진단 수집과 자동 분석에 상호 배제 잠금을 추가해 차단 동작과 오프라인 재현을 확인했다. [상세 보고서](../../tmp/act/left-center-60-v2-diagnosis/left.B2OhFM8G/report.md) · [시간 대조](../../tmp/act/left-center-60-v2-diagnosis/left.B2OhFM8G/timing.py) · [영역별 교체](../../tmp/act/left-center-60-v2-diagnosis/left.B2OhFM8G/compare_regions.py) · [같은 구동 대조](../../tmp/act/left-center-60-v2-diagnosis/left.B2OhFM8G/within_trial.py) · [바구니 위치 대조](../../tmp/act/left-center-60-v2-diagnosis/left.B2OhFM8G/basket/basket.py)

### 2026-12-23 · ACT 학습 속도 비교

**사전 벤치마크 완료, 검증한 조합을 표준 IL 학습의 기본값으로 채택.** 기존 [60개](../../tmp/act/runs/left-center-60datasets-d8972519492c-kTX4lgt9/run.json)와 [150개](../../tmp/act/runs/il-150datasets-d8972519492c-ITTZrV34/run.json)의 epoch 120과 원래 AdamW 상태를 읽어 배치 128, 기존 FP32 설정과 손실, 데이터·증강을 유지했다. 별도 [벤치마크](../../tmp/act/speed-study-20261223/bench.py)에서 GPU 대기와 입력 처리를 측정했다. 전송 중첩·고정값 재사용·지표 조회 지연과 읽기 전용 매핑에 ResNet-18 한정 NCHW 유지·융합 제한 컴파일을 더해 각각 840.7→988.1, 836.5→986.2샘플/초를 얻었다. 고정 가중치 12배치의 손실은 같았고 gradient 상대 L2 차이는 최대 5.24e-9였다. 기존 GPU 연산 경로와 비교한 실험으로 추론에는 변경이 없다.

기본 컴파일·channels_last·행렬곱 TF32는 수치 차이, CUDA Graph·fused AdamW·동시 학습은 작은 추가 이득으로 보류했다. 초기 Graph 캡처 실패와 재시도 결과도 남겼다. 전체 학습 수렴과 장기 재개, 실물 성능은 미검증이다. 본학습, 가중치 저장, 별칭 변경은 없었다. [조건·실행 명령과 상세 보고서](speed-study-20261223.md) · [속도](../../tmp/act/speed-study-20261223/throughput.csv) · [수치](../../tmp/act/speed-study-20261223/accuracy.csv) · [측정 자료](../../tmp/act/speed-study-20261223/evidence.zip)

**공용 실행기 적용 및 최소 호환성 확인.** [실행기](../../scripts/act/train.py)는 가중치와 상태 복원 후 [최적화](../../scripts/act/train_optimized.py)와 [읽기 전용 로더](../../scripts/act/train_mmap.py)를 학습 범위 안에서만 연결한다. CUDA 입력 전송 중첩, 고정 정규화 통계 검사와 상수 재사용, L1·KL의 지연 집계, 고정 BatchNorm 계수 사전 계산 및 NCHW 유지·융합 제한 백본 컴파일을 적용했다. 원래 ACT 정책을 저장하고 학습 모드는 별도 `training-runtime.json`에 기록한다. 신규 학습, 가중치 기반 Fine-tuning, 기존 상태 재개, [출발 구간 실험](../../scripts/act/startup_training.py)이 같은 선택을 공유한다. [CLI](../../scripts/bin/act)에서 `--training-mode original`을 지정하거나 `ACT_TRAINING_MODE=original`을 설정하면 이전 경로를 쓴다. [명령 예시와 적용 범위](../project/act.md#act-학습-실행-방식)

기존 `left-center-60datasets` epoch 120, AdamW 85,320스텝을 두 방식으로 복원했다. 동일한 128개 샘플 한 배치의 예측·총손실·L1·KL과 CUDA 난수 상태가 일치했다. gradient 상대 L2 차이 3.89e-9, 기존 정책의 246개 상태 키 엄격 로드와 오프라인 Action 출력 확인. 두 모드의 Hydra 설정이 일치했다. CPU에서 실행 모드 우선순위와 지표 집계·누적 스텝을 모의 검사했다. 옵티마이저 업데이트는 0회다. 통합 후 처리량은 다시 측정하지 않았다. [호환성 결과](../../tmp/act/training-runtime-check-20261223/result.json) · [검사 코드](../../tmp/act/training-runtime-check-20261223/check.py) · [CPU 회귀 검사](../../tests/test_act_train_runtime.py)

### 2026-12-23 · 60회 손잡이 좌표와 상대 위치 보조 학습

**별도 실험 구성 및 사전 검증.** `left-center-60datasets-v3`는 기존 60회 epoch 120에서 30에폭 추가, `left-center-60datasets-v4`는 같은 60회로 120에폭 신규 학습을 계획했다. 손잡이 정렬 실패를 조사하기 위해 cam2의 표식과 손가락 끝 중심 사이의 2D 상대 변위를 가시 구간에만 지도한다. [전용 실행기](../../scripts/act/handle_experiment.py)에서 `--aux off|handle|relative|both`를 고르며 기본은 off다. 기존 가속 학습은 그대로 사용한다. 추론에 보조 헤드는 필요 없다. 첫 화면 60개 표식 검출, 소량의 손가락 표본 및 CPU 모의 검사를 완료했다. 가림 구간의 라벨 품질, 전체 학습, 재개 및 로봇 성능은 미검증이다. [계획·실행 조건과 예상 시간](handle-ab.md) · [기존 벤치마크](speed-study-20261223.md) · [모의 검사](../../tmp/act/handle-ab-plan-20261223/checked.json)

**2026-12-23 17:33 KST · A만 독립 백그라운드 학습 시작.** [실행 기록](../../tmp/act/runs/left-center-60datasets-v3-d8972519492c-9gh3xhwh/run.json) · [부모 epoch 120](../../tmp/act/runs/left-center-60datasets-d8972519492c-kTX4lgt9/train/weights/capstone_act_rgb/left-center-60datasets/epoch-120/checkpoint.json) · [가속 설정](../../tmp/act/runs/left-center-60datasets-v3-d8972519492c-9gh3xhwh/checkpoints/training-runtime.json) · [시작 명령](../../tmp/act/handle-ab/launch-a.ouSKlBe0/launch.sh) · [소스 해시](../../tmp/act/handle-ab/launch-a.ouSKlBe0/source.sha256) · [진행 상태](../../tmp/act/runs/left-center-60datasets-v3-d8972519492c-9gh3xhwh/progress.json) · [로그](../../tmp/act/runs/left-center-60datasets-v3-d8972519492c-9gh3xhwh/train.log). 기존 60회 전체와 기존 ACT 손실을 유지했다. ACT·백본 학습률 3e-6, 별도 보조 헤드 1e-4, 새 AdamW, 30에폭 추가, 5에폭 간격 저장. [라벨 감사](../../tmp/act/runs/left-center-60datasets-v3-d8972519492c-9gh3xhwh/label-coverage.json)에서 손잡이 20,874개, 상대 위치 13,941개가 유효했다. 마지막 30틱에는 상대 위치 감독이 없다. 첫 시도는 Hydra의 기본 설정 탐색 실패로 업데이트 전에 종료했다. [오류 기록](../../tmp/act/handle-ab/launch-a.OCav9EFb/train.log). 실험 전용 설정 경로를 절대 경로로 수정해 새 실행에서 두 옵티마이저 모두 100스텝 이상 동작하고 유한한 손실을 기록했다. 정상 종료 후 [CPU 오프라인 검사](../../tmp/act/handle-ab/verify_finish.py)를 자동 호출한다. 완료·성능 검증은 대기 중이며 B와 실물 구동은 시작하지 않았다.

**2026-12-23 18:15 KST · A 학습과 자동 검사 완료.** 추가 21,330회 업데이트 후 누적 epoch 150을 저장했다. [검사 결과](../../tmp/act/runs/left-center-60datasets-v3-d8972519492c-9gh3xhwh/completion.json)에서 두 AdamW 상태와 기존 추론용 정책 로드, 학습 관측 6개의 출력 형식과 회전행렬을 확인했다. 별도 평가 시연과 실물 파지 성능은 확인하지 않았다.

**2026-12-24 02:55 KST · B 독립 백그라운드 학습 시작.** `left-center-60datasets-v4`는 A와 동일한 60회와 [같은 라벨](../../tmp/act/runs/left-center-60datasets-v4-d8972519492c-gqmo6y8u/label-coverage.json)을 사용해 처음부터 보조 학습한 결과를 비교한다. 기존 ACT 가중치나 옵티마이저 상태를 불러오지 않고 ResNet-18은 기존 ImageNet 가중치로 초기화했다. 배치 128, 120에폭 85,320회, 10에폭 간격 저장, ACT·백본 학습률 1e-5, 보조 헤드 1e-4, 손잡이와 상대 위치 손실 가중치 각각 0.002다. A와 가속 설정이 같고 두 옵티마이저가 25스텝까지 진행했을 때 세 손실이 유한했고 보조 헤드의 기울기가 0보다 컸다. A와 학습량과 학습률이 달라 초기화 효과만 분리할 수 없다. 공용 학습·추론 코드와 기존 가중치는 유지했다. [실행 기록](../../tmp/act/runs/left-center-60datasets-v4-d8972519492c-gqmo6y8u/run.json) · [가속 설정](../../tmp/act/runs/left-center-60datasets-v4-d8972519492c-gqmo6y8u/checkpoints/training-runtime.json) · [시작 명령](../../tmp/act/handle-ab/launch-b.1TKvSdwi/launch.sh) · [소스 해시](../../tmp/act/handle-ab/launch-b.1TKvSdwi/source.sha256) · [진행 상태](../../tmp/act/runs/left-center-60datasets-v4-d8972519492c-gqmo6y8u/progress.json) · [로그](../../tmp/act/runs/left-center-60datasets-v4-d8972519492c-gqmo6y8u/train.log) · [종료 후 CPU 검사](../../tmp/act/handle-ab/verify_finish_b.py)

**2026-12-24 05:42 KST · B 학습과 자동 검사 완료.** 120에폭, 85,320회 업데이트 후 [검사](../../tmp/act/runs/left-center-60datasets-v4-d8972519492c-gqmo6y8u/completion.json)를 통과했다. A와 같은 범위의 CPU 검사이며 실물 파지 성능은 미검증이다.

**2026-12-24 · 60회 모델 이름 통일.** A의 `il-60-both-a`를 [left-center-60datasets-v3](../../tmp/act/runs/left-center-60datasets-v3-d8972519492c-9gh3xhwh/left-center-60datasets-v3)로, B의 `il-60-both-b`를 [left-center-60datasets-v4](../../tmp/act/runs/left-center-60datasets-v4-d8972519492c-gqmo6y8u/left-center-60datasets-v4)로 변경했다. 각 별칭은 epoch 150과 120을 가리킨다. [이전 기록과 실행기](../../tmp/act/handle-ab/rename-v3-v4.xflz1933)를 보존했고 기존 실행 경로는 호환 링크로 남겼다. 새 경로에서 가중치 해시 일치와 CPU 정책 로드, 기존 중간 체크포인트의 재개 설정 일치를 확인했다. [실험 전용 실행기](../../scripts/act/handle_experiment.py)는 `--aux both`에서만 새 이름을 사용한다. 학습 재실행과 실물 구동은 하지 않았다.

**2026-12-24 · v3·v4 실물 정체와 시각 반응 진단 완료.** A·B 각 1회에서 X 334~336 mm 부근에 실측이 전진 목표를 추월했다. B의 최초 닫힘은 가장 가까운 시연 파지점에서 287.8 mm 떨어졌다. 이번 기록에 영상이 없어 부모·v2의 저장 입력과 같은 60회 시연으로 네 정책을 고정 재생했다. 손잡이 위치를 읽어도 왼쪽 세부 배치에 맞는 접근은 확인되지 않았다. 과거 소매 장면에서 해당 어두운 영역만 복원하면 네 정책 모두 닫힘에서 열림으로 바뀌었다. 실제 A·B의 사람 출입 시점과 원인은 미확정이다. 비정상 상승·닫힘을 우선 검토하고 누적 해제와 실물 적용은 보류한다. 분석은 독립 실행하며 학습·추론·가중치 변경과 실물 구동은 없었다. [결과와 재현 방법](handle-ab-diagnosis.md) · [실물 비교](../../tmp/act/aux-diagnosis-20261224/dynamics/summary.json) · [영상 대조](../../tmp/act/aux-diagnosis-20261224/vision.py) · [보조 특징 분해](../../tmp/act/aux-diagnosis-20261224/heads/projection.json) · [입력 및 결과 해시](../../tmp/act/aux-diagnosis-20261224/evidence.json)

**2026-12-24 · 상대 위치 누락 및 촬영 배치 진단 완료.** 60회 시연의 초기와 파지 직전은 기존 손끝 검색 높이와 조건으로 탈락했다. 별도 영상 검사로 2,344장 중 2,269장에 상대 좌표 후보가 나왔다. 0부터 센 시연 129→130 사이 원판이 영상상 2.09° 회전했고 같은 자세의 손목·손끝과 파지 좌표가 함께 달라졌다. 이후 배치로 추정한 변환은 이전 실물 6회의 손끝 투영 잔차 중앙값을 16.09→1.48 px로 줄였다. A·B의 실제 영상은 없고 다른 저장 입력에서 손끝 영역만 바꿔 전방 여유가 10.3–11.9 mm 감소함을 확인했다. 배치별 분리와 기준점 확인을 우선한다. 실제 설치 원인과 교정량은 미확정이어서 제어 보정·라벨 교체·학습·실물 적용은 하지 않았다. [분석과 개선 순서](label-camera-audit.md) · [재현 코드와 실행 방법](../../tmp/act/label-camera-audit-20261224/geometry/README.md) · [입력 경로 대조](../../tmp/act/label-camera-audit-20261224/pipeline/findings.md) · [시연별 결과](../../tmp/act/label-camera-audit-20261224/geometry/layout.png)

**2026-12-24 · v4 파지 후 개방 누락 진단, 오프라인 대조 완료.** [v4 epoch 120](../../tmp/act/runs/left-center-60datasets-v4-d8972519492c-gqmo6y8u/completion.json)과 기존 Temporal 0.01, 30 Hz, 속도·가속 비율 0.10/0.5에서 저장한 두 실행을 비교했다. 원본 태그는 모두 `left`이고 사용자 설명에 따라 [1차](../../tmp/act/field-infer-lc60-v4-temporal.ey21G0IK/action-tcp.json)는 왼쪽 구역 가운데, [2차](../../tmp/act/field-infer-lc60-v4-temporal.ki7P0dy2/action-tcp.json)는 왼쪽 구역 왼쪽으로 구분했다. 1차는 42.75초에 0.528로 개방했고 2차는 놓는 구간에서 최대 0.166으로 70초까지 파지를 유지했다. 2차에는 16–19프레임 뒤의 개방 예측만 간헐적으로 나타났다. 2차 최고점에 기여한 20프레임에서 cam1만 1차 개방 구간으로 교체하면 0.511, 반대로 교체하면 0.150이었다. 한 위치당 한 번이고 이후 두 구간의 교체 점수는 0.5 미만이라 cam1에 대한 민감성만 확인했다. 물리 원인은 미확정이며 위치 기반 개방이나 임계값 변경은 적용하지 않았다. 원본 로그·가중치·추론 코드를 유지했다. [비교 화면](../../tmp/act/v4-release-20261224/report.html) · [CPU 재생](../../tmp/act/v4-release-20261224/replay.py) · [입력별 결과](../../tmp/act/v4-release-20261224/replay.json) · [영상 영역 대조](../../tmp/act/v4-release-20261224/regions.py) · [결과](../../tmp/act/v4-release-20261224/regions.json)

**2026-12-24 · v4 공구를 넣은 바구니 개방 비교.** 선반 영상에서 시작부터 공구가 보이는 [16:57 성공](../../tmp/act/field-infer-lc60-v4-temporal.MMjbzkoB/action-tcp.json)과 [16:58 실패](../../tmp/act/field-infer-lc60-v4-temporal.TIbEYF7q/action-tcp.json)를 같은 v4 epoch 120, Temporal 0.01, 속도·가속 비율 0.10/0.5에서 비교했다. [16:55](../../tmp/act/field-infer-lc60-v4-temporal.THA8Fx2B/action-tcp.json)는 운반 후 내용물이 바뀌어 두 조건 대조에서 제외했다. 성공은 43.09초에 개방 점수 0.50173, 실패는 놓는 구간 최대 0.28335였다. 두 실행에서 각각 43.09초에 가장 가까운 시점까지의 20프레임을 CPU로 재생하고 cam1만 서로 교체했다. 성공 쪽 점수는 0.5014→0.0873, 실패 쪽은 0.0761→0.4624였다. 두 실행에서 공구가 보인다는 사실만으로 성공 여부를 설명할 수 없다. 영상 입력에 민감하지만 무게와 자세의 영향은 분리하지 못했다. 제어·가중치 변경 없이 [오프라인 비교](../../tmp/act/v4-release-20261224/tool_compare.py)와 [점수](../../tmp/act/v4-release-20261224/tool_compare.json)를 기록했다.

**2026-12-24 · v4 손잡이 중앙 정렬과 개방 시점 비교.** 공구를 넣고 시작한 세 실행을 비교했다. [17:00](../../tmp/act/field-infer-lc60-v4-temporal.fV01y93T/action-tcp.json)은 개방 직전부터 해당 시점까지 cam1 20프레임에서 손가락 묶음과 손잡이의 가로 중심 차이가 약 1px였다. 실측 Y > 700, Z < 575 mm 첫 진입 후 1.44초 만에 개방했다. [16:58](../../tmp/act/field-infer-lc60-v4-temporal.TIbEYF7q/action-tcp.json)은 최고 점수 시점까지 약 5px로 미개방, [16:57](../../tmp/act/field-infer-lc60-v4-temporal.MMjbzkoB/action-tcp.json)은 약 5.5px로 8.98초 후 개방했다. 운반 후 224×224 영상의 투영 차이이며 실제 접촉점이나 중앙 파지의 인과 효과는 미확정이다. 같은 v4와 Temporal 0.01을 유지하고 제어 변경 없이 기록만 비교했다. [장면 비교](../../tmp/act/v4-release-20261224/centering.html) · [분석](../../tmp/act/v4-release-20261224/centering.py) · [측정](../../tmp/act/v4-release-20261224/centering.json)

**2026-12-24 · 기존 150회 시연의 개방 학습과 현장 미개방 대조.** [IL-version1](../../tmp/act/datasets/d8972519492c/manifest.json) 150회 모두 닫은 뒤 한 번 열었다. 추가 90회는 오른쪽과 두 중간 구역에서 출발했다. [v4](../../tmp/act/runs/left-center-60datasets-v4-d8972519492c-gqmo6y8u/completion.json)와 [il-150datasets](../../tmp/act/runs/il-150datasets-d8972519492c-ITTZrV34/run.json)의 epoch 120을 Temporal 0.01로 CPU 재생했다. 직전 명령을 닫힘으로 고정했을 때 시연의 개방 명령 프레임에서 0.5를 넘긴 횟수는 v4 학습분 58/60, 미학습분 63/90, 150회 모델 학습분 102/150이었다. 6프레임 전에는 각각 0, 52, 1회였다. 이 비교로 실물 성공률이나 데이터 수만의 효과를 추정할 수 없다. v4 현장 입력 5건에서 미개방 2건은 150회 모델도 놓는 구간 최고 0.211과 0.450에 그쳤다. 시작 회전 문제로 150회 모델의 실물 보류를 유지하고 현재 배치의 왼쪽 파지 편차와 개방 복구 사례를 우선 검토한다. 제어·가중치 변경 없이 [비교표와 시연별 영상](../../tmp/act/v4-release-20261224/compare150.html)을 기록했다. 프로젝트 루트에서 [재생 스크립트](../../tmp/act/v4-release-20261224/reproduce150.sh)를 `bash tmp/act/v4-release-20261224/reproduce150.sh`로 실행한다. [현장 기록 대조](../../tmp/act/v4-release-20261224/field150.py) · [시연 재생](../../tmp/act/v4-release-20261224/release150.py) · [150회 모델](../../tmp/act/v4-release-20261224/fit150.py) · [위치·자세 비교](../../tmp/act/v4-release-20261224/coverage150.py)

### 손잡이·손끝 상대 위치를 Action에 연결하는 선택 실험

**2026-12-24 · 구현과 CPU 검사 완료, 본학습·실물 미검증, 기본 적용 보류.** [기존 v3·v4](handle-ab.md)에서 두 접근 구간의 상대 라벨이 전부 누락됐고 보조 출력이 추론 경로에서 빠졌다. [동일한 60회](../../tmp/act/runs/left-center-60datasets-d8972519492c-kTX4lgt9/source_manifest.json)에서 [기존 FK 투영](../../scripts/act/guided_projection.py)과 [영상 검출](../../scripts/act/guided_detection.py)을 결합해 [별도 라벨](../../tmp/act/handle-guided/labels-60.npz)을 만들었다. 첫 닫기 관측까지 상대 라벨 13,941→18,764개, 초기 0→539/544개, 직전 1초 0→1,737/1,800개다. 가림 가능성과 저신뢰 후보를 구별하고 영상 근거가 부족한 좌표는 제외했다. [생성기](../../scripts/act/guided_labels.py) · [구간별 결과](../../tmp/act/handle-guided/coverage.json)

[선택 모듈](../../scripts/act/guided_action.py)이 현재 cam2에서 예측한 두 좌표와 신뢰도를 기존 ACT 상태 토큰에 반영한다. [학습기](../../scripts/act/guided_experiment.py)는 `python -B -m scripts.act.guided_experiment A` 또는 `B`로 계획만 확인하며 `--execute`로 활성화한다. A는 [60회 epoch 120](../../tmp/act/runs/left-center-60datasets-d8972519492c-kTX4lgt9/train/weights/capstone_act_rgb/left-center-60datasets/epoch-120/checkpoint.json) 기반, B는 새 ACT다. 공용 IL과 기존 가속·추론은 유지한다. 전용 가중치는 [일반·누적 전용 로더](../../scripts/act/infer_guided.py)가 필요하다. 보조 정답 변경 시 행동 차이 0, 예측 두 좌표의 독립 변화 시 각각 TCP 변화와 역전파를 확인했다. 초기 영향은 작고 파지 성능은 미확인이다. 업데이트 0회, 새 모델 등록과 실물 Trace 없음. [설계·사용·복귀 및 한계](handle-guided.md) · [CPU 검사 결과](../../tmp/act/handle-guided/offline-check.json) · [이전 현장 기록](handle-ab-diagnosis.md)

### 2026-12-24 · 무작위 ACT·RGB 초기화와 손잡이 좌표 입력 비교

**독립 실행 3건, 순차 학습.** 기존 150회 정책의 179° 회전 수렴 재발 여부를 검사하고 추가 좌표 입력의 영향을 비교한다. [60회 분할](../../tmp/act/act-series-20261224.ZfXtbx6W/snapshot/60/splits.tsv)로 [left-center-60datasets-v5](../../tmp/act/runs/left-center-60datasets-v5-d8972519492c-xotl5p20/run.json)를 학습한 후, [같은 150회 분할](../../tmp/act/act-series-20261224.ZfXtbx6W/snapshot/150/splits.tsv)로 [il-150datasets-v2](../../tmp/act/runs/il-150datasets-v2-d8972519492c-kpxyj6a3/run.json)와 [il-150datasets-v3](../../tmp/act/runs/il-150datasets-v3-d8972519492c-fjfjoy2h/run.json)를 차례로 학습한다. 1·3번에만 학습 시연으로 적합한 [FK·영상 라벨](../../scripts/act/series_labels.py)과 현재 영상의 예측 좌표를 상태 토큰에 더하는 선택 기능을 쓴다. 2번은 기본 IL이다. 기존 모델에 영향을 주지 않도록 새 폴더와 데이터 사본을 사용한다.

세 모델 모두 부모 가중치 없이 ResNet18과 ACT를 시드 0으로 초기화한다. 위치별 27회 학습과 3회 검증, 120에폭, 배치 128, AdamW 전체 학습률 1e-5, 드롭아웃 0.1, 청크 20, L1 + 10 × KL 및 기존 가속을 사용한다. WACO·출력 보정은 적용하지 않는다. 10에폭 간격 체크포인트에서 공통 검증 손실 및 회전 오차로 선정한다. 반회전 재발 또는 최종 검증 실패 시 별칭 등록과 프로젝트 실물 추론을 차단한다. 독립 테스트 및 실물 평가는 미실시다. [실행·로그·검증 기준·일반 및 누적 명령](series-20261224.md) · [고정 설정](../../tmp/act/act-series-20261224.ZfXtbx6W/config/config.yaml) · [순차 실행기](../../scripts/act/series_queue.py) · [자동 기록 경로](../../tmp/act/act-series-20261224.ZfXtbx6W) · [차단 검사](../../scripts/act/series_gate.py)

**2026-12-25 · 60회 v5의 개방 누락 질문, 오프라인 대조.** [실물 1건](../../experiments/trials/df95f2322f354da592a8937cf67dfaec.json)은 사용자 종료 후 N으로 분류돼 제어 기록이 없다. 사용자가 바구니를 내려놓은 뒤 손이 열리지 않은 채 중간으로 복귀하고 재접근했다고 보고했다. [v5 epoch 120](../../tmp/act/act-series-20261224.ZfXtbx6W/model1/selection.json)으로 검증 시연 6개에서 개방 전 4초부터 첫 개방 명령까지 726틱과 [기존 v4 실행 5건](../../tmp/act/v4-release-20261224/field150.json)의 놓기 구간 2,575틱을 고정 재생했다. 각 구간에 앞선 19틱을 포함해 Temporal 0.01을 재현했다. 상대 위치 입력만 0으로 두면 누적 개방 점수의 최대 변화는 0.000225, TCP 목표 위치 차이는 최대 0.021 mm 이내였다. 이때와 두 좌표를 함께 뺐을 때 모두 개방 판정 변화는 0/3,301이었다. 좌표 학습이 공유 특징에 남긴 간접 효과는 분리하지 못했다. [재생 코드](../../tmp/act/v5-release-20261225/replay.py) · [행동 대조](../../tmp/act/v5-release-20261225/results.json)

검증 6개에서 개방 시점에 같은 영상과 관절값으로 직전 명령만 닫힘에서 열림으로 바꾸면 첫 슬롯 원점수가 모두 약 0에서 약 1로 바뀌었다. 닫힘 입력에서 마지막 슬롯은 6개 모두 약 1이었다. 실제 시연의 개방 시점까지 누적 점수 0.5를 넘긴 경우는 2개였다. 이후 시연 영상·관절을 그대로 쓰고 직전 명령만 닫힘으로 고정하면 추가 3개에서 1·8·10틱 뒤 기준을 넘겼다. 이때 영상은 이미 개방 동작을 포함할 수 있다. 실제 로봇이 개방 명령을 보냈는지는 확인할 수 없다. 다음 실패 시 F로 제어 기록을 남겨 누적 개방 점수, 전송과 팔 복귀 시각을 비교한다. 학습·추론·제어 변경 없음. [직전 명령 비교](../../tmp/act/v5-release-20261225/prev_command.py) · [결과](../../tmp/act/v5-release-20261225/prev_command.json) · [전환 시점 확인](../../tmp/act/v5-release-20261225/timing.py) · [결과](../../tmp/act/v5-release-20261225/timing.json)

**2026-12-25 · il-150datasets-v3 epoch 110, L4 현장 기록 3건 대조.** 같은 Temporal 0.01, 30 Hz, 0.10/0.5 조건에서 [1회](../../experiments/trials/8c7fc28b30934578a706789c790df1ad.json)·[2회](../../experiments/trials/1597d27780244affb58118da1f30f758.json)·[3회](../../experiments/trials/1d84c6eec06e4e3fa1b2b6a87d51c0b9.json) 모두 사용자 메모상 운반·놓기 완료, 공식 결과는 F다. 개방 명령 전송은 제어 시작 후 38.73·37.74·38.37초, 누적 점수는 0.548·0.630·0.561이었다. 1·3회는 손잡이 옆 파지 보고가 있었고 최초 닫힘 시 TCP Y는 349.52·349.50 mm로 2회의 333.24 mm와 약 16.3 mm 차이가 났다. 같은 L4 안에서 실제 표식 중심을 확인할 영상이 없어 정렬 오차는 미확정이다.

2회는 개방 19.87초 후 제어 57.61초에 오른쪽 Y −412.84 mm에서 재닫힘이 전송됐다. [훈련 분할](../../tmp/act/act-series-20261224.ZfXtbx6W/snapshot/150/splits.tsv)의 오른쪽 62번 최초 닫힘 위치까지 XYZ 거리는 6.34 mm였다. 135개 학습 시연은 모두 닫기·열기 한 번씩이고 개방부터 마지막 관측까지 중앙값 9.20초, 최대 13.17초였다. [현재 제어 루프](../../external/neuromeka-il/deploy/middle_level_controller/act_il/controller.py#L98)에는 이 모델의 개방 후 복귀 완료 판정이 없다. 1·3회는 개방 9.35·12.12초 후 수동 종료돼 이후 재발 여부는 알 수 없다. 완료 후 재접근 차단을 우선 검토한다. 실제 오른쪽 선택 원인은 미확인이다. 기존 채점·모델·제어는 유지했다. [재현 코드](../../tmp/act/il150-v3-l4-20261225/check.py) · [정량 결과](../../tmp/act/il150-v3-l4-20261225/summary.json)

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
| WACO 및 작업 공간 정합 | 2026-12-24 · 향후 과제로만 기록. [촬영 배치 차이](label-camera-audit.md)에 대해 WACO(World-Anchored Canonicalization, arXiv 2611.24360), 기준 마커와 RGB-D를 검토 대상으로 둔다. 카메라와 로봇 베이스 변화를 분리하고 영상·관측·TCP Action 일관성, 30 Hz 지연 및 실패 시 정지 조건을 검증한 뒤 채택 여부를 판단한다. 이번 라벨 작업은 과거 고정 계수만 재사용했다. 공간 정합과 좌표계 변환은 미구현이다. |
| v5-b 운영 채택 | 초기 후진 감소를 실물에서 확인했다. 전체 작업에서 운반 실패 2회가 보고돼 기본 채택을 보류한다. |
| 전체 Pick & Place 반복 안정성 | v4-a의 작업 완료와 위치별 성공 편차가 보고됐다. 실행별 위치·성공 여부·중단 사유, 정체 시 실측 관절과 제어기 상태를 연결해 차이를 확인해야 한다. |
| 첫 목표 제거·역방향 차단·Home 고정·`z=0` 경로 직접 학습 | 미구현·보류. 출발 위치 손실 실험은 공식 posterior forward를 사용한다. |

## 2026-12-24 · 실물 정량 평가 field-v1

- **상태**는 선택 기능 구현 및 오프라인 검증 완료, 실물 미검증이다. 모델과 조건별로 분산된 기록을 [통합 보고서](../../EXPERIMENT_RECORD.md)에서 비교하기 위해 도입했다. 기존 결과는 이관하지 않는다. 신규 가중치나 학습 Run을 만들지 않는다.
- [기본 ACT](../../scripts/act/infer.py)와 [Temporal](../../scripts/act/infer_temporal.py)에 `--experiment [--zone L5]`를 추가한다. 기존 정책, RGB 전처리, SDK 순서와 ARM·정지 절차를 유지한다. [모델 식별](../../scripts/act/experiment_model.py), [추론 설정과 환경](../../scripts/act/experiment_context.py), [종료 후 채점](../../scripts/act/experiment_record.py), [NPZ](../../scripts/act/experiment_trace.py), [원본 저장](../../scripts/act/experiment_store.py), [자동 집계](../../scripts/act/experiment_report.py)를 공유한다. 상세 JSON·영상·추가 SDK 진단은 별도 실행으로 유지한다.
- [v4 체크포인트](../../tmp/act/runs/left-center-60datasets-v4-d8972519492c-gqmo6y8u/left-center-60datasets-v4)와 고정 합성 입력 25개를 CPU에서 비교했다. 기본과 Temporal 각각 기록 유무에 따른 TCP·그리퍼 출력 최대 절대차는 0이었다. [모의 장비 테스트](../../tests/test_act_experiment_record.py)에서 첫 송신까지의 SDK 순서, 명령 거절, 해제 후 채점, 중복 방지와 복구를 확인했다. 실물 지연·성공률은 아직 측정하지 않았다.
- [과거 Trace 표본](../../tmp/act/field-infer-lc60-v4-temporal.ki7P0dy2/action-tcp.json) 등 4건의 [메모리 변환](../../tools/diagnostics/act_experiment_size.py) 평균은 0.572 MiB였다. 전체 필드를 채운 합성 Temporal 2,100주기는 0.756 MiB였다. 지정한 저장량과 제어 경로 분리 조건을 오프라인에서 충족해 선택 기능으로 두었다. 제어 중 강제 종료 시 미저장 프레임 유실 가능성이 있다. [실행·복구 및 측정 조건](experiment-record.md)과 [지표 정의와 한계](experiment-metrics.md)를 참조한다.

### 2026-12-25 · 실패 사유 한글 입력과 정정

- 실패 26건을 JSON에서 다시 렌더링했을 때 두 표에 원문이 유지됐다. 기존 터미널 입력에서 한글 삭제 시 UTF-8 손상과 방향키 제어 문자 유입을 가상 터미널에서 재현했다. 과거 입력 과정은 기록하지 않아 개별 누락의 원인은 확정할 수 없다.
- [종료 후 채점](../../scripts/act/experiment_record.py)에 한글 줄 편집과 저장 전 확인을 적용했다. [정정 명령](experiment-record.md#실패-사유-정정)은 [저장소](../../scripts/act/experiment_store.py)에 이전 문장을 보존한다. [M3 Trial 001](../../experiments/trials/0317f4ac462e40da800544060541d49d.json)은 사용자가 보고서에 고쳐 둔 150개 문구로 일치시켰다.
- [오프라인 테스트](../../tests/test_act_experiment_record.py) 포함 평가 관련 43건 통과. 배포·시스템 Python에서 한글 편집과 재확인을 검증했다. 실제 입력기 조합과 실물 구동은 미검증이다. 기본·Temporal 제어 및 판정 기준은 유지한다. 기존 소스 해시 집계 규칙에 따라 이후 실행은 새 추론 설정 번호를 받을 수 있다.
