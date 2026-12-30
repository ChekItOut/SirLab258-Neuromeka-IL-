# 손잡이와 손끝의 상대 위치를 사용하는 선택형 ACT

2026-12-24 KST · [실험 레지스트리](experiment_registry.md) · [이전 보조 학습](handle-ab.md) · [현장 진단](handle-ab-diagnosis.md) · [라벨과 카메라 진단](label-camera-audit.md)

**라벨 복구와 CPU 연결 검사까지 완료했다.** 기존 IL, v3·v4, 공용 학습 가속과 추론 진입점은 그대로다. 이 실험을 학습하려면 전용 진입점에서 명시적으로 실행해야 한다. 본학습, 실물 평가, 모델 등록은 하지 않았다.

## 적용 데이터와 결과

[IL-version1 d8972519492c의 고정 스냅샷](../../tmp/act/runs/left-center-60datasets-d8972519492c-kTX4lgt9/source_manifest.json)에서 기존 v3·v4와 같은 왼쪽 30회, 가운데 30회만 사용했다. [분할표](../../tmp/act/runs/left-center-60datasets-d8972519492c-kTX4lgt9/splits.tsv)의 0–59번 총 91,079행을 보존했다. 첫 닫기 명령 시점에는 관측이 명령보다 앞서므로 해당 관측까지 좌표를 부여했다.

| 상대 위치 라벨 구간 | 전체 | 기존 유효 | 새 유효 | 새 유효율 |
|---|---:|---:|---:|---:|
| 첫 닫기 명령 관측까지 | 20,905 | 13,941 | 18,764 | 89.8% |
| 초기 접근 X 315 mm 이상 345 mm 미만 | 544 | 0 | 539 | 99.1% |
| 첫 닫기 직전 30틱 | 1,800 | 0 | 1,737 | 96.5% |
| 첫 닫기 직전 21틱 | 1,260 | 0 | 1,260 | 100% |
| 첫 닫기 명령 관측 | 60 | 0 | 60 | 100% |
| 그 이후 | 70,174 | 0 | 0 | 적용 구간 밖 |

구간이 겹친다. 전체 복구량은 **상대 위치 4,823개, 손잡이 31개**다. 손잡이 유효 행은 20,874개에서 20,905개가 됐다. 기존 유효 좌표 값은 모두 동일하다. 새 쌍의 가중치는 보수적으로 낮췄다. 전체 상대 위치 가중치 합은 17,192다. 유효율은 라벨을 부여한 비율이며 실제 접촉점 정확도와 파지 성공률은 별도 지표다.

[원본 라벨](../../tmp/act/handle-ab/labels-60.npz) · [별도 생성본](../../tmp/act/handle-guided/labels-60.npz) · [구간별 결과와 입력·코드 SHA-256](../../tmp/act/handle-guided/coverage.json) · [오프라인 검사 결과](../../tmp/act/handle-guided/offline-check.json)

## 좌표를 복구한 기준

