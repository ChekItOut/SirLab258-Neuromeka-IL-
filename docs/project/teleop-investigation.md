# Indy7 GA12 텔레오프 장애 조사 · 2026-12-06

**후속 승인 사항.** 아래 조사 이후 정체 판정의 정지·폐기 연결이 승인되어 시험 프로필에 적용됐다. 하위 제어기 교체와 Home·P1 속도 시험은 미완료다. [시험 프로필 및 Fault Trace 판독](act.md#정체-감지-시험)

**현재 선택은 공식 Task Absolute 경로를 유지하고 GA12의 목표 채택 및 모드 종료 사유를 제조사와 확인하는 것이다.** 같은 J4 각도에서 정체한 두 세션 중 하나는 당시 자세로 시드한 제어기 IK 계산이 실패했고, 다른 하나는 허용 범위 안의 해를 반환했다. ARM 해제는 첫 목표 송신 전에도 발생했다. 두 장애를 하나의 원인으로 묶을 근거는 없다. 이번 조사에서 실물에 보낸 것은 상태·설정 조회와 저장된 입력에 대한 FK·IK 계산뿐이다.

## 기술지원 전달용 사건 기록

Indy7, 제어기 `3.3.2-GA12 [2026.09.15]`, Python IndyDCP3 `3.4.2.2`, 공식 neuromeka-il 커밋 `6d3e1bb9bfe7e4886f83141c443df39f7078fad0`. 유선 Xbox, Mark7, RAW Task Absolute(10/0), 제어 주기 50 ms, MoveTeleL 비율 0.1/0.5. 아래 KST는 같은 호스트가 계속 부팅돼 있었다는 전제에서 사후 UTC 기준점으로 환산한 검색용 시각이다. 기존 Trace에는 부팅 ID나 제어기 벽시계가 없다. 원본 호스트 단조 시각을 첨부한다.

| 사건 | KST 검색 구간 | 기록 |
|---|---|---|
| 바구니를 들어 올린 뒤 정체 | 00:55:29.7–00:56:03.8 | hsnNPxKf. ARM 두 번째 시도에서 유지. 623/623 ACK. 379–623번 실측 구간 12.75초, 관절별 변동 폭 최대 0.011°. 마지막에도 목표와 실측이 약 20.5 mm, 11.1° 어긋남. |
| Share 후 ARM 두 번 해제 | 01:03:57.7–01:03:58.2 | tFTZ2UpV. 첫 MoveTeleL, 수집 프레임, Home 모두 0건. |
| 같은 ARM 프로필의 후속 세션 | 01:04:15.6–01:07:12.0 | MFSpiCfX. 첫 시도로 ARM 확인. 3,282/3,282 ACK. 218–3049번은 중립 147.35초 동안 목표 오차 약 32.2 mm가 남았고 각 관절 변동 폭은 0.00055° 이내였다. 3050번부터 다시 입력이 들어와 목표가 변해도 정체가 이어졌다. |
| 조사 중 사후 조회 | 01:10:21.453 이후 | 별도 조회에서 이미 Idle(5), TeleOp mode 0. J4 165.90562°, 나머지 관절·TCP는 MFSpiCfX 말미와 일치하는 수준. 위 세 사건과 별도 표본이다. |

**ARM 호출 순서.** tFTZ2UpV의 Recorder가 요청한 순서는 Stop(arm_reset), Start, Stop(arm_retry), Start, Stop(fault)다. Stop 세 건은 모두 `TeleOp Stop Requested`, Start 두 건은 모두 `TeleOp Enabled`, code 0이었다.

| 시도 | Start 요청 (호스트 s) | Start 응답까지 | 17/10/0 및 드라이브 확인 | Idle 최초 재관측 | 이후 Recorder Stop |
|---|---:|---:|---:|---:|---:|
| 1 | 4002823.937497 | +0.58 ms | +2.56 ms | +205.13 ms | +206.68 ms |
| 2 | 4002824.147406 | +0.66 ms | +2.79 ms | +205.11 ms | +205.20 ms |

두 readback 사이에는 이 Recorder의 Stop 호출이 없다. 205 ms는 프로젝트의 0.2초 확인 주기에 영향을 받는 **관측 시점**이다. 실제 전이 순간은 그 사이에 있다. Idle readback에서는 mode/method/드라이브 조회를 건너뛰므로 그 표본의 값은 미상이다. 처음부터 Idle인 상태에서 Stop ACK와 Idle 조회만으로 비동기 Stop 처리가 완료됐는지도 판별할 수 없다. 이 경쟁 가능성과 외부 클라이언트의 요청은 미확인이다.

프로젝트 잠금은 같은 파일에 참여하는 Recorder/진단만 배제한다. 조사 당시 이 호스트의 대상 IP에 대한 기존 TCP 연결, 조사한 Indy 드라이버·QP·Recorder 프로세스, 조회 가능한 사용자 journal의 해당 시간대 Start/Stop 기록을 찾지 못했다. 이는 과거 이 호스트 전체나 다른 PC·Conty의 호출 감사 기록을 대신할 수 없다. 사후 GetTeleOpDevice의 connected=false는 설정된 원격 장치 상태다. SDK 세션 목록으로 해석할 근거가 없다.

**공식 Collector와의 차이.** 공식 start hook은 TeleOp이면 통과하고 그 외에는 Stop 직후 Start, 0.2초 대기, op_state 재조회 절차를 최대 10초 시도한다. 공식 루프도 녹화 버튼 전에는 상태와 장치 입력을 읽으며 MoveTeleL을 보내지 않는다. 프로젝트는 명시적 Share와 중립, Stop 뒤 정지·빈 큐, ACK, RAW/Task Absolute와 GA12 서보·브레이크, Collector 진입을 확인하고 송신 간격·목표 증분을 제한한다. 실패 세션은 송신 이전에 끝났다. 유지된 세션의 마지막 Start ACK부터 첫 송신까지 hsnNPxKf 1.18초, MFSpiCfX 5.38초였다. 보편적인 ‘첫 명령 200 ms’ 제한은 이 기록과 맞지 않는다. 제조사가 보장하는 첫 목표 기한, heartbeat, 비동기 Stop 완료 조건 및 외부 제어권 상실 규칙은 확인되지 않았다. [공식 전환 코드](https://github.com/neuromeka-robotics/neuromeka-il/blob/6d3e1bb9bfe7e4886f83141c443df39f7078fad0/deploy/helper/controller_utils.py#L142-L156) · [공식 수집 루프](https://github.com/neuromeka-robotics/neuromeka-il/blob/6d3e1bb9bfe7e4886f83141c443df39f7078fad0/deploy/data_collector/collector.py#L152-L217)

**호환성.** 공식 IL의 environment.yaml은 SDK 3.4.0.1을 지정한다. 해당 wheel과 설치 3.4.2.2의 descriptor에서 Start/StopTeleOp·MoveTeleL의 입출력 메시지명, TeleOpState·MoveTeleLReq·Response의 필드 번호와 타입이 일치했다. 실물에서 기본 호출 성공과 일부 RPC의 UNIMPLEMENTED가 함께 확인됐다. 이 GA12 빌드에 대한 전체 지원표 및 텔레오프 수정 이력은 공개 릴리스에서 확인되지 않았다. [공식 IL 환경](https://github.com/neuromeka-robotics/neuromeka-il/blob/6d3e1bb9bfe7e4886f83141c443df39f7078fad0/environment.yaml#L91) · [SDK 3.4.2.2 릴리스](https://github.com/neuromeka-robotics/neuromeka-package/releases/tag/v3.4.2.2)

## ACK, 내부 목표 및 자세

설치 wheel이 실제로 import하는 `neuromeka/indydcp3.py`와 Python 3.10용 `neuromeka.proto`의 descriptor를 확인했다. MoveTeleLReq의 tpos는 절대 TCP 6개(mm/deg), method는 TELE_TASK_ABSOLUTE다. 결과는 code와 msg뿐이다. 목표 ID, 채택된 관절해, 보간 완료 여부, 실측 반영 확인이 없으며 SDK도 이를 기다리지 않는다. code 0으로 입증되는 범위는 RPC의 성공 응답까지다. [설치 버전 배포본](https://pypi.org/project/neuromeka/3.4.2.2/)

| 값 | 정확히 확인한 의미 | 유효 범위 |
|---|---|---|
| MotionData.traj_state=5 | common_msgs.TrajState.TRAJ_CRUISE. ERROR는 9, FINISHED는 8 | MotionData의 궤적 열거값. GA12 RAW TeleOp에서 어떤 궤적에 대해 갱신되는지는 미상. Idle에서도 5, 도달=true, 운동=false, 큐=0이었다. 새 스트림 목표의 실행 표지로 쓸 수 없다. |
| ControlData2.manipulability=0.0 | GetControlState의 proto3 단일 float, 기본값 0, presence 없음 | SDK가 기본값을 출력해 미제공과 실제 0을 구분할 수 없다. GA12의 계산식, 단위, 갱신 모드, 유효 플래그는 미확인. |
| StopState.category=-1 | RTDE 메시지의 중첩 enum STOP_CAT_NONE | 해당 표본에 보고된 정지 카테고리가 없음. 과거 이벤트를 보존한다는 계약은 없다. 명령 인자용 common_msgs.StopCategory와 구분한다. |
| safety_state의 255 | SafetyControlData.safety_state는 메시지. 이번 원문은 id=0, state=255이며 GetSafetyFunctionState와 일치. state는 uint32로 enum이 없다. | 255는 uint32 기본값 0과도 다르다. 해당 id·펌웨어에 대한 비트표/센티널 정의가 필요하다. 안전 정상, 고장, 보호 해제로 분류할 수 없다. |

**호스트 목표와 내부 목표의 시간 관계.** hsnNPxKf 469번의 호스트 송신 XYZ는 [837.129, 39.023, 728.276] mm, 직전 실측은 [858.507, 45.181, 714.824] mm였다. 496번은 각각 [840.810, 31.210, 719.651], [858.506, 45.181, 714.825]였다. 새 목표까지 각각 26.00/23.06 mm와 약 11.07°였다. 두 증분 모두 실제 송신된 5 mm이고 ACK 왕복은 0.57/0.65 ms였다. Trace의 position_error_mm은 앞서 ACK된 목표와 비교하므로 이 두 수치와 다를 수 있다. 자세 차이는 Rz·Ry·Rx의 상대 회전각으로 계산했다. Task Absolute의 호스트 송신값에는 qdes가 없다.

사용자가 관측한 op_state 17 표본은 pdes≈p, qdes≈q, 목표 속도≈0을 보여준다. 제공된 수치에는 해당 GetControlState의 호스트 조회 구간이 없어 469번이나 496번 이후의 내부 목표로 대응시킬 수 없다. 이번 조사에서 저장한 GetControlState는 4003207.655249–4003207.656128초로 후속 세션의 마지막 송신보다도 189.7초 늦다. 직접 비교하려면 같은 부팅의 단조 시계에서 ‘이전 ACK ≤ 내부 상태 요청 ≤ 내부 상태 응답 < 다음 송신’인 표본을 찾아야 한다. 겹치면 미배정한다. 이 조건을 충족해도 RTDE 자체 표본 시각·지연과 제어기 내부 목표 채택 여부는 별도의 정보다.

**관절·IK.** 사후 GetSafetyLimits의 J4 범위는 ±175°, 정체 자세의 양의 상한 여유는 9.094°였다. 제어기의 활성 MDH와 기록한 q로 계산한 FK가 SDK FK와 대표 자세에서 0.001 mm/0.001° 이내로 일치했다. 이 MDH에서 TCP 기하 Jacobian(선속도 m, 각속도 rad, 입력 rad)은 469·496번과 후속 241번 모두 rank 6이며 최소 특이값은 각각 0.0641, 0.0641, 0.1528이다. 첫 세션의 297번에서는 최소 특이값이 약 3.9×10⁻⁷까지 작아졌고 이후 팔이 계속 움직였다. 이는 정체 구간 약 4.3초 전의 근특이 자세다. 후속 세션 전체의 최솟값은 0.0668이었다. 두 정체를 동일한 기하학적 특이점으로 설명할 수 없다. 제어기 내부 보수 여유 및 하중에 따른 제한은 미확인이다.

| 사후 계산 전용 시험 | 결과 |
|---|---|
| hsnNPxKf 350·377·469·496·623의 송신 자세, 각 프레임의 측정 q를 시드로 사용 | SDK InverseKinematics가 5건 모두 code 1, Calculate IK Failed, 빈 jpos. 1번 초기 목표 및 469·496번의 실측 FK 자세는 같은 방식으로 성공. |
| 469·496에서 동일한 회전을 다른 Euler 표현으로 입력하거나 Episode 시작 q로 시드 교체 | 각각 동일한 실패. 오프라인 다중 시드 계산에서는 두 목표에 대해 설정 한계 안의 다른 해가 존재했다. 예를 들어 469번 해 하나는 J4 −24.21°로 실측 +165.91°에서 약 190° 떨어져 있다. 연속 경로와 충돌 조건은 검증하지 않았다. |
| MFSpiCfX 241의 송신 자세, 당시 측정 q 시드 | SDK IK 성공, J4 +173.27673°. 해를 다시 SDK FK로 확인한 목표 잔차는 0.008 mm, 0.0011°. 실측 J4는 +165.90558°. 165·3121번도 성공. |

이 결과는 첫 세션에서 당시 자세로 목표를 푸는 데 실제 문제가 있음을 보여준다. 후속 세션에서는 같은 종류의 정체 중에도 별도 IK RPC가 성공했다. MoveTeleL 내부 IK와 독립 IK RPC가 동일한 시드·분기·보호 여유·보간기를 쓴다는 보장은 없다. 실제 제어기의 마지막 채택 목표와 내부 거부 사유가 원인 구분에 필요하다.

**툴·보호 상태.** 사후 활성 툴 설정은 질량 1.6, 질량중심 [0, −50, 100], 관성 여섯 값 0, tool_frame/ref_frame 모두 0이었다. 실물 Mark7·부착물·바구니 총질량 및 무게중심 실측은 확보되지 않았다. 조사 시점 load factor 원값은 [1, 8, 8, 8, −5, −1]%, 충돌 정책 3(COLL_STOP), servo 6개 활성/브레이크 6개 해제, 위반 코드 0, 위반 큐 비어 있음, program_alarm 빈 문자열이었다. GetJointLimitConfig와 GetCollisionModelState는 이 펌웨어에서 UNIMPLEMENTED였고 GetSafetyLimits 및 GetSafetyStopConfig는 응답했다. 이 조회는 바구니를 들었던 시점의 하중·토크·보호 이력을 복원하지 못한다.

## 기술지원에 요청할 확인

1. 위 시각의 제어기 서버 로그에서 Start/Stop 호출자의 IP·세션, 요청 수신과 비동기 완료 순서, 17→5 전이 주체와 reason code를 확인할 수 있는가? Stop 요청 때 이미 Idle인 경우 이전 Stop 처리가 새 Start 뒤에 완료될 수 있는가?
2. 이 빌드의 TELE_RAW/TELE_TASK_ABSOLUTE에 필요한 세션 소유권, Conty·enable 조건, 첫 명령 기한, heartbeat/최대 패킷 간격 및 스트림 휴지 시 전이 규칙은 무엇인가? 공식 Collector처럼 Menu 전에 목표가 없는 상태를 지원하는가?
3. 첨부한 입력에서 MoveTeleL의 ACK는 검사·보간 파이프라인 어느 단계에서 반환되는가? 내부 적용 TCP, IK 시드/분기, 실패·클램프·폐기 카운터, 마지막 유효 목표 ID나 타임스탬프를 조회하거나 내보낼 수 있는가?
4. 서로 다른 자세에서 실측 J4가 약 +165.9056°에 머문 이유를 확인해 달라. +175° 안전 설정과 별개인 캘리브레이션·드라이브·소프트 여유, 하중·자기충돌 보호, 속도/토크 제한이 개입했는가? 241번 IK 해와 RAW 스트림에서 허용하는 경로 사이의 차이는 무엇인가?
5. GA12에서 traj_state, is_target_reached, manipulability 및 safety function id=0/state=255의 정의·유효 모드·미제공 값, violation queue 보존/조회 동작을 알려 달라. 이 조합의 권장 SDK·펌웨어와 관련 수정 릴리스, 검증된 다른 스트리밍 인터페이스를 지정해 달라.

첨부할 파일은 두 정체 Trace, ARM 실패 Trace, 시각을 담은 사후 조회, 기록 목표의 FK/IK 요청·응답이다. Conty 상단 Log에서 사건 시각을 찾고, 제어기 측 파일은 Maintenance Service → Log → Getting Log에서 해당 구간을 선택해 Download to Conty로 복사한다. 태블릿 저장 위치는 Conty/log다. UI 명칭은 설치 버전에 따라 확인한다. 제어기 시각과 KST 차이, 당시 Conty 모드·버전, 현장 측정 하중을 같이 전달하면 된다. 설치 SDK의 Boot/Control/RTDE/Device/Config/CRI 서비스 정의에서 과거 시스템 이벤트 파일 다운로드나 SDK 클라이언트별 명령 이력 API를 찾지 못했다. GetTeleFileList는 기록된 TeleOp 모션 파일 목록이다. SDK GetViolationMessageQueue는 확보했으며, Conty의 과거 제어기 로그는 이 호스트에 없어 첨부 대기 상태다. [Indy7 제조사 매뉴얼, 로그 관리](https://www.manualslib.com/manual/2816863/Neuromeka-Indy7.html?page=309)

## 경로 선택과 장애 대응

| 후보 | 이번 장애에 기대할 수 있는 효과와 한계 | 개발 비용 | 공식 ACT 및 데이터 |
|---|---|---|---|
| **현재 Task Absolute + 확인된 진단 결함 수정** | 현재 승인된 전환·정지와 실제 ACK/관측을 유지한다. 제조사가 적용 거부 사유 또는 전환 완료 조건을 특정하면 가장 좁게 수정할 수 있다. 현재 실물 안정화는 미확인. | 낮음 | 수집·학습·추론의 TCP Action과 HDF5를 그대로 사용 |
| 다른 공식 SDK 경로 | Task Relative(MoveTeleL relative)는 절대 목표→증분 변환, 패킷 누락·중복·기준 프레임 처리가 필요하다. TeleOp 수명과 내부 IK를 공유할 수 있다. 일반 MoveL/궤적은 큐·취소 의미가 달라 스트림 대체 지원 여부를 제조사에 확인해야 한다. | 중간 | 저장 Action을 절대 TCP로 유지하고 수집과 추론 양쪽에서 변환해야 한다. |
| PC 기반 IK + 공식 Joint Absolute(MoveTeleJ) | 분기 연속성, 관절·속도 여유, FK 잔차와 해 없음 처리를 PC에서 검증할 수 있다. ARM 수명, 제어기 관절·하중 보호 및 충돌 문제는 남는다. 먼 해로의 점프 금지와 중단 시 동작 검증 필요. | 중간~높음 | 하위 어댑터로 구현하면 호환. 관절값을 학습 Action으로 바꾸면 기존 정책·통계와 불일치. |
| 기존 ROS 2 QP 방식 | 참고 프로젝트는 30 Hz 감쇠·센터링·관절 제약 QP와 상대 관절 SDK를 사용한다. 직접 IK의 불연속을 줄일 수 있지만 포화 시 TCP 추종 오차가 남고, 기존 Home 후 자동 ARM 동작은 현 요구사항과 충돌한다. ROS 2만 추가하면 통신·시각·세션 관리가 바뀌며 IK/제어기 동작은 그대로다. | 알고리즘과 ROS 운영까지 도입하면 높음 | 참조 프로젝트의 Xbox→관절 증분을 그대로 학습 Action으로 쓰면 비호환. 현재 6D 절대 TCP 목표로부터 추종 오차를 계산하는 별도 제어기가 필요. 참조만 수행. |
| 공식 ACT + 하위 경로 교체 | 제어 경로 교체가 필요해질 때의 **우선 대안**. 같은 TCP 목표를 수집·추론 공통 어댑터에 넣고 제조사 지원이 확인된 Joint Absolute 등의 경로를 선택한다. 동일 목표라도 물리 응답·지연이 달라지므로 기존 시연과의 분포 차이를 평가해야 한다. | 중간~높음 | tele_abs_control_0, 이진 gripper_command_0, RGB·q·p, 단위/좌표계·시간 및 학습 파이프라인 유지. 실제 보낸 관절 명령은 별도 진단 기록으로 대조. |

**오프라인 정체 판정.** 이전 ACK 이후의 다음 실측으로 비교했으며, 마지막 송신 직후에는 판단을 유보했다. 1.5초 창에서 정상 모드와 연속 ACK, 프레임 간격 ≤3주기를 요구했다. 병진은 실측 XYZ 범위 대각선 ≤0.3 mm, 자세 편차 ≤0.1°, 각 관절 폭 ≤0.05°인 동안, 제한 적용 후 실제 목표가 4 mm 이상 변하고 목표 오차가 계속 5 mm 이상인 경우를 확인했다. 회전은 목표 변화 1°, 지속 오차 2°로 같은 방식으로 비교했다. 최근 비중립 입력에 의미 있는 송신 변화가 네 번 이상, 최소 0.4초에 걸쳐 있어야 한다. 값은 이번 기록의 판별 가능성을 시험하기 위한 선택이다.

| 입력 Trace | 프레임 수 | 후보로 끝난 창 수 | 첫 후보의 관측 프레임 |
|---|---:|---:|---:|
| hsnNPxKf | 623 | 62 | 423 |
| MFSpiCfX | 3,282 | 9 | 213 |
| FVDLAhkx / asrCHTYD / uLyDCbk1 | 1,528 / 1,014 / 1,648 | 각각 0 | — |

창들은 겹치며 횟수는 독립 장애 건수가 아니다. 합성 중립, 0.01 mm/프레임 미세 이동, 실제 감속 중인 TCP, 제한으로 송신 목표가 고정된 경우는 각각 후보 0개였다. 중립에서 남은 오차만 있는 긴 구간도 신규 장애 근거에서 제외했다. 자세·하중·속도가 다른 정상 저속 추종, 제어기 데이터 자체가 오래된 경우, 유효 목표의 기구학적 도달 가능성은 기존 관측만으로 구분하기 어렵다. 이 결과로 운용 임계값이나 오탐률을 확정할 수 없다.

**승인 대상**은 이 판정을 실시간 정지에 연결하는 변경과 하위 제어기 교체다. 정체 판정을 채택하면 기존 기록 루프의 장애 경계로 전달해 추가 목표·Soft Stop 재송신을 차단하고 StopTeleOp 및 Idle 확인, 기존 CAT2 대체 절차, 시연·타이밍 버퍼 폐기, fault 유지를 사용한다. 같은 세션의 자동 재ARM·Home은 허용하지 않는다. 적용 전에 정상·미세·감속·제한 Trace와 통신 공백에 대한 판별 기준, 그리고 온라인 정지·폐기가 실제 시연에 미치는 영향을 승인받아야 한다. 현재 현장 대응은 기존 Share DISARM·시연 폐기다.

**프로젝트 수정.** 기존 release trace는 카메라 조회까지 끝난 시각을 TCP 관측 시각으로 기록했다. GetControlData 요청/응답 구간을 기록하도록 수정하고 이전 ACK와 비교할 때 조회 시작을 사용한다. 녹화 루프에 RPC를 추가하지 않았다. 새 Trace에는 호스트 UTC/단조시계 기준점·부팅 ID·PID, TeleOp 이벤트 유실 개수와 ARM 실패 결과도 남긴다. 별도 `--sdk-status --fault-details`에서는 RPC별 요청/응답 시각, 위반 큐, 툴·하중·보호 설정과 부분 실패를 저장한다. 운영 모드·속도·재시도·정지 정책 변경은 없다.
