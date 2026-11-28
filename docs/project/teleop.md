# Xbox QP Teleop

| Xbox 입력 | 동작 |
| --- | --- |
| 왼쪽 스틱 ↑↓ / ←→ | Cartesian X / Y |
| RT / LT | Z |
| 오른쪽 스틱 ←→ | Rz (Yaw). 세로축은 이동에 사용하지 않습니다. |
| D-pad ←→ / ↑↓ | Rx / Ry |
| A / B | Mark7 Grasp / Open |
| Share | ARM / DISARM |
| View + A / B / Y | Recover / Zero / Capstone Home |
| View + LB / RB | 이동량 감소 / 증가. View 단독은 modifier입니다. |

QP는 컨트롤러에 상대 관절 명령을 전송합니다. 입력은 deadzone과 지수 변환을 거쳐, 입력을 유지하는 동안 직선·Yaw 가속 제한이 적용됩니다. 관절 각도 및 속도 제한을 적용하고 Joy 또는 관절 상태가 끊기면 0.5초 기준으로 DISARM합니다. 외부 장애물 회피는 제공되지 않습니다.

`indy7.yaml`에서 30 Hz 주기, 이동량 0.25–5.00 mm/tick과 0.25 mm/tick 증감, 각속도 상한 0.3 rad/s, 관절 속도 45 deg/s, soft margin 15 deg를 관리합니다. 30 Hz에서 5 mm/tick은 목표 증분 기준 150 mm/s이며, 실제 경로와 속도는 관절 한계와 제어기에 따라 달라집니다. 회전량은 선택한 이동량에 비례합니다. 가속 제한은 600 mm/s² 및 1.5 rad/s², 제어기 smoothing은 0.5, cutoff는 8 Hz, error gain은 10입니다. Home 목표는 YAML에 있는 여섯 개의 deg 값이며 이동 비율은 `vel_ratio=18.0`, `acc_ratio=100.0`입니다.

기본 자동 ARM은 시작 시와 Home 후에 사용합니다. Home은 먼저 DISARM하고 TELE_OP 정지를 확인한 뒤 이동합니다. Home 명령 수락 후 새 관절 상태가 목표 오차 0.5 deg 이내이고, 컨트롤러가 Idle이며 이동·정지 진행·대기 모션이 없고, Xbox가 중립일 때 ARM을 요청합니다. 자동 ARM은 TELE_OP 응답 이후 받은 중립 Xbox 입력과 새 관절 상태를 확인한 뒤 완료됩니다.

Home 요청부터 최대 60초 동안 확인하며, 자동 TELE_OP 전환에는 최대 5초를 허용합니다. 이 기한은 자동 ARM 허용 기한입니다. Home 실패, 통신 오류, 정지 미확인 또는 기한 초과 시에는 자동 ARM을 취소합니다. Share로 수동 DISARM한 상태는 Home 이후에도 유지됩니다. `auto_arm:=false`는 시작 및 Home 후 자동 ARM을 끕니다. Recover와 Zero는 TELE_OP 정지를 확인하고 요청하며 자동 ARM을 예약하지 않습니다.

GUI는 `/capstone/teleop_status`의 `std_msgs/msg/String`과 `/capstone/teleop_speed_mm`의 `std_msgs/msg/Float64`를 구독하고, 상태 업데이트가 끊기면 `TELEOP OFFLINE`을 표시합니다. GUI 창이 닫힌 뒤에도 QP 노드는 계속 실행됩니다. GUI의 DISARM은 로컬 송신 상태이므로 물리 정지는 별도로 확인합니다.

## Mark7

`mark7.yaml`에서 포트와 위치 프리셋을 관리합니다. 축 순서는 엄지 굽힘, 검지, 중지, 약지, 소지, 엄지 회전입니다. 위치 값의 단위는 step이고, 속도와 전류 기본값은 각각 50, 100입니다. 두 값은 0–255 범위의 원시 바이트 값입니다. 프로토콜 패킷은 기존처럼 두 번 전송합니다.

## 실물 검증 결과

사용자가 Indy7 드라이버와 관절 상태, Mark7 열기·닫기, Xbox QP Teleop과 GUI, 이동·회전·속도 조절·스무딩을 확인했습니다. 초기 ARM, ARM/DISARM, Home 복귀와 정지 후 자동 ARM, 수동 DISARM 유지, `auto_arm:=false` 동작도 확인했습니다. 정상 종료 후 수동 잠금 해제 없이 재실행했습니다.

## 실물 운용 전후 확인

1. 팀 및 다른 사용자가 Indy7, Mark7, 각 D435를 점유 중인지 확인합니다. 장비 양도를 확인한 뒤 프로세스와 ROS 이름을 점검합니다. 세션 내 `ROS_DOMAIN_ID`를 워크스페이스의 관련 노드와 맞추고 비교 대상 ROS 환경과 격리할 수 있습니다. 물리 장비 점유는 도메인과 별도로 확인합니다.
2. Indy7 IP, Mark7 실제 포트 및 카메라별 시리얼이 의도한 장비를 가리키는지 확인합니다. 영역을 비우고 E-stop에 접근할 수 있는 상태에서 Indy 드라이버와 Mark7을 각각 확인합니다. 저속으로 `auto_arm:=false`에서 Xbox와 GUI를 검증한 뒤 Share로 수동 ARM/DISARM을 확인합니다. 각 축, 속도, Home, Recover, Zero, 자동 ARM은 충분한 가동 공간과 확인된 이동 경로에서 순서대로 시험합니다.
3. D435를 각자 RGB로 확인하고 동시에 RGB로 시험합니다. 다음으로 각 장치에 Depth를 독립적으로 켜고 프로파일, 영상·보정 정보, 선택 정렬 및 RGBD를 확인합니다. 밝기와 자동 노출 및 화이트밸런스는 그 장치의 범위 및 지원 여부를 확인합니다.
4. 정상 종료 후에도 실제 정지를 확인한 뒤 제어 프로그램을 넘깁니다. 통신 장애, 강제 종료 또는 정지 미확인 시에는 제조사 정지 절차와 화면으로 상태를 확인하기 전까지 재실행 및 ARM을 보류합니다. 공유 프로세스는 장비 소유자와 조율합니다. 고정된 공식 드라이버의 일부 상태 대기와 SDK 호출에는 자체 통신 기한이 없어, 통신 장애 시 소프트웨어 응답 시간만으로 장비 정지를 판단할 수 없습니다.

CLI는 이 Clone에서 Indy 드라이버/Teleop 및 카메라 슬롯 중복을 프로세스 수명에 연동된 잠금으로 막습니다. Mark7은 같은 장치를 잠그는 협력 프로세스 간 시리얼 파일 잠금을 사용합니다. 직접 `ros2 launch`, 다른 Clone, 팀 프로젝트, SDK 직접 사용 또는 카메라 슬롯 사이의 시리얼 변경에는 실행 전 확인이 필요합니다. 잠금 해제는 프로세스 정리만 나타냅니다.