1. [라벨 생성기](../../scripts/act/guided_labels.py)가 원본 목록과 시각 파일, 기존 라벨, 순서, 관절값, 명령 전환을 대조한다. 복구 대상과 각 시연의 처음·닫기 시점에서 cam2 원본을 224×224로 축소한 결과가 학습 영상과 같은지 확인한다.
2. [FK 투영](../../scripts/act/guided_projection.py)은 실측 관절과 [기존 기구학 파라미터](../../tmp/act/ga12-investigation-kinematics.json), [이전 진단의 고정 계수](../../tmp/act/label-camera-audit-20261224/geometry/fit.json)를 사용한다. 해당 시연을 제외한 5분할 중 `episode % 5`에 대응하는 mode 2 계수로 열린 손끝 중심을 추정한다. cam2 수신 시각에서 분할별 약 40–42 ms를 빼고 현재까지 관측한 3D 점 사이에서 보간한다. 미래 관절, 목표 관절과 TCP 명령을 사용하지 않는다. 다른 촬영 배치에 맞추는 공간 정합은 수행하지 않는다.
3. [영상 검출](../../scripts/act/guided_detection.py)에서 기존 빨간 표식 검출이 실패하면 3×3 열림 연산 후 원래의 막대·색·형상 조건과 첫 프레임 중심 5 px 이내 조건을 다시 검사한다. 기존 손잡이 가중치는 1, 복구본은 0.5다. 손잡이만 확인한 프레임에도 손잡이 감독을 유지한다.
4. FK는 손끝 탐색 영역 선택과 후보 검증에 쓴다. 기존 검출 누락분은 하단과 손잡이 위쪽을 구분해 서로 분리된 네 손끝을 찾는다. 단일 검은 막대는 배제한다. 여러 밝기 기준 중 최소 두 기준에서 네 끝이 확인되고 좌표 변화가 축별 3 px 이하여야 한다. 복구한 표식에 기존 손끝 검출을 재사용한 20개도 별도 구분했다.
5. 학습 라벨은 cam2 원본 640×480 영상의 빨간 표식 중심 `uv`와 `delta = 표식 중심 − 네 손끝 윗점의 평균`이다. 두 좌표를 각각 (639, 479)로 나눈다. FK만으로 좌표를 채우지 않는다. 상대 가중치는 손잡이 가중치와 기존 1 또는 복구 0.75 중 작은 값이다. FK와 영상의 차이가 5 px를 넘으면 절반으로 낮추고 8 px를 넘으면 제외한다. 이전 유효 쌍의 차이 중앙값 1.77 px, 95백분위 4.75 px를 참고한 실험 기준이다.
6. `uv_reason`, `delta_reason`, `uv_weight`, `delta_weight`, `fk_residual_px`를 행별로 저장한다. 잔차 −1은 비교할 후보가 없는 경우다. 채택된 18,764쌍의 잔차 중앙값은 1.95 px, 95백분위는 4.91 px다. FK가 선별에도 쓰여 이 수치는 독립 정확도 검증에 쓸 수 없다.

**제외한 2,141행** 중 1,419행은 손잡이와 겹쳤을 가능성, 684행은 화면 경계에서 손끝 일부가 잘릴 위험이 있다. 한 밝기 기준에서만 검출된 18행, 네 손끝 근거가 없는 3행, FK 차이 8 px 초과 17행도 구분했다. 초기 누락 5행은 모두 FK 불일치, 직전 30틱 누락 63행은 겹침 후보 62행과 단일 기준 검출 1행이다. 중심이 화면 안에 있어도 손가락 일부는 잘릴 수 있다. 개별 프레임의 실제 가림 여부는 미확정이다.

## ACT가 좌표를 사용하는 경로

v3·v4에서는 손잡이와 상대 위치를 맞히는 보조 손실이 공유 영상 특징에 영향을 주었고 추론에서 좌표 출력이 빠졌다. [새 모듈](../../scripts/act/guided_action.py)은 ACT가 이미 계산한 cam2의 7×7 특징을 사용한다. 이미지 백본을 다시 실행하지 않는다.

