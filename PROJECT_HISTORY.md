# SirLab258 Neuromeka IL 프로젝트 최종 정리

기록 기준일은 2026-12-22 KST다. 이 문서는 `capstone_act`의 초기 Git 이력, 현재 소스, 데이터셋 manifest, 학습 설정·완료 로그와 실물 Trace를 종합한다. 대상 작업은 Indy7 GA12와 Mark7으로 선반의 바구니를 파지해 옮기는 작업이다.

- **수집**은 팀 native QP와 SDK Joint Relative 30 Hz, 유선 Xbox, D435 컬러 두 대, Mark7을 사용한다.
- **학습**은 Neuromeka IL의 RGB 두 대 기반 ACT다. 15회 기준 데이터의 v1–v5, 팀 시연을 변환한 v6, 새 `IL-version1` 시연으로 처음부터 학습한 left-15·30·60 계열이 있다.
- **실물 추론**은 공식 Task Absolute를 사용한다. v4-a epoch 260은 기존 전체 작업 비교 후보로, 선반 왼쪽 구역에서 위치를 바꿔 6/9회 성공했다. 신규 left-30 epoch 120에는 가운데 위치에서 운영자가 성공으로 표기한 2건이 있다. 위치별 반복 안정성의 확인 범위는 아래 결과 표와 같다.

[ACT 설치·운용](docs/project/act.md) · [ACT 실험 레지스트리](docs/act/experiment_registry.md) · [ROS 2 Base](docs/project/overview.md)

## 개발 연표

| 시기 (KST) | 개발 및 검증 이력 | 재현 기준 |
|---|---|---|
| 10월 1일 | 워크스페이스 초기화, 공식 Indy ROS 2 의존성 도입, Python 환경과 Jazzy용 EmPy 고정, Indy7 MoveIt 기준 검증. | `d1a44a7` → `58d096e` |
| 10월 2일 | Xbox QP를 XYZ에서 6자유도로 확장하고 Indy7·Mark7을 통합했다. 수동 조작·ARM과 독립 장비 운용 경로를 정리했다. | `e31f868` → `a1b5e27` |
| 10월 16일–11월 29일 | Xbox 입력 가속·평활화와 중립 응답을 개선했다. Indy7 드라이버, Mark7, Xbox TeleOp·GUI, D435를 독립 실행하는 ROS 2 Base를 고정했다. | `443bb73`, `3f0a6a1`, 태그 `base-v1.0.0` |
| 11월 29일 | Base에서 ACT 작업본을 만들고 공식 Neuromeka IL 커밋, 학습·배포 환경을 고정했다. 합성 HDF5 생성 → 전처리 → CUDA 학습 → 체크포인트 재로딩 → 오프라인 추론을 확인했다. | 합성 실행 `20261128T180404Z.TeMl0OVl`, `20261128T181410Z.VNTE6fC5`와 `deploy-20261128T185117Z.P77mgVbN` |
| 12월 1일–6일 | 공식 Collector에 Xbox, Mark7 및 RGB 두 대를 연결했다. Task Absolute 20 Hz 경로, SDK 모드·정지 확인, 추종·정체 감지, Home·P1, Dataset GUI와 검증 도구를 구현했다. 첫 실물 통합 기록은 552프레임·19.42 FPS였다. | `capture-20261201T123836Z`, `c973268`, 태그 `pre-teleop-redesign-20261206` |
| 12월 6일 | Task Absolute의 병진·자세·J4 정체를 분석했다. 실측 기준 병진, J4 IK 사전 검사, 별도 시작 자세를 비교한 뒤 PC 전체 자세 IK Joint Absolute와 두 QP 버전을 시험했다. | `0d7e4f0`, `8e1db46`, `13af993`, `ed3c71d`, `818588e` |
| 12월 6일 | 현장 팀 QP를 이식해 Joint Relative 30 Hz를 기본으로 선택했다. 텔레오프와 에피소드 저장을 분리하고 Home 복귀 설정 및 ARM 재시도를 조정했다. 같은 날 기존 시연 15회를 저장했다. | `45f7099` → `f45a9a3`, 태그 `pre-team-qp-import-20261206`, `team-qp-field-baseline`, Dataset `95842424b6c1` |
| 12월 7일 | v1→v2→v3 연속 학습과 epoch 선택, Baseline·Temporal 비교, v4 샘플링 및 v5 시작 위치 손실 A/B를 수행했다. 전체 작업 Trace와 실패 기록을 남겼다. | `95842424b6c1`의 실행별 `run.json`, 평가와 Trace |
| 12월 8일 | 팀 `movedesk_variation` 성공 시연을 공식 Neuromeka IL 형식으로 이식했다. 독립 v6의 10에폭을 완료하고 Task Absolute 실물 Trace를 남겼다. | `v6-3e7eeb786713-20261208T102644Z` |
| 12월 21일–22일 | 왼쪽 선반 구역의 세 위치에서 `IL-version1`을 추가 수집했다. 15회 및 30회 스냅샷 학습, 60회 스냅샷 학습 시작, 유선 통신 비교, 위치·결과가 포함된 현장 Trace를 기록했다. | `d8972519492c`, `left-15datasets`·`left-30datasets`·`left-60datasets` |

