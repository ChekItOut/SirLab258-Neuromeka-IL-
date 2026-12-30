# Neuromeka ACT 환경과 검증

현재 운용 조합과 채택·보류·실패 이력은 [ACT 기능 및 실험 레지스트리](../act/experiment_registry.md)에서 관리한다.

실물 추론은 [기본 실물 추론 명령어](../act/experiment-record.md#기본-실물-추론-명령어)를 사용한다. Temporal Ensembling과 정량 기록을 함께 켜고 속도 비율 0.10으로 최대 70초간 실행한다. [전체 실험 결과](../../EXPERIMENT_RECORD.md)에서 모델별 기록을 확인할 수 있다.

## 데이터셋 선택 없이 Home으로 이동

**`homepos`를 입력하면 추가 확인 없이 로봇이 움직일 수 있다.** Conty에서 대상 Indy7의 주소가 USB LAN `10.42.0.52`인지 확인한다. 다른 제어 프로그램을 종료하고 유선 Xbox를 중립으로 둔다. 빈 그리퍼와 배선, 팔 전체가 작업대나 사람과 간섭하지 않는 검증된 복귀 경로에서만 사용한다. 물리 비상정지 버튼을 즉시 사용할 수 있어야 한다.

활성 터미널에서 `homepos`를 한 번 실행한다. Recorder의 Home으로 MoveJ 한 번을 요청하고 도착과 정지를 확인하면 종료한다. 카메라·데이터셋·그리퍼 제어·자동 ARM은 사용하지 않는다. 기존 녹화 설정의 기본 IP는 그대로 유지한다.

이동 중 해당 터미널에서 **숫자 0~9 중 하나**를 누르면 Enter 없이 정지를 요청한다. Xbox Share와 Ctrl+C도 사용할 수 있다. 통신 응답 대기 중에는 입력 처리가 늦어질 수 있다. 화면의 정지 확인과 실제 정지 상태를 모두 확인한다. 통신 단절, 이상 동작 또는 정지 미확인 시 현장 [물리 비상정지](https://www.neuromeka.com/controlbox) 절차를 따른다. 이 명령의 실물 정지 시간과 제동거리는 미검증이다.

## 그리퍼만 열기

**`gripopen`을 실행하면 즉시 Mark7 개방 명령을 한 번 보낸다.** 팔의 위치나 정지 상태를 조회하지 않으므로 실행 전에 팔이 멈췄는지, 손가락이 펴질 공간이 있는지, 떨어질 물체가 없는지 확인한다. Home 복귀와 독립적으로 사용할 수 있으며 Xbox와 카메라는 필요 없다.

[운영 설정](../../scripts/act/team-operation.json)의 `devices.mark7_port`를 사용한다. `homepos`나 Recorder, 추론 프로그램이 같은 제어 잠금을 보유하면 전송하지 않는다. 전송 완료 메시지는 시리얼 쓰기 성공을 뜻한다. 실제로 그리퍼가 펴졌는지는 현장에서 확인한다.

## 기본 Recorder · 팀 QP native

```bash
./scripts/bin/act record --gui
```

두 RGB 카메라와 Xbox·Mark7 초기화가 끝나고 30 Hz용 Dataset을 선택하면 입력 중립, 로봇 Idle·정지, TeleOp 모드 확인을 거쳐 자동 ARM한다. ARM 상태에서는 녹화 전에도 팔과 그리퍼를 조작할 수 있다. Recorder를 새로 실행하면 병진 입력은 **1.00 mm/tick (30 mm/s)**으로 시작한다. GUI에는 한 제어 주기의 병진 입력과 초당 병진·회전 입력이 함께 표시된다. 스틱을 끝까지 밀었을 때 평활 가속을 거쳐 설정한 입력에 도달한다. 실측 TCP 속도는 경로와 제어기 추종에 따라 달라진다. SDK는 Joint Relative, 속도·가속 비율은 **0.8/1.0**이다. 팀 원본의 속도 연동식에 따라 초기 최대 회전 입력은 0.06 rad/s다. [Xbox 입력](../../scripts/act/xbox.py) · [운영 설정](../../scripts/act/team-operation.json)

| Xbox | 기본 동작 |
|---|---|
| 왼쪽 스틱 / 트리거 | XY / Z 병진 |
| 오른쪽 스틱 좌우 / D-pad / 일반 X·Y | yaw / roll·pitch / J6 조그 |
| View+LB / View+RB | 누를 때마다 0.25 mm/tick (7.5 mm/s)씩 감소 / 증가. 범위 0.25–5.00 mm/tick (7.5–150 mm/s) |
| A / B | Mark7 파지 / 개방 |
| View+Y | 녹화 전이나 녹화 종료 후 기존 Home으로 MoveJ. 저장 대기와 파일 저장 중에도 사용 가능 |
| View+X / View+A | 할당 없음 |
| Menu / Share | 녹화 요청·종료 / 명시적 ARM·DISARM |

1. 녹화 전에도 자유롭게 이동할 수 있다. Mark7에는 실제 개폐 센서가 없으므로 프로그램을 새로 열면 첫 시연에 맞는 그리퍼 상태를 A 또는 B로 한 번 지정한다. 기본 명령 상태는 개방이다.
2. **Menu** 또는 GUI **녹화**는 그 주기의 실측 여섯 관절이 모두 기존 Home의 ±0.5° 이내면 녹화를 요청한다. 밖에서는 “Home Position으로 이동한 후 녹화를 시작하세요. (View+Y)”가 표시되고 텔레오프를 계속할 수 있다. View+Y로 도착하면 중립에서 자동 ARM한다. 녹화는 다시 Menu로 요청한다.
3. 같은 ARM에서 이미 ACK된 관절 목표가 있으면 시작 프레임부터 그 목표의 FK를 기록할 수 있다. 아직 관절 ACK가 없다면 GUI에 **첫 관절 ACK 대기**가 표시된다. 실제 접근 입력으로 **녹화 중**이 표시된 뒤 학습할 파지·개방을 수행한다. 중립에서는 직전 Action을 유지하며 그리퍼 전환도 기록한다.
4. **Menu**로 녹화를 종료하면 정지·DISARM·빈 큐를 확인하고 Episode를 확정한다. **저장 대기** 또는 **저장 중**에 다시 조작하려면 스틱과 트리거를 놓고 **Share**로 ARM한다. 팔·그리퍼 조작과 View+Y 복귀는 종료된 Episode에 기록되지 않는다. GUI 또는 터미널 `s/e`로 저장·폐기를 선택할 수 있다. 이미 ARM이면 그대로 조작을 이어간다. DISARM이면 기존 자동 ARM 조건이 적용되며, 명시적으로 중단했으면 다시 Share를 눌러야 한다. 다음 녹화는 이전 Episode의 저장·폐기가 끝난 뒤 Home에서 새로 요청한다.
   - **첫 관절 ACK 대기**와 **녹화 중**에는 View+Y를 무시한다. Home 이동 중에는 일반 조작과 저장·폐기 입력을 무시하며 Share 중단과 기존 정지 수단은 유효하다.
   - GUI의 현재 번호와 저장 완료 메시지는 1부터 센다. 15개를 저장하면 다음 표시는 **Episode 16**, 해당 파일명은 `15.h5`다. 폐기는 번호를 소비하지 않는다.
5. 40/10 첫 시험은 운영자가 그리퍼·작업대·배선의 여유를 확인한 기존 경로에서 진행한다. 짧게 녹화한 뒤 **Menu → 저장 대기 → View+Y** 순서로 복귀 속도와 정지 성능, 도착 후 DISARM 유지, Episode 프레임 수를 확인한다. 저장한 뒤 중립에서 자동 ARM하는지 확인하고 `./scripts/bin/act dataset validate "$DATASET_ID"`로 검증한다. `--team-qp low`는 텔레오프 SDK 비율만 바꾸므로 Home 시험값은 동일하다.

**Home 시험 설정**은 기존 절대 MoveJ의 속도·가속 비율 **40/10**이다. 설치 SDK 3.4.2.2는 각각 0–100을 받는다. 이전 25/5 복귀 두 건의 실측 표본 최고 TCP 속도는 각각 92.71·35.29 mm/s였고 모두 Idle·정지·빈 큐로 끝났다. 고정 Home 목표에서 제어기 관절 한계까지의 최소 여유는 J3의 45.00°이며 도착 허용 오차는 관절별 ±0.5°다. 기존 Trace에는 이동 중 주변 물체와의 최소 간격이나 40/10의 제동거리 측정값이 없다. 과거 작업 시작 자세에서 Home으로 직접 이탈하는 미승인 경로의 잠금과 Share 중단·GUI 종료·Ctrl+C·제조사 보호는 기존대로 적용한다. [25/5 실측 Trace](../../tmp/act/tracking-stall.i9gvck42/trace.json) · [SDK MoveJ](https://github.com/neuromeka-robotics/neuromeka-package/blob/develop/python/neuromeka/indydcp3_channels/_control.py)

**Joint Relative ARM**은 StartTeleOp ACK 직후와 기존 0.2초 확인 시점의 상태를 구분한다. 실물 Trace에서 첫 관측은 약 2 ms에 `op_state=17, mode=0, method=11`이었고 약 205 ms에 Idle이 됐다. 첫 표본의 비활성 모드가 기존 재시도를 막았다. 이제 요청한 method의 비활성 모드를 진입 중 관측으로 취급한다. 확인 시점에 Idle이면 중립·정지·빈 큐 등 기존 조건을 확인하고 한 번만 재시도한다. 두 시도 모두 정상 Idle로 끝나고 종료 절차까지 확인되면 DISARM에서 새 Share 입력을 기다린다. 실제 ARM 허가는 여전히 `17/10/11` 확인 후에만 부여한다. 보호정지·통신 오류·정지 확인 실패는 기존 Fault 경로를 따른다. [실물 Trace](../../tmp/act/tracking-stall.r1g34dky/trace.json)

## 팀 QP 원본과 ACT 데이터 계약

이식 기준은 `/home/sirlab2/sirlab258`의 설치된 ROS 패키지가 가리키는 현장 작업 트리다. Git HEAD는 `aaff5549a72b857ea24633dac4a5c7bb2eb55624`이고 아래의 미커밋 변경을 포함한다. 배포 환경은 기존 NumPy·PyYAML과 Neuromeka SDK 3.4.2.2를 사용한다. 이동 우선 QP 기준점은 `pre-team-qp-import-20261206`(`818588e`)다.

| 현장 원본 | SHA-256 | 사용 범위 |
|---|---|---|
| `capstone_teleop/qp_core.py` | `79d034e1818f07d6c340b3a5aa088ca5dea484384ae4f413326fce0247715a68` | Jacobian, 60 mm TCP, 관절 중앙 항, 관절 증분, 제약 해 계산 원본 |
| `capstone_teleop/input_profile.py` | `fe942c86b8bf92e7f24b85acdc1cf88c142315f9f668568f48912dde32b68bb9` | Xbox 정규화 이후 가속·중립 처리 원본 |
| `config/indy7.yaml` | `cf5fd1ee2879dfdcded75fa46d008d817bd7e73c1a16941ad329ca681ab64d38` | 제어·SDK 설정 원본. 운영 Home MoveJ 비율은 ACT 프로필에서 지정 |
| `capstone_teleop/qp_teleop.py` | `ee588f87178b3c191b8eaaf290328943820fa871c8a4f1dc20cf894c9945312e` | `joy_callback`, `joint_callback`, `control_loop`의 J6 버튼, ARM 원점, 누적 송신 처리 |

일반 수집의 초깃값과 증감 폭은 팀 설정의 `linear_step_mm`, `linear_step_delta_mm`를 따른다. 2026년 12월 30일 변경 전에는 운영 초깃값이 100/30 mm/tick이었다. 현재 0.25 mm/tick 간격에서 여기에 가장 가까운 값은 3.25 mm/tick (97.5 mm/s)이다. 왼쪽 스틱은 XY, 트리거는 Z, 오른쪽 스틱 좌우는 yaw, D-pad는 roll/pitch, 일반 X/Y는 J6 조그다. 관절 속도는 45°/s, 소프트 마진은 15°, 회전·중앙·감쇠 가중치는 25/0.08/0.04다. SDK 평활 계수·차단주파수·오차 이득은 0.5/8/10이다. 새 호스트는 기록에 쓰는 evdev 표본을 팀의 SDL2·ROS joy 3.3.0 축 표현으로 변환한다. 운영체제의 입력 이벤트 시각과 실물 응답은 현장 확인 대상이다. [팀 설정](../../scripts/act/team_qp/indy7.yaml) · [관절 송신 연결](../../scripts/act/team_joint.py)

팀 모션에서는 확인된 ARM 직후의 실측 관절을 원점으로 잡고, 활성 프레임마다 원점 기준 누적 상대 목표를 보낸다. ACK 뒤에만 다음 계산의 누적값을 갱신한다. HDF5의 `tele_abs_control_0`는 **원점 + SDK 송신 정밀도(float32)의 ACK된 상대 목표**에서 계산한 GA12 플랜지 FK다. `p_0`는 같은 수집 주기의 실측 TCP다. 첫 ACK 전에는 학습 행을 만들지 않는다. 이후 중립 행은 직전 Action과 ACK 시각을 참조하며 그 행의 송신·ACK 시각은 비워 둔다. RGB 두 대, HDF5 키와 공식 전처리는 기존 구현을 쓴다. 30 Hz 전용 Dataset을 사용한다. 기존 프리셋의 10/20프레임은 각각 약 0.33/0.67초이므로 이 시연으로 학습한 정책의 실행 주기도 30 Hz를 기준으로 한다.

중립에서 시작한 첫 학습 행이 녹화 전 ACK를 사용하면 타이밍 파일의 `initial_action_ack_host_s`와 첫 행의 `action_source_ack_host_s`에 실제 ACK 시각이 남는다. 실측 TCP는 `p_0`, 그리퍼의 이진 명령은 `gripper_command_0`에 기록한다. GUI·RGB·공식 HDF5 키 및 공식 전처리·학습 규격은 동일하다. [공식 Neuromeka IL](https://github.com/neuromeka-robotics/neuromeka-il/tree/6d3e1bb9bfe7e4886f83141c443df39f7078fad0) · [Recorder 검증](../../tests/test_act_control_boundary.py)

모의 SDK 검증에서 Home의 한 관절이 0.51° 벗어나면 녹화만 거절하고 병진 송신은 계속됐다. 0.49°에서는 녹화 전 ACK의 FK와 이후 파지가 공식 HDF5에 기록됐다. 같은 Xbox 표본에 대해 녹화 전환을 거친 관절 송신값과 원본 QP를 연속 실행한 값이 일치했다. Home 중 Share와 보호정지, 저장 중 Share로 자동 ARM을 취소하는 경계도 오프라인에서 확인했다. [운영 흐름 검증](../../tests/test_act_control_boundary.py) · [Xbox 입력 검증](../../tests/test_act_hardware_interfaces.py)

현장 조작성을 확인한 변경 전 커밋은 `60c1624`, 태그는 `team-qp-field-baseline`이다. 아래 시험 절차와 측정값은 각 실험 프로필의 기록이다. 현재 운영 명령과 키맵은 문서 상단을 따른다.

## 이동 우선 QP 시험과 데이터 수집

```bash
./scripts/bin/act record --gui --trial-qp
```

Xbox XYZ·Roll·Pitch·Yaw를 조작하면 PC가 실측 관절에서 그 프레임의 병진·회전 증가량에 대응하는 관절 목표를 계산해 SDK Joint Absolute로 보낸다. 병진 중에는 먼저 수평 보조를 끈 경우의 관절해와 TCP 위치를 계산한다. 그 위치와 관절 여유를 유지하면서 사용자가 지정한 기울기를 개선할 수 있는 경우에만 자세 보조를 적용한다. 기울기는 베이스 수직 벡터를 목표·실제 TCP 좌표로 각각 표현해 비교한다. Mark7의 실제 손바닥 법선과 손가락 접촉점은 미확인이다. 수평면 내 방향은 밀릴 수 있다.

직접 회전할 때는 자세 보조를 끈다. 새 회전 조작은 마지막 ACK 관절의 FK 자세에서 시작하고, 같은 입력을 유지하는 동안에는 기존 추종 오차 제한을 적용한다. 회전만 조작하면 마지막 ACK의 TCP 위치에서 회전한다. 완전 중립이면 다음 프레임부터 마지막 ACK 관절값을 그대로 보낸다. 실물은 이미 받은 명령까지 움직일 수 있다. 공식 Soft Stop, DISARM, 정체·통신 장애 처리와 두 RGB 카메라의 기록 경로는 기존 구현을 사용한다.

1. QP용 Dataset과 두 RGB 미리보기를 확인한다. 터미널에 `Mobility QP / Joint Absolute`가 표시되고 `ref_frame`, `tool_frame`이 기존 시험과 같이 모두 0인지 확인한다. 원하는 시작 위치에서 Xbox 중립으로 **Share → Menu**를 누른다.
2. 1단계에서 병진·입력 해제, 단독 및 병진과 동시 Roll·Pitch·Yaw를 확인한다. 손을 기울인 뒤 병진할 때와 중립일 때 각각 의도대로 움직이는지, 손끝 높이와 파지 방향이 실제 작업에 맞는지 확인한다. 이상이 있으면 기존 **Share DISARM → 폐기** 절차를 사용한다.
3. **Menu → 정지·DISARM 확인 → 저장** 후 `./scripts/bin/act dataset validate "$DATASET_ID"`로 짧은 Episode를 검증한다. 정상이면 같은 GUI에서 이어 수집한다. 타이밍 JSON에는 `joint_solver=mobility_qp`가 남는다. 공식 HDF5의 `tele_abs_control_0`는 ACK한 관절 목표의 FK, `p_0`는 실측 TCP다. 원래 요청 TCP·관측 및 송신 관절·각 시각은 Trace에 남는다. SDK 3.4.2.2의 기존 `GetControlData`에 내부 `qdes`가 없어 `controller_qdes_deg`는 `null`이다.

**수동 자세 이동**은 DISARM·Idle에서 요청한다. **View+Y**는 Home, **View+X**는 P1, **View+A**는 작업 시작 자세다. 위 QP 실행 명령은 이 장비에서 검증한 **Home → 작업 시작** 단방향 경로를 기본으로 읽는다. Home의 여섯 관절이 각각 ±0.5° 안에 있을 때 스틱·트리거를 놓고 View를 누른 채 A를 한 번 누른다. 버튼을 놓아도 MoveJ 5/5는 도착까지 진행하며, 이동 중에는 다른 조작을 하지 않는다. 도착 후 DISARM이 유지되고 Share ARM은 작업 시작 자세와 독립적이다. P1·임의 자세에서의 직접 진입과 작업 시작에서의 역방향은 잠겨 있다. [기본 경로 프로필](../../scripts/act/work-start-from-home.json) · [현장 진입 시험](../../.act_deploy/work-start.NvivujUB/entry.json) · [후속 수집 도착 기록](../../tmp/act/tracking-stall.9e0cttqb/trace.json)

최신 실물 세션은 경로 파일을 명시했고, Home 밖에서 두 번 차단된 뒤 Home에서 MoveJ를 시작했다. 약 0.8초까지 이동이 관측됐고 이후 터미널에 `Xbox invalid or operator request during Work start`와 정지 확인이 출력됐다. 당시 Trace에는 이 순간의 Xbox 입력이 없다. 이후 같은 상황에서는 `work_start_movej_failed`에 오류 사유·마지막 유효 Xbox 입력·정지 확인 결과가 남는다. [해당 실행 Trace](../../tmp/act/tracking-stall.qu9zh1yr/trace.json)

### 오프라인 이동 비교

같은 시작 관절과 베이스 XYZ·회전 입력을 사용했다. 과거 저위 경로에서 요청은 XYZ **(−30.327, +388.716, 0) mm**였다. 현재 방식은 20 Hz에서 78개 증분으로, 팀 방식은 같은 3.90초 동안 같은 이동량이 되도록 30 Hz에서 117개 증분으로 계산했다. 팀 수치는 팀 목적함수·관절 상자 제약을 독립 계산한 값이다. 모든 결과는 송신 관절을 실제로 추종한다는 가정에서 같은 GA12 FK로 비교했다.

| 같은 경로의 모델 결과 | 팀 QP | 새 QP 자세 보조 끔 | 새 QP 자세 보조 켬 |
|---|---:|---:|---:|
| +Y 진행량 (mm) | 388.434 | 388.125 | 388.124 |
| 입력 방향 평균 속도 (mm/s) | 99.949 | 99.895 | 99.894 |
| J1 순변위 (°) | +35.40 | +34.77 | +34.81 |
| 목표 대비 최대 기울기 오차 (°) | 7.068 | 0.557 | 0.137 |

같은 관절에서 보조 유무에 따른 단일 프레임의 FK 위치 차이는 최대 0.000052 mm였다. 보조를 켠 최종 XYZ는 (−32.688, +388.124, −0.119) mm다. 같은 시점의 작업 방향이 모두 같아지는 것은 아니다. 전체 자세 오차는 최대 31.66°였고 대부분 수평면 내 회전이었다. 관절 경로가 달라 J4 +165.9056°를 지나는 모델 +Y 위치도 보조를 끈 경우 347.11 mm, 켠 경우 345.42 mm였다. 이 각도는 과거 관측값이며 J4 안전 상한은 +175°다. 팀 모델은 자체 여유 설정 때문에 이 구간에서 J4 +164.66°를 유지했다. 팀의 15° 여유·45°/s와 SDK 비율을 새 프로필에 옮기지 않았다. 실제 J4·J6 추종과 SDK 내부 보간은 현장 확인 대상이다. [실물 입력 Trace](../../tmp/act/tracking-stall.tb7d2q9m/trace.json) · [제어식](../../scripts/act/joint_teleop.py)

이전 단일 가중합 QP에서는 자세 오차를 줄일수록 같은 경로의 +Y 진행량이 100.69 mm에서 83.43 mm로 줄었다. 이번에는 사용자의 XYZ·회전 증분으로 먼저 관절 목표를 계산하고, 병진 중 남은 자유도에서만 자세 오차를 줄인다. 보조 가중치는 베이스 수평축 회전 0.36, 수직축 회전 0.10 m/rad다. 수직축의 비중을 줄여 사용자가 지정한 기울기를 우선했다. 자세 보조가 적용돼도 FK 위치가 같은지는 관절 명령을 SDK의 float32로 변환한 뒤 비교했다.

이전 QP 실물 Trace 789프레임의 실측 상태와 입력 증가분을 고정해 재생했다. 조작 후 중립 331프레임에서 새 명령의 관절 변화는 모두 0°였다. 병진·회전 입력이 있는 403프레임의 QP·송신 정밀도 FK·기존 이동량 판정은 P50 0.58 ms, P95 1.49 ms였다. 이전 실물 프레임 간격 P95는 52.4 ms였다. 새 방식의 실물 속도와 주기는 아직 측정하지 않았다. SDK 비율은 기존 0.10/0.5, 명목 주기는 20 Hz다. 팀 실물의 30 Hz·0.8/1.0과 차이가 있다. [재생에 사용한 기존 실물 Trace](../../tmp/act/tracking-stall.1s3vhda7/trace.json)

기존 전체 자세 IK는 `./scripts/bin/act record --gui --trial-joint`, 기본 운용은 `./scripts/bin/act record --gui`로 실행한다. 이전 절대 자세 피드백 QP의 구현과 기존 시험 명령은 Git 브랜치 `redesign/absolute-feedback-qp`의 `13af993`에 보존했다.

### 이전 절대 자세 피드백 QP의 비교 기록 (13af993)

**가중치 선정.** 병진 오차는 m, 회전 오차는 두 회전행렬 사이의 회전벡터(rad)로 계산한다. 수평축·수직축 회전 가중치가 각각 0.30/0.22, 0.36/0.25, 0.45/0.30 m/rad인 세 후보의 +Y 진행량과 최대 자세 오차는 100.69 mm·3.56°, 92.47 mm·2.79°, 83.43 mm·1.93°였다. 관절 증분 가중치도 함께 비교했다. 기존 자세 추종 감속이 시작되는 3°를 참고해 중간 후보를 선정했다. 실제 파지 허용각은 현장 확인 대상이다. 관절 증분 기본 비용 가중치는 0.008 m/rad이며 각 축의 정규화 위치 `u`(중앙 0, 양 끝 ±1)에 따라 `1 + 16u⁴`를 곱한다. 과거 분기 경계 999번에서 계수 0/4/16별 최대 관절 증분은 3.56/1.61/0.50°였다. 모든 관절에 같은 식을 적용하며 정지 중 중앙으로 되돌리는 항은 없다. [제어식](../../scripts/act/joint_teleop.py) · [기존 분기 경계 분석](teleop-path-comparison.md)

| 오프라인 비교 | 결과 |
|---|---|
| 과거 저위 270–347번, 같은 입력을 직전 결과에서 다시 적용, 이상 추종 | 요청 합계 XYZ (−30.33, +388.72, 0) mm. 기존 전체 자세 IK의 +Y는 59.52 mm, QP의 XYZ는 (−22.60, +92.47, +10.00) mm였다. J1 순변위는 +7.79→+10.94°. QP의 최대 상대 회전각은 2.79°, 베이스 수평축 성분의 최대 크기는 0.07°였다. 과거 실측 J4 +165.9056°를 지나는 시점까지의 모델 +Y는 8.36→11.01 mm였다. |
| 같은 경로에서 마지막 지정 자세 유지 | 관절 한계 부근에서 중립 2초 후에도 2.39°가 남았다. 반대 방향으로 24표본 이동해 여유가 생긴 뒤 중립 2초 후 0.00001° 미만으로 복원됐다. 별도 여유 자세에서 직접 지정한 +5° 기울기는 최대 지연 0.115°, 입력 해제 0.5초 후 잔차 0.00001° 미만이었다. |
| 최신 Joint Absolute 실물 관측 2,336개를 고정하고 QP 목표만 순서대로 재계산 | 최대 주기당 관절 변화는 기록된 4.324°에서 모델 2.068°로 줄었다. 배포 환경에서 QP·float32 FK·기존 이동량 판정 시간 P50/P95는 0.203/0.223 ms였다. 기존 실물 프레임 간격 P50/P95는 52.17/52.75 ms였다. 435번의 +Z 약 10 mm 요청에는 FK로 +9.77 mm 진행했지만, 실측 J6 +204.999°에서 송신 목표는 여전히 +205.70°였다. |

이 수치는 제어기 내부 보간과 실물 추종을 재현하지 않는다. 팀 실물 명령 주기 중앙값은 33.35 ms였고 당시 SDK 비율은 0.8/1.0이었다. 입력 가속 처리와 명령 모드도 달랐다. QP 연산 시간만으로 30 Hz나 SDK 비율 변경의 효과를 분리할 수 없어, 시험 프로필의 속도·가속도는 기존 값을 사용한다. [저위 실물 Trace](../../tmp/act/tracking-stall.tb7d2q9m/trace.json) · [최신 Joint Absolute 실물 Trace](../../tmp/act/tracking-stall.7c9qh9wd/trace.json)

기존 전체 자세 IK 시험은 `./scripts/bin/act record --gui --trial-joint`, 기본 운용은 `./scripts/bin/act record --gui`로 실행한다. QP 도입 전 전체 자세 IK 구현을 보존한 Git 기준점은 `redesign/pc-joint-teleop`의 `8e1db46`이다.

## 전체 자세 IK 관절 제어 시험과 데이터 수집

```bash
./scripts/bin/act record --gui --trial-joint
```

이 옵션은 기존 `measured-translation-trial.json`의 속도 1단계, SDK 비율 0.10/0.5, 추종 제한, 정체 감지와 Home·P1 설정을 사용합니다. PC가 Xbox의 절대 TCP 요청을 현재 관절 분기에서 풀고 공식 SDK Joint Absolute로 보냅니다. 회전 입력이 없으면 사용자가 마지막으로 지정한 방향을 유지합니다. Home과 P1에서 계산한 TCP +X는 베이스 위쪽을 향하지만, Mark7의 손바닥·손가락 축은 미확인입니다. 최초 중립에서는 실측 관절을 유지하며 자동 수평 맞춤이나 분기 전환을 하지 않습니다.

1. 운영자가 작업 공간과 정지 수단을 확인하고, GUI에서 시험용 Dataset을 선택합니다. 두 RGB 영상과 터미널의 `PC IK / Joint Absolute`를 확인합니다. 첫 시험은 기록과 같은 Indy7에서 두 출력값 `ref_frame`과 `tool_frame`이 각각 여섯 개의 0인 베이스·플랜지 설정으로 진행합니다. 좌표가 다르면 ARM 전에 시험을 중단합니다. 시작 자세를 자동으로 변경하지 않습니다.
2. Xbox 중립에서 **Share → Menu**로 녹화를 시작합니다. 1단계로 빈 공간에서 짧은 병진·회전 및 입력 해제 후 정지를 확인합니다. 파지에 쓸 방향을 지정하고 병진할 때 실제 손이 그 방향을 유지하는지 확인합니다. 평소 경로에서 한 방향이 더 진행되지 않으면 중립 후 조금 전의 반대 방향으로 조작해 응답을 확인합니다. 시험을 위해 기존 정체 위치까지 밀 필요는 없습니다. 예상 밖의 움직임에는 기존 Share DISARM·폐기를 사용하고, 즉시 정지가 필요한 상황에서는 현장 비상정지 절차를 따릅니다.
3. **Menu**로 종료하고 정지와 DISARM을 확인합니다. 이상이 있던 Episode는 **폐기**합니다. 정상인 짧은 Episode를 **저장**하고 `./scripts/bin/act dataset validate "$DATASET_ID"`로 프레임·카메라·타임스탬프를 확인합니다. 파지와 이탈을 포함한 작업이 정상이라면 같은 Recorder에서 해당 방식의 Dataset에 이어 수집합니다. 다음 Episode는 다시 Share로 명시적으로 ARM합니다.

**모드와 정지.** 기존 ARM·프레임·정상 종료 readback에 `op_state=17`, RAW `mode=10`, Joint Absolute `method=10`을 요구합니다. 기존 TCP 주기당 이동량·정체 판정에는 float32 송신 관절의 FK를 전달합니다. Menu 종료 시 공식 Soft Stop이 마지막 ACK 관절값을 약 0.2초간 `MoveTeleJ`로 반복하고 기존 StopTeleOp·Idle·빈 큐 확인으로 넘어갑니다. Share DISARM, 통신 장애와 Fault 정지 경로는 그대로입니다. [공식 Soft Stop](../../external/neuromeka-il/deploy/helper/controller_utils.py)

**도달 불가능한 입력.** 현재 분기에서 전체 XYZ·방향을 만족하지 못한 프레임은 마지막 ACK 관절을 유지합니다. 송신 ACK 뒤 그 프레임의 병진·회전 증가량을 버리고 같은 녹화 중에 다음 Xbox 입력을 받습니다. 혼합 입력이 불가능하면 사용자가 다음 샘플에서 방향을 바꿀 수 있습니다. 해가 있던 명령을 보냈는데 실물이 멈춘 경우에는 기존 정체 판정이 적용됩니다. SDK 거절·통신 실패·모드 상실은 기존 정지·폐기 대상입니다.

**기록.** 세션 시작 시 제어기의 MDH·관절 위치 한계를 한 번씩 읽습니다. 주기별 SDK 조회는 기존과 같습니다. HDF5의 `p_0`는 실측 TCP, `tele_abs_control_0`는 ACK된 관절 목표의 FK입니다. Episode 타이밍 파일에는 `action_source=fk_of_acked_move_tele_j`를 남깁니다. 세션 Trace에는 요청 TCP, 송신 관절값, FK, 응답, 계산 시간과 호스트의 보류 사유(`ik_hold_reason`)가 남습니다. 공식 ACT의 TCP Action과 두 RGB 전처리 규격은 같습니다. 향후 정책의 절대 TCP 출력도 같은 `JointTeleop.command` 변환을 사용할 수 있습니다. 실제 관절 속도는 저장한 Episode의 `qdot_0`에서 확인할 수 있습니다.

```bash
# TRACE에 세션 종료 시 표시된 경로를 지정해 ACK 명령과 실측 관절의 표본 변화율 비교
./scripts/bin/act replay-joint "$TRACE"
# 기존 실측 병진 + Task Absolute로 복구
./scripts/bin/act record --gui --limits scripts/act/measured-translation-trial.json
```

새 시험 옵션이 없는 `./scripts/bin/act record --gui`는 기존 현장 운용 설정을 사용합니다. 재생 출력에서 `recorded_peak_command_deg_s`·`recorded_peak_feedback_deg_s`는 한 Episode의 송신·관측 시각 차분으로 구한 축별 표본 최대값입니다. `first_unsolved_frame`은 별도의 이상 추종 모델에서 원래 요청을 재생한 결과입니다. 재설계 이전 개발 기준점은 `pre-teleop-redesign-20261206`(`c973268`)입니다. [5.62° 관절 목표 변화와 기존 분기의 도달 한계](teleop-path-comparison.md#pc-관절-명령으로-기존-trace-재생)

## 현장 수집 시험 · 파지 방향을 유지하는 작업 시작 자세

기존 P1과 같은 TCP 위치·방향을 만드는 분기 4에서 실측 XYZ 병진과 공식 SDK Task Absolute를 사용합니다. 최초 진입은 **기존 Home에서 작업 시작 자세까지 저속 MoveJ 한 번**입니다. 관절값 개별 입력이나 Conty는 필요 없습니다. Xbox의 View+A가 이동을 요청하고 Share가 별도로 ARM합니다. [Home·P1 경로 비교](teleop-path-comparison.md#home에서의-최초-진입)

### 최초 현장 시험

```bash
cd /home/sirlab2/minseo/capstone_act
work_trial=$(mktemp -d .act_deploy/work-start.XXXXXXXX)
./scripts/bin/act record --gui --trial-work-start-movej from-home --release-trace "$work_trial/entry.json"
```

1. 이 옵션은 운영자가 이번 세션의 **Home→작업 시작** 방향 시험을 명시적으로 승인하는 입력입니다. 기존 5/5 MoveJ 설정을 사용합니다. GUI에서 시험 Dataset을 선택하고 DISARM·Idle에서 빈 그리퍼, 두 RGB 영상, 셀 안 사람·작업물과의 거리, 링크·툴·배선 전체의 이동 여유 및 비상정지를 확인합니다. 시작 시 이동 명령을 보내지 않습니다.
2. 이미 Home이면 그대로 시작합니다. P1 또는 다른 자세에 있으면 **기존 Home 복귀 경로를 현장에서 확인할 수 있을 때만** View+Y로 Home을 요청하고 도착·정지를 기다립니다. 중립에서 View를 누른 채 A를 한 번 눌러 작업 시작 자세로 갑니다. 실측 J1–J6가 Home에서 축별 ±0.5° 이내인지 기존 Idle 조회로 송신 직전까지 확인합니다. P1에서는 View+A 직접 진입이 잠깁니다.
3. 운영자는 이동 전체에서 팔꿈치·Mark7·주변물 간격, 케이블 당김, 예상 밖 움직임과 도착 후 정지를 확인합니다. **View+A를 놓아도 MoveJ는 계속됩니다.** 통상 중단은 GUI **종료** 또는 Ctrl+C로 요청하고, 위험 시 현장의 물리 비상정지 절차를 사용합니다. 창의 X는 GUI만 닫습니다. 중단·접촉·추종 이상이 있었으면 그 시도를 운용에 채택하지 않습니다.
4. **Work start reached. DISARM.** 및 실제 정지를 확인합니다. 목표 J1–J6은 `[43.849361, 22.962401, −137.340755, 66.737001, 48.938397, 123.705194]°`입니다. 시험만 마칠 때는 그 자리에서 GUI **종료**를 누릅니다. 명시한 방향의 도착 기록과 정상 DISARM 종료가 있으면 Trace 옆에 `entry.from-home.candidate.json`이 생성됩니다. 이는 시험에 쓴 설정 사본입니다. 작업 셀에서 실제 여유를 확인한 운영자가 다음 단계에서 이 파일을 선택합니다. 기본 운용 파일에는 쓰지 않습니다.

### 시험 통과 후 수집

```bash
./scripts/bin/act record --gui --limits "$work_trial/entry.from-home.candidate.json"
```

- 첫 시험 직후 작업 시작 자세에 있으면 새 분기용 Dataset 선택 → Xbox 중립에서 **Share → Menu/녹화**로 시작합니다. 짧은 빈손 병진·회전·중립 정지, 실제 파지 방향, 인양·운반·내려놓기와 퇴피를 확인합니다. 기존 먼 고위 경로는 이 분기로 오프라인 완주가 확인된 범위 밖입니다.
- 다음 Episode는 **Menu/대기 → 정지 확인 → 저장 또는 폐기** 후 준비합니다. 확인된 종료점→Home 경로에서 **View+Y**, Home 도착 후 **View+A**, 작업 시작 도착 후 **Share → Menu**입니다. 이미 Home 또는 작업 시작에 있으면 해당 이동은 생략합니다. Recorder와 Dataset은 계속 열어 둡니다. 작업 종료점마다 Home까지의 실제 경로는 별도입니다. Home→작업 시작 시험 결과를 임의 종료점 출발에 적용하지 않습니다.
- 첫 저장 후 `./scripts/bin/act dataset list`와 `./scripts/bin/act dataset validate "$DATASET_ID"`로 HDF5·시각·카메라 행을 확인합니다. 다음 로그인에는 최초 시험 때 출력된 실제 후보 파일 경로를 `--limits`에 전달합니다. 같은 현장 조건에서 승인한 파일을 재사용할 수 있습니다.

종료 시 출력되는 Trace 경로(미지정 시 `tmp/act/tracking-stall.*/trace.json`)에서 시작 판정(`arm_start_pose`), ARM 모드 readback, 프레임별 J1–J6·직전 ACK 대비 XYZ/상대 회전 오차, `releases`의 중립 후 움직임, `collection_attempts`의 정지 결과를 확인합니다. 회전 오차는 SO(3) 각도로 계산합니다. Pitch가 −90°에 가까운 작업에서 RPY 표시값 각각의 차는 손의 회전량으로 쓸 수 없습니다. 직전 measured_tcp 실물 기록의 프레임 간격 중앙값은 51.67 ms, P95는 52.14 ms였습니다. 새 프로필에서 현장 비교할 기준입니다. [이전 실물 Trace](../../tmp/act/tracking-stall.k_lxww_v/trace.json)

이전 실측 병진 방식으로 돌아갈 때는 세션 종료 후 `./scripts/bin/act record --gui --limits scripts/act/measured-translation-trial.json`을 실행합니다. 기존 현장 기본 저속 설정은 `./scripts/bin/act record --gui`입니다. 이전 P1 분기까지 복구하려면 현장에서 확인한 복귀 경로로 물리 자세를 별도로 준비합니다. 기존 시연과 새 분기는 관절 관측 분포가 달라 별도 Dataset ID로 수집합니다. 추론에서는 같은 준비 분기·주기·제어 비율에서 복원한 **절대 TCP Action**을 Task Absolute에 보냅니다. Xbox 증분 적분은 시연 입력에만 적용됩니다. 실물 정책 실행은 별도 검증 대상입니다.

새 시험 파일로 가짜 장비를 연결해 Share→공식 Collector→GUI 정지·저장→관리 Dataset 검증→공식 전처리까지 확인했습니다. 5개 프레임 모두 송신 ACK와 Trace·HDF5 Action이 float32 정밀도에서 일치했고 manifest는 첫 실측 q를 `work_start`로 분류했습니다. `p_0`는 실측 TCP, `tele_abs_control_0`는 ACK 목표입니다. 전처리 후 위치(m)·회전·관절(rad)·이진 Mark7·Cam1/2 순서와 픽셀이 일치했습니다. 기존 학습 설정은 두 RGB와 관절 위치·속도, 직전 그리퍼 명령을 정책 관측으로 사용합니다.

### 작업 시작 자세의 수동 MoveJ 승인

잠긴 `work-start-trial.json`과 16/5 속도 시험 파일의 `movej_from_joints_deg`, `movej_exit_targets`는 빈 배열입니다. 최초 시험 옵션은 고정된 5/5 템플릿에 선택한 방향만 메모리에서 적용합니다. 시험 방향은 Trace의 `profile.trial_work_start_movej`에, SDK 송신 직전과 도착의 목표·실측 q는 `work_start_movej_send`와 `work_start_movej_reached`에 남습니다. 도착 판정에는 관절 허용오차, Idle·정지·빈 큐가 모두 필요합니다. 잠금 거절은 `work_start_movej_locked`와 GUI 결과줄에서 확인합니다.

**작업 시작 자세에서 Home으로 직접 이탈할 필요가 있을 때**는 같은 셀·툴·하중에서 반대 방향을 별도로 시험합니다. 진입 시험 직후 작업 시작 자세에서 다음 명령을 실행하고, 운영자가 **View+Y**로 한 번 요청합니다. 도착 메시지는 **Home reached. DISARM.**입니다. 이 명령은 P1 이탈이나 Home→작업 시작 방향을 열지 않습니다.

```bash
./scripts/bin/act record --gui --trial-work-start-movej to-home --release-trace "$work_trial/return.json"
```

양방향을 실제로 통과하고 운영자가 모두 승인한 경우에만, 두 시험 사본에서 해당 방향을 합칩니다. 아래 명령은 위에서 생성한 고유 시험 디렉터리에서 한 번 사용합니다.

```bash
(set -C; jq -ne --slurpfile entry "$work_trial/entry.from-home.candidate.json" \
  --slurpfile back "$work_trial/return.to-home.candidate.json" \
  '$entry[0] | .limits.arm_start.movej_exit_targets = $back[0].limits.arm_start.movej_exit_targets' \
  > "$work_trial/both.json") &&
  ./scripts/bin/act record --gui --limits "$work_trial/both.json"
```

### Home·P1 속도만 비교할 때

```bash
./scripts/bin/act record --gui --limits scripts/act/work-start-home-speed-trial.json
```

수집 프로필은 기존 MoveJ `5/5`를 사용합니다. 위 속도 시험 파일만 `16/5`를 사용하며, 두 파일의 다른 설정은 같습니다. 이미 여유가 확인된 **동일한 출발 관절·도착 관절 경로**에서 DISARM·Idle로 수동 요청합니다(Home은 View+Y, P1은 View+X). 새 분기에서 기존 P1로 직접 넘어가는 속도 시험은 준비 경로에 포함되지 않습니다. 실측 TCP 표본에서 속도와 도착·정지를 확인하고 Home과 P1을 따로 판단합니다. P1 실측은 8/5에서 최고 44.25 mm/s, 12/5에서 68.88 mm/s였고 출발 자세가 달랐습니다. 16/5의 약 92 mm/s는 후자 경로의 비례 추정이며, 16/5 및 17.5/5의 이동 속도 실측은 없습니다. 후속 실물 Trace에서 5/5 Home 두 건의 표본 최고 TCP 속도는 29.05·27.45 mm/s, 작업 시작 자세로 진입한 한 건은 8.08 mm/s였습니다. 100 mm/s 운용 설정은 미확정입니다. [후속 현장 Trace](../../tmp/act/tracking-stall.9e0cttqb/trace.json) 속도 시험은 수집을 시작하기 위한 선행 조건이 아닙니다.

### 이전 RGB Recorder · ACK 기준 병진 비교

```bash
cd /home/sirlab2/minseo/capstone_act
./scripts/bin/act record --gui --limits .act_deploy/tracking-stall-trial.json
```

J4 시험 직전과 동일한 Task Absolute 설정입니다. 병진 추종 오차 15~35 mm, 회전 추종 오차 3~10°에서 목표 증가분을 제한합니다. 정체 감지 시 정지·시연 폐기 후 Fault를 유지하며 Trace는 `tmp/act/tracking-stall.*/trace.json`에 저장합니다. Cam1·Cam2는 RGB8 640×480 @ 60 FPS로 엽니다. `--limits`를 생략하면 같은 두 보호 기능을 켠 현장 기본 파일 `.act_deploy/operation.json`의 기존 저속 설정을 사용합니다. [J4 오프라인 분석·실험 기록](teleop-online-avoidance.md)

### 실측 TCP 기준 병진 비교 시험

```bash
cd /home/sirlab2/minseo/capstone_act
./scripts/bin/act record --gui --limits scripts/act/measured-translation-trial.json
```

위의 `tracking-stall-trial.json`과 시험 프로필은 `xbox.translation_reference`만 다릅니다. 생략하거나 `previous_target`을 지정하면 병진 증가량을 직전 목표에 더합니다. `measured_tcp`는 입력 중 매 프레임 기존 실측 XYZ에 증가량을 더하고, 병진을 놓는 첫 프레임에는 실측 XYZ를 기준으로 한 번 정한 목표를 다음 병진 입력까지 유지합니다. 회전만 조작해도 고정된 XYZ를 사용합니다. 회전 목표는 기존 방식으로 누적하며 녹화 종료 시 Soft Stop은 마지막 ACK 목표를 사용합니다. 중립 동작은 호스트의 추가 선행과 실측 노이즈의 반복 반영을 막지만 실제 제동 거리와 잔여 움직임은 미검증입니다. Trace의 `profile.translation_reference`로 두 방식을 구분합니다.

두 프로필 모두 SDK 0.10/0.5, 5단계 병진 입력 최대 5 mm/주기입니다. 실측 기준에서는 전체 XYZ 목표가 직전 ACK에서 승인 상한(이 프로필은 10 mm/주기)을 넘으면 그 방향으로 상한까지만 생성합니다. 중립 전환에서도 제한된 위치를 고정하며 남은 거리를 이월하지 않습니다. 실제 송신 직전에도 기존 상한 검사를 거칩니다.

실측 기준의 병진 정체는 기존 1.5초 관측 창 전체에서 유효 병진 증가량과 ACK 목표 대비 다음 실측 위치 오차가 각각 0.3 mm를 초과하고, TCP 위치·자세와 전체 관절이 기존 정체 범위 안에 머물 때 판정합니다. 중립이나 주기당 상한으로 잘린 목표는 지속 입력 근거에서 제외합니다. Trace 이벤트에는 창 안의 최소 유효 병진 증가량(`min_measured_translation_step_mm`)도 기록합니다.

최신 1,873프레임의 실측값을 고정한 오프라인 재생에서 959·1465·1803번의 목표 변화량은 각각 10 mm였고 마지막 관측에서 정체가 검출됐습니다. 기존 방식은 원래 목표와 정체 검출 시점을 재현했습니다. 실측 기준 방식의 실제 속도·제동 거리·현장 오탐률은 미검증입니다. [재생 원본](../../tmp/act/tracking-stall.4qxetasa/trace.json)

## 환경 설치

프로젝트 루트에서 `uv`와 CUDA 장치 접근이 가능한 Linux x86-64를 사용합니다. 설치에는 Python 배포, PyPI, PyTorch 공식 wheel 및 ResNet18 가중치 다운로드가 필요합니다.

```bash
bash scripts/setup_act_env.sh
```

`.venv_act`에는 Python 3.10.16, Torch 2.7.1+cu128, torchvision 0.22.1+cu128, NumPy 2.2.3, h5py 3.13.0을 설치합니다. `scripts/act/uv.lock`이 패키지 버전과 아티팩트 해시를 고정합니다. Python 설치, uv 캐시, CUDA 캐시, 사전학습 가중치와 임시 파일은 `tmp/act/`에 둡니다. `nrmk_il`은 고정 커밋의 임시 사본에서 빌드하여 `.venv_act`에 설치합니다. 설치 명령은 학습을 시작하지 않습니다.

`.venv_act`의 실행 파일은 `tmp/act/python/`의 관리형 Python에 연결됩니다. `tmp/act/` 전체를 지운 경우 설치 명령으로 환경과 가중치 캐시를 다시 준비합니다.

공식 학습 환경의 직접 의존성과 함께 해석 가능한 하위 버전을 유지합니다. Torch 2.6.0 및 torchvision 0.21.0 대신 Blackwell을 지원하는 cu128 배포를 고정하고, CUDA 런타임·Triton·SymPy는 그 wheel의 요구사항으로 해석합니다. 공식 패키지 빌드의 `setuptools>=77` 조건을 위해 80.9.0을 사용합니다. `wandb`는 공식 코드가 import하므로 설치하고, 실험 로깅은 비활성화합니다. 오디오, ROS, Neuromeka SDK, 직접 RealSense 획득, VIVE, SpaceMouse 및 Robotiq 패키지는 이 단계의 의존성에 포함하지 않습니다. [공식 PyTorch wheel 조합](https://pytorch.org/get-started/previous-versions/#v271)

## 합성 데이터부터 정책 추론까지

```bash
bash tools/diagnostics/run_act_smoke.sh
```

이 진단은 GPU 행렬곱·역전파·ResNet18을 먼저 확인합니다. 이후 `tmp/act/runs/<실행 ID>/train/`에 공식 학습 파일을 복사하고 그 위치에서 공식 생성기, 전처리기, 로더와 `imitate.py`를 호출합니다. 입력과 출력은 각 실행 디렉터리에 있습니다. 생성기와 전처리기의 폴더 삭제 분기가 실제 데이터에 접근할 수 없도록 실행마다 새 경로를 만듭니다. 학습과 추론은 공식 ResNet18의 로컬 캐시를 사용합니다.

`single_robot_gripper_task.yaml`을 기준으로 카메라 `wrist`, `left`를 사용하고 Seed 0, 1 epoch, batch 32, worker 1로 실행합니다. 공식 생성기는 카메라 세 대와 `[0,1]` 범위의 연속 그리퍼 값을 생성합니다. 세 카메라가 HDF5에 남고 모델은 지정한 두 대를 사용합니다. 오프라인 정책은 공식 그대로 로드하고, 그리퍼는 배포 코드와 같은 clip·round 규칙으로 이진 명령을 확인합니다. 목표는 파이프라인 연결 확인입니다.

실행별 `run.log`, `train.log`, `hydra/.hydra/config.yaml`과 `train/weights/test_single_robot_gripper/<모델 ID>/`의 checkpoint, 통계, 설정을 확인할 수 있습니다. 기본 실행 환경에서 GPU가 감춰져 있다면 같은 프로젝트 루트의 GPU 접근 가능한 사용자 터미널에서 진단 명령을 실행합니다.

## 검증 결과

2026-11-29 KST 실행 `20261128T181410Z.VNTE6fC5`에서 RTX PRO 6000 Blackwell, 드라이버 595.99.02 및 cu128의 `sm_120`을 확인했습니다. CUDA 행렬곱과 역전파, ResNet18 forward가 통과했습니다. 공식 생성기와 전처리기는 각각 100프레임짜리 HDF5 5개를 기록했고, 공식 로더가 RGB 두 대와 Absolute Task Space Action으로 배치를 구성했습니다.

공식 학습기는 AdamW로 행동 복제 15회와 success head 1회를 갱신했습니다. 행동 복제 평균 loss는 `22.22354889`, success BCE는 `0.84792173`이며, 두 값 모두 유한했습니다. PyTorch CUDA 피크 할당량은 2,358.3 MiB였습니다. 저장한 checkpoint를 엄격 로드한 뒤 실제 합성 관측으로 `(1, 20, 10)` chunk, `(1, 13)` 단계별 출력, 회전 직교성과 determinant, 그리퍼 출력, 큐 재생성과 reset을 확인했습니다.

공식 예제 HDF5, 물리 장비, 실물 성능은 이 검증에서 확인하지 않았습니다.

## STEP 08 배포 환경

| 환경 | 역할 |
| --- | --- |
| `.venv` | 기존 Capstone Base, CPython 3.12.3, ROS Jazzy, SDK 3.4.2.2 |
| `.venv_act` | 공식 학습 및 오프라인 평가, CPython 3.10.16, NumPy 2.2.3 |
| `.venv_deploy` | 공식 Collector 및 로컬 추론, CPython 3.10.18 (20250808), SDK 호환 NumPy 1.26.4 |

```bash
bash scripts/setup_deploy_env.sh
```

배포 잠금 파일은 `scripts/act/deploy/uv.lock`입니다. 설치 스크립트는 Linux x86_64용 공식 Python 빌드와 SHA-256을 고정하고, 검사가 끝난 환경을 `.venv_deploy`에 연결합니다. 새 Python과 가상환경은 `.act_deploy/` 아래에 버전별로 두며 기존 배포 Python `.act_deploy/python/`과 학습 Python `tmp/act/python/`을 보존합니다. 시스템 site-packages는 사용하지 않습니다. 두 환경은 프로젝트 내부 uv·Torch·CUDA 캐시를 공유합니다. 기존 시스템의 GCC와 Linux 헤더로 evdev와 getch를 빌드했습니다. 설치 명령은 장치나 정책을 실행하지 않습니다.

기존 배포 환경의 CPython 3.10.16은 2025-03-17 빌드였습니다. CPython 3.10.18 `20250808` 빌드에는 Linux Tk/XCB 수정이 포함됩니다. 새 가상환경에서 기존과 동일한 패키지 73개, 필수 모듈 import, RTX PRO 6000의 CUDA 12.8 인식, Tk 단독 창과 가짜 RGB 두 장의 Recorder 프리뷰를 확인했습니다. [원인 이슈](https://github.com/astral-sh/python-build-standalone/issues/146) [공식 릴리스](https://github.com/astral-sh/python-build-standalone/releases/tag/20250808)

설치 시 교체된 환경의 백업 경로가 출력됩니다. 복구하려면 수집 세션이 종료된 상태에서 현재 `.venv_deploy` 링크를 `unlink .venv_deploy`로 해제하고, 출력된 백업 디렉터리를 `mv -T -- "$BACKUP" .venv_deploy`로 원래 위치에 돌려놓습니다. `BACKUP`에는 출력된 전체 경로를 지정합니다.

- SDK `neuromeka 3.4.2.2`, `numpy 1.26.4`, `protobuf 4.25.4`, `Pillow 9.5.0`, `PyYAML 6.0.1`, gRPC `1.59.0`을 설치했습니다. 기존 학습 환경의 NumPy·Protobuf·Pillow 핀은 SDK 요구사항과 충돌합니다. [SDK 메타데이터](https://pypi.org/pypi/neuromeka/3.4.2.2/json)
- 로컬 정책은 `torch 2.7.1+cu128`, `torchvision 0.22.1+cu128`, `ruamel-yaml 0.18.15`, `einops 0.8.1`, `wandb 0.19.7` 및 고정 커밋의 `nrmk_il 1.0.0`을 사용합니다. Collector와 입력은 `h5py 3.13.0`, `opencv-python 4.11.0.86`, `matplotlib 3.10.5`, `getch 1.0`, `pyrealsense2 2.56.5.9235`, `evdev 1.9.2`를 사용합니다. ROS, SpaceMouse, VIVE와 Robotiq 패키지는 설치하지 않았습니다.
- `uv pip check`에서 **73개 패키지**가 호환됐습니다. SDK, RealSense, evdev와 공식 Collector·로컬 정책·제어기, Xbox·Mark7 모듈을 장치 생성 없이 import했습니다. RTX PRO 6000 Blackwell에서 CUDA 12.8, `sm_120`, 행렬곱과 ResNet18 GPU forward를 확인했습니다.

### Checkpoint 호환성

```bash
bash tools/diagnostics/run_deploy_check.sh
```

기존 STEP 06 실행 `20261128T181410Z.VNTE6fC5`의 checkpoint, 통계, 설정과 합성 HDF5, 공유 ResNet18 캐시가 필요합니다. GPU에서 검증하며 기존 학습과 산출물을 재생성하지 않습니다. 결과는 `tmp/act/runs/deploy-*/`에 기록합니다.

검증 실행 `deploy-20261128T185117Z.P77mgVbN`에서 NumPy 2.2.3의 통계 pickle을 NumPy 1.26.4가 그대로 로드했습니다. 공식 로컬 `NN_policy`가 269개 모델 상태 항목과 `wrist`, `left` 입력 순서를 읽었습니다. 두 환경의 같은 11 tick 및 reset 이후 입력에서 RGB 전처리, 정규화, chunk, TCP 위치·회전·그리퍼의 최대 절대차는 모두 0이었습니다. chunk는 `(1, 20, 10)`이며 10개 목표를 소비한 뒤 새 chunk를 생성했습니다. 공식 후처리의 mm·Euler deg 변환과 이진 그리퍼 변환도 확인했습니다. 기존 파일 해시는 전후 일치했습니다.

학습 환경의 진단은 SDK import 이름과 YAML 읽기만 대체하고, 그리퍼 history의 NumPy 2 `float32`를 Python `float`로 변환했습니다. 공식 래퍼의 PyTorch indexed assignment가 해당 NumPy 2 스칼라를 거부했기 때문입니다. 배포 환경의 NumPy 1.26.4에서는 공식 래퍼가 그대로 실행됐습니다. 두 환경에서 공식 로컬 래퍼를 비교한 결과와 별도로, 공식 학습 로더의 OpenCV resize와 공식 배포의 TorchVision resize는 합성 첫 프레임에서 최대 **0.5360 (`wrist`), 0.5706 (`left`)**만큼 달랐습니다. 학습·실배포 영상 전처리 일치와 정책 성능은 후속 데이터 검증 항목입니다.

## Xbox·Mark7 연동

`EvdevXbox.connect()`는 명시한 경로의 Linux 축·버튼 프로파일을 검사합니다. 기본 Share 후보는 `KEY_RECORD`이고, 실제 드라이버가 쓰는 코드가 다르면 확인한 코드를 명시적으로 지정합니다. `XboxDevice`는 `reset()`, `get_input()`, `exit()`를 통해 시연 개시 TCP를 기준으로 공식 `TaskControlTransformation.apply()`의 절대 `xyz mm + Euler XYZ deg`를 반환합니다. 입력을 놓으면 마지막 목표를 유지합니다. `absinfo()`와 `active_keys()`로 현재 커널 상태를 읽으며 조회 오류, 잘못된 입력, 0.25초를 넘긴 샘플에서 `valid=False`를 반환합니다. 성공한 ioctl은 커널이 보존한 상태를 반환하므로 무선 링크의 신선도를 증명하지 않습니다. [Linux 입력 상태](https://docs.kernel.org/input/event-codes.html) · [Linux xpad 키 매핑](https://github.com/torvalds/linux/blob/master/drivers/input/joystick/xpad.c)

| 입력 | 적용 동작 |
| --- | --- |
| 왼쪽 스틱 상하·좌우 | X·Y |
| LT / RT | +Z / −Z |
| D-pad 좌우·상하 | Roll·Pitch |
| 오른쪽 스틱 좌우 / 상하 | Yaw / 미사용 |
| A / B | Grasp `0` / Open `1`. 선택 유지 |
| Share | ARM 요청 또는 입력 권한 즉시 해제 및 DISARM 요청 |
| View + Y | 정지·Idle 확인을 받은 경우 공식 Home 요청 |
| View + X | 후보 A 시험 프로필에서만 기존 Home 절차로 A 요청 |
| View + LB / RB | 직선 속도 한 단계 감소 / 증가 |
| Menu | 명시적 입력 권한이 있는 중립 상태에서 시연 시작. 놓았다 다시 누르면 종료 |
| View 단독 / LB·RB 단독 / X·Y 단독 | 조합키 / 미사용 / 미사용 |
| View + A / View + B | Recover·Zero 제외. Grasp·Open도 발생하지 않음 |

공식 Collector 기본값 `control_dt=0.05 s`와 SpaceMouse 예제 `0.10 m/s`, `0.50 rad/s`를 참고합니다. `View+LB/RB`는 설정된 병진·회전 상한을 각각 10%씩 조절합니다. 기본은 1단이며, 설정의 `speed_level`로 1–10단을 지정할 수 있습니다. 공식 gain 곡선을 적용한 뒤 복합 벡터의 노름을 제한하고 공식 주기로 적분합니다.

`scripts/act/mark7.py`는 Base의 `mark7.yaml`을 그대로 읽습니다. Base 인코더가 ROS 노드 안에 있으므로 필요한 11바이트 인코딩만 가져와 Base 패킷과 바이트 단위로 비교합니다. 포트 잠금과 115200 8N1을 유지합니다. 공식 Robot이 호출하는 두 메서드는 nonblocking FD에 동기 쓰기를 수행하여 오류를 호출자에게 전달합니다. `1=Open`, `0=Grasp`이고, 동일한 직전 쓰기 성공 명령은 생략합니다. 한 명령의 두 패킷을 모두 쓴 뒤에만 `last_written_command`를 갱신합니다. `gripper_pos`와 `is_grasping`은 `None`이며, 쓰기 성공은 물리 파지 성공을 뜻하지 않습니다.

`create_xbox_scheduler()`는 공식 Scheduler 생성 중에만 `TeleopDataCollector(device=...)` 인자를 연결한 뒤 공식 팩토리와 설정 레지스트리를 복원합니다. 단일 로봇 초기화에만 사용합니다. `Robot.gripper_client`에 Mark7을 주입하며 Collector는 `gripper_command`만 기록합니다. `bind_local_mark7_policy()`는 로드된 공식 로컬 정책이 Absolute Task Space·이진 그리퍼이고 측정 그리퍼 입력을 요구하지 않을 때 연결합니다. 공식 로컬 모델이 필수 키로 넘기는 미지원 값은 배열 변환 후 결측값이 되며, 정책 입력 선택에서 제외됩니다. `observation.prev_gripper_command`는 사용할 수 있습니다. ACT 실물 추론의 장치 설정과 소유권은 [v1 실물 추론 절차](#v1-실물-추론)를 따릅니다.

### 테스트와 실물 실행 전 항목

```bash
(
  source scripts/act/workspace.sh
  export PYTHONPATH="$ACT_ROOT:$ACT_IL_REPO/deploy:$ACT_IL_REPO/train/nrmk_il/src"
  "$ACT_ROOT/.venv_deploy/bin/python" -B -m unittest discover -s tests -v
)
```

STEP 09-A는 배포 환경에서 기존 회귀 테스트 19개와 제어 경계 테스트 26개를 실행해 총 45개를 통과했습니다. 가짜 gRPC stub에 설치된 IndyDCP3 3.4.2.2 메서드를 연결해 실제 요청 protobuf와 deadline, 호출 순서와 횟수를 확인했습니다. SDK 채널, USB, 시리얼, 카메라 생성은 테스트에서 차단했습니다. 정상 종료된 짧은 Episode에서 공식 HDF5 파일과 TCP·그리퍼 Action을 확인했습니다.

## STEP 09-A Task Absolute 제어권과 정지

`scripts/act/task_absolute.py`의 `guarded_xbox_scheduler()`는 단일 로봇을 받아 프로세스 잠금을 잡고 공식 Scheduler를 구성합니다. 초기화는 SDK의 실제 로봇 연결 플래그, Idle, 모션 플래그와 큐를 조회합니다. 이미 TELE_OP나 다른 모드에 있는 로봇은 기존 상태 그대로 두고 시작을 거부합니다. STEP 09-B 진단 진입점은 동일 checkout의 `.act_deploy/task_absolute.lock`을 사용합니다. 이 잠금을 사용하는 프로세스끼리만 배타적입니다. 설치된 SDK의 제어 경로에서 다른 SDK 클라이언트나 제조사 UI까지 배제하는 소유권 토큰을 확인하지 못했습니다. 실제 연결 전 Base, 팀 캡스톤, 제조사 UI의 실행 작업과 원격 제어원을 운영자가 확인합니다.

`create_xbox_scheduler()` 단독 호출과 공식 `collect_data.py`는 이 제어권 경계를 적용하지 않습니다. 프로젝트의 Task Absolute 실물 검증은 `guarded_xbox_scheduler()`를 호출하는 진단 진입점을 사용합니다.

| 입력 또는 상태 | 제어 경계 |
|---|---|
| 시작 또는 DISARM에서 Menu | TCP 송신과 TELE_OP 진입을 허용하지 않습니다. |
| Share ARM | 승인된 한계, 중립 Xbox, 유한한 초기 TCP와 Idle을 확인합니다. XYZ 제한을 켠 경우 초기 TCP 범위도 확인합니다. `StartTeleOp` ACK와 `op_state=17`, `GetTeleOpState`의 `TELE_RAW=10`, `TELE_TASK_ABSOLUTE=0` 확인 뒤에만 Xbox 권한을 활성화합니다. |
| ARM 후 Menu | 공식 `_collection_fn()`이 Menu 상승 에지에서 기록을 시작합니다. 새 이동 목표는 기록 구간에만 허용합니다. |
| Menu로 정상 종료 | 공식 Soft Stop이 마지막 승인 목표를 재송신하고 공식 종료 hook으로 넘어갑니다. `StopTeleOp`과 Idle 확인을 마친 정상 Episode만 `s`로 저장하거나 `e`로 폐기합니다. 다음 Episode에는 새 Share가 필요합니다. |
| Share DISARM 또는 시연 장애 | 마지막 목표를 재송신하지 않습니다. 정지를 시도하며 현재 Episode를 폐기합니다. 명시적인 DISARM은 정지가 확인되면 새 Share를 받을 수 있습니다. 입력, SDK, 목표, Mark7 장애는 같은 세션에서 재ARM할 수 없습니다. |
| View+Y 또는 키보드 `1` | 승인된 Home과 중립 입력이 있고 기록·대기 저장이 없는 DISARM + Idle에서 공식 `default_home_movement()`의 `MoveJ`를 실행합니다. 관절 오차 범위 도달과 Idle을 확인합니다. |
| 키보드 `2` 또는 `3` | `2`는 Home 뒤 DISARM 상태에서 새 Share와 Menu를 기다립니다. `3`은 확인된 ARM 없이 수집 경로를 열 수 없습니다. 실행 중 쌓인 키는 복귀 때 버립니다. |

공식 `Controller.set_teleop()`은 첫 장치 조회 전에 모드를 바꿀 수 있고, `set_idle()`에는 자동 복구와 direct teaching 해제 경로가 있습니다. 프로젝트 초기화는 상태를 조회해서 Idle을 요구합니다. Share ARM은 공식 `Robot.start_teleop()`을 호출하고 모드가 확인된 뒤 기록 루프 진입을 허용합니다. 공식 Collector의 Observation 처리, 입력과 기록 루프, Mark7 의미 및 HDF5 Writer를 사용합니다. 명시적 Home은 공식 기본 hook을 사용합니다. SDK 명령은 `Robot.start_teleop()`과 `Robot.tele_move()`를 통해 `start_teleop(method=0)`과 `movetelel_abs()`에 도달하며, 프로젝트 경계가 제어 명령의 `Response.code=0`을 요구합니다. RTDE 성공 응답의 `response` 필드는 선택적이며 필요한 상태 필드를 확인합니다.

`TaskLimits`는 사용자가 승인한 병진 변화율(mm/s), SO(3) 회전 변화율(deg/s), SDK 속도·가속 비율, RPC 및 상태 확인 시간을 요구합니다. 선택적으로 동일 좌표계의 XYZ 범위(mm)를 검사합니다. 첫 목표는 SDK에서 다시 읽은 TCP에 비교하고 이후 목표는 마지막 승인된 명령에 비교합니다. 6개 값의 유한성, 두 목표 사이의 거리·회전각 및 송신 간격은 항상 검사합니다. 링크 전체의 충돌, 관절 Home 경로, 실제 TCP 추종·속도 및 특이점 동작은 실제 설정과 제조사 제어로 별도 확인합니다.

gRPC unary deadline은 SDK의 Control 및 RTDE 호출에 적용합니다. deadline 이후 로봇에서 이미 수락된 명령이 취소됐는지는 알 수 없습니다. 정상 `StopTeleOp`이 거절되거나 정지를 확인하지 못하면 SDK의 `StopMotion(CAT2 / SMOOTH_ONLY)`를 시도합니다. Home 실행 실패는 CAT2 정지를 시도합니다. SDK 응답과 `Idle`, `is_in_motion=false`, `is_stopping=false`, `motion_queue_size=0`을 함께 확인합니다. 실패하면 오류와 미확정 상태가 남습니다. Ctrl+C 및 SIGTERM에서 움직임 중이었다면 같은 정지 경계로 들어갑니다. 정지가 불확실하면 운영자와 물리 E-stop 절차에 따릅니다. 호스트 강제 종료, 전원 상실, 통신 상실에는 소프트웨어 정지의 보장이 없습니다.

명시적 Share 요청에서 기존 준비 조건을 확인한 뒤 공식 `StopTeleOp` → `StartTeleOp` 순서를 첫 시도부터 사용합니다. Stop 응답과 Idle·정지·빈 큐를 확인한 뒤 Start를 요청합니다. Start 응답 직후 상태는 진단에 사용하고, ACK 이후 0.2초를 넘겨 다시 읽은 Task Absolute 모드에서 ARM을 승인합니다. 공식 Collector의 확인 시점을 기존 ARM 타임아웃 안에 적용합니다. 이 시점에 Idle이면 기존 명시적 Share 요청 안에서 한 번만 준비 조건을 확인하고 재시도합니다. Collector 진입 확인은 상태 조회로만 수행하며, 기록 중 장애는 기존 정지 경계로 전달됩니다. 최초 `MoveTeleL`은 Menu 또는 GUI 녹화 요청과 기존 모드 확인을 거친 뒤에 송신합니다. [공식 전환 코드](https://github.com/neuromeka-robotics/neuromeka-il/blob/6d3e1bb9bfe7e4886f83141c443df39f7078fad0/deploy/helper/controller_utils.py#L142-L156)

`record-check.w0v1F8Ga`에서는 Collector 진입이 Idle에서 거절됐고 관측·목표 송신이 각각 0건이었습니다. 공개 SDK·Collector에는 첫 목표의 제조사 제한 시간이나 GA12의 모드 해제 원인이 명시돼 있지 않습니다. `--release-trace`의 `teleop_events`는 Start·Stop 요청과 응답, ARM·Collector 상태를 `frames`의 첫 송신과 같은 호스트 시계에 기록합니다. RPC deadline 오류에는 호출 이름과 설정 시간을 포함합니다. [실패 Trace](../../tmp/act/record-check.w0v1F8Ga/trace.json)

`EvdevXbox`는 파일 디스크립터 `POLLHUP`·`POLLERR`·`POLLNVAL`, ioctl 오류 및 오래 걸린 조회를 검출합니다. 재연결 시 다른 장치를 자동으로 열지 않습니다. `absinfo()`와 `active_keys()`의 성공은 커널 상태 조회를 의미합니다. 정상적인 중립·스틱 유지 중 이벤트가 없을 수 있고, 블루투스 링크 장애가 커널의 장치 제거로 바로 드러나지 않을 수 있습니다. STEP 09-B는 물리 USB 유선 연결을 먼저 검증합니다. [Linux 입력 이벤트 문서](https://docs.kernel.org/input/event-codes.html)

### STEP 09-B Indy7 GA12 연결 플래그 호환성

현장 Indy7에서 `GetControlData`는 `OP_IDLE`과 실물 모드로 응답했지만 `is_robot_connected`는 `False`였습니다. 이 필드는 `proto3 bool`이어서 SDK 3.4.2.2가 생략과 명시적 `False`를 같은 값으로 반환합니다. 공식 Neuromeka IL과 indy-ros2의 해당 제어 경로는 `op_state`를 사용하며, [공식 IL 예제](https://github.com/neuromeka-robotics/neuromeka-il/blob/6d3e1bb9bfe7e4886f83141c443df39f7078fad0/deploy/helper/notebook/robot_example.ipynb#L66)에도 Idle과 `False`가 함께 기록돼 있습니다.

사용자 승인에 따라 세션 첫 응답이 `False`일 때, 설치된 `neuromeka==3.4.2.2`와 성공한 `GetControlInfo`의 `Indy7` 및 `3.3.2-GA12`가 함께 확인된 경우에만 이 플래그를 제어 필수 조건에서 제외합니다. 컨트롤러 버전은 날짜 없는 빌드명 또는 확인된 날짜가 붙은 `3.3.2-GA12 [2026.09.15]`를 허용합니다. SDK 반환값은 그대로 노출하고 적용 시 진단 로그에 `False`를 기록합니다. 그 외 조합과 시작 응답이 `True`였던 세션은 기존 필수 조건을 적용합니다.

호환 경로는 ARM과 승인된 Home 송신 전에 컨트롤러 식별을 재확인합니다. `GetServoData`에서 6축 서보 활성과 6축 브레이크 해제를 확인하고, Task Absolute 모드 확인 및 TCP 목표 송신 전에도 재확인합니다. 실물 모드, Idle 및 빈 모션 큐, SDK ACK, `TELE_OP`·`TELE_RAW`·Task Absolute readback, 기존 입력·작업공간·속도 제한 및 정지 확인은 계속 적용됩니다. `id=0/state=255`는 의미 미확인 값으로 남겨두며 코드에서 제어 승인 근거로 사용하지 않습니다. 이 변경은 현장 사용자가 승인한 호환 범위에 적용되며 제조사 안전 설정을 바꾸지 않습니다.

배포 환경에서 기존 45개와 호환성 테스트 9개가 오프라인에서 통과했습니다. 가짜 SDK에서 원본 `False` 보존, 다른 버전·모델 거부, 서보·브레이크 오류와 조회 실패의 ARM 차단, 송신 중 서보 상태 이상 시 마지막 목표 재전송 없는 정지를 확인했습니다.

### 공식 Collector 중심 리팩터링

공식 Collector 프레임의 `GetControlData` 응답을 `op_state` 검사에 재사용합니다. 송신 전 `GetTeleOpState`와 GA12 `GetServoData`는 유지합니다. 첫 목표의 Xbox 기준 자세는 공식 관측을 사용합니다. 승인된 병진·회전 변화량을 확인하는 첫 송신 경계는 더 최근의 실제 TCP를 얻기 위해 별도 조회를 유지합니다. 관측 후 TCP가 바뀐 가짜 SDK 테스트에서 이 확인이 목표를 차단했습니다.

첫 기록 프레임의 별도 50ms 대기를 제거했습니다. Menu 대기는 공식 Collector의 동작을 따릅니다. 기록 주기와 Xbox 적분 주기는 공식 `control_dt`를 사용합니다. 목표 간 변화량 상한은 실제 두 송신 사이의 최소 간격에 의존하므로, 기록 중 `_sent_at` 대기를 유지했습니다. 예를 들어 공식 50ms 프레임에서 첫 목표가 프레임 시작 30ms 뒤, 두 번째 목표가 다음 프레임 시작 5ms 뒤에 준비되면 송신 간격은 25ms입니다. 대기 제거와 변화량 보호의 동등성이 확인될 때까지 이 항목은 보류합니다. 속도·가속도 비율은 초기화에서 검증한 공식 config에 고정합니다. 매 목표마다 같은 비율을 다시 비교하지 않습니다.

| SDK 호출 수 | 공식 | 리팩터링 전 일반 / GA12 | 리팩터링 후 일반 / GA12 |
|---|---:|---:|---:|
| 첫 기록 목표 프레임 | 2 | 5 / 6 | 4 / 5 |
| 이후 정상 기록 프레임 | 2 | 4 / 5 | 3 / 4 |

위 호출 수는 로봇 한 대와 기본 관측을 사용하는 가짜 SDK 기준입니다. 실제 주기와 네트워크 지연은 측정하지 않았습니다. 모드·서보 검사와 첫 실측 확인을 유지하므로 프레임당 2회 목표는 보류 상태입니다.

배포 환경의 오프라인 회귀 테스트 58개가 통과했습니다. 정상 종료 재송신은 기존 HDF5 프레임에 추가되지 않았고, Soft Stop 중에 단절이나 Share DISARM을 감지하면 남은 재송신을 중단하고 Episode를 폐기하는 것을 확인했습니다.

정상 Menu 종료는 공식 Soft Stop의 약 0.2초 재송신과 공식 종료 hook을 사용합니다. 재송신 직전 Xbox를 확인하며 마지막 승인 목표만 허용합니다. 단절, Share DISARM, 신호, SDK 거절 또는 Mark7 오류는 공통 실패 종료 경계로 전달됩니다. 이 경로는 추가 목표 송신을 중단하고 `StopTeleOp`과 기존 정지 확인을 수행합니다. 팔 SDK가 거절한 틱은 Mark7 명령과 정상 Episode 저장으로 진행하지 않습니다. 정상 종료의 Idle·빈 큐 확인은 한 곳에서 수행하며, 기존 CAT2 대체 조건은 유지합니다.

Home은 기존 공식 `MoveJ`, 도착 오차, 이동 중 Xbox 중립 및 승인 설정을 유지합니다. 사전 Idle 재확인 하나를 통합했고, 완료 폴링에서 동일 관절·상태·모션 응답을 재사용합니다. Share와 Menu 사용법, 시연별 재ARM, 프로젝트 잠금, 실물 진단의 저장 금지와 공식 HDF5 구조를 보존했습니다. 공식 Submodule 소스는 변경하지 않았습니다.

## STEP 09-B 운영자 검증 순서

아래 장치 명령은 STEP 09-B 승인 뒤 별도 터미널에서 실행합니다. 일반 설치와 자동 테스트에는 포함되지 않습니다. 프로젝트 루트에서 다음 변수를 준비합니다. 실제 장비 경로, IP, 시간과 제한은 현장 운영자가 설정합니다.

```bash
source scripts/act/workspace.sh
export PYTHONPATH="$ACT_ROOT:$ACT_IL_REPO/deploy:$ACT_IL_REPO/train/nrmk_il/src"
PY="$ACT_ROOT/.venv_deploy/bin/python"
"$PY" -B -m tools.diagnostics.task_absolute_check --help
```

1. Conty에서 현재 운전 모드가 외부 SDK 제어를 허용하는지 확인합니다. 현장 운영자가 물리 E-stop의 위치와 작동 절차, 작업 반경 및 주변 인원 상태를 확인합니다. 제조사 UI와 다른 Base·SDK 프로세스가 로봇을 제어하지 않는지 확인합니다. 외부 제어 허용 여부가 불명확하면 읽기 전용 확인까지만 진행합니다.
2. 실제 유선 Xbox를 연결합니다. `--xbox-status`로 각 축의 부호와 Share, Menu, View 조합, A/B를 확인합니다. 로봇 송신 전에 정상 스틱 유지와 유선 분리가 어떻게 표시되는지 확인합니다. Share 코드가 기존 프로필과 다르면 확인된 코드만 `--share-code`에 추가합니다.
3. `--sdk-status`로 연결, Idle·모션 큐, TCP `p`, `q`, `ref_frame`, `tool_frame`, 제조사 Home 값을 읽습니다. 제조사 Home 조회값과 사용할 Capstone Home을 확인하고, 초기에는 승인된 Home이 없으면 설정에서 생략합니다.
4. 초기 TCP와 작업공간, 방향, 허용 선속도·각속도, SDK 비율 및 통신 시간을 승인합니다. Home을 활성화할 때 관절 경로의 주변 간섭과 제조사 제한도 확인합니다. 동일 프로젝트에서 한 제어 프로세스만 실행합니다.
5. `--arm-check`로 DISARM에서 스틱과 Menu, 키보드 `3`이 모드를 바꾸거나 이동시키지 않는지 관측합니다. Home을 첫 검사에서 생략하면 `1/2`도 이동하지 않습니다. 이후 중립에서 Share로 모드 전환을 확인하고 Menu 없이 두 번째 Share를 눌러 명령을 보내기 전 정지 절차를 먼저 확인합니다. SDK 상태와 실제 로봇 상태를 함께 관측합니다.
6. 정지 방법이 확인된 뒤 새 ARM과 Menu를 사용합니다. 승인된 좁은 범위에서 한 번에 한 축만 짧게 움직여 명령 방향과 실제 TCP 추종을 확인합니다. Menu 정상 종료와 Idle을 확인하고 `e`로 폐기합니다. 버퍼 초기화가 완료되면 `Not saved`가 표시됩니다.
7. 정상 정지가 확인된 뒤, 먼저 움직임이 없는 상태에서 유선 분리나 종료 신호를 시험합니다. 정지 응답과 오류 상태를 관측하고 장애 후 자동 재ARM이 없는지 확인합니다. 승인된 조건에 한해 제한된 Xbox Task Absolute 조작 및 정상 종료를 반복합니다.

```bash
# Xbox 확인과 SDK 상태 확인은 각각 읽기 전용입니다.
"$PY" -B -m tools.diagnostics.task_absolute_check --xbox-status --xbox "$XBOX_EVENT"
"$PY" -B -m tools.diagnostics.task_absolute_check --sdk-status --ip "$INDY_IP" --rpc-s "$SDK_RPC_S"

# STEP 09-B에서 한계 승인과 실제 유선 입력 확인을 마친 뒤에만 실행합니다.
"$PY" -B -m tools.diagnostics.task_absolute_check --arm-check "$APPROVED_LIMITS_JSON" \
  --ip "$INDY_IP" --xbox "$XBOX_EVENT"
```

승인 파일은 JSON이며 저장 위치는 프로젝트의 `tmp/act/step09b/`를 사용합니다. `wired_usb_confirmed`에는 운영자가 확인한 뒤 `true`를 넣습니다. `limits`는 `approved: true`, `tcp_min_mm`, `tcp_max_mm`(각 XYZ 세 값), `linear_mm_s`, `angular_deg_s`, `vel_ratio`, `acc_ratio`, `rpc_s`, `settle_s`가 필요합니다. `limits.home`을 넣을 때는 `joints_deg`(여섯 값), `vel_ratio`, `acc_ratio`, `tolerance_deg`, `settle_s`가 필요합니다. `xbox`는 `max_pos_speed`(m/s), `max_rot_speed`(rad/s)와 필요시 `max_age`(s), `speed_level`을 받습니다. Xbox 속도 상한은 `limits`를 넘을 수 없습니다. 테스트 수치는 실물 승인 파일로 재사용하지 않습니다.

`--arm-check`는 빈 공식 카메라 구성과 Mark7 비활성 설정을 사용합니다. Task Absolute SDK 및 공식 Collector를 사용하며, 공식 구조상 Menu 이후 메모리 Episode는 필요하지만 `s`로 HDF5를 저장할 수 없습니다. 첫 진단만으로 제조사 클라이언트 배타권, 실측 정지시간, 실제 TCP 기준·추종, Bluetooth 단절, 카메라 추가 시 정지 지연 또는 실물 Mark7이 검증되지는 않습니다. 기존 공식 로컬 정책의 하드웨어 실행 경로에는 이 제어 경계가 아직 연결되지 않았습니다.

### 입력 해제 지연 기록

기존 승인 설정으로 실행하는 `--arm-check`에 아래 옵션을 추가합니다. 승인된 한 축의 입력을 놓은 뒤 Menu를 바로 누르지 않고, 기록 중 중립 구간을 남깁니다. Menu 종료, `e` 폐기, Ctrl+C로 세션을 마치면 진단 JSON이 기록됩니다.

```bash
TRACE_DIR=$(mktemp -d "$ACT_ROOT/tmp/act/step09b/release.XXXXXXXX")
"$PY" -B -m tools.diagnostics.task_absolute_check --arm-check "$APPROVED_LIMITS_JSON" \
  --ip "$INDY_IP" --xbox "$XBOX_EVENT" --release-trace "$TRACE_DIR/trace.json"
```

진단은 기록 중 `MoveTeleL`을 시도한 최근 4,096프레임을 메모리에 보관하고 `dropped_frames`에 이전 프레임의 유실 수를 표시합니다. 프레임마다 기존 실측 TCP·관절값, evdev 원본 및 정규화 축, 데드존·축 매핑 후 이동/회전 입력, 목표와 SDK 요청·응답 시각을 기록합니다. 진단용 추가 SDK 조회나 프레임별 파일 쓰기는 없습니다. 메뉴 종료 후 Soft Stop 재전송은 이 측정에서 제외합니다.

`releases`는 이동 입력 후 처음 전체 축이 중립으로 관측된 시각, 마지막 목표 변경, 중립 이후 목표 변경 여부, 위치·상대 회전 오차 및 마지막 움직임으로 관측된 시점까지의 시간을 제공합니다. 실측 오차는 송신 전에 확보한 실측값과 직전에 수락된 목표 사이에서 계산합니다. 입력 시각은 커널 상태 조회 시작 시각입니다. 움직임 시간은 연속 실측값의 차이가 0.02 mm 또는 0.02°를 넘은 마지막 표본을 기준으로 하며, `quiet_tail_after_neutral_s`가 짧으면 충분한 정지 구간을 관측하지 못했을 수 있습니다. 이 기준은 결과 분석에만 적용합니다.

### STEP 09-B 실물 결과

- 기존 운영 경로에서 Indy7 GA12와 SDK 3.4.2.2의 ARM/DISARM과 공식 Task Absolute 모드 전환, 유선 Xbox의 저속 X/Y/Z 및 Rx/Ry/Rz 조작을 확인했습니다.
- Menu 기록 시작·종료와 Idle·빈 큐 복귀, `e`로 메모리 Episode 폐기를 확인했습니다. 버퍼 초기화 뒤 `Not saved`가 출력됩니다. Ctrl+C 종료 요약은 `phase=disarmed, idle_stop_confirmed=True, error=None`이었습니다.
- `tmp/act/step09b/release.EzMH8Q1i/trace.json`의 기록 프레임 705개에서 `MoveTeleL` 응답은 모두 `code=0`이었습니다. 프레임 간격 평균 51.337 ms, 중앙값 51.356 ms, P95 51.715 ms, 최대 55.747 ms로 실측 19.48 FPS였습니다. SDK 요청·응답 시간은 중앙값 0.497 ms, P95 0.614 ms, 최대 3.109 ms였습니다. Xbox 상태 조회 시작부터 송신까지의 중앙값은 50.309 ms였습니다.
- 중립 관측 뒤 7회 모두 TCP 목표가 고정됐고, 실측 TCP 오차가 줄어드는 동안 J1·J5와 J4·J6의 보상 움직임이 관측됐습니다. 공식 Indy7 모델은 현재 Home이 기구학적 특이점에 가까움을 보여 줍니다. 11.98초 검출은 관절 증분이 거의 없는 구간의 고립된 TCP 자세 표본에서 발생했습니다. Home 부근의 특이성과 입력 해제 뒤 관절 추종은 실제 작업 자세와 운용 속도 선정 시 검토합니다.
- **미완료** 항목은 정상 운용 속도, 작업반경, Home 동작 검증, 공식 최소 구현 후보의 실물 적용입니다. 위 결과의 범위는 기존 운영 경로의 저속 시험입니다.

#### 입력 해제 뒤 추종과 작업 자세

`release.EzMH8Q1i`의 해제 7건은 병진 4건과 Pitch 3건입니다. 최초 중립 관측에서 위치 오차는 0.16–1.05 mm, 회전행렬 기준 자세 오차는 0.05–0.69°였습니다. 모든 구간에서 마지막 관측까지 오차가 줄었고 일부 Pitch 구간에서는 J5가 약 10–15° 움직이며 J4와 J6이 서로 반대로 움직였습니다. 11.98초 표본의 프레임 간 변화는 위치 0.0004 mm, 자세 0.0214°였습니다. 이 값은 마지막 임계값 초과 표본의 시각이며 연속 움직임의 지속시간으로 해석할 수 없습니다.

Xbox는 시연 시작 때 실측 TCP를 기준으로 병진 변위와 Euler 회전 오프셋을 누적합니다. 공식 `TaskControlTransformation.apply()`가 이를 절대 TCP 목표로 변환합니다. 입력이 중립이면 누적값이 멈추고 기록 루프는 같은 목표를 계속 보냅니다. 순수 병진에서는 기존 자세 목표가 유지됩니다. 기존 자세를 추종하는 동안 관절 보상이 생겼다는 관찰은 trace와 일치합니다. SDK의 `MoveTeleL`은 TCP와 비율을 제어기에 보내며, ACK는 명령 수락을 나타냅니다. GA12의 IK 분기, 보간·제동 방식, 동일 목표 재수신 처리와 지연 기여도는 공개 클라이언트와 이 trace에서 확정할 수 없습니다. 스틱 중립 구간은 Menu 종료의 공식 0.2초 Soft Stop 및 `StopTeleOp`와 별개입니다. [공식 SDK 제어 요청](https://raw.githubusercontent.com/neuromeka-robotics/neuromeka-package/develop/python/neuromeka/indydcp3_channels/_control.py#L425-L492)

기존 고정 파지 방향 모델 결과에서 동일 척도의 Jacobian 조건수는 Home 약 751, P1 약 14.5입니다. P1은 명목 파지 방향을 유지하면서 기구학적 민감도가 낮습니다. 두 자세 모두 Euler pitch가 약 −89.49°로 Euler 표현 특이점에 가깝습니다. 실물 P1과의 같은 입력 비교 자료는 아직 없습니다. 비교 시 자세 오차는 축별 Euler 차이 대신 회전행렬의 상대각을 사용합니다.

| 개선안 | 예상 효과와 확인할 점 | ACT 영향 |
|---|---|---|
| 동일 파지 방향의 P1부터 비교 | 관절 보상이 줄어들 가능성이 있습니다. 실제 시작 자세와 작업 경로에서 확인합니다. | 기존 TCP Action 형식을 유지합니다. 시작 자세가 달라진 시연은 별도로 식별합니다. |
| 목표를 유지한 채 Xbox 상한과 SDK 비율을 한 항목씩 조정 | 목표와 실측의 지연이 줄 수 있습니다. 가속을 높이면 오버슈트나 정지 거리가 커질 수 있어 수렴시간·자세 오차·관절 변화도 함께 비교합니다. | 기록·추론의 Action 형식은 유지합니다. 다른 설정으로 만든 시연은 구분하고 실제 추론에서도 추종 응답을 확인합니다. |
| 제조사의 TeleOp 파라미터 검토 | SDK가 `get_teleop_params()`로 평활 관련 설정을 읽을 수 있습니다. GA12 Task Absolute에 적용되는 조건을 제조사에서 확인한 후에만 조정을 검토합니다. | 제조사 설정을 바꾸는 경우 시연과 추론에서 제어 응답의 일관성을 확인합니다. |
| 중립에서 실측 자세로 목표 재설정 또는 송신 중단 | 재설정하면 기존 파지 방향 오차가 목표에 남습니다. 송신 중단은 GA12의 정지·watchdog 동작이 확인돼야 합니다. 이번 변경에는 적용하지 않습니다. | 목표의 의미나 유지 시점이 달라져 학습 Action과 실물 추론 동작을 함께 검토해야 합니다. |

200 mm/s 시험 중 입력을 놓은 뒤 손목 보상이 전체 작업 구간에서 커졌다는 현장 관찰이 추가됐습니다. 기존 저속 trace에서 입력이 있었던 138프레임의 추종 오차 P95는 0.675 mm, 0.503°입니다. 고속 시험의 목표·실측 시계열은 확보되지 않아 오차가 얼마나 더 누적됐는지는 미확인입니다.

추종 검증은 P1을 비교 시작점으로 사용하고 여러 작업 구간을 포함합니다. 첫 비교에서는 승인된 동일 상한·속도 단계·경로에서 SDK 속도 비율을 한 단계 조정한 뒤, 가속 비율은 별도로 비교합니다. 하중이나 SDK 설정 차이가 결과에 영향을 줄 수 있으므로 사용한 프로필을 기록합니다. **이동 중** 위치 오차와 회전행렬 상대각의 P95·최댓값을 비교하고, **입력 해제 후** TCP 이동 거리, 각 관절의 변화량, 안정적인 구간에 도달하는 시간을 따로 비교합니다. 그리퍼 수평·방향 오차와 오버슈트도 확인합니다.

최신 고속 Trace에 따라 Xbox 수집 경로에 [선택형 추종 오차 제한](#추종-오차-제한-비교)을 추가했습니다. 공개 SDK의 `StopTeleOp`는 TeleOp를 종료하며, GA12에서 ARM을 유지하는 감속·홀드 기능은 아직 확인되지 않았습니다. [공식 SDK TeleOp 제어](https://raw.githubusercontent.com/neuromeka-robotics/neuromeka-package/develop/python/neuromeka/indydcp3_channels/_control.py#L425-L442)

## STEP 10 Mark7 단독 실물 검증 준비

공식 `Robot.move_gripper(mode="thread")`는 `MoveGripperWThread()`를 호출합니다. 단독 진단은 기존 Xbox 버튼 판정과 `Mark7Client.MoveGripperWThread()`를 사용하며 Indy7 SDK 연결이나 공식 Robot 생성 없이 실행합니다. 기존 Mark7 시리얼 경로는 Base 프리셋, 115200 8N1, 포트 잠금, 명령당 두 패킷 및 직전 성공 명령의 중복 생략을 사용합니다.

1. Indy7 팔이 정지해 있고 기존 제어 세션이 종료됐는지 확인합니다. 시리얼 장치의 고정 경로와 실제 유선 Xbox 이벤트 경로를 확인합니다. 아래 변수에는 현장에서 확인한 경로를 넣습니다.
2. `fuser` 또는 `lsof`에 포트를 열린 상태로 유지하는 프로세스가 나오면 해당 운영자와 점유를 해소합니다. 프로세스 조회 권한이 제한되면 다른 사용자 세션의 점유가 없다고 판단할 수 없습니다. 기존 `flock`은 같은 잠금을 따르는 프로세스 간에 동작합니다.
3. 손가락 가동부가 비어 있는 상태에서 진단을 시작합니다. Xbox **B는 Open(1)**, **A는 Grasp(0)**입니다. B와 A를 한 번씩 눌러 각 명령의 시리얼 쓰기 메시지와 실제 손가락 움직임을 각각 확인합니다. 종료는 Ctrl+C입니다.

```bash
cd /home/sirlab2/minseo/capstone_act
ls -l /dev/serial/by-id/ /dev/input/by-id/
MARK7_PORT='/dev/serial/by-id/확인한-Mark7-장치'
XBOX_EVENT='/dev/input/by-id/확인한-Xbox-event-장치'
fuser -v -- "$(realpath -e -- "$MARK7_PORT")"
```

포트 점유가 없음을 확인한 뒤 같은 터미널에서 실행합니다.

```bash
source scripts/act/workspace.sh
export PYTHONPATH="$ACT_ROOT:$ACT_IL_REPO/deploy"
"$ACT_ROOT/.venv_deploy/bin/python" -B -m tools.diagnostics.mark7_check \
  --port "$MARK7_PORT" --xbox "$XBOX_EVENT"
```

비표준 Share 매핑을 사용한 경우 STEP 09-B에서 확인한 `--share-code`를 동일하게 전달합니다. `serial write complete (2 packets)`는 호스트가 두 패킷을 시리얼 포트에 썼다는 뜻입니다. 실제 손가락 위치나 파지 성공은 센서 피드백으로 보고되지 않습니다.

### STEP 10 실물 결과

운영자가 Arduino Micro 시리얼 인식, Xbox B의 실제 열림(1), A의 실제 닫힘(0), 명령당 두 패킷 및 동일 명령 중복 생략을 확인했습니다. 팀 프로젝트의 `act prepare` 종료 후 같은 장비에서 재검증도 통과했습니다. 쓰기 완료는 도구 출력으로, 물리 개폐는 운영자 관찰로 확인했습니다.

## STEP 11 RealSense 두 대 연동

RGB Recorder는 [TimedCamera](../../scripts/act/recording_timing.py)로 각 장치의 컬러 스트림 하나만 **RGB8, 640×480 @ 60 FPS**로 엽니다. Depth 프레임 없이 녹화할 수 있습니다. RGB 이미지와 그 프레임의 번호·장치 시각·시계 도메인·호스트 수신 시각을 함께 게시하며 GUI 미리보기와 Collector가 같은 영상에서 읽습니다. 초기화 오류에는 장치 시리얼과 SDK 원인이 표시되며, 먼저 열린 카메라도 닫힙니다.

아래 RGB-D 진단 도구는 공식 `RealsenseCamHandler`를 사용합니다. 시리얼은 기존 `devices.yaml`에서 읽으며 현재 `cam1=317222074298`, `cam2=844212071939`입니다. 공식 Collector와 동일하게 RGB 기준 Depth 정렬과 1 m Depth 클리핑을 적용하며 노출 설정은 전달하지 않습니다. 고정 버전의 공식 드라이버는 RGB8과 Z16을 모두 **640×480 @ 60 FPS**로 시작합니다. 이는 요청 프로필입니다. 진단은 실제 활성 프로필, RGB `(480, 640, 3) uint8`, 새 프레임 수 및 두 카메라 동시 수신 FPS를 출력합니다. Handler의 기본 갱신 간격은 0.03초이므로 이 FPS는 앱에 게시된 프레임 속도입니다.

현장 터미널에서 두 시리얼을 사용하는 프로그램이 없는지 확인한 후 실행합니다. `/dev/v4l/by-id/`와 해당 장치의 `fuser -v` 결과를 참고하고, 점유가 있으면 해당 운영자와 조율합니다. 아래 진단은 지정한 두 시리얼의 영상만 열며, 팔·그리퍼·ROS와 연결하지 않습니다.

```bash
cd /home/sirlab2/minseo/capstone_act
source scripts/act/workspace.sh
export PYTHONPATH="$ACT_ROOT:$ACT_IL_REPO/deploy"
"$ACT_ROOT/.venv_deploy/bin/python" -B -m tools.diagnostics.realsense_check \
  --seconds 5 --compare-preprocess
```

정렬된 Depth 배열 `(480, 640) float32`(m)과 0이 아닌 픽셀 수도 확인하려면 `--depth`를 추가합니다. 이 옵션은 진단 출력 범위를 지정합니다. 이 진단 도구에서는 Depth 스트림도 매번 켜집니다. 공식 Collector에서는 각 카메라의 `data_to_collect["camera"]`를 `["rgb", "intrinsics"]`로 두고 필요할 때 `"depth"`를 추가합니다. 공식 추론에서는 카메라별 `enable_depth`로 Depth 전달을 선택합니다.

RGB 저장 키 `images.rgb.cam1`, `images.rgb.cam2`는 공식 전처리에서 `observation.images.rgb.cam1`, `observation.images.rgb.cam2`로 이어집니다. 새 RGB 정책은 카메라 이름을 Collector·배포 설정, 학습 `input_shapes`와 `input_normalization_modes`에 동일하게 지정합니다. 예제의 RGB 입력 크기는 카메라별 `[3, 224, 224]`입니다. STEP 08의 합성 체크포인트는 `wrist`·`left` 키를 사용합니다.

`--compare-preprocess`는 장치 종료 후 각 카메라의 한 프레임으로 학습 쪽 OpenCV 리사이즈와 배포 쪽 TorchVision 리사이즈를 비교합니다. 이 비교는 공통 `224×224`, crop·augmentation 제외, RGB `[0, 1]` 범위의 최대·평균 픽셀 오차를 출력합니다. STEP 08의 합성 입력 차이도 이 처리 경로에서 나왔습니다. Depth를 정책 입력에 추가할 경우 공식 Loader는 m 값을 유지하고 공식 로컬 추론은 이미지 공통 경로에서 Depth도 255로 나누므로 별도 일치 검증이 필요합니다.

오프라인에서는 가짜 카메라 두 대로 공식 Handler의 새 프레임 집계와 종료를 확인했습니다. `.venv_act`의 공식 `DataProcessor`와 `ImageLoadDataset`은 합성 `cam1`·`cam2` 데이터를 RGB 단독 및 RGB+Depth로 각각 읽었습니다. 카메라별 RGB tensor는 `float32 [3, 224, 224]`, Depth를 포함한 경우 Depth tensor는 `float32 [1, 224, 224]`였습니다.

### STEP 11 실물 결과

RGB 전용 Recorder 래퍼로 cam1(317222074298)과 cam2(844212071939)를 동시에 열어 각 활성 프로필이 컬러 하나(RGB8, 640×480 @ 60 FPS)임을 확인했습니다. 각 카메라에서 서로 다른 프레임 30개와 RGB intrinsics, 프레임 번호, 장치 타임스탬프·도메인, 호스트 수신 시각을 확인한 뒤 두 파이프라인을 종료했습니다. 이 검증은 팔·그리퍼에 연결하지 않았습니다.

이전 RGB-D 시험에서는 운영자가 cam1·cam2를 동시에 열었고 RGB8 및 Z16의 **640×480 @ 60 FPS** 활성 프로필과 진단 수신 속도 **약 33.2 FPS**를 확인했습니다. RGB와 정렬 Depth 배열을 정상 수신했으며 RGB 전처리 결과는 카메라별 `float32 (3, 224, 224)`였습니다. 정렬 Depth의 nonzero 비율은 cam1 **23.68%**, cam2 **15.93%**였고 실제 RGB에서도 OpenCV와 TorchVision 결과 차이가 관측됐습니다. Depth 품질과 카메라 FPS 최적화는 보류합니다. 초기 ACT는 RGB 두 대를 사용합니다.

## STEP 12 RGB 두 대 ACT 통합

### 수집과 기록 검증

기존 STEP 09-B 제어 경계에 유선 Xbox, 공식 Robot/Collector, Mark7 및 RGB 전용 RealSense 두 대를 연결합니다. 공식 HDF5에 관절·TCP, Task Absolute 목표, 이진 그리퍼, `images.rgb.cam1`·`images.rgb.cam2`, RGB intrinsics를 저장합니다. Home 특이점, 정상 운용 속도, 작업반경 및 공식 최소 구현 후보의 실물 적용은 STEP 09-B의 미완료 항목으로 유지합니다.

현장에서 두 카메라와 Mark7 포트 및 Indy7 제어 세션의 점유를 확인합니다. 아래 세 장치 변수와 승인 JSON은 STEP 09-B·10에서 확인한 실제 값으로 설정합니다. 현재 시험은 기존 저속 설정과 `limits.home`이 없는 승인 JSON을 사용합니다.

```bash
cd /home/sirlab2/minseo/capstone_act
source scripts/act/workspace.sh
export PYTHONPATH="$ACT_ROOT:$ACT_IL_REPO/deploy:$ACT_IL_REPO/train/nrmk_il/src"
RUN="$ACT_WORK/runs/capture-$(date -u +%Y%m%dT%H%M%SZ)"
"$ACT_ROOT/.venv_deploy/bin/python" -B -m scripts.act.collect \
  --limits "$APPROVED_LIMITS_JSON" --ip "$INDY_IP" --xbox "$XBOX_EVENT" \
  --mark7-port "$MARK7_PORT" --run-dir "$RUN"
```

Share로 ARM/DISARM, Menu로 기록 시작·종료, Idle 복귀 뒤 `s`로 저장 또는 `e`로 폐기합니다. A는 닫기(0), B는 열기(1)입니다. 처음에는 저속으로 짧은 Episode를 하나 저장하고 하나 폐기한 뒤 Ctrl+C로 세션을 종료합니다. 비표준 Share 코드에는 이전과 같은 `--share-code`를 전달합니다. 명시적인 저장만 HDF5와 타이밍 JSON을 생성합니다.

```bash
"$ACT_VENV/bin/python" -B -m scripts.act.dataset "$RUN"
```

HDF5는 `$RUN/data/capstone_act_rgb/<id>.h5`, 대응 타이밍은 `$RUN/timing/<id>.json`에 있습니다. 검증기는 기록 FPS, 프레임 간격, 카메라 간·관절 조회 대비 호스트 수신 시차, 관절 조회→팔 송신, 팔 RPC, 그리퍼 호출 완료 및 카메라 메타데이터 누락·반복을 출력합니다. RGB 원본 시각·프레임 번호·시계 도메인도 저장합니다. 서로 다른 장치의 원본 시계는 직접 비교하지 않습니다. 공통 호스트 monotonic 수신 시각은 센서 노출 또는 물리 동작 시각과 구분합니다. 추가 SDK 조회나 프레임별 파일 쓰기는 없습니다.

### 전처리, 학습 및 오프라인 추론

완료된 수집 세션을 split별로 전달하면 검증 뒤 새 작업 디렉터리에서 고정 커밋의 공식 전처리기를 실행합니다. `splits.tsv`가 원본 Episode와 staged ID를 연결합니다. 학습 경로에는 train Episode만 두므로 공식 로더가 train 데이터로 정규화 통계를 계산합니다. 검증·테스트는 서로 다른 수집 세션을 사용합니다. train 인자 하나로 파일럿 전처리도 가능합니다.

```bash
bash scripts/act/prepare_training.sh "$TRAIN_RUN" "$VALIDATION_RUN" "$TEST_RUN"
```

`WORK`에는 위 명령이 출력한 절대 `.../step12-*/train` 경로를 지정합니다. 학습은 운영자가 실제 train 데이터와 GPU를 확인한 뒤 별도로 실행합니다. 공식 로더는 미완성 배치를 버리므로 `ACT_BATCH_SIZE`는 train 프레임 수 이하로 선택합니다.

```bash
./scripts/bin/act train "$WORK" train.num_epochs="$ACT_EPOCHS" train.batch_size="$ACT_BATCH_SIZE"
```

공식 출력은 `$WORK/weights/capstone_act_rgb/<모델 ID>/`의 `policy_last.ckpt`, `dataset_stats.pkl`, `config.yaml`입니다. 세 파일을 함께 보관합니다. `CHECKPOINT`에는 자신이 생성한 신뢰할 수 있는 이 디렉터리를 지정합니다. 오프라인 명령은 보류한 테스트 Episode로 Action chunk, TCP 단위·회전, 이진 그리퍼와 reset을 확인합니다.

```bash
export PYTHONPATH="$ACT_ROOT:$ACT_IL_REPO/deploy:$ACT_IL_REPO/train/nrmk_il/src"
"$ACT_ROOT/.venv_deploy/bin/python" -B -m tools.diagnostics.deploy_check infer deploy \
  "$CHECKPOINT" "$WORK/processed_data/capstone_act_rgb_test/0.h5" "$WORK/offline-actions.npz" \
  --device cpu --match-training-rgb
```

`--match-training-rgb`는 오프라인에서 공식 래퍼의 resize를 학습 로더와 같은 uint8 OpenCV 경로로 설정하고 픽셀 일치를 검사합니다. 향후 실물 추론에서 동일 resize를 적용하는 방안을 우선 평가합니다. 현재 오프라인 Action은 파일에 기록됩니다. 실제 정책 성능은 현장 데이터로 별도 평가합니다.

### STEP 12 합성 통합 검증 결과

가짜 Xbox·SDK·Mark7과 합성 RGB 두 대로 train·validation·test에 각각 12프레임 Episode를 저장했고, 각 세션에서 두 번째 Episode를 폐기했습니다. 저장한 HDF5는 타이밍 12행과 일치했고 폐기 Episode는 두 파일 모두 남지 않았습니다. 공식 Handler에 가짜 SDK 프레임을 넣어 한 번의 프레임 읽기로 원본 번호·시각을 전달하고 종료하는 것도 확인했습니다. 합성 기록 주기는 약 19.97 FPS였으며 실물 동시 부하를 반영하지 않습니다.

`tmp/act/runs/step12-YDOqVVGx/`에서 공식 전처리와 train 전용 통계를 사용했습니다. GPU와 다중 프로세스 IPC가 제한된 환경이라 합성 진단에서만 공식 학습기를 CPU·단일 프로세스로 실행하고 모델 크기와 chunk를 줄였습니다. 1 epoch에서 AdamW 1회와 유한한 gradient를 확인했고 loss는 약 96.1이었습니다. 저장한 체크포인트를 별도 합성 test Episode에 로드해 Action chunk `(1, 4, 10)`, TCP·회전·이진 그리퍼 및 reset을 확인했습니다. RGB 최대 픽셀 차이는 기본 배포 처리에서 cam1 0.5431, cam2 0.5330이었고 `--match-training-rgb` 적용 후 두 카메라 모두 0이었습니다. 배포 환경 회귀 테스트 61개가 통과했습니다.

### STEP 12 실물 통합 수집 결과

`tmp/act/runs/capture-20261201T123836Z`에서 공식 HDF5 1개와 대응 타이밍 JSON의 **552프레임**이 일치했습니다. 데이터 검증 명령으로 두 카메라의 RGB 배열, 관절·TCP, Task Absolute 목표 및 이진 그리퍼의 형식을 확인했습니다.

| 측정 | 결과 |
| --- | --- |
| 기록 주기 | 19.42 FPS |
| 프레임 간격 | 중앙값 51.39 ms, P95 53.03 ms, 최대 55.95 ms |
| 관절 관측→팔 명령 송신 | 중앙값 50.32 ms, P95 51.49 ms |
| 팔 명령 RPC | 중앙값 0.49 ms, P95 0.71 ms |
| cam1·cam2 호스트 수신 시차 | 중앙값 9.83 ms, P95 20.98 ms |
| 카메라 메타데이터 누락·인접 반복 | 카메라별로 각각 0건 |

카메라 시차는 호스트 수신 기준입니다. 운영자는 임시 XYZ 범위를 초과한 시도의 Idle·빈 큐 복귀 및 해당 Episode 미저장을 확인했습니다. 통합 경로에서 정상 종료 후 `e`로 폐기하는 실물 시험은 미완료입니다. 첫 실행에서 `StartTeleOp` ACK 이후 모드 전환을 확인하지 못했고 재실행에서는 성공했습니다. 이 실패의 원인은 확인되지 않았습니다.

### 정상 운용 전 검토안

1. Share 승인, 공식 Task Absolute 시작 요청, 모드 readback의 순서를 유지합니다. 전환 확인 실패 시 기존 정지 경로를 거쳐 Idle·빈 큐를 확인하고 운영자가 새 세션에서 다시 승인합니다. 재발 시 ACK와 `op_state`·`mode`·`method`의 시간 기록으로 전환 실패 원인을 좁힙니다.
2. 공식 최소 후보는 오프라인 비교용으로 유지합니다. 첫 관측의 재사용, 모드·서보 조회의 전환 시점 이동, 공식 단일 주기 복원을 분리해서 검토합니다. 자체 최소 송신 간격과 목표 변화량 검사는 함께 평가합니다. 후보가 의존하는 GA12 모드·서보 인터록과 짧은 명령 간격의 처리 동작이 확인될 때까지 실물 수집은 기존 경로를 사용합니다.
3. 새 작업 시작 관절 자세와 전체 접근·퇴피 경로를 공식 Indy7 모델과 현장 셀 기준으로 검토합니다. 그 경로에 맞춰 승인된 XYZ 범위와 Xbox 직선·회전 상한을 정합니다. 제조사 한계와 SDK 비율, Xbox 목표 증가율을 각각 확인합니다. 임시 XYZ 제한은 작업용 범위를 승인할 때까지 유지합니다.
4. 승인된 Home은 기존 공식 `MoveJ`로 별도 저속 검증합니다. 가까운 승인 시작점에서 DISARM·Idle 상태로 한 번 요청하고 SDK 응답, 최종 6관절 오차, Idle·빈 큐, 자동 ARM이 없음을 확인합니다. 시작점과 Home 사이의 중간 링크 경로도 확인합니다. STEP 12의 시연 수집과 나누어 진행합니다.

위 검토안에는 새 속도·작업반경·Home 설정의 적용이 포함되지 않습니다.

### 정상 운용 설정 준비

정상 운용 설정은 프로젝트 내부의 `.act_deploy/operation.json`에 둡니다. 초안은 기존 저속 시험의 속도·SDK 비율과 Home/P1용 MoveJ 설정을 사용합니다. 기존 시험 JSON은 별도로 보존합니다.

```bash
cd /home/sirlab2/minseo/capstone_act
mkdir -p .act_deploy
OP_LIMITS="$PWD/.act_deploy/operation.json"
if [[ ! -e "$OP_LIMITS" ]]; then
  cp scripts/act/operation.example.json "$OP_LIMITS"
fi
ls -l /dev/input/by-id/ /dev/serial/by-id/
```

`devices.ip`는 기존 현장 주소를 사용합니다. 확인한 Xbox 이벤트 링크를 `devices.xbox`에, Mark7 시리얼 링크를 `devices.mark7_port`에 한 번 입력합니다. 기존에 `--share-code`를 사용했다면 그 값을 `devices.share_code`에 입력합니다. `--limits`, `--ip`, `--xbox`, `--mark7-port`, `--share-code`는 다른 시험 설정을 사용할 때 기존과 같이 지정할 수 있습니다.

**선택적 XYZ 제한.** `limits.enforce_tcp_bounds`를 생략하거나 `true`로 두면 기존처럼 `tcp_min_mm`·`tcp_max_mm`이 필요합니다. 제조사의 보호 기능이 현재 제어기의 외부 Task Absolute 모드와 실제 툴·작업 환경에 적용됨을 확인한 뒤, 운영 프로필에서 `enforce_tcp_bounds: false`로 전환할 수 있습니다. 이때 두 XYZ 값은 생략하거나 `null`로 둘 수 있습니다. 초안의 제한과 운용 승인은 아직 전환하지 않았습니다.

기존 SDK의 `get_safety_limits()`는 TCP 속도·힘, 전력과 관절 한계를 조회합니다. 공간 구역과 툴 형상은 `get_environment_list()`·`get_tool_shape_list()`에 따로 있습니다. 현장 Conty 설정에서 선택된 환경과 툴을 확인하고, 해당 구역과 보호 기능이 현재 펌웨어의 외부 Task Absolute 모드에서도 적용되는지 확인합니다. 이 조건을 확인하기 위해 새 XYZ 측정이나 이동을 요구하지 않습니다.

로컬 XYZ 제한을 사용한다면 기존 현장 좌표 기록을 사용할 수 있습니다. 새 좌표가 필요할 때만 제조사의 현장 티칭 절차로 Home, P1, 선반 접근, 파지, 상승·하강, 책상 이동·퇴피의 극점과 중요한 중간점을 확인합니다. 아래 명령은 상태 조회만 수행합니다. `POINT`를 `p1`, `shelf-approach`, `grasp`, `lift`, `desk-lower`, `retreat` 등으로 바꿔 기록할 수 있습니다.

```bash
source scripts/act/workspace.sh
export PYTHONPATH="$ACT_ROOT:$ACT_IL_REPO/deploy:$ACT_IL_REPO/train/nrmk_il/src"
PY="$ACT_ROOT/.venv_deploy/bin/python"
OP_DIR="$ACT_ROOT/.act_deploy"
OP_LIMITS="$OP_DIR/operation.json"
mkdir -p "$OP_DIR/poses"
INDY_IP=$("$PY" -B -c 'import json, sys; from pathlib import Path; print(json.loads(Path(sys.argv[1]).read_text())["devices"]["ip"])' "$OP_LIMITS")
POINT=home
"$PY" -B -m tools.diagnostics.task_absolute_check \
  --sdk-status --ip "$INDY_IP" --rpc-s 0.5 | tee "$OP_DIR/poses/$POINT.json"
```

측정점의 기준·툴 프레임을 맞춘 뒤 아래 명령으로 XYZ 최소·최대를 계산합니다.

```bash
"$PY" -B - "$OP_DIR/poses" <<'PY'
import json
from pathlib import Path
import sys

points = [(path.stem, json.loads(path.read_text())["control"])
          for path in sorted(Path(sys.argv[1]).glob("*.json"))]
if not {"home", "p1"}.issubset(name for name, _ in points):
    raise SystemExit("Include measured home.json and p1.json")
frames = {(tuple(state["ref_frame"]), tuple(state["tool_frame"])) for _, state in points}
if len(frames) != 1:
    raise SystemExit("Pose snapshots use different ref_frame or tool_frame")
xyz = [state["p"][:3] for _, state in points]
print("measured minimum XYZ (mm):", [min(axis) for axis in zip(*xyz)])
print("measured maximum XYZ (mm):", [max(axis) for axis in zip(*xyz)])
PY
```

두 시작점과 작업 경로의 극점에 작업물 편차와 현장에서 승인한 여유를 반영해 `limits.tcp_min_mm`·`limits.tcp_max_mm`을 입력합니다. 이 설정은 Task Absolute TCP 목표 범위입니다. Home·P1 사이의 관절 이동 경로와 각 링크·툴의 여유는 현장에서 별도로 확인합니다.

**속도 단계.** View+LB/RB는 병진·회전 상한에 같은 `단계 / 10` 배율을 적용하며 Recorder에는 두 목표 속도가 표시됩니다. 기존 운영 파일의 상한인 100 mm/s·0.02 rad/s를 유지하면 1단은 10 mm/s·0.002 rad/s입니다. 현장 승인을 거쳐 `xbox.max_pos_speed=0.200` m/s와 `limits.linear_mm_s=200` mm/s를 적용한 경우 1–10단은 20–200 mm/s입니다. 10단의 계획상 최대 변위는 공식 0.05초 주기에서 10 mm/tick입니다. 실측 속도는 제어기 추종과 현장 보호 설정에 따릅니다.

고속 시험 프로필 `.act_deploy/rotation.Jp6npogT.json`은 Xbox 병진 0.2 m/s, 회전 0.5 rad/s, 10단계 조절, SDK 0.05/0.5를 사용합니다. 양쪽 제한은 200 mm/s와 28.65°/s이므로 명목 0.05초당 10 mm와 1.4325°입니다. 기존 Euler 합성에서 누적 Pitch가 있을 때 Roll+Yaw 목표는 약 1.96°까지 올라갈 수 있었고, 단일 축도 float32의 trace/acos 오차로 경계에서 거절되는 사례가 재현됐습니다. Xbox는 물리 회전 상한을 넘는 복합 증가분만 줄입니다. 송신 경계는 float64 상대 회전과 atan2를 사용합니다. 목표 적분과 제한의 기준은 기존 명목 `control_dt`이며, 실제 송신이 지연돼도 허용 변화량을 늘리지 않습니다. 첫 목표의 실측 TCP 재확인, 이후 목표의 직전 ACK 목표 기준 검사와 실패 시 정지는 유지합니다. 새로운 초과 오류에는 실제 병진·회전 변화량, 각 한도와 최근 송신 간격이 표시됩니다.

Home과 P1에서 승인된 View+Y 또는 View+X를 순서대로 떼는 중간 상태를 허용합니다. 새 버튼 요청과 비중립 입력은 기존처럼 차단합니다. 고속 현장 오류 당시의 입력 및 프레임 로그는 확보되지 않아 두 오류의 실제 발생 조건은 재현 결과와 구분합니다.

Task Absolute의 SDK 비율은 병진 mm/s, 회전 rad/s와 별개입니다. 설치 SDK의 `movetelel_abs()` 기본은 `0.8 / 7.0`이고, 공식 Collector 예시는 `1.0 / 10.0`이며 주석 범위는 각각 0–1과 0–10입니다. 이 값은 실물 GA12 권장값이나 물리 속도 환산식으로 확인되지 않았습니다. 현장에서는 기존 `0.05 / 0.5`로 기준을 기록하고, Xbox 상한·자세·축을 고정해서 비율을 한 항목씩 비교합니다. 별도 현장 승인용 사본에서 첫 비교는 `0.10 / 0.5`, 가속 비교가 필요하면 `0.10 / 1.0`을 후보로 검토할 수 있습니다. 승인된 외부 Task Absolute 상태와 현재 툴·안전 상한에서 실제 TCP 이동·정지 응답을 확인한 뒤 범위를 올립니다. [공식 SDK 제어 요청](https://raw.githubusercontent.com/neuromeka-robotics/neuromeka-package/develop/python/neuromeka/indydcp3_channels/_control.py#L485-L492)

**Home·P1 MoveJ.** SDK는 목표 관절각(deg)과 무차원 관절 속도·가속 비율을 받습니다. 설치 SDK 문서와 공개 SDK는 두 비율을 0–100으로 안내합니다. 공식 Collector는 50/50을 예시로 사용하며 가속 상한 주석은 SDK 문서와 달라, GA12 제조사 확인 전에는 0–100 범위의 승인값을 사용합니다. 기존 `5 / 5`를 기준으로 같은 승인 경로에서 `home.vel_ratio`부터 소폭 올리고 가속은 고정합니다. TCP 위치 표본의 거리/시간으로 경로 중 최고 선속도와 정지를 비교하고, 필요할 때만 `home.acc_ratio`를 따로 조정합니다. 약 100 mm/s는 실측 튜닝 목표입니다. MoveJ에는 TCP 속도 지정 인자가 없고 TCP 속도는 자세와 관절 경로에 따라 달라집니다. Home·P1 목표 관절값, MoveJ 호출, 완료 확인과 기존 운영 비율은 유지합니다. [공식 SDK MoveJ](https://raw.githubusercontent.com/neuromeka-robotics/neuromeka-package/develop/python/neuromeka/indydcp3_channels/_control.py#L31-L83)

2026-12-06 P1 실물 Trace에서 `8 / 5`는 419.2 mm 경로의 최고 44.25 mm/s, P95 39.60 mm/s, 표본 평균 20.41 mm/s, 20.52초였습니다. `12 / 5`는 다른 출발 자세에서 680.8 mm 경로의 최고 68.88 mm/s, P95 61.20 mm/s, 표본 평균 32.53 mm/s, 20.92초였습니다. 두 속도 프로파일은 경로 중간에서 가장 빠르며 긴 일정 속도 구간은 관측되지 않았습니다. 각 경로에서 동일 가속 비율만 사용했고 관절 계획 속도는 저장하지 않았으므로 가속 비율의 독립 효과는 미확인입니다.

`12 / 5`의 최고 실측 속도에서 동일 출발 자세와 경로에 대한 국소 비례 추정을 적용해 `16 / 5`는 약 92 mm/s, `17.5 / 5`는 약 100 mm/s의 최고 속도 후보로 잡았습니다. 이후 저장된 16/5 설정의 두 Trace에서 실제 MoveJ 건수는 0이었습니다. 이번 속도 비교는 상단의 전용 `work-start-home-speed-trial.json`에서 같은 시작 자세로 `16 / 5`를 먼저 측정합니다. 17.5/5는 현장 결과를 검토할 때까지 보류합니다. 실측은 경로마다 달라지며 Home 경로는 별도로 확인합니다.

**진동 및 입력 불능 재현.** 이전 `tracking.6mlxrvRt.json`은 Task Absolute `0.20 / 0.5` 시험용입니다. 복원 기준인 `tracking-recovery.json`은 `0.10 / 0.5`와 Xbox 200 mm/s, 0.5 rad/s, 10단계 및 MoveJ `5 / 5`를 사용합니다. 후속 실물 시험은 Trace의 `profile`에 기록된 설정으로 구분합니다.

```bash
cd /home/sirlab2/minseo/capstone_act
trace_dir=$(mktemp -d tmp/act/record-check.XXXXXXXX)
./scripts/bin/act record --gui --limits .act_deploy/tracking-recovery.json \
  --release-trace "$trace_dir/trace.json"
```

Recorder는 시작 시 사용한 프로필과 SDK 비율을 표시합니다. 옵션을 켜면 Xbox 원본·변환 입력, 목표·실측 TCP와 관절값, SDK 응답, 모드 readback, 관측·송신 시각을 메모리에 보관하고 종료 후 별도 JSON에 저장합니다. `collection_attempts`에는 폐기한 시연도 진단용으로 남으며 `buffered_frames_before_disposition`과 `accepted_moves`를 비교할 수 있습니다. `motion_reads`는 기존 전환·정지 폴링의 큐이고 TeleOp 내부 보간 상태는 공개 SDK에서 확인되지 않았습니다. `home_moves`의 `sampled_peak_tcp_mm_s`는 기존 완료 폴링의 TCP 거리와 호스트 표본 시각으로 계산한 추정치입니다. 가짜 SDK 테스트 6개에서 기록이 계속되는 동안 실측이 고정된 사례, 조회 횟수, Home 속도 계산, P1 및 기존 공식 저장·정지를 확인했습니다.

별도 터미널에서 같은 호스트의 읽기 전용 상태를 한 번 조회하면 `observed_host_s`로 제어·큐 상태를 trace와 대조할 수 있습니다. `INDY_IP`에는 시험 프로필의 주소를 사용합니다.

```bash
source scripts/act/workspace.sh
PYTHONPATH="$ACT_ROOT:$ACT_IL_REPO/deploy:$ACT_IL_REPO/train/nrmk_il/src" \
  .venv_deploy/bin/python -B -m tools.diagnostics.task_absolute_check \
  --sdk-status --ip "$INDY_IP" --rpc-s 0.5
```

정상 녹화에서는 SDK가 목표를 수락하는 동안 TCP가 정지해 있어도 프레임이 진행될 수 있습니다. 재현되면 Xbox 입력과 목표 증분이 변했는지, ACK가 계속되는지, 실측이 따라왔는지 순서대로 비교합니다. 폐기는 수집 버퍼와 타이밍만 초기화합니다. 다음 Share와 녹화는 모드를 다시 확인하고, 시작 실측 TCP 및 입력 오프셋에서 새 목표를 만듭니다. Home은 그 사이 별도로 `MoveJ`를 수행합니다. 이 순서만으로는 어느 단계가 실물 상태를 되돌렸는지 알 수 없습니다.

`record-check.hsnNPxKf`에서는 바구니를 들어 올린 뒤 약 12.8초 동안 실측 TCP 변위가 0.26 mm 이내이고 관절별 최대 변동 폭이 0.013° 이내였습니다. 이 구간에서도 469번 프레임의 하강 목표와 496번 프레임의 병진 목표가 각각 5 mm 그대로 전송됐습니다. 전체 623회 `MoveTeleL`은 ACK됐으며, 499번 프레임의 B 입력은 Open으로 변환됐습니다. 추종 제한은 일부 목표 증분을 줄였고 제한이 개입하지 않은 명령에서도 실측 정체가 이어졌습니다. 실물 하중과 보호 이벤트는 Trace에 없어 제어기 내부 원인은 미확인입니다. 이런 Episode는 기존 폐기 기능으로 정상 데이터에서 제외합니다.

후속 세션과 읽기 전용 FK·IK 계산에서 확인한 두 가지 정체 양상, ARM 호출 시각, 기술지원에 전달할 로그와 질문은 [Indy7 GA12 장애 조사](teleop-investigation.md)에 정리했습니다.

#### 정체 감지 시험

Recorder의 `--limits .act_deploy/tracking-stall-trial.json`은 기존 `tracking-error-trial.json`에 `limits.detect_tracking_stall: true`를 추가한 시험 프로필입니다. 기존 프로필에서 이 키를 생략하면 감지는 꺼집니다. 시험 중 별도 `--release-trace` 경로를 주지 않으면 종료 시 `tmp/act/tracking-stall.*/trace.json`에 기록합니다.

감지는 녹화 중 ACK된 목표를 바로 다음 TCP·관절 관측과 연결합니다. 연속된 1.5초 창에서 비중립 입력에 따른 **제한 적용 후 송신 목표**가 반복적으로 변하고 오차가 유지되는 동안 TCP와 관절이 모두 정체해야 후보가 됩니다. 3주기를 넘는 관측 공백은 창을 초기화합니다. 다음 송신 경계에서 기존 모드·드라이브 검사를 통과한 뒤 정체가 확인되면 해당 목표를 차단합니다. Menu 정상 종료와 겹치면 첫 Soft Stop 재송신도 차단합니다. 기존 StopTeleOp·Idle 확인 및 필요 시 CAT2 절차를 수행하고 Episode와 타이밍 버퍼를 폐기하며 Fault를 유지합니다.

Trace의 `teleop_events`에서 `tracking_stall`을 찾으면 적용 임계값, 관측 창과 입력 변화 횟수, ACK된 마지막 목표와 시각, 실측 TCP·관절 범위, 다음 송신에서 차단한 목표, 모드 readback을 볼 수 있습니다. `collection_attempts`의 `final_phase`, `error`, `idle_stop_confirmed`가 정지 결과입니다. 실물 오탐률, 정상 운용 프로필 확정 및 Home·P1 속도 시험은 미완료입니다.

재발 시 기존 정지 절차를 우선하고, 안전 상태에서 재ARM·Home 전에 위 읽기 전용 명령에 `--fault-details`를 추가해 정지 상태, 위반 정보, 제어기 내부 목표·실측과 토크, 서보 및 안전 기능 상태를 저장합니다. 정상 시험의 같은 조회 및 Conty 이벤트와 비교합니다. 이 조회는 Recorder 주기와 분리되며, 보호 상태가 정지 과정에서 바뀔 수 있습니다. 일부 조회 실패는 `read_errors`에 남습니다.

공식 Soft Stop은 마지막 목표를 약 0.2초 재송신하며 Menu 정상 종료에 적용합니다. 입력 중립 전환, Menu 정상 종료, Share DISARM의 응답을 따로 비교합니다. 현재 비교에서는 SDK `0.10 / 0.5`를 고정합니다.

#### 추종 오차 제한 비교

`limits.tracking_limit`을 생략하거나 `null`로 두면 기존 목표 계산을 사용합니다. `.act_deploy/tracking-error-trial.json`은 `.act_deploy/tracking-recovery.json`과 같은 속도 상한, 10단계 및 SDK 비율의 별도 시험 설정입니다. 현장에서 승인한 뒤 시험 파일의 `limits.approved`를 `true`로 설정합니다.

| 프로필 설정 키 | 제한 시작 | 추가 선행을 막는 기준 |
|---|---:|---:|
| `position_start_mm` / `position_full_mm` | 15 mm | 35 mm |
| `rotation_start_deg` / `rotation_full_deg` | 3° | 10° |

이 값은 5단 병진 입력의 위치 오차 중앙값 약 12 mm와 P95 약 54 mm, 일정 목표 구간의 회전 오차 약 1.1°와 큰 회전 입력 구간의 오차 최대 약 34°를 참고한 시험 초깃값입니다. 전송 전 기존 프레임의 실측 TCP와 누적 목표를 비교합니다. 병진 거리와 상대 회전각을 각각 평가해, 오차가 커지는 목표 증가분만 부드러운 곡선으로 줄입니다. 주어진 입력 경로에서 이동량을 줄이고 제한된 증가분은 다음 프레임에 누적하지 않습니다. 오차를 줄이는 방향과 중립에서의 목표 유지는 기존 동작을 따릅니다. `*_full_*`은 현재 오차에 추가 목표 선행을 막는 조작성 설정입니다. 실측 오차는 제어기 응답으로 이 값을 넘을 수 있습니다.

```bash
cd /home/sirlab2/minseo/capstone_act
trace_dir=$(mktemp -d tmp/act/record-check.XXXXXXXX)
./scripts/bin/act record --gui --limits .act_deploy/tracking-error-trial.json \
  --release-trace "$trace_dir/trace.json"
```

기존 기준 프로필과 같은 자세, 경로, 조작 단계에서 실측 위치·회전 오차, 중립 후 TCP 이동 거리와 관절 변화량, 수렴시간, 정속 입력 중 실측 속도 변동 및 조작 응답을 비교합니다. 가짜 SDK에서는 공식 HDF5의 `tele_abs_control_0`과 `MoveTeleL` 목표가 일치하고 SDK 조회 수와 기존 주기당 이동량 검사가 유지됨을 확인했습니다. 1,648프레임의 Trace 재생에서 기준 목표를 재현했습니다. 병진 및 회전 구간을 각각 비교한 재생에서, 중립 첫 표본의 같은 실측 TCP에 대한 목표 오차가 133.7→23.7 mm 및 24.15→10.56°로 바뀌었습니다. 실측 궤적을 고정한 오프라인 비교이므로 실제 정지 거리, 수렴시간 및 진동의 개선 여부는 현장에서 확인합니다.

**기존 Home 복귀 확인.** 승인된 작업용 JSON에서 별도의 Home 시험용 사본을 만듭니다. 그 사본의 `limits.home.joints_deg`에는 기존 `indy7.yaml`의 `capstone_home_joint_deg` 여섯 값을 그대로 넣고 `home.vel_ratio`, `home.acc_ratio`, `home.tolerance_deg`, `home.settle_s`를 현장 승인값으로 채웁니다. 시험 사본 작성 중에는 `limits.approved`를 `false`로 둡니다. 기존 Home 관절값이나 제조사 Home을 변경하지 않습니다. 가까운 승인 자세에서 MoveJ의 링크 경로를 확인하고, Idle·빈 큐·DISARM·Xbox 중립 상태에서 아래 진단을 엽니다. `HOME_CHECK_LIMITS`에는 승인된 시험용 사본을 지정합니다.

```bash
"$PY" -B -m tools.diagnostics.task_absolute_check \
  --arm-check "$HOME_CHECK_LIMITS" --ip "$INDY_IP" --xbox "$XBOX_EVENT"
```

Share 또는 Menu를 누르기 전에 `1`이나 `View+Y` 중 하나를 한 번 사용합니다. 요청 후 최종 6관절 오차, Idle·빈 큐, 자동 ARM 여부를 확인합니다. 진단을 종료한 뒤 같은 읽기 전용 조회로 최종 상태를 `$OP_DIR/home-after.json`에 따로 저장합니다. 정상 작업 시작점에서의 복귀는 가까운 자세의 복귀를 확인한 후 경로를 별도로 검토합니다.

**통합 저장·폐기 확인.** 승인된 `OP_LIMITS`와 실제 `XBOX_EVENT`, `MARK7_PORT`를 사용합니다. ARM 후 Menu로 시작·종료한 짧은 정상 Episode 하나를 `s`로 저장합니다. 새 Share로 ARM한 뒤 두 번째 정상 Episode를 만들고, Idle 복귀와 `Press s to save or e to discard.` 표시 이후 `e`를 눌러 `Not saved`를 확인합니다. Ctrl+C로 종료한 뒤 검증합니다. 비표준 Share 코드에는 두 실행 명령 모두 기존 `--share-code` 값을 추가합니다.

```bash
RUN="$OP_DIR/capture-check"
"$PY" -B -m scripts.act.collect --limits "$OP_LIMITS" --ip "$INDY_IP" \
  --xbox "$XBOX_EVENT" --mark7-port "$MARK7_PORT" --run-dir "$RUN"
"$ACT_VENV/bin/python" -B -m scripts.act.dataset "$RUN"
find "$RUN/data/capstone_act_rgb" "$RUN/timing" -maxdepth 1 -type f | sort
```

위 순서의 합격 기준은 `0.h5`와 `0.json`만 남고 데이터 검증을 통과하는 것입니다. 공식 최소 구현 후보, RPC·주기 최적화, Depth 및 카메라 FPS 개선은 이 검증에서 보류합니다. ARM 실패는 기존 상태 로그를 보존하며 재발 빈도에 따라 공식 전환 절차를 별도로 검토합니다.

### 이전 Task Absolute 프로필의 Home과 P1

View+Y와 키보드 `1`은 기존 Home, View+X는 P1을 요청합니다. P1 관절값(deg)은
`[-44.0722, 21.528700000000004, -137.1074, 114.03868843814436, -49.61294711838193, 55.97122738243202]`입니다.
`limits.home`을 구성하고 `limits.enable_p1: true`를 사용합니다. 기존 JSON의
`enable_candidate_a`도 읽으며, 새 이름을 함께 지정하면 `enable_p1`을 우선합니다.
두 자세 모두 기존 MoveJ와 동일한 완료 확인을 사용하고 도착 후 DISARM을 유지합니다. 작업 시작 분기 시험에서 이 두 버튼은 원래 Home·P1을 호출합니다.
이전에 시험한 후보 A와 그 경로 분석은 사례로 보존합니다. 실제 Home↔P1 경로와 바구니 접근성은 현장에서 확인합니다.

### 데이터셋과 Recorder

프로젝트 루트에서 `./scripts/bin/act`를 사용합니다. 팀의 전역 `act`와 Base 명령은 기존 등록이 유지됩니다.
기본 데이터셋 위치는 `tmp/act/datasets/`입니다. 다른 위치에는 Record와 Preprocess의
`--dataset-root DIR`, Dataset의 `--root DIR`를 사용합니다.

```bash
cd /home/sirlab2/minseo/capstone_act
./scripts/bin/act record --gui
```

짧은 `act` 명령을 사용하려면 같은 위치에서 `PATH="$PWD/scripts/bin:$PATH" bash --noprofile --norc`로
프로젝트 전용 셸을 열고 `act record --gui`를 실행합니다.

로컬 데스크톱의 터미널에서 실행합니다. 데이터셋 선택 화면에서 이름과 저장된 Episode 수를 확인하고
**선택한 데이터셋 열기**를 누르거나, 이름을 입력해 **새 데이터셋 만들기**를 누릅니다. 선택이 완료되면
Recorder로 진입합니다. 같은 실행에서 데이터셋을 바꾸려면 DISARM 상태에서 저장·폐기까지 마친 뒤
**데이터셋 변경**을 누릅니다.

두 RGB 영상은 기존 카메라 프레임을 사용합니다. 창 비율에 따라 가로 또는 세로로 배치하고 각 영상의
종횡비를 유지합니다. 글자, 표 행 높이, 버튼과 여백도 창 크기에 맞춰 조절됩니다. Recorder는 기존 Ubuntu
Tcl/Tk를 GUI 프로세스에서 불러와 설치된 `Noto Sans CJK KR` 글꼴을 사용합니다.
Tk 메인 스레드는 영상 표시를 카메라별 최대 약 30 FPS로 시도하고 상태 정보는 약 8 Hz로 갱신합니다.
카메라 제목의 **표시 FPS**는 실제로 새 RGB를 그린 빈도입니다. 상태 패널의 **기록 FPS**는
Episode 타이밍 행에 기록된 주기이며, 카메라 진단의 수신 FPS와 별개입니다.
영상은 카메라마다 최신 RGB만 사용합니다. 수집 작업은 기존 작업 스레드에서 처리합니다.
키 입력은 터미널에 초점을 두고 사용합니다. GUI를 닫은 뒤에는 Xbox와 터미널로 조작할 수 있습니다.
Recorder의 **종료** 버튼과 Ctrl+C는 기존 정지 절차를 거쳐 수집을 종료합니다.

기본 Recorder의 자동 ARM, Home 녹화 시작 조건 및 키맵은 문서 상단의 **기본 Recorder · 팀 QP native** 절을 따른다. 파일 저장 스레드는 종료된 Episode의 HDF5·타이밍·시각화와 Dataset 등록만 처리한다. Xbox·Mark7·로봇 SDK 명령은 기존 제어 스레드가 담당한다.

CLI 전용으로 수집할 때는 데이터셋을 명시합니다. 기존 `--run-dir`도 새 디렉터리에 저장하는 별도 경로로 유지합니다.

```bash
DATASET_ID=$(./scripts/bin/act dataset create "Basket")
./scripts/bin/act record --dataset "$DATASET_ID"
./scripts/bin/act dataset list
./scripts/bin/act dataset show "$DATASET_ID"
./scripts/bin/act dataset validate "$DATASET_ID"
```

데이터셋은 고유 ID와 이름을 분리합니다. `manifest.json`은 생성·저장 UTC, 고정 공식 커밋과 데이터 계약,
Episode별 프레임 및 첫·마지막 프레임 사이의 시간, 최초 실측 관절·TCP, `home/p1/work_start/current` 분류,
공식 HDF5·타이밍 JSON·생성된 시각화의 상대경로를 기록합니다. 자세 분류는 승인된 관절 허용 오차
내에서 일치한 경우에만 적용합니다. 기존 HDF5 포맷과 타이밍 JSON은 그대로 유지합니다.
데이터셋별 쓰기 잠금과 Episode 파일 존재 검사를 사용하며 폐기는 번호를 소비하지 않습니다.
저장 중 오류로 등록되지 않은 파일이 남으면 원본을 보존하고 해당 데이터셋의 재개·검증 시 오류를 표시합니다.

전처리와 학습·평가는 명시한 데이터셋·워크스페이스만 사용합니다. 각각 다른 Dataset ID 또는 기존 수집 경로로
split을 지정합니다. 수집이 끝난 후 실행합니다.

```bash
./scripts/bin/act preprocess "$TRAIN_ID" "$VAL_ID" "$TEST_ID"
./scripts/bin/act train "$WORK" train.num_epochs="$ACT_EPOCHS" train.batch_size="$ACT_BATCH_SIZE"
./scripts/bin/act eval "$CHECKPOINT" "$WORK/processed_data/capstone_act_rgb_test/0.h5" "$WORK/offline-actions.npz"
```

`WORK`는 전처리가 출력한 공식 학습 워크스페이스입니다. 오프라인 평가는 학습과 동일한 RGB resize 경로를 사용합니다. 실물 추론에는 [기본 실물 추론 명령어](../act/experiment-record.md#기본-실물-추론-명령어)를 사용합니다.

현장 승인 후 한 세션에서 DISARM으로 기존 Home과 P1의 승인 경로를 각각 확인합니다.
승인된 작업 자세에서 첫 속도 단계로 바구니 접근·파지·이동·퇴피를 확인합니다.
정상 Episode를 하나 저장한 뒤 새로 ARM해 두 번째 Episode를 기록하고 폐기합니다.
종료한 뒤 `dataset show`와 `dataset validate`로 저장 개수, 다음 번호, HDF5와 타이밍의 정합성 및
실제 프레임 간격을 확인합니다.

가짜 SDK와 RGB로 수행한 변경부 테스트 4개에서 GUI 제어 요청의 ARM·중립 경계,
정상 정지 및 저장·폐기, 재개 시 번호 증가, 원본 파일 덮어쓰기 방지, P1과 기존 설정의 호환성을
확인했습니다. CLI의 데이터셋 생성·목록·상세 조회도 확인했습니다.
레이아웃 변경 후 로컬 Tk 창에서 데이터셋 목록, 선택 후 Recorder 진입, 창 크기에 따른 두 가짜 RGB 영상의
가로·세로 재배치와 종횡비 유지를 확인했습니다. 실카메라 프리뷰와 GUI 사용 중 기록 주기,
정상 작업 범위·속도 및 Home/P1 실물 경로는 현장 검증 대기입니다.

## ACT 학습 실행 방식

2026-12-23부터 프로젝트의 표준 IL ACT 학습은 `optimized`가 기본입니다. 신규 학습, 가중치로 시작하는 파인튜닝, `--resume`과 `scripts.act.startup_training`에서 공통으로 사용합니다. 작업 디렉터리의 `imitate.py`를 단독 실행하면 프로젝트의 최적화·재개·기록 기능을 거치지 않습니다.

아래는 서로 다른 실행 예시입니다. 원래 사용하던 학습률, 배치 크기, 에폭 및 저장 주기 인자는 그대로 전달합니다. `WORK`는 전처리 워크스페이스입니다. `PARENT`는 가중치가 있는 디렉터리, `BUNDLE`은 학습 상태까지 저장한 epoch 디렉터리입니다. 두 경로는 절대 경로를 권장합니다.

```bash
# 신규 학습
./scripts/bin/act train "$WORK" train.num_epochs="$ACT_EPOCHS"

# 가중치 기반 파인튜닝. AdamW는 새로 초기화
./scripts/bin/act train "$WORK" "+base.pretrained_ckpt_dir=$PARENT" train.num_epochs="$ACT_EPOCHS"

# 중단한 학습 재개. 저장한 AdamW와 난수 상태도 복원
./scripts/bin/act train "$WORK" --resume "$BUNDLE" train.num_epochs="$ACT_EPOCHS"

# 기존 학습 방식으로 한 번 실행
./scripts/bin/act train "$WORK" --training-mode original train.num_epochs="$ACT_EPOCHS"
```

**기존 방식으로 복귀**하려면 같은 명령에 `--training-mode original`을 추가합니다. 파인튜닝과 재개에서도 같습니다. 현재 셸에서 계속 기존 방식을 쓰려면 `export ACT_TRAINING_MODE=original`을 실행합니다. `unset ACT_TRAINING_MODE`로 기본값을 복원하거나 개별 실행에 `--training-mode optimized`를 지정합니다. 명령행 옵션을 환경 변수보다 우선합니다. 이 선택은 다음 실행부터 적용됩니다.

실행 로그의 `ACT training mode`와 `train-metrics.csv` 옆의 `training-runtime.json`에서 실행 방식, 초기 epoch·step, 컴파일·전송·매핑 설정과 기존 정밀도 설정을 확인할 수 있습니다. 실행 방식은 Hydra 설정과 재개 시 일치시켜야 할 학습 조건에서 분리했습니다. 추론 명령과 파일 형식은 같습니다.

**적용 범위**는 고정 버전의 두 RGB 카메라, ResNet-18·VAE, 단일 그리퍼 절대 TCP 학습입니다. 원래 전처리한 연속·비압축 HDF5를 읽기 전용으로 매핑하므로 학습 중 전처리 파일을 변경하지 않습니다. 압축·청크 저장 데이터처럼 매핑 조건에 맞지 않는 입력은 안내에 따라 `original`로 실행합니다. DAGGER·별도 성공 판별기 학습은 기존 경로를 사용합니다. 처음 실행할 때는 백본 컴파일 준비 시간이 듭니다.

ResNet-18에만 NCHW 배치를 유지하고 부동소수점 연산 융합을 제한한 컴파일을 적용합니다. 행렬곱 TF32는 꺼진 상태를 요구하며 기존 cuDNN 합성곱 설정은 그대로 둡니다. 전체 모델 컴파일, channels_last, AMP, CUDA Graph, fused AdamW는 사용하지 않습니다. [벤치마크와 적용 내역](../act/experiment_registry.md#2026-12-23--act-학습-속도-비교) · [공용 실행기](../../scripts/act/train.py) · [최적화 구현](../../scripts/act/train_optimized.py) · [메모리 매핑](../../scripts/act/train_mmap.py)

## ACT 학습 재개

`act train`은 표준 ACT 학습의 마지막 epoch에 `weights/capstone_act_rgb/<실행 시각>/epoch-<누적 epoch>/`를 저장합니다. `--checkpoint-every 25`를 지정하면 누적 epoch가 25의 배수일 때도 저장합니다. 각 디렉터리의 `policy_last.ckpt`, `config.yaml`, `dataset_stats.pkl`은 공식 추론에서 그대로 읽을 수 있습니다. 별도의 `training_state.pt`는 optimizer, scheduler가 있을 때의 상태, 누적 epoch·step과 Python·NumPy·PyTorch·CUDA·DataLoader 난수 상태를 보관합니다. 한 epoch가 모두 끝난 상태를 저장하며, 입력·학습 설정과 가중치 파일의 일치 여부를 재개 시 확인합니다.

`v3`처럼 가중치만 저장한 실행에서는 다음 학습을 공식 pretrained 옵션으로 시작합니다. 아래 명령의 `WORK`는 원래 학습에 사용한 전처리 디렉터리와 설정을 가리킵니다.

```bash
./scripts/bin/act train "$WORK" "+base.pretrained_ckpt_dir=$V3_CHECKPOINT_DIR" \
  --checkpoint-every 25 train.num_epochs=100
```

이후에는 `training_state.pt`가 있는 epoch 디렉터리를 사용합니다. `train.num_epochs=25`는 저장된 epoch 이후 25 epochs를 뜻합니다. 기존에 사용한 다른 학습 설정은 같은 값으로 지정합니다.

```bash
./scripts/bin/act train "$WORK" --resume "$TRAINING_CHECKPOINT_DIR" \
  --checkpoint-every 25 train.num_epochs=25
```

같은 전처리 파일과 배포된 학습 환경을 사용합니다. CUDA 연산의 결정성은 기존 PyTorch 및 GPU 설정에 따릅니다. 누적 step별 비교에 필요한 총손실·L1·KL은 실행 디렉터리의 `train-metrics.csv`에 기록합니다.

## v1 실물 추론

`act infer`는 CUDA에서 공식 로컬 `NN_policy`와 `NN_controller`의 추론 루프를 실행합니다. 기존 RGB 전용 `cam1/cam2`와 학습 로더의 OpenCV 224×224 resize를 사용하고, 공식 이진 그리퍼 출력을 Mark7에 연결합니다. `.act_deploy/operation.json`의 Indy7 IP·Home·Mark7 포트와 SDK 비율 **0.05 / 0.5**, 기존 카메라 설정의 시리얼, 명목 **30 Hz**를 사용합니다. 모델의 절대 TCP 목표는 공식 `MoveTeleL`에 위치 mm와 Euler deg로 전달됩니다. Xbox용 주기당 목표 변화량 검사는 텔레오프 경로에만 적용합니다. [추론 진입점](../../scripts/act/infer.py) · [공식 SDK Task Absolute](https://raw.githubusercontent.com/neuromeka-robotics/neuromeka-package/develop/python/neuromeka/indydcp3_channels/_control.py#L485-L492)

### 현장 실행 전

1. Conty에서 현재 툴 형상·부하, 공간 보호구역, 관절 한계, TCP 속도·힘 제한과 충돌 감지가 외부 Task Absolute에도 적용되는지 확인합니다. Dataset `95842424b6c1`의 Episode 13 수집 기록에서 `ref_frame`과 `tool_frame`은 각각 여섯 값 모두 0이었습니다. 현재 좌표계가 수집 당시와 일치하는지 확인합니다. [제조사 설정 조회 항목](#정상-운용-설정-준비) · [Episode 13 수집 Trace](../../tmp/act/tracking-stall.f472un_k/trace.json)
2. Recorder·팀 제어기·다른 원격 제어 클라이언트를 종료합니다. 현장 절차로 수집 당시 Home에 준비하고 Mark7을 개방합니다. 공식 컨트롤러가 실행 직전 Home 관절 오차의 L2 노름 0.5° 이내를 요구합니다. 작업 공간을 비우고 운영자가 물리 비상정지 장치를 즉시 사용할 수 있는 위치를 확보합니다.
3. 데스크톱의 대화형 터미널에서 아래 명령을 실행합니다. 초기 장치 연결 후 DISARM 상태에서 기다립니다. `2`는 명시적 ARM과 1회 실행을 요청합니다. 지정한 시간은 정책 루프에 적용됩니다. 첫 추론에서 5초만 실행하는 예입니다.

```bash
cd /home/sirlab2/minseo/capstone_act
CKPT="$PWD/tmp/act/runs/v1-95842424b6c1-vYlHzdTh/train/weights/capstone_act_rgb/2026-12-07-00-00-52"
./scripts/bin/act infer "$CKPT" --duration 5
```

### 정지와 확인

- `0`, `q`, Ctrl+C는 DISARM 및 종료를 요청합니다. 정상 시간 종료는 공식 Soft Stop으로 마지막 ACK 목표를 유지한 뒤 `StopTeleOp`으로 넘어갑니다. DISARM·모드 이상·RPC 오류에는 목표 재송신 없이 정지를 요청합니다.
- 기존 로컬 제어권 잠금, Idle·정지·빈 큐, Task Absolute 모드 확인, RPC deadline과 명령 ACK를 사용합니다. `StopTeleOp` 실패 시 `StopMotion(CAT2)`를 요청합니다. 터미널의 `DISARM confirmed` 또는 `CAT2 stop confirmed`와 현장 Idle·정지를 확인합니다. 이미 전송된 RPC는 deadline 이후에도 컨트롤러에서 처리될 수 있습니다. 정지 미확인·이상 동작·통신 상실 시 현장 물리 비상정지 절차를 사용합니다.
- 오프라인에서 Episode 13의 첫 chunk `(1, 20, 10)`과 공식 큐가 소비하는 첫 10개 목표의 mm·Euler deg 형식과 회전 변환을 확인했습니다. 현장 Task Absolute 추종·실제 주기·정지 응답과 바구니 작업 성공 여부는 현장 시험 항목입니다.

### 선택적 Action·TCP 기록

기존 명령에 `--trace "$RUN/action-tcp.json"`을 추가하면 실제 관측 TCP와 속도, 정책 호출 시작·종료, chunk 갱신, `MoveTeleL` 목표와 송신·응답 시각을 기록합니다. 기존 파일을 덮어쓰지 않습니다. 제어 중에는 기존 관측과 SDK 응답만 메모리에 모으고 세션 종료 후 JSON에 씁니다. `soft_stop` 행은 마지막 목표의 정지용 재송신이며, 정책 주기를 계산할 때는 `policy` 행을 사용합니다.

## v3 Temporal Ensembling 비교

두 방식 모두 Dataset `95842424b6c1`로 학습한 v3 epoch 250 체크포인트와 정규화 통계를 읽습니다. 비교는 Chunk 20, 30 Hz, SDK 속도·가속 비율 `0.10 / 0.5`에서 진행합니다. [현장 실행 전 확인](#현장-실행-전)과 [정지 절차](#정지와-확인)는 두 방식에 공통입니다.

- **Baseline**은 기존 `act infer`로 Chunk의 앞 10개 Action을 소비합니다. 평상시 `--vel-ratio`를 생략하면 기본 `0.05 / 0.5`가 적용됩니다.
- **Temporal Ensembling**은 매 tick에 20개를 예측하고, 같은 실행 시각에 해당하는 예측을 오래된 순으로 가중 평균합니다. 가중치는 `exp(-0.01 × 순서)`입니다. 정규화된 위치, 회전 6D, 이진화 전 그리퍼 점수를 집계한 뒤 공식 위치 역정규화, 회전 디코더, Mark7 이진화와 Task Absolute 제어를 사용합니다. ARM마다 앙상블 이력을 초기화합니다. [원본 ACT](https://github.com/tonyzhaozh/act/blob/main/imitate_episodes.py#L225-L240) · [LeRobot 온라인 갱신](https://github.com/huggingface/lerobot/blob/main/src/lerobot/policies/act/modeling_act.py#L153-L235) · [실험 진입점](../../scripts/act/infer_temporal.py)

대화형 터미널에서 공통 경로를 준비합니다.

```bash
cd /home/sirlab2/minseo/capstone_act
source scripts/act/workspace.sh
CKPT="$ACT_WORK/runs/v3-95842424b6c1-YOndjsjn/checkpoints/epoch-250"
```

Baseline 5초 비교 명령입니다.

```bash
RUN=$(mktemp -d "$ACT_WORK/field-infer-B-baseline.XXXXXXXX") &&
  ./scripts/bin/act infer "$CKPT" --vel-ratio 0.10 --duration 5 --trace "$RUN/action-tcp.json"
```

Temporal Ensembling 5초 비교 명령입니다.

```bash
RUN=$(mktemp -d "$ACT_WORK/field-infer-B-temporal.XXXXXXXX") &&
  act_check_commit &&
  PYTHONPATH="$ACT_ROOT:$ACT_IL_REPO/deploy:$ACT_IL_REPO/train/nrmk_il/src" \
    .venv_deploy/bin/python -B -m scripts.act.infer_temporal "$CKPT" \
    --vel-ratio 0.10 --duration 5 --trace "$RUN/action-tcp.json"
```

실험 Trace에는 `inference_mode=temporal_ensembling`, 계수, 체크포인트의 소비 개수 10과 실행 소비 개수 1, tick별 집계 개수와 최종 그리퍼 명령이 기록됩니다. 실험에서 `chunk_start`는 매 tick의 새 예측을 표시합니다. 두 방식은 공통 접근 구간에서 목표 TCP의 스텝 변화, 누적 역방향 이동, 실측 순전진량과 속도 변화를 비교합니다.

## v4-a 전체 작업 관절 Trace

선반 왼쪽 구역 내 실제 바구니 위치에 맞춰 `BASKET`을 `left`, `center`, `right` 중에서 선택합니다. 이전 전체 작업과 같은 v4-a epoch 260, Temporal 0.01, Chunk 20, 30 Hz 및 SDK `0.10 / 0.5`를 사용합니다. [현장 실행 전 확인](#현장-실행-전)과 [정지 절차](#정지와-확인)는 기존과 같습니다.

```bash
cd /home/sirlab2/minseo/capstone_act
source scripts/act/workspace.sh
BASKET=center
CKPT="$ACT_WORK/runs/v4-a-95842424b6c1-3iNqMUnf/checkpoints/epoch-260"
RUN=$(mktemp -d "$ACT_WORK/field-infer-v4-a-full.XXXXXXXX") &&
  act_check_commit &&
  PYTHONPATH="$ACT_ROOT:$ACT_IL_REPO/deploy:$ACT_IL_REPO/train/nrmk_il/src" \
    .venv_deploy/bin/python -B -m scripts.act.infer_temporal "$CKPT" \
    --vel-ratio 0.10 --duration 60 --trace "$RUN/action-tcp.json" \
    --basket-position "$BASKET" --trace-controller-state
```

기록된 Home과 열린 Mark7을 확인한 뒤 `2`로 ARM합니다. `0`, `q` 또는 `Ctrl+C`로 DISARM합니다. 정지 확인 뒤 실제 작업 결과를 `success`, `failure`, `unknown` 중 하나로 입력하고 중단 사유를 남깁니다. 판정은 작업자가 입력하며 실행기의 오류와 종료 상태는 별도로 저장됩니다. 정지를 확인할 수 없으면 입력 프롬프트 없이 Trace를 저장합니다. Baseline 비교는 `./scripts/bin/act infer`에 같은 인수를 사용합니다.

- `--basket-position`은 기존 `GetControlData` 응답의 `q`(°), `qdot`(°/s), `op_state`, `locked_joint`를 TCP와 같은 `observation_host_s`의 행에 기록합니다. 같은 행의 `send_gate`에는 기존 송신 전 모드·드라이브 확인 결과와 호스트 시각이 들어갑니다. 이 옵션의 추가 RPC는 없습니다.
- Temporal에서는 같은 tick의 최신 Chunk 슬롯 0을 `latest_raw_action`에 남깁니다. 정지 뒤 공식 변환을 적용해 `latest_prediction_tcp_mm_deg`와 `latest_prediction_gripper_command`도 기록합니다. 기존 `sdk_target_tcp_mm_deg`와 `gripper_command`가 앙상블을 거친 목표와 그리퍼 명령입니다. 기존 송신·ACK 필드로 실제 송신 여부를 확인합니다.
- `--trace-controller-state`는 별도 작업에서 `GetControlState`의 `qdes`·`q`를 최대 약 5 Hz, `GetSafetyControlData`를 약 1 Hz로 읽습니다. 시작 전 `GetSafetyLimits`와 종료 후 정지·위반·보호 상태도 저장합니다. 추가 조회를 생략하려면 이 옵션만 뺍니다. 각 비동기 조회의 요청·응답 시각과 조회 실패는 `metadata.field_trial.sdk_diagnostics`에 남습니다. 사용 불가한 실시간 조회는 해당 스트림을 멈춥니다. SDK 상태 코드와 수치는 반환 원문 기준입니다. [이전 GA12 응답](../../tmp/act/ga12-investigation-status.json) · [SDK 상태 해석](teleop-investigation.md#ack-내부-목표-및-자세)

분석할 때 작업자 판정과 바구니 위치가 있는 기록을 같은 조건끼리 묶습니다. 닫힘 명령 이후 실측 `X ≤ 460 mm`, `Z ≥ 650 mm`의 첫 관측을 운반 정렬 기준으로 삼습니다. 그 지점에 못 미친 기록은 인양·이탈 구간에서 비교합니다. 시연은 해당 지점 이후 3.84–4.44초에 J5가 0°를 통과했습니다. 시연의 `q_0`와 실물의 `observed_q_deg`를 같은 GA12 MDH에 넣어 Jacobian 최소 특이값과 축별 한계 여유를 계산하고, J4·J5·J6 및 `qdot`의 연속성을 함께 비교합니다. SDK의 `manipulability` 기본값 0만으로 특이점을 판정할 수 없습니다. `qdes`는 직전 ACK와 다음 송신 사이에 요청과 응답이 모두 들어간 표본만 그 목표와 대응시키고, 그 외에는 별도 시계열로 비교합니다. 저빈도 `qdes`에 나타나지 않은 순간 변화는 미확인으로 둡니다. [시연 Dataset](../../tmp/act/datasets/95842424b6c1/manifest.json) · [GA12 FK·Jacobian 구현](../../tmp/act/ga12-three-trace/analyze.py) · [기존 정체 분석](teleop-path-comparison.md)

### v4-a Grasp 이후 행동 분기 분석

**인양 지연과 운반 중 목표 분기, 실측 추종 정체가 각각 관측됐다.** v4-a epoch 260의 전체 작업 Trace 9개 중 정책 기록이 있는 8개는 모두 Temporal 0.01, Chunk 20, 30 Hz, Task Absolute `0.10 / 0.5`였다. `soft_stop`, SDK 미ACK 행 1개와 정책 행 0개인 실행 1개를 비교에서 제외했다. 각 실물 실행은 첫 `gripper_command=0` 행의 **TCP 송신 시각**으로 정렬했다. 그리퍼 호출은 TCP ACK 뒤에 이뤄지며 Mark7은 실제 파지·개도를 읽지 못한다. 이전 팀 ACT와 동일 조건으로 대조할 기록은 확보하지 못했다. [체크포인트](../../tmp/act/runs/v4-a-95842424b6c1-3iNqMUnf/checkpoints/epoch-260/checkpoint.json) · [기존 전체 경로](../../tmp/act/full-task-trace-comparison.G6zfEaOR/full-task-traces.pdf) · [공식 명령 순서](../../external/neuromeka-il/deploy/middle_level_controller/act_il/controller.py#L193) · [Mark7](../../scripts/act/mark7.py#L47)

시연은 첫 닫힘 tick의 `gripper_done_host_s`로 정렬했다. 인양 시작은 닫힘 행의 Z보다 5 mm 이상 높은 상태가 0.2초 지속되는 첫 시각으로 잡았다. Z 650 mm 도달은 인양 구간을 비교하는 지표로, `X ≤ 460 mm` 및 `Z ≥ 650 mm`는 선반 이탈·운반 정렬 지표로 사용했다. 물체의 인양 완료와 Place 성공은 별도 기록이 필요하다. 아래 시각은 닫힘 기준이다.

| 비교 지표 | v4-a 실물 8회 | 시연 15개 (Train 14·검증 1) |
|---|---:|---:|
| 실측 X=450 mm부터 닫힘까지 | 10.02–12.10초 | 9.85–12.36초 |
| 인양 시작 | 송신 목표 2.30–3.31초, 실측 2.39–3.33초 | ACK 목표 1.94–2.57초, 실측 2.00–2.64초 |
| 실측 Z 650 mm 도달 | 3.60–4.80초 | 3.20–3.87초 |
| 실측 선반 이탈 | 8.87–11.51초, 1회는 기록 종료까지 미도달 | 8.05–9.35초 |
| 닫힘 후 2초간 닫힘 행 대비 최대 수평 변위 | 목표 4.1–10.5 mm, 실측 5.4–9.6 mm | 목표 ≤0.03 mm, 실측 ≤0.46 mm |
| 배치 위치 부근 열림 명령 | 4회, 29.32–35.73초 | 15개, 27.58–30.55초 |

**첫 지속 분기는 인양에서 검출됐다.** 닫힘 전 1초의 TCP 위치 RMS가 가장 가까운 세 쌍은 4.08, 5.33, 6.16 mm였다. 바구니 위치 라벨과 RGB가 없으므로 접근 궤적을 유사 조건의 대리 지표로 사용했다. 닫힘 행에서 세 쌍의 실측 위치 차이는 0.58–4.25 mm였고, +2초에는 실측 1.28–5.21 mm, 송신 목표 1.64–5.07 mm였다. 각자의 닫힘 시각에 맞춰 10 ms 간격으로 보간하고, 닫힘 후 10 mm 차이가 0.2초 지속되는 첫 시각을 비교했다. 가장 유사한 쌍 `4EmUKjGT` / `pbxAXuXF`는 실측 +3.15초, 목표 +3.65초였다. `8Z6dGHbb` / `rXE3axcU`는 목표 +3.06초, 실측 +3.12초였다. `dxLYIe7H` / `yeh8yzaY`는 접근 중에도 위치 차이가 있었고, 닫힘 후에는 목표 +2.38초, 실측 +2.47초에 다시 벌어졌다. 시각 차이는 임계값·주기·정렬에 의존한다. 이 기록에서 먼저 확인 가능한 계층은 송신 목표와 실측까지다. [4EmUKjGT](../../tmp/act/field-infer-v4-a-full.4EmUKjGT/action-tcp.json) · [pbxAXuXF](../../tmp/act/field-infer-v4-a-full.pbxAXuXF/action-tcp.json) · [8Z6dGHbb](../../tmp/act/field-infer-v4-a-full.8Z6dGHbb/action-tcp.json) · [rXE3axcU](../../tmp/act/field-infer-v4-a-full.rXE3axcU/action-tcp.json) · [dxLYIe7H](../../tmp/act/field-infer-v4-a-full.dxLYIe7H/action-tcp.json) · [yeh8yzaY](../../tmp/act/field-infer-v4-a-full.yeh8yzaY/action-tcp.json)

**운반에서는 목표 정체와 추종 정체가 모두 있었다.** `VeMLbQae`의 +23–30초에는 목표와 실측이 배치 방향으로 거의 진행하지 않았고 위치 오차 중앙값/P95는 0.19/0.32 mm였다. `JCL4J8yn`은 Z 650 mm를 넘겼으나 닫힘 +15초에도 목표 X 809 mm·실측 X 826 mm로 이탈이 지연됐다. `8Z6dGHbb` / `rXE3axcU`는 거의 동시에 이탈했지만 닫힘 +14.32초에 목표 회전 간격이 5°를 지속해서 넘었고 실측은 +14.37초에 넘었다. 이후 `8Z6dGHbb`의 +28.00–38.77초에는 목표 323개가 ACK됐고, 실측 위치 범위의 대각선은 0.02 mm, 목표–실측 거리 중앙값/P95는 23.54/24.20 mm였다. `rXE3axcU`는 +29.32초에 배치 위치 부근에서 열림 명령을 냈다. ACK는 TCP의 실행 완료를 보장하지 않는다. 회전은 회전행렬 사이 각도로 계산했다. `8Z6dGHbb`의 접근 중 Euler 성분이 359.86° 바뀐 구간의 실제 목표 회전 거리는 0.15°였다. TCP 자세 표현의 래핑과 관절 IK 분기는 별도 관측이 필요하다. [목표 정체](../../tmp/act/field-infer-v4-a-full.VeMLbQae/action-tcp.json) · [선반 이탈 지연](../../tmp/act/field-infer-v4-a-full.JCL4J8yn/action-tcp.json) · [실측 정체](../../tmp/act/field-infer-v4-a-full.8Z6dGHbb/action-tcp.json) · [배치 위치 도달](../../tmp/act/field-infer-v4-a-full.rXE3axcU/action-tcp.json)

닫힘 후 0–2초에는 각 실행의 목표–실측 위치 오차 중앙값이 0.45–1.04 mm여서 지속 추종 정체가 공통으로 나타난 구간은 없었다. 이탈 시각을 다시 맞춰도 `4EmUKjGT` / `pbxAXuXF`는 이탈 +2초에 실측 TCP가 29.51 mm 벌어졌고, `8Z6dGHbb` / `rXE3axcU`는 이탈 +8초에 실측 자세가 33.18° 벌어졌다. 단계 시작 시차에 더해 후속 경로와 회전 차이가 남았다. 오차가 이후 관측과 예측을 통해 증폭되는 Compounding Error와 일치하는 양상이지만, 기존 기록에는 해당 입력으로 다음 추론을 재생할 자료가 없다. [첫 번째 비교 쌍](../../tmp/act/field-infer-v4-a-full.4EmUKjGT/action-tcp.json) · [상대 실행](../../tmp/act/field-infer-v4-a-full.pbxAXuXF/action-tcp.json)

#### 결정성과 시연 대조

- **결정성 및 입력 민감도.** 공식 `NN_policy`와 `select_action`은 `eval()`을 적용한다. 배포 입력에 정답 `action`이 없어서 VAE는 32차원 `z=0`을 사용한다. 저장된 검증 Episode 13과 Train Episode 14에서 닫힘 −5, 0, +30, +75 tick의 관측과 이전 그리퍼 명령을 각각 고정해 CPU에서 5회씩 재생했다. raw Chunk `(1, 20, 10)`의 최대 절대차는 8개 관측 모두 0이었고 Dropout은 비활성 상태였다. CUDA 직접 반복은 GPU 미노출로 확인하지 못했다. 이전 명령만 반전하면 슬롯 0 TCP가 0.16–4.73 mm, cam2만 직전 tick 이미지로 바꾸면 0.38–4.33 mm 바뀌었다. 검증 닫힘 tick에서 후자의 raw 닫힘 판단은 유지됐고 열림 점수는 0.058→0.237이었다. 입력 민감도의 오프라인 예이며 실물 입력 변동 폭은 미확인이다. [공식 정책](../../external/neuromeka-il/deploy/middle_level_controller/act_il/model.py#L76) · [공식 큐](../../external/neuromeka-il/train/nrmk_il/src/nrmk_il/policies/ACT/modeling_act.py#L92) · [VAE](../../external/neuromeka-il/train/nrmk_il/src/nrmk_il/policies/ACT/modeling_act.py#L397) · [저장 관측 재사용 코드](../../tools/diagnostics/act_startup.py#L25)
- **Chunk와 단계 전환.** 동일 저장 관측 및 시연의 이전 그리퍼 명령으로 만든 raw Chunk 시퀀스에서 최신 슬롯 0, Temporal 0.01, Baseline의 10개 소비를 비교했다. 검증 Episode 13의 닫힘 예측은 시연 대비 각각 −1, +6, +5 tick이고, Train Episode 14는 −4, 0, 0 tick이었다. Episode 13의 시연 닫힘 tick에서 동일 raw Chunk의 슬롯 0 점수 0.058(닫힘)이 Temporal 이력 적용 후 0.923(열림)이 됐고 TCP 목표는 8.20 mm 달라졌다. 시연 닫힘 tick에서 각 방식이 예측한 Z보다 5 mm 높은 목표의 첫 교차는 Episode 13에서 70/71/74 tick 뒤, Episode 14에서 70/71/72 tick 뒤였다. 두 저장 관측에서 Temporal의 인양 교차 변화는 최신 슬롯 대비 +1 tick이었다. 기존 검증 Episode 13 전체 재생에서도 자기 그리퍼 명령 피드백을 사용한 Temporal은 닫힘 +6 tick·열림 −8 tick, 누락·추가 전환 0회였다. 실물에서는 Temporal이 최근 20개 예측(최고 연령 19 tick)을 집계하고 Baseline은 최대 9 tick 전 관측의 Chunk를 소비한다. 이력이 전환을 바꿀 수 있으며, 비교한 실물 전체 작업은 모두 Temporal이라 두 처리 방식의 현장 영향은 미확인이다. [집계 코드](../../scripts/act/infer_temporal.py#L14) · [기존 검증 평가](../../tmp/act/runs/v4-a-95842424b6c1-3iNqMUnf/eval.json)
- **시연 일관성과 분포 차이.** cam2 첫 RGB의 바구니 손잡이 표식 위치를 2D 대리값으로 사용했다. 유사 위치 세트 Episode 0–4(가로 141–145 px)와 5·7·8·9(133–135 px)의 닫힘 시 실측 TCP 간 최대 간격은 각각 15.79/13.95 mm, 회전은 1.06/0.82°였다. 두 세트의 닫힘→인양 시작은 2.10–2.50/2.14–2.57초였다. 전체 시연의 인양 시작→Z 650 mm 구간은 수평 변위 0.8 mm 미만, 회별 Z 속도 중앙값 92–97 mm/s였고, 선반 이탈 높이는 Z 662–714 mm였다. 운반 정렬 +4초에는 두 세트의 시연 쌍 간 위치 차이 중앙값이 31.52/36.70 mm였다. 인양은 비교적 일정했고 운반 경로 편차가 컸다. 실물의 닫힘 직후 수평 이동과 달리 시연에서는 이전 명령이 닫힘인 동안 실측 TCP와 관절이 거의 고정됐다. 선반 이탈 +8초에 시연의 닫힘 대비 회전은 65–73°였으나 `pbxAXuXF`는 약 4°, `VeMLbQae`는 약 17°였다. 실물의 TCP 경로·단계 진행은 시연 범위를 벗어났으며, 실제 모델 입력인 RGB·q·qdot의 결합 분포와 오차가 다음 추론을 악화시키는 인과관계는 확인할 수 없다. 시연은 팀 Joint Relative로 수집하고 배포는 Task Absolute를 사용했다. [Dataset](../../tmp/act/datasets/95842424b6c1/manifest.json) · [Epoch 260 입력과 Action 설정](../../tmp/act/runs/v4-a-95842424b6c1-3iNqMUnf/checkpoints/epoch-260/config.yaml) · [수집 데이터 계약](#팀-qp-원본과-act-데이터-계약)
- **시간 정합성과 제어 관측.** 실물 닫힘 ±2초의 tick 간격 중앙값은 실행별 약 33.4 ms, 관측 응답→추론 시작 약 0.1 ms, 추론 4.9–5.7 ms, 추론 종료→TCP 송신 약 2.2 ms, 송신→ACK 약 0.6 ms였다. 시연의 같은 창에서 로봇 관측 응답과 두 카메라의 호스트 수신 차이 P95는 28.9/28.3 ms이며, 양 카메라 수신 차이 P95는 20.6 ms였다. 호스트 수신 시차로 물리 촬영 시차를 확인할 수 없다. 실물은 카메라별 최근 프레임을 가져오며 기존 Trace에 프레임 시각, q·qdot, SDK 내부 목표·모드, 최신 raw Chunk, Mark7 쓰기 시각과 물체 상태가 없다. Task Absolute 송신 직전 검사는 TCP 값을 검증하고 동일 좌표를 SDK에 전달한다. 시각 불일치, 그리퍼 명령과 물리 접촉 상태 불일치, 관절 분기·보호 정체의 시간 순서는 현장 기록이 필요하다. [카메라](../../scripts/act/recording_timing.py#L57) · [SDK 송신](../../scripts/act/infer.py#L191) · [검증](../../scripts/act/task_absolute.py#L157) · [시연 타이밍 예](../../tmp/act/datasets/95842424b6c1/timing/13.json)

#### 다음 확인 순서

1. 같은 실측 바구니 위치·Home에서 **기존 단일 v4-a Temporal**로 [위 현장 명령](#v4-a-전체-작업-관절-trace)을 2–3회 반복한다. `--trace`와 `--basket-position`으로 최신 슬롯 0·송신 목표·TCP·관절·판정을 함께 확보하고, 호스트 시각에 맞춘 영상에 실제 파지·슬립·놓임을 표시한다. 실측 정체를 진단하는 실행에는 `--trace-controller-state`도 붙여 `qdes`와 보호 상태를 수집한다.
2. 최신 슬롯부터 이상이 나오면 해당 관측·그리퍼 명령을 기준으로 시연의 유지·인양·이탈 후 회전·운반을 비교한다. 슬롯 0과 송신 목표 사이에서 분기하면 동일 관측으로 Chunk를 재생해 Temporal 이력과 Baseline 소비를 대조한다. 이때 기존 Trace에 없는 두 카메라의 프레임 번호·호스트 수신 시각, 정책에 사용된 RGB, Mark7 쓰기 완료 시각, raw Chunk 20개를 분기 전후로만 추가 확보한다. 목표를 ACK하고도 실측이 멈추면 시연과의 관절·IK·보호 상태 비교를 우선한다.
3. **단일 ACT 유지가 우선이다.** 반복 기록에서 인양 목표 생성 또는 이탈 후 회전이 지속적으로 불안정하면 동일 위치의 시연과 구간별 데이터 커버리지를 먼저 개선한다. 실제 파지·인양을 확인할 수 있는 전환 신호가 확보된 뒤 필요시 명시적 단계 전환을 비교한다. Pick / Place 별도 모델은 전환 상태에서의 입력 분포와 인계 실패까지 포함한 전 작업 성공률을 검증할 수 있을 때 후속 후보로 둔다.

## 출발 구간 샘플링 A/B

기존 v3 epoch 250 가중치와 정규화 통계를 공유한다. `v4-a`는 공식 전역 셔플을 사용하고, `v4-b`는 Train 각 Episode의 첫 10개 시작 인덱스를 매 epoch 다섯 번 사용한다. B의 나머지 자리는 다른 시작 인덱스를 비복원 추출해 채운다. split, 시드 0, 학습률·백본 학습률 `1e-5`, weight decay `1e-4`, 배치 128, 초기화한 AdamW 및 공식 ACT 손실을 공유한다. 두 실행 모두 10 epoch·1,630 update로 누적 epoch 260·42,380 step에서 종료한다. [오프라인 결과 및 상태](../act/experiment_registry.md#baseline에-선택적으로-연결되는-기능)

프로젝트 루트의 같은 Bash 셸에서 아래를 준비한다.

```bash
source scripts/act/workspace.sh
act_check_commit
V3="$ACT_WORK/runs/v3-95842424b6c1-YOndjsjn"
AB="$ACT_WORK/runs/startup-sampling.3iNqMUnf"
SUFFIX="${AB##*.}"
TRAIN_PYTHONPATH="$ACT_ROOT:$ACT_IL_REPO/train:$ACT_IL_REPO/train/nrmk_il/src"
EVAL_PYTHONPATH="$ACT_ROOT:$ACT_IL_REPO/deploy:$ACT_IL_REPO/train/nrmk_il/src"
set -o pipefail
```

현재 실행의 `run.sh`는 두 모델을 순차 학습한다. 실행 결과 경로는 `runs/v4-{a,b}-95842424b6c1-3iNqMUnf`이며 각 모델의 `run.json`, Hydra 설정, `checkpoints/train-metrics.csv`, 완료 기록을 보존한다. 새 실험은 새 고유 식별자를 사용한다. [실행 매니페스트](../../tmp/act/runs/startup-sampling.3iNqMUnf/pair.json)

```bash
bash "$AB/run.sh"
```

개별 모델을 별도 실행할 때는 새 출력 디렉터리를 지정한다.

```bash
PYTHONPATH="$TRAIN_PYTHONPATH" "$ACT_VENV/bin/python" -Bu -m scripts.act.startup_training \
  v4-a "$V3" "$ACT_WORK/runs/v4-a-95842424b6c1-NEW_RUN_ID"
```

진행 상태는 마지막으로 완료한 epoch와 종료 코드를 확인한다. 종료 코드 0은 성공을 뜻한다.

```bash
for model in v4-a v4-b; do
  run="$ACT_WORK/runs/$model-95842424b6c1-$SUFFIX"
  printf '%s\n' "$model"
  [[ ! -f "$run/checkpoints/train-metrics.csv" ]] || tail -n 2 "$run/checkpoints/train-metrics.csv"
  [[ ! -f "$AB/$model.exit" ]] || cat "$AB/$model.exit"
done
```

학습 뒤 저장된 Episode 6·13·14의 첫 20개 관측으로 두 체크포인트를 비교한다. 각 JSON에는 첫 TCP 예측 및 오차, 출발 X 뒤쪽 목표의 tick 수·시간 적분, 위치·회전 오차의 중앙값·P95가 기록된다. `--full-gripper temporal`은 검증 Episode 13 전체를 한 번 재생하고 예측 그리퍼의 이전 값을 피드백해 닫힘·열림 전환과 전환 시점을 기록한다. 동일한 비교를 Baseline 10개 소비로 하려면 두 실행 모두 `--full-gripper baseline`을 사용한다. 저장 관측 재생은 로봇 수동·자동 제어 경로를 호출하지 않는다.

```bash
for model in v4-a v4-b; do
  run="$ACT_WORK/runs/$model-95842424b6c1-$SUFFIX"
  [[ -f "$run/completed.json" ]] || continue
  PYTHONPATH="$EVAL_PYTHONPATH" "$ACT_ROOT/.venv_deploy/bin/python" -B -m tools.diagnostics.act_startup \
    "$run/checkpoints/epoch-260" "$V3/train/processed_data" "$run/eval.json" \
    --device cuda --full-gripper temporal
done
```

A와 B의 결과를 기존 epoch 250의 기준값과 함께 본다. 출발 위치·자세 및 역방향 목표가 개선되고 전체 검증 시연의 불필요한 개폐가 늘지 않으면 다음 현장 비교 후보로 등록한다. 현재 검증 split은 Episode 한 개다.

## 출발 구간 TCP 위치 손실 A/B

`v5-a`와 `v5-b`는 모두 `v4-a` epoch 260의 가중치에서 시작한다. Dataset `95842424b6c1`, Train 0–12·14, 검증 13, 공식 전역 셔플, 배치 128, 시드 0, 학습률·백본 학습률 `1e-5`, weight decay `1e-4`, 부모 정규화 통계 및 새 AdamW를 공통으로 사용한다. 모델마다 10 epoch·1,630 step을 수행하면 누적 epoch 270·44,010 step이 된다. `v5-a`는 공식 손실을 사용한다. `v5-b`는 공식 손실에 `0.02 × 출발 구간 정규화 XYZ L1`을 더한다. 두 모델의 실행 기록과 체크포인트는 별도 경로에 저장한다. [실험 조건·가중치 근거](../act/experiment_registry.md#출발-구간-tcp-위치-손실)

프로젝트 루트의 Bash에서 준비한다.

```bash
source scripts/act/workspace.sh
act_check_commit
V3="$ACT_WORK/runs/v3-95842424b6c1-YOndjsjn"
PARENT="$ACT_WORK/runs/v4-a-95842424b6c1-3iNqMUnf/checkpoints/epoch-260"
AB=$(mktemp -d "$ACT_WORK/runs/startup-loss.XXXXXXXX")
SUFFIX="${AB##*.}"
TRAIN_PYTHONPATH="$ACT_ROOT:$ACT_IL_REPO/train:$ACT_IL_REPO/train/nrmk_il/src"
EVAL_PYTHONPATH="$ACT_ROOT:$ACT_IL_REPO/deploy:$ACT_IL_REPO/train/nrmk_il/src"
printf 'Run group %s\n' "$AB"
```

아래 명령은 CUDA 학습을 두 모델에 순차 실행한다. 각 실행의 `run.json`에는 모델 ID, 부모·통계 해시, split, 설정과 손실 적용 여부가 기록된다. `v5-b`의 학습 CSV에는 `startup_l1`, `startup_weighted`, `startup_targets`, `startup_active`의 배치 평균이 추가된다. 미적용 배치는 각 항목에 0으로 집계된다. 공식 epoch 평균 손실은 `total_loss - startup_weighted`로 비교할 수 있다.

```bash
for model in v5-a v5-b; do
  run="$ACT_WORK/runs/$model-95842424b6c1-$SUFFIX"
  PYTHONPATH="$TRAIN_PYTHONPATH" "$ACT_VENV/bin/python" -Bu -m scripts.act.startup_training \
    "$model" "$V3" "$run" --parent-checkpoint "$PARENT" >"$AB/$model.log" 2>&1 || break
done
```

다른 터미널에서 확인한다면 환경 설정을 불러오고 위에서 출력된 `AB` 경로의 마지막 점 뒤 문자열을 `SUFFIX`에 지정한다.

```bash
for model in v5-a v5-b; do
  run="$ACT_WORK/runs/$model-95842424b6c1-$SUFFIX"
  [[ ! -f "$run/checkpoints/train-metrics.csv" ]] || tail -n 2 "$run/checkpoints/train-metrics.csv"
  [[ ! -f "$run/completed.json" ]] || cat "$run/completed.json"
done
```

세 모델을 같은 저장 관측에서 평가한다. 첫 20 tick은 Episode 6·13·14에 대해 최신 예측, 공식 10개 소비, Temporal로 각각 비교한다. 전체 Episode 13은 Temporal 결과의 위치·자세 오차와 그리퍼 전환을 기록한다. 전체 재생에서 카메라·관절 관측은 저장값을 사용하고 직전 그리퍼 명령은 예측을 피드백한다. 출력은 해당 A/B 그룹에 한 번씩 저장한다.

```bash
for model in v4-a v5-a v5-b; do
  ckpt="$PARENT"
  if [[ "$model" != v4-a ]]; then
    ckpt="$ACT_WORK/runs/$model-95842424b6c1-$SUFFIX/checkpoints/epoch-270"
  fi
  PYTHONPATH="$EVAL_PYTHONPATH" "$ACT_ROOT/.venv_deploy/bin/python" -B -m tools.diagnostics.act_startup \
    "$ckpt" "$V3/train/processed_data" "$AB/$model.eval.json" \
    --device cuda --full-gripper temporal || break
done
```