- 1×1 합성곱과 공간 softmax의 기댓값으로 표식과 손끝 중심을 각각 예측한다. 두 점의 차이로 상대 위치를 구한다. 평균 영상 특징에서 두 감독 신호의 사용 가능성 점수도 각각 예측한다.
- `[(uv − 0.5) × sigmoid(s_uv), delta × sigmoid(s_delta)]`를 편향 없는 선형층으로 512차원으로 변환해 기존 로봇 상태 토큰에 더한다. ACT Encoder와 Decoder를 통과하므로 전체 Action Chunk 생성과 행동 손실의 역전파 경로에 두 예측값이 들어간다. 새로운 파라미터는 4,098개다. 초기 투영은 ±0.01 균등분포로 작게 시작해 부모 정책의 초기 변화를 제한한다.
- 학습과 추론 모두 현재 cam2 예측값을 쓴다. FK, 정답 라벨, 가중치, 시연 번호, 닫기 시점, 미래 Action은 좌표 추정기에 넣지 않는다. 기존 ACT의 학습용 CVAE 잠재변수도 좌표 추정기에서 분리했다. 기본 cam1·cam2, 관절 위치·속도·직전 그리퍼 명령, Absolute TCP, Rotation 6D, 청크 20, 일반 10개 소비, 누적 0.01 및 30 Hz 제어 경로는 유지했다. 제어기 출력에 위치 보정을 더하지 않는다.
- [선택 학습기](../../scripts/act/guided_experiment.py)는 모든 기존 표본의 ACT 손실 `L1 + 10 × KL`을 유지한다. 각 좌표 손실에는 유효 행별 Smooth L1(β=0.05)에 해당 가중치를 곱해 유효 행 개수로 나눈 뒤 각각 0.002를 곱한다. 무효 행은 좌표 회귀에서 빠진다. 가용성 점수에는 두 가중치를 목표로 BCEWithLogits를 적용한다. 모든 행에 적용되므로 초기 계수는 0.0001로 작게 설정했다. 첫 닫기 이후에는 좌표 감독을 끄고 가용성 목표를 0으로 둔다. 점수는 해당 시점의 학습 라벨 사용 가능성을 나타내며 물리적 가시성이나 안전을 보장하지 않는다.

## 사용과 복귀

아래 두 명령은 기존 자료와 설정을 검사하고 계획만 출력한다.

```bash
cd /home/sirlab2/minseo/capstone_act
source scripts/act/workspace.sh
act_check_commit
BASE="$ACT_WORK/runs/left-center-60datasets-d8972519492c-kTX4lgt9"
export PYTHONPATH="$ACT_ROOT:$BASE/train:$BASE/train/nrmk_il/src"
export OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1
"$ACT_VENV/bin/python" -B -m scripts.act.guided_experiment A
"$ACT_VENV/bin/python" -B -m scripts.act.guided_experiment B
```

| 향후 실행 계획 | 초기화 | ACT와 백본 학습률 | 에폭 / 업데이트 | 저장 간격 |
|---|---|---:|---:|---:|
| A · `left-center-60datasets-guided-ft` | [기존 60회 epoch 120](../../tmp/act/runs/left-center-60datasets-d8972519492c-kTX4lgt9/train/weights/capstone_act_rgb/left-center-60datasets/epoch-120/checkpoint.json) | 3e-6 | 추가 30 / 21,330 | 5에폭 |
| B · `left-center-60datasets-guided-scratch` | 기존 ImageNet 백본과 새 ACT | 1e-5 | 120 / 85,320 | 10에폭 |

- 위 ID는 계획에만 있다. 실제 학습 시 해당 명령에 `--execute`를 붙인다. 재개 시 같은 계획에 `--resume "$CKPT" --execute`를 사용한다. 데이터, 라벨 해시, 설정과 저장 형식을 대조한다. 원본 v3·v4의 보조 헤드를 가져오지 않는다.
- 배치 128, 에폭당 711회, 기존 증강·FP32·`optimized` 경로를 유지한다. 새 모듈만 기존 AdamW의 별도 파라미터 그룹에 학습률 1e-4로 추가한다. 실행별 `$ACT_WORK/runs/<모델 ID>-d8972519492c-<고유 ID>/`에 `run.json`, `progress.json`, `exit-code`, `checkpoints/{training-runtime.json,train-metrics.csv,guided-metrics.csv,epoch-*}`를 남긴다. 체크포인트는 `model.handle_guidance.*`를 포함하며 부가 학습 상태는 `training_state.pt`에 저장한다.
- 이미 생성한 라벨은 기본 경로에서 읽는다. 재현 시 `"$ACT_VENV/bin/python" -B -m scripts.act.guided_labels --output-dir "$ACT_WORK/handle-guided-recheck"`처럼 새 경로를 지정한다. 기존 결과가 있으면 중단한다. 대체 파일은 `--labels "$ACT_WORK/handle-guided-recheck/labels-60.npz"`로 지정한다.
- [전용 추론](../../scripts/act/infer_guided.py)은 향후 전용 가중치에만 사용한다. 기존 deploy용 `PYTHONPATH="$ACT_ROOT:$ACT_IL_REPO/deploy:$ACT_IL_REPO/train/nrmk_il/src"`와 `.venv_deploy/bin/python -B -m scripts.act.infer_guided "$CKPT"`에 기존 필수 `--duration` 및 추론 옵션을 사용한다. 일반 모드가 기본이며 `--temporal`을 추가하면 누적 모드다. 기존 가중치는 전용 로더에서 거부된다. 기존 IL로 복귀하려면 공용 학습·추론 진입점과 원래 체크포인트를 사용한다. 설정 복원이나 파일 교체는 필요 없다.