## 텔레오프 변화와 선택 근거

| 방식 | 제어 및 기록 구조 | 검증과 결정 |
|---|---|---|
| ROS 2 Base Xbox QP | `joy_node`와 `/joint_states`를 받아 QP에서 Cartesian 입력을 제한된 관절 변화량으로 푼다. ROS 서비스로 모드를 바꾸고 SDK로 상대 관절 목표를 보낸다. Mark7·카메라 경로는 독립적이다. | 수동 조작과 장비 운용의 재현 기준인 `base-v1.0.0`에 보존했다. [Base 키맵](docs/project/teleop.md) |
| 초기 ACT Task Absolute | 공식 Collector에 Xbox를 연결했다. 20 Hz 루프에서 직전 ACK 또는 실측 TCP를 기준으로 병진하고 마지막 자세 요청을 유지한다. | 저속 6축 및 정지 확인을 통과했다. 특정 저위 경로에서 J4 여유 부족, 목표가 수락돼도 실측 정체, 중립 이후 관절 보상이 관측됐다. 실측 기준 병진, 추종 제한, J4 검사·감속, Home/P1·별도 시작 분기를 비교했다. [장애 조사](docs/project/teleop-investigation.md) · [목표 조정 비교](docs/project/teleop-online-avoidance.md) |
| PC 전체 자세 IK | PC에서 TCP 위치·자세를 같은 관절 분기의 절대 관절 목표로 풀어 SDK Joint Absolute로 보낸다. | 릴리스와 HDF5 경로는 유지했다. 자세를 고정한 저위 경로에서 +Y 진행량 저하와 관절 증분이 관측돼 기본 수집에서 보류했다. [시험 절차](docs/project/act.md#전체-자세-ik-관절-제어-시험과-데이터-수집) |
| 절대 자세 피드백 QP | `13af993`에서 위치와 자세 오차를 가중합으로 줄이고 관절 한계 근처 증분에 비용을 부과한다. | 같은 오프라인 저위 입력에서 +Y 진행량 59.52→92.47 mm, 자세 오차 최대 2.79°였다. 자세 가중치를 더 높이면 이동량이 줄었다. [비교 기록](docs/project/act.md#이전-절대-자세-피드백-qp의-비교-기록-13af993) |
| 이동 우선 QP | 사용자 증분을 먼저 만족하는 Joint Absolute 해를 구하고, 남은 자유도로 기울기를 보정한다. | 비교 모델에서 +Y 388.124 mm, 최대 기울기 오차 0.137°였으나 전체 자세 오차 최대 31.66°였다. 제어기 추종·보간은 해당 시뮬레이션에 포함되지 않았다. [경로 비교](docs/project/teleop-path-comparison.md) |
| 팀 native QP | 팀 QP와 입력 프로필을 가져와 evdev 표본을 팀 축 의미에 매핑했다. ARM 실측 관절을 원점으로 하고, ACK를 받은 상대 목표만 누적해 다음 명령에 사용한다. SDK Joint Relative 30 Hz, 속도·가속 비율 0.8/1.0, 초기 병진 100 mm/s다. | 현장 접근 실측 약 100 mm/s, 시연 평균 약 49.8초로 이전 기록 약 150초보다 짧았다. 기본 Recorder로 채택했다. 원본 작업 트리의 커밋과 각 파일 SHA-256은 ACT 운용 문서에 기록했다. [팀 QP 출처와 데이터 계약](docs/project/act.md#팀-qp-원본과-act-데이터-계약) |

현재 Recorder에서는 왼쪽 스틱·트리거로 병진, 오른쪽 스틱 좌우·D-pad로 회전, 일반 X/Y로 J6 조그, A/B로 파지·개방한다. View+LB/RB는 병진 입력 속도를 7.5 mm/s씩 조정한다. View+Y는 승인된 Home으로 복귀하고, Menu는 녹화 시작·종료, Share는 ARM·DISARM이다. Home의 관절별 ±0.5° 조건과 첫 관절 ACK가 기록 시작을 결정한다. 종료 시 정지를 확인하고 에피소드를 확정하며, 저장 스레드는 확정본만 다룬다. [현재 Recorder와 키맵](docs/project/act.md#기본-recorder--팀-qp-native)

12월 21일 읽기 전용 비교에서 기존 유선 경로의 20초 SDK 조회는 100 ms 초과 58건, 타임아웃 1건, 수신 오류 증가 62건, TCP 재전송 40건이었다. USB LAN 경로 40초의 3,594건은 최대 9.8 ms였고 타임아웃·수신 오류 증가·재전송은 0건이었다. 관측한 로봇 쪽 MAC이 달라 원인 부품은 미확정이다. [유선 통신 기록](docs/act/experiment_registry.md#현재-사용하는-조합)

## 내부 파이프라인과 학습 사양

```mermaid
flowchart LR
    A["Xbox · Indy7 · Mark7 · D435 RGB 두 대"] --> B["팀 QP · Joint Relative · Recorder"]
    B --> C["공식 HDF5 · 타이밍 JSON · Dataset manifest"]
    C --> D["에피소드 split · 공식 전처리 · Train 통계"]
    D --> E["Neuromeka IL ACT · 체크포인트와 학습 상태"]
    E --> F["저장 관측 평가 · 정책 초기화 및 재로딩"]
    E --> G["Baseline 또는 Temporal Ensembling"]
    G --> H["Task Absolute · Mark7 · 현장 Trace"]
```

1. **수집.** Recorder는 D435 RGB8 640×480 @ 60 FPS 프로필 두 개에서 최신 프레임과 메타데이터를 읽는다. 현재 에피소드 계약은 30 Hz다. 관측에는 실측 관절과 속도, 실측 TCP `p_0`, RGB, 그리퍼 명령을 기록한다. `tele_abs_control_0`은 ARM 원점에 ACK된 float32 상대 관절 목표를 더한 후 GA12 플랜지 FK로 변환한 절대 TCP 목표(mm·Euler deg)다. 중립에는 마지막 ACK 목표를 유지하며 Mark7 명령은 닫힘 0, 열림 1이다. Mark7 피드백은 시리얼 쓰기 여부다. [Recorder 코드](scripts/act/task_absolute.py) · [팀 QP 연결](scripts/act/team_joint.py) · [Dataset 등록](scripts/act/dataset.py)
2. **전처리.** 에피소드 단위로 split을 확정한다. 공식 전처리에서 관절·각속도를 rad·rad/s, TCP 위치를 m, 회전을 행렬로 변환한다. 그리퍼 이력은 직전 명령에서 만든다. 로더는 cam1/cam2를 OpenCV 224×224로 리사이즈하고 CHW로 변환한다. 기본 설정에서 RGB, 관절 위치·속도와 TCP 위치 정규화에 학습 통계를 사용한다. STEP 08에서 학습 OpenCV와 기존 배포 TorchVision의 수치 차이를 확인했고, 현 배포는 학습과 같은 리사이즈 경로를 쓴다. Depth는 센서 진단에서 검증했다. 모델 입력은 RGB 두 대다. [전처리·배포 호환성](docs/project/act.md#checkpoint-호환성) · [카메라 검증](docs/project/act.md#step-11-realsense-두-대-연동)
3. **모델.** `capstone_act_rgb`, single-robot gripper, task space. 입력은 RGB `2 × [3,224,224]`, 관절 위치 6, 속도 6, 직전 그리퍼 명령 1이다. 단일 관측에서 앞으로 20개 Action을 예측한다. Action은 TCP XYZ 3, 회전 6D, 그리퍼 1로 총 10차원이다. ImageNet1K V1 ResNet18, Transformer 폭 512·8 heads·FFN 3200, encoder 4층·decoder 1층, VAE encoder 4층·latent 32, dropout 0.1, KL 가중치 10을 사용한다. [실제 모델 YAML](scripts/act/capstone_act_rgb.yaml)
4. **최적화와 재개.** 공식 패딩 마스크 L1 재구성 오차 + KL, 기본 전역 프레임 셔플, AdamW, seed 0, 모델·백본 LR 각각 `1e-5`, weight decay `1e-4`, 기본 batch 128·worker 4를 사용한다. v6 배치는 64다. v2·v3는 부모 가중치에서 새 AdamW로 시작했다. 현재 학습 실행기는 epoch 경계의 optimizer·필요 시 scheduler·RNG 상태를 따로 저장해 이어서 실행할 수 있다. 공식 배포용 구성은 `policy_last.ckpt`, `config.yaml`, `dataset_stats.pkl`이다. [학습 코드](scripts/act/train.py) · [재개 절차](docs/project/act.md#act-학습-재개)
5. **실물 추론.** Baseline은 Chunk 20에서 처음 10개 목표를 소비한다. Temporal Ensembling은 매 tick 새 Chunk를 생성하고 같은 실행 시각의 예측을 계수 0.01로 합친다. 두 경로는 같은 모델 가중치를 로딩한다. 공식 디코더가 목표를 mm·Euler deg와 이진 그리퍼로 변환하고 Task Absolute 30 Hz로 보낸다. CLI 기본 SDK 비율은 0.05/0.5이고 주요 v3–v5 비교는 0.10/0.5다. 추론은 물리 정지 확인, 명시적 ARM과 모드·ACK를 사용한다. 선택 Trace는 TCP·관절·송신 목표·최신 raw 예측과 운영자 결과를 남길 수 있다. [Baseline](scripts/act/infer.py) · [Temporal](scripts/act/infer_temporal.py) · [제어기 상태 Trace](scripts/act/infer_field_trace.py)

| 실행 환경 | 기록된 사양 |
|---|---|
| 로봇과 센서 | Indy7 GA12, Mark7 + Arduino Micro, 유선 Xbox, Intel RealSense D435 RGB 두 대 |
| 로컬 학습 PC | Linux x86-64, NVIDIA RTX PRO 6000 Blackwell 96 GB급(97,887 MiB 보고), 드라이버 595.99.02, CUDA 12.8 wheel, compute capability 12.0 |
| ROS 2 Base | Ubuntu 24.04, Jazzy, Python 3.12.3, SDK 3.4.2.2, RealSense ROS 4.57.7 |
| ACT 학습 | Python 3.10.16, PyTorch 2.7.1+cu128, torchvision 0.22.1+cu128, NumPy 2.2.3, h5py 3.13.0 |
| ACT 수집·배포 | Python 3.10.18, PyTorch 2.7.1+cu128, NumPy 1.26.4, Neuromeka SDK 3.4.2.2, pyrealsense2 2.56.5.9235 |
| 고정 외부 코드 | `neuromeka-il` `6d3e1bb9bfe7e4886f83141c443df39f7078fad0`, `indy-ros2` `ca0353f077620c877c1edff2e26c8cd976773f27` |

[학습 의존성](scripts/act/pyproject.toml) · [배포 의존성](scripts/act/deploy/pyproject.toml) · [Submodule 정의](.gitmodules)

## 데이터셋과 모델 계보

| 데이터셋 | 수집 또는 변환 | 학습 시점에 고정한 데이터 |
|---|---|---|
| 합성 | 공식 생성기, 5회 × 100프레임, 모델은 wrist/left RGB 사용. 별도 STEP 12는 cam1/cam2 12프레임씩 Train/Val/Test. | CUDA smoke는 batch 32·1에폭·BC 15회·success head 1회. STEP 12는 축소 모델 CPU·1에폭·BC 1회. |
| `95842424b6c1` (`test`) | 팀 QP 실물 시연 15회·22,361프레임. | Train 0–12·14 (20,887프레임), 검증 13 (1,474프레임), 독립 Test 없음. |
| `3e7eeb786713` | 팀 `movedesk_variation` 성공 시연 167회·원본 502,702프레임. 20→30 Hz로 정렬하고 파지 전 자유공간 접근을 약 3.3배 시간 압축했다. 파지 3초 전 또는 80 mm 진입의 이른 시점부터 원 속도를 사용하고, 실측·목표 관절 각각에 FK를 적용했다. | 변환 결과 651,828프레임. Train 134회·520,216프레임, 검증 33회·131,612프레임. 시연별 접근 목표 속도 대표값 약 100 mm/s. 두 RGB 시간 오차 최대 25 ms, 그리퍼 전환 이동 최대 1 tick. |
| `d8972519492c` (`IL-version1`) | 선반 왼쪽 구역의 왼쪽·가운데·오른쪽 위치를 다시 수집했다. 12월 22일 확인 manifest는 108회·166,694프레임이다. | 15회 스냅샷은 23,690프레임. Train 12회·18,925프레임, 검증 1·6·12번 3회·4,765프레임. 30회는 0–29번·48,161프레임, 60회는 0–59번·91,079프레임을 전부 Train에 사용했다. |

에피소드 번호는 HDF5 기준 0부터 센다. `IL-version1`의 15회 스냅샷은 카메라 첫 프레임과 최초 파지 실측 Y로 왼쪽 5–9, 가운데 0–4, 오른쪽 10–14로 분류하고 각 위치의 중앙 사례를 검증에 보류했다. 108회는 수집 현황이며 모델별 학습 범위는 아래와 같다.

| 모델과 실행 식별자 | 데이터 · 초기화 | 실제 학습 및 선택 |
|---|---|---|
| 합성 공식 ACT · `20261128T181410Z.VNTE6fC5` | 합성 HDF5, ImageNet ResNet18 | 1에폭, BC 평균 손실 22.22355, success BCE 0.84792. 두 환경의 정책 입출력 호환성 검증에 사용. |
| STEP 12 축소 ACT · `step12-YDOqVVGx` | 합성 RGB·모의 SDK, 축소 정책 | CPU 학습 후 별도 합성 평가에서 `(1,4,10)` Action, 그리퍼와 리셋 확인. 실물 후보에서 제외. |
| v1 · `vYlHzdTh` | `95842424b6c1`, 부모 ACT 없음 | 100에폭·16,300 step. 첫 실물 5초 Baseline의 비교 기준. |
| v2 · `tYSPCK5a` | 동일, v1 epoch 100 | +100에폭, 누적 200·32,600 step. 125·150·175·200 저장. |
| v3 · `YOndjsjn` | 동일, v2 epoch 200 | +100에폭, 누적 300·48,900 step. 225·250·275·300 저장. epoch 250(40,750 step)을 접근 비교와 후속 모델의 부모로 선택. 275·300은 검증 에피소드에서 각각 닫힘·열림이 2회씩 추가됐다. |
| v4-a · `3iNqMUnf` | 동일, v3 epoch 250 | 공식 전역 셔플로 +10에폭. 누적 260·42,380 step, 마지막 L1 0.005923. 기존 전체 작업 우선 후보. |
| v4-b · `3iNqMUnf` | 동일, v3 epoch 250 | Train 에피소드별 앞 10개 시작 관측을 5회 샘플링. 동일 260·42,380 step, 마지막 L1 0.005912. X·자세 성능에서 v4-a가 앞서 현장 후보로 미채택. |
| v5-a · `WHdFarDk` | 동일, v4-a epoch 260 | 공식 손실로 +10에폭, 누적 270·44,010 step. v5-b와 학습량이 같은 대조군. |
| v5-b · `WHdFarDk` | 동일, v4-a epoch 260 | 동일 270·44,010 step. 유효한 `t+j<10` 목표의 정규화 TCP XYZ L1에 0.02를 곱해 공식 손실에 추가. 초기 후진 개선, 전체 작업 운반 실패로 기본 채택 보류. |
| v6 · `20261208T102644Z` | `3e7eeb786713`, 부모 ACT 없음 | Batch 64, 8,128 step/epoch, 10에폭·81,280 step 완료. 에폭별 저장. epoch 10을 Temporal 실물 Trace에서 로딩했다. |
| left-15datasets · `lBMp7A8v` | `d8972519492c` 15회 스냅샷, 부모 ACT 없음 | 100에폭·14,700 step, 25/50/75/100 저장. 학습 손실 6.83044→0.01449, 보류 3회의 초기 오프라인 호환 검사 통과. 5초 실물 Baseline에서 왕복이 보고됐다. |
| left-30datasets · `aeXmmACI` | `d8972519492c` 30회 스냅샷, 부모 ACT 없음 | 120에폭·45,120 step 완료. 10에폭 단위 저장, 최종 평균 손실 0.006799. Train Episode 0 오프라인 재로딩/추론과 가운데 위치 실물 실행 확인. |
| left-60datasets · `kTX4lgt9` | `d8972519492c` 60회 스냅샷, 부모 ACT 없음 | 711 step/epoch, 120에폭·85,320 step 계획, 10에폭 단위 저장. 기준일 확인 때 진행 중이었다. 보류 시연·실물 결과 미확인. |

[계보와 A/B 기록](docs/act/experiment_registry.md) · [샘플링 코드](scripts/act/startup_training.py) · [초기 TCP 손실 코드](scripts/act/startup_loss.py)

## 실물과 오프라인 결과

| 비교 | 조건과 확인 결과 |
|---|---|
| Baseline 10개 소비 → Temporal | v3 epoch 250, 같은 SDK 0.10/0.5·30 Hz, 실측 X=300–395 mm에서 통과 1.80→1.19초, 속도 중앙값 54.10→81.20 mm/s, 최대 목표 간격 14.36→2.93 mm, 연속 감속 6→0회. 초기 실측 후진은 3.69→8.12 mm였다. 5개 소비는 실물 앞뒤 진동으로 미채택했다. |
| SDK 0.05/0.5 → 0.10/0.5 | Episode 14의 동일한 34개 고정 TCP 목표 재생에서 속도 35.89→76.69 mm/s, 추종 오차 42.08→20.94 mm, X=320 mm를 지나는 지연 592→199 ms. 이 재생과 정책의 Chunk 전환 비교는 서로 다른 시험이다. |
| v3 → v4-a → v4-b | 검증 Episode 13의 Temporal 첫 목표 위치 오차 19.28→14.40→16.07 mm. 첫 20 tick 중앙값 15.40→10.29→13.62 mm. 세 정책 모두 검증 전체에서 추가·누락 그리퍼 전환 0회. |
| v4-a → v5-a → v5-b | 검증 Episode 13 첫 위치 오차 14.40→15.01→8.93 mm, 첫 20 tick 위치 중앙값 10.29→10.61→5.47 mm. 실물 5초에서 v3/v4-a/v5-b의 초기 X 후진은 8.12/4.68/<0.001 mm. v5-b는 v4-a보다 초기 Y 이동과 접근 목표–실측 간격이 커졌고, 전체 작업 운반 실패 2건이 보고됐다. |
| v4-a 전체 작업 | 선반 왼쪽 구역 왼쪽 2/3, 가운데 3/3, 오른쪽 1/3로 6/9 성공. 정책 목표 정체와 ACK 이후 실측 정체가 각각 관측됐다. 동일 관측의 raw Chunk 재실행은 결정적이었다. 초기 전체 작업 Trace의 개별 성공 라벨과 제어기 내부 상태가 없어 파지 이후 최초 원인은 미확정이다. |
| v6 전체 작업 | epoch 10, Temporal 0.01·30 Hz·0.05/0.5. 5초 Trace 10개 중 6개 및 전체 작업 Trace 5개에서 정책 행을 확인했다. 전체 작업 2개에 열린 상태에서 닫힘으로 전환한 정책 명령이 있었고, 두 기록 모두 이후 개방 명령이 없었다. 운영자 결과 라벨과 분모가 있는 성공률은 확보되지 않았다. |
| left-15datasets 초기 왕복 | 실물 보고 설정은 Baseline·0.05/0.5다. 동일한 신규 Home 관측의 첫 X 목표는 정답 +0.2~+0.8 mm, 새 모델 −32.6~−25.3 mm, v4-a −11.3~−7.7 mm였다. 고정 관측에서 새 모델은 10틱마다 22–24 mm 되돌았다. cam2 교차가 새 모델 첫 X를 16–22 mm 바꿨다. 실물 송신·실측 시계열은 해당 보고에서 확보되지 않았다. |
| left-30datasets 전체 작업 | epoch 120, Temporal 0.01·30 Hz·0.10/0.5. 가운데 위치 Trace 10개 중 6개에 정책 행과 관절 관측이 있다. 그중 2개에 작업자 성공, 2개에 unknown, 2개에 결과 공란이 있다. 정책 행이 없는 4개 중 1개는 Task Absolute 모드 확인 오류였다. 이 기록만으로 위치별 성공률을 계산할 수 없다. |

실물 수치의 비교 조건, Trace 이름과 실패 원인은 [ACT 실험 레지스트리](docs/act/experiment_registry.md)와 [현장 관절 Trace 설명](docs/project/act.md#v4-a-전체-작업-관절-trace)에 연결되어 있다.

## 재구축 및 원본 추적

```bash
git clone --recurse-submodules https://github.com/ChekItOut/SirLab258-Neuromeka-IL-.git
cd SirLab258-Neuromeka-IL-
git log --all --graph --oneline --decorate
git tag --list
./scripts/bin/act --help
```

환경 설치와 합성 검증은 [ROS 2 설치 및 재구축](docs/project/setup.md)과 [ACT 환경·합성 검증](docs/project/act.md#환경-설치)을 따른다. 실물 CLI 흐름은 `act record` → `act dataset validate` → `act preprocess` → `act train` → `act eval` → 운영자 승인 후 `act infer` 순서다. 별도 Temporal 실행 방식은 [Temporal Ensembling 비교](docs/project/act.md#v3-temporal-ensembling-비교)에 기록했다.

| 보존 지점 | 확인할 변경 |
|---|---|
| `base-v1.0.0` → `3f0a6a1`, 초기 `feat/joystick-smoothing` | 독립 ROS 2 장비 운용과 joystick 평활화 |
| `pre-teleop-redesign-20261206` → `c973268` | 기존 ACT Recorder와 Task Absolute 수집 기준점 |
| `redesign/pc-joint-teleop` → `8e1db46` | 전체 자세 PC IK와 Joint Absolute |
| `redesign/absolute-feedback-qp` → `13af993` | 절대 자세 피드백 QP |
| `redesign/mobility-first-qp`, `pre-team-qp-import-20261206` → `818588e` | 이동 우선 QP 및 팀 QP 이식 직전 |
| `team-qp-field-baseline` → `60c1624`, `redesign/team-qp-relative` | 검증 당시 팀 QP 기준점과 현 작업본. GitHub `main`은 현 작업본을 가리킨다. |

GitHub에는 소스, 브랜치, 태그, 설정 및 이 문서가 들어간다. 원본 HDF5·RGB, 정책 가중치, CUDA 캐시, 실물 Trace와 장비별 런타임 설정은 기존 로컬 보관 경로를 사용한다. 아래는 로컬 원본 위치이며 GitHub Clone에서 원본을 보려면 해당 아티팩트가 필요하다.

| 자료 | 프로젝트 루트 기준 로컬 위치 |
|---|---|
| 원본 수집·manifest | `tmp/act/datasets/95842424b6c1/manifest.json`, `tmp/act/datasets/d8972519492c/manifest.json`, 각 manifest가 가리키는 HDF5·타이밍 |
| 초기 합성·배포 검증 | `tmp/act/runs/20261128T181410Z.VNTE6fC5/`, `tmp/act/runs/deploy-20261128T185117Z.P77mgVbN/`, `tmp/act/runs/step12-YDOqVVGx/` |
| v1–v5 및 독립 A/B | `tmp/act/runs/<모델>-95842424b6c1-<실행 식별자>/`, `startup-sampling.3iNqMUnf/`, `startup-loss.WHdFarDk/`. 각 `run.json`, split, 학습 지표 및 체크포인트로 연결된다. |
| v6 이식과 학습 | `tmp/act/runs/v6-3e7eeb786713-20261208T102644Z/`의 `conversion_summary.json`, `numeric_audit.json`, `splits.tsv`, `train.log`, `train/weights/capstone_act_rgb/v6/epoch-10/` |
| IL-version1 학습 | `tmp/act/runs/left-15datasets-d8972519492c-lBMp7A8v/`, `left-30datasets-d8972519492c-aeXmmACI/`, `left-60datasets-d8972519492c-kTX4lgt9/`의 실행 설정, 스냅샷, 로그 |
| 실물 Trace | `tmp/act/tracking-stall.*/trace.json`, `tmp/act/field-infer-*/action-tcp.json`. left-30의 성공 표기는 `field-infer-left-30datasets.Y1bHshTG`, `field-infer-left-30datasets.po4Jh5s6`에 있다. |

독립 검증의 범위는 기존 데이터 검증 1회, 신규 left-15 검증 3회, v6 보류 33회로 모델별로 다르다. left-30과 left-60은 각각의 전체 스냅샷을 학습에 사용했다. 저장 관측 평가와 실물 성공 결과는 별도 지표로 해석하며, 현장 Trace에서 결과가 비어 있으면 미확인으로 기록한다.
