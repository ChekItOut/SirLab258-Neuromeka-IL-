# 시스템과 독립 하드웨어 인터페이스

| 구성 | 실행과 역할 |
| --- | --- |
| 공식 `indy_driver`, `indy_interfaces`, `indy_description` | `indy driver`가 `indy_driver`와 `robot_state_publisher`를 시작합니다. 드라이버는 IndyDCP3와 연결하고 ROS 상태·명령 인터페이스를 제공합니다. 모델은 URDF/Xacro로 설치됩니다. |
| `capstone_mark7` | `grip.launch.py`의 `mark7_node`가 Mark7 프리셋 서비스를 제공하고 시리얼 패킷을 전송합니다. |
| `capstone_teleop` | Launch와 장비 기본값을 제공합니다. `qp_teleop.py`는 ROS와 SDK를 연결합니다. `input_profile.py`가 Xbox 입력을 다듬고 `qp_core.py`가 목표 Cartesian 변화량을 제한된 관절 변화량으로 풉니다. `teleop_gui.py`는 Teleop 상태와 속도를 구독합니다. |
| 공식 `realsense2_camera`, `realsense2_camera_msgs` | `camera.launch.py`가 D435별 공식 Launch를 포함합니다. 영상, 카메라 보정 정보와 선택 RGBD를 각 노드가 발행합니다. |

Xbox는 독립적인 클라이언트입니다. `joy_node`의 `/joy` (`sensor_msgs/msg/Joy`)와 드라이버의 `/joint_states`를 받고, `/indy_srv`에서 SDK 제어 모드를 전환한 뒤 상대 관절 목표를 SDK에 전달합니다. Mark7은 별도 서비스로 호출합니다. 드라이버만 필요하면 `./scripts/bin/indy driver`, Mark7만 필요하면 환경을 로드한 뒤 `ros2 launch capstone_teleop grip.launch.py`, 영상만 필요하면 `./scripts/bin/camera`를 사용합니다. 세 경로 모두 Xbox, QP 노드, 상태 GUI 없이 작동하도록 정의되어 있습니다. 실행 조건과 플래그는 [CLI 문서](cli.md)에 있습니다.

## Indy7 인터페이스

| 용도 | 이름과 타입 | 데이터와 동작 |
| --- | --- | --- |
| 관절 상태 | `/joint_states`, `sensor_msgs/msg/JointState` | 배열 순서 `joint0`…`joint5`. 위치 rad, 속도 rad/s. `effort`는 SDK `tau_act`를 변환 없이 전달합니다. `header.stamp`는 드라이버 콜백의 ROS 시계로 읽기 직전에 작성됩니다. 20 Hz 타이머 기준이며 컨트롤러 측 하드웨어 샘플 시각은 전달되지 않습니다. |
| 절대 관절 목표 | `/joint_trajectory_controller/joint_trajectory`, `trajectory_msgs/msg/JointTrajectory` | 서비스로 Joint Absolute 모드를 먼저 요청합니다. 공식 콜백은 비어 있지 않은 `points`의 첫 `positions`만 사용하고, rad를 SDK deg로 변환합니다. 여섯 관절을 드라이버 순서대로 전달합니다. 드라이버는 `joint_names` 재정렬, 헤더 및 `time_from_start` 기반 예약을 구현하지 않습니다. 빈 궤적은 고정 버전 콜백에서 인덱스 오류가 발생할 수 있으므로 정지 용도로 쓰지 않습니다. |
| 절대 관절 경로 | `/joint_trajectory_controller/follow_joint_trajectory`, `control_msgs/action/FollowJointTrajectory` | 드라이버가 직접 제공하는 액션입니다. Idle에서 시작하며 각 점의 `positions`를 주기적으로 보냅니다. 요청의 `time_from_start`는 소비하지 않고, 피드백에는 변환된 desired(deg)와 관절 상태 actual(rad)이 함께 들어갑니다. 이 액션의 실물 동작과 결과 판정은 별도 검증 대상입니다. |
| Recover, 정지, 모드 | `/indy_srv`, `indy_interfaces/srv/IndyService` | 요청은 `int32 data`, 응답은 `bool success`와 `string message`입니다. 타임스탬프가 없고 응답과 독립적으로 장비 정지 상태를 확인해야 합니다. |
| 로봇 상태와 모션 | 공식 Python SDK `IndyDCP3.get_control_data()`, `get_motion_data()`, `get_control_state()` | 콜백/사용자가 읽는 dict입니다. `op_state`의 Idle은 5, TELE_OP는 17이며 `q`와 `qdot`는 deg와 deg/s로 소비됩니다. 모션 상태에는 이동 여부, 정지 진행 여부, 대기 모션 수가 있습니다. 이 반환 구조에 공통 ROS Header가 없으므로 SDK 조회 시각은 호출자가 별도로 기록합니다. |
| SDK 모션 및 정지 | `movej(jtarget=…)`, `start_teleop(method=…)`, `movetelej_abs(jpos=…)`, `movetelej_rel(jpos=…)`, `stop_teleop()`, `stop_motion()` | 관절 각도는 deg이고 `movej` 및 absolute 목표는 절대 각도, relative 목표는 TELE_OP 시작점 기준 오프셋입니다. 명령 응답의 `code`를 검사하고 `get_control_data()` 및 `get_motion_data()`로 상태를 확인합니다. |

