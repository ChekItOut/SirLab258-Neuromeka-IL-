# 실행 명령어

[설치 절차](setup.md)를 완료한 후 아래 명령어를 `./scripts/bin/명령어`로 실행하거나 선택 등록합니다. Indy7 및 Mark7 실행 전에는 [장비 점유 및 안전 확인](teleop.md#실물-운용-전후-확인)을 따르세요. 카메라 역시 팀 및 다른 프로그램의 점유 여부를 먼저 확인합니다.

| CLI | 실행 스크립트 | Launch 및 기본 노드 |
| --- | --- | --- |
| `indy` | `scripts/bin/indy` | `capstone_teleop/setup.launch.py` → `indy.launch.py`, `grip.launch.py`, `xbox.launch.py`의 아래 노드 |
| `indy driver` | `scripts/bin/indy` | `capstone_teleop/indy.launch.py` → `indy_driver/indy_bringup.launch.py` → `indy_driver`와 `robot_state_publisher` |
| `indy teleop` | `scripts/bin/indy` | `capstone_teleop/xbox.launch.py` → `joy/joy_node`, `capstone_teleop/qp_teleop`, `capstone_teleop/teleop_gui` |
| Mark7 단독 | `source scripts/setup_env.sh` 후 `ros2 launch capstone_teleop grip.launch.py` | `capstone_mark7/mark7_node` |
| `camera` | `scripts/bin/camera` | `capstone_teleop/camera.launch.py` → 공식 `realsense2_camera/rs_launch.py` → `/camera/cam1`과 `/camera/cam2` |
| `cam1` | `scripts/bin/cam1` → `camera` | 같은 카메라 Launch에서 `/camera/cam1` |
| `cam2` | `scripts/bin/cam2` → `camera` | 같은 카메라 Launch에서 `/camera/cam2` |

Indy 래퍼는 공식 Launch의 RViz를 비활성화합니다. 공식 Launch에서 RViz는 조건부이고, `ros2_control_node`는 시작 목록에서 주석 처리되어 있습니다. RealSense 노드 실행 파일은 `realsense2_camera_node`입니다. 이 PC에 설치된 공식 패키지의 설정은 일반 `Node`이며, lifecycle로 빌드된 배포판은 공식 Launch에서 `LifecycleNode`를 고릅니다.

Indy 전체/드라이버/Teleop에서 `indy_ip:=…`를 지원합니다. 전체 실행에서 `mark7_device:=…`를 전달할 수 있습니다. `indy auto_arm:=false` 또는 `indy teleop auto_arm:=false`는 [자동 ARM을 끕니다](teleop.md#xbox-qp-teleop). Teleop 단독 실행 시 동일한 로봇과 ROS 도메인에 연결된 드라이버가 필요하며, Mark7 서비스는 그리퍼 조작 시 필요합니다. GUI에는 데스크톱 세션이 필요합니다.

```bash
./scripts/bin/indy --help
./scripts/bin/indy indy_ip:=192.168.1.114 --show-args
./scripts/bin/indy driver indy_ip:=192.168.1.114 --show-args
./scripts/bin/indy teleop indy_ip:=192.168.1.114 auto_arm:=false --show-args
source scripts/setup_env.sh
ros2 launch capstone_teleop setup.launch.py --show-args
ros2 launch capstone_teleop indy.launch.py --show-args
ros2 launch capstone_teleop xbox.launch.py --show-args
ros2 launch capstone_teleop grip.launch.py mark7_device:=/dev/ttyACM1 --show-args
```

`--show-args`는 오프라인 옵션 확인용이고, `--print-description`은 노드를 시작하지 않고 Launch 구성을 출력합니다. 장비 실행이 승인된 경우 이 옵션을 빼고 실행합니다.

## 카메라

| 명령 | D435 시리얼 | 기본 Namespace / 노드 이름 |
| --- | --- | --- |
| `cam1` | `317222074298` | `/camera` / `cam1` |
| `cam2` | `844212071939` | `/camera` / `cam2` |

`camera`는 두 대를 RGB로 엽니다. `camera depth:=true`는 두 대에 Depth를 활성화합니다. `camera cam1_depth:=true`와 `camera cam2_depth:=true`는 각각 한 대의 Depth만 켭니다. `cam1 depth:=true`, `cam2 depth:=true`도 지원합니다. 개별 `camN_depth` 값이 공통 `depth`보다 우선합니다. CLI를 거치지 않는 경우에는 환경 로드 후 `ros2 launch capstone_teleop camera.launch.py use_cam2:=false`처럼 카메라를 선택할 수 있습니다.

| Launch 인자 (`N`은 1 또는 2) | 동작 |
| --- | --- |
| `camN_serial`, `camN_namespace` | 숫자 시리얼 선택 및 ROS Namespace. 기본값은 [장비 설정](setup.md#장비-설정)에 있습니다. |
| `camN_color_profile`, `camN_depth_profile` | 공식 `widthxheightxfps` 프로파일. 기본값 `0,0,0`은 공식 드라이버가 프로파일을 선택합니다. 실제 장비에서 지원하는 조합을 확인 후 지정하세요. |
| `camN_auto_exposure`, `camN_depth_auto_exposure` | RGB와 Depth 자동 노출, 기본 `true`. |
| `show_camera` | 선택된 카메라의 RGB 미리보기, 기본 `true`. `show_camera:=false`로 창을 끕니다. |
| `camN_align_depth` | Depth 좌표를 RGB 영상으로 정렬, 기본 `false`. 같은 카메라의 Depth 필요. |
| `camN_sync` | 같은 카메라의 RGB/Depth 프레임 동기화, 기본 `false`. |
| `camN_rgbd` | 결합 RGBD 토픽, 기본 `false`. 같은 카메라의 Depth, 정렬, 동기화 필요. |

```bash
./scripts/bin/camera cam1_depth:=true cam1_align_depth:=true cam1_sync:=true cam1_rgbd:=true --show-args
```

토픽은 `/<namespace>/camN/color/image_raw`, `color/camera_info`, Depth 사용 시 `depth/image_rect_raw`, `depth/camera_info`입니다. 정렬 시 `aligned_depth_to_color/image_raw`, RGBD 사용 시 `rgbd`가 추가됩니다. 나머지 이름 및 타입은 [하드웨어 인터페이스](overview.md#카메라-인터페이스)를 참조하세요.

Brightness와 Auto White Balance는 공식 노드의 장치별 ROS 파라미터 `rgb_camera.brightness` 및 `rgb_camera.enable_auto_white_balance`로 관리합니다. 장비가 승인된 상태에서 `ros2 param describe /camera/cam1 rgb_camera.brightness`로 범위를 확인한 뒤 `ros2 param set /camera/cam1 rgb_camera.brightness <integer>`, `ros2 param set /camera/cam1 rgb_camera.enable_auto_white_balance true`로 설정할 수 있습니다. 이 항목의 적용 여부는 실물 센서에서 확인해야 합니다.

미리보기는 Depth 활성화 여부와 관계없이 공식 `image_tools/showimage`로 RGB 영상을 표시합니다. 기본 미리보기 노드는 `/camera/cam1_preview`와 `/camera/cam2_preview`입니다. 카메라 Namespace를 변경하면 해당 미리보기 노드와 구독 토픽에도 같은 Namespace가 적용됩니다. 구독 QoS는 RELIABLE이며 카메라 Launch를 종료하면 미리보기도 함께 종료됩니다. `DISPLAY`와 `WAYLAND_DISPLAY`가 모두 없는 SSH·Headless 세션에서는 안내를 출력하고 카메라 스트림만 시작합니다. [공식 showimage 소스](https://github.com/ros2/demos/blob/jazzy/image_tools/src/showimage.cpp)

### 실물 검증 결과

사용자가 두 대 동시 RGB 및 RGB+Depth, 개별 실행과 카메라별 Depth 분리, Alignment 및 RGBD 메시지 수신, 기본 미리보기와 `show_camera:=false`, Headless 실행, 정상 종료 후 수동 잠금 해제 없는 재실행을 확인했습니다. 이전 측정 프로파일은 두 카메라 모두 RGB 640×480@30 FPS, Depth 848×480@30 FPS였습니다.

```bash
./scripts/bin/camera depth:=true \
  cam1_color_profile:=640x480x30 cam2_color_profile:=640x480x30 \
  cam1_depth_profile:=848x480x30 cam2_depth_profile:=848x480x30
```

네 스트림을 RELIABLE QoS로 동시에 10초간 구독한 결과입니다.

| 스트림 | 수신 FPS | 최대 수신 간격 |
| --- | ---: | ---: |
| cam1 RGB | 30.01 | 44.7 ms |
| cam1 Depth | 30.01 | 44.6 ms |
| cam2 RGB | 29.79 | 45.2 ms |
| cam2 Depth | 29.76 | 44.6 ms |

같은 환경의 BEST_EFFORT 구독에서는 수신 FPS가 크게 낮아지고 메시지 손실이 관찰됐습니다. 이 환경의 영상 구독에는 RELIABLE을 권장합니다.

cam2(FW 5.9.2)에서 `global_timestamp_reader` 오류가 한 번 발생했고, 두 카메라의 RGBD 메시지 바깥쪽 Header에서 같은 Frame ID가 관찰됐습니다. 이번 실물 결과는 메시지 수신까지 확인한 것으로, 센서 간 시각 정합성과 Alignment의 공간 정확도는 미검증입니다. [RealSense 4.57.7 RGBD 소스](https://github.com/realsenseai/realsense-ros/blob/4.57.7/realsense2_camera/src/base_realsense_node.cpp)

### cam2 노출 경고

RealSense ROS 4.57.7의 기본 `depth_module.exposure`는 정수 `8500`으로 전달됩니다. 드라이버는 센서가 보고한 옵션 범위의 단계값을 사용해 ROS 파라미터 타입을 결정합니다. cam2(시리얼 `844212071939`, FW 5.9.2)에서는 이 타입이 `double`이라 기본 정수가 거부됐습니다. cam1(시리얼 `317222074298`, FW 5.13.0.55)에서는 같은 경고가 관찰되지 않았습니다. [공식 Launch 기본값](https://github.com/realsenseai/realsense-ros/blob/4.57.7/realsense2_camera/launch/rs_launch.py) · [센서 파라미터 등록](https://github.com/realsenseai/realsense-ros/blob/4.57.7/realsense2_camera/src/sensor_params.cpp)

`devices.yaml`의 시리얼별 예외로 cam2에만 `8500.0`을 전달합니다. 사용자는 변경 후 타입 경고가 사라졌음을 확인했습니다. Depth 자동 노출 인자의 기본값은 `true`이며, 공식 드라이버는 초기화 시 수동 노출 이후 자동 노출 옵션을 적용합니다. 펌웨어를 바꾼 경우 이 시리얼의 파라미터 타입을 다시 확인하세요. [Depth 노출 옵션 등록](https://github.com/realsenseai/librealsense/blob/v2.57.7/src/ds/d400/d400-device.cpp) · [센서 옵션 등록 순서](https://github.com/realsenseai/librealsense/blob/v2.57.7/include/librealsense2/h/rs_option.h)

## 가상환경과 선택 등록

`capv`는 현재 사용자의 대화형 Bash에 등록된 로컬 Alias입니다. 사용자가 이 Alias로 원본 Capstone의 `.venv`가 활성화되는 것을 확인했습니다. Clone과 Bootstrap은 이를 자동 등록하지 않습니다. 새 복제본에서는 그 폴더에서 `source .venv/bin/activate`를 실행하고, 가상환경에서 나오려면 `deactivate`를 실행합니다. 기존 `capv`의 대상은 원본 Capstone입니다.

```bash
bash scripts/install_commands.sh indy=cap_indy camera=cap_camera cam1=cap_cam1 cam2=cap_cam2
source .venv/bin/activate
hash -r
type -a cap_indy cap_camera cap_cam1 cap_cam2
readlink "$(command -v cap_cam1)"
```

인자 없이 등록하면 `indy`, `camera`, `cam1`, `cam2`를 사용합니다. 기존 이름과 충돌하면 다른 이름을 지정하세요. 같은 대상을 향한 링크는 재등록할 수 있습니다. 팀 프로젝트와 이름이 겹치면 `type -a`로 alias·함수·PATH 순서를 확인하고 첫 번째 파일이 이 Clone의 `.venv/bin`인지 확인합니다. 경로가 모호하면 `./scripts/bin/…`을 사용합니다.