## 최소 검증과 한계

같은 학습 환경에서 아래 검사를 재현한다. [CPU 검사기](../../tools/diagnostics/guided_action_check.py)는 임시 디렉터리에만 미학습 가중치 묶음을 만들고 [배포 검사기](../../tools/diagnostics/guided_deploy_check.py)를 별도 CPU 프로세스로 호출한 뒤 정리한다.

```bash
"$ACT_VENV/bin/python" -B -m unittest discover -v -s tests -p 'test_guided*.py'
"$ACT_VENV/bin/python" -B -m tools.diagnostics.guided_action_check
```

- [투영](../../tests/test_guided_projection.py)·[라벨](../../tests/test_guided_labels.py)·[Action 연결](../../tests/test_guided_action.py) 9개, 기존 학습 런타임 2개, 모의 추론 8개 통과. 전체 20,905개 투영은 과거 고정 결과와의 최대 거리가 4×10⁻¹⁰ px 미만이었다. 미래 관절을 바꿔도 이전 투영이 유지됐다.
- 원본 epoch 120과 초기화한 모듈로 0번 시연 14·406·408틱을 CPU에서 검사했다. 실제 mmap 표본과 최적화 학습의 손실 계산 함수를 사용했다. 정답 보조 라벨만 0으로 바꾸고 잠재변수 난수를 고정하자 Action 최대 차이는 0이었다. 같은 영상에서 학습용 posterior 사용 여부에 따른 좌표·점수 차이도 0이었다.
- 첫 정규화 TCP 위치 합에서 손잡이와 상대 위치로 전달된 기울기 노름은 각각 3.55×10⁻⁴, 4.39×10⁻⁴였다. 배포 역정규화는 미분을 끄므로 추론은 독립적인 입력 변화로 검사했다. 고정 영상에서 예측 u 또는 Δu만 각각 0.05 올리자 첫 TCP의 축별 최대 변화는 각각 0.00256 mm, 0.00185 mm였다. 초기 영향은 작으며 실제 학습 후 좌표 의존성과 방향의 적절성은 미검증이다.
- 엄격한 정책·옵티마이저 상태 재로딩과 저장 영상 두 프레임의 배포용 일반·누적 첫 Action 일치를 확인했다. 일반은 모델 1회, 누적은 2회 호출됐다. 업데이트는 0회다. GPU 가속 실행, 실제 학습 중 재개, 30 Hz 지연, 정체 개선 및 파지 성공률은 확인하지 않았다.
- 다음 평가에서는 같은 관측에서 새 입력을 켠 경우와 0으로 둔 경우의 접근 방향, 손잡이 정렬 오차, 후진 빈도와 닫기 시점을 비교한다. 카메라·로봇 배치 차이, 가림 구간의 행동, 검은 물체에 대한 일반화는 별도 과제다. 이 결과의 적용 범위는 배치 변경 전 60회다. 150회 전체로 확대하려면 각 배치에서 투영과 검출을 다시 확인해야 한다.