`IndyService.data` 값은 1 Recover, 2 컨트롤러 Home, 3 Zero, 4 Task Absolute, 5 Task Relative, 6 Joint Absolute, 7 Joint Relative, 8 TELE_STOP입니다. Capstone Home은 별도 설정 자세로 SDK `movej`를 사용합니다. SDK의 `start_teleop` method는 Task Absolute/Relative가 0/1, Joint Absolute/Relative가 10/11입니다. ROS 모드 요청과 SDK method 값은 서로 다른 숫자 공간을 사용합니다. 상대 관절 스트리밍은 고정 버전 ROS 구독에 구현되어 있지 않으므로 SDK를 사용합니다. 명령의 수락과 실제 동작 완료를 별도로 확인하세요. [고정된 공식 Indy 소스](https://github.com/neuromeka-robotics/indy-ros2/tree/ca0353f077620c877c1edff2e26c8cd976773f27)

제어 프로그램을 넘길 때 기존 프로그램의 명령 송신을 먼저 멈추고 TELE_OP를 종료합니다. 제조사 화면 또는 모션 상태로 Idle과 정지를 확인하고, 기존 프로그램의 자동 ARM이 더 이상 작동하지 않는 상태에서 다음 제어 프로그램을 시작합니다. SDK를 직접 사용하는 프로그램과 ROS 서비스·토픽으로 명령을 내리는 프로그램을 동시에 운용하지 않습니다. [실물 운용 전후 확인](teleop.md#실물-운용-전후-확인)

## Mark7 인터페이스

`/gripper/open`, `/gripper/grasp`는 `std_srvs/srv/Trigger`입니다. 요청에 필드나 Timestamp가 없습니다. 응답 `success`는 시리얼 쓰기 성공을 나타냅니다. 손가락 위치나 이동 완료의 피드백은 제공되지 않습니다. 위치 프리셋은 장치 step이고 속도와 전류는 원시 프로토콜 값입니다. [Mark7 설정](teleop.md#mark7)

## 카메라 인터페이스

기본 토픽 접두사는 `/camera/cam1`과 `/camera/cam2`입니다. 아래 경로는 접두사 뒤에 붙습니다.

| 접미사 | ROS 타입과 데이터 |
| --- | --- |
| `color/image_raw`, `depth/image_rect_raw`, `aligned_depth_to_color/image_raw` | `sensor_msgs/msg/Image`의 `height`, `width`, `encoding`, 바이트 배열 `data`, 행 길이 `step`. 기본 RGB는 `rgb8`, 16비트 Depth는 `16UC1`의 mm 단위이며 0은 깊이 미측정 픽셀입니다. |
| `color/camera_info`, `depth/camera_info`, `aligned_depth_to_color/camera_info` | `sensor_msgs/msg/CameraInfo`의 해상도, `k`, `d`, `r`, `p`에 보정 정보가 들어갑니다. |
| `rgbd` | `realsense2_camera_msgs/msg/RGBD`의 공통 Header, `rgb`, `depth`, 각 `CameraInfo`. 구독 시 내부 영상의 `frame_id`와 토픽 접두사를 함께 사용하세요. 공식 4.57.7의 바깥 RGBD Header frame은 고정 문자열입니다. |
| `color/metadata`, `depth/metadata` | `realsense2_camera_msgs/msg/Metadata`의 Header와 JSON 문자열. 장치에서 제공되는 경우 프레임 번호 및 클럭 도메인 정보를 조회할 수 있습니다. |

영상과 보정 정보의 `header.stamp`는 RealSense 프레임 시각에서 생성됩니다. 하드웨어 클럭인 경우 장치별 ROS 시각 기준에 매핑합니다. `sync`는 같은 장치 내부 프레임용입니다. 두 D435 및 Indy7 사이의 시각 정렬은 사용 측에서 검증해야 합니다. [RealSense 4.57.7 프레임 처리 소스](https://github.com/realsenseai/realsense-ros/blob/4.57.7/realsense2_camera/src/base_realsense_node.cpp)
