# 설치 및 재구축

아래 절차는 기존 Capstone Base용 `.venv`와 ROS Workspace를 구성합니다. 공식 ACT의 학습·평가는 `.venv_act`, 수집·로컬 정책 배포는 `.venv_deploy`를 사용합니다. 두 환경의 별도 설치 및 검증은 [ACT 문서](act.md#step-08-배포-환경)를 참조하세요.

Ubuntu 24.04의 시스템 Python 3.12와 ROS 2 Jazzy가 필요합니다. ROS apt 저장소가 준비된 PC에서 운영자가 시스템 의존성을 설치합니다. [ROS 2 Jazzy 설치](https://docs.ros.org/en/jazzy/Installation/Ubuntu-Install-Debs.html)

```bash
sudo apt install git build-essential cmake util-linux python3.12-venv python3-dev \
  libjpeg-dev zlib1g-dev \
  python3-tk python3-setuptools python3-catkin-pkg-modules python3-empy \
  python3-lark python3-yaml python3-colcon-common-extensions \
  ros-jazzy-ros-base ros-jazzy-ament-cmake-python ros-jazzy-rosidl-default-generators \
  ros-jazzy-control-msgs ros-jazzy-joint-trajectory-controller \
  ros-jazzy-joy ros-jazzy-robot-state-publisher ros-jazzy-joint-state-publisher \
  ros-jazzy-joint-state-publisher-gui ros-jazzy-xacro ros-jazzy-urdf ros-jazzy-rviz2 \
  ros-jazzy-realsense2-camera ros-jazzy-image-tools
```

`ros-jazzy-image-tools`는 기본 RGB 미리보기에 사용하는 공식 `showimage`를 제공합니다. 카메라 Launch는 이 PC의 공식 RealSense ROS 4.57.7 인터페이스를 기준으로 구성했습니다. 다른 버전에서는 공식 Launch의 프로파일 및 RGBD 인자 호환성을 확인하세요. [RealSense ROS 4.57.7](https://github.com/realsenseai/realsense-ros/tree/4.57.7)

```bash
git clone --no-local --branch base-v1.0.0 --recurse-submodules /path/to/capstone capstone-experiment
cd capstone-experiment
# 이 복제본에서 실험을 개발할 경우
git switch -c exp/my_experiment
bash scripts/bootstrap.sh
./scripts/bin/indy --help
source scripts/setup_env.sh
ros2 pkg prefix capstone_teleop
```

Bootstrap은 필수 시스템 패키지와 고정 Submodule을 확인하고, 필요할 때 프로젝트 내부 `.venv`를 구성합니다. `requirements.txt`의 Neuromeka SDK 3.4.2.2와 NumPy 1.26.4를 설치합니다. QP는 NumPy를 사용합니다. Mark7은 Python 표준 라이브러리의 `termios`, `os`, `fcntl`을 사용합니다. GUI는 시스템 Tkinter를 사용하며 실제 창에는 그래픽 세션이 필요합니다. `--dev`는 `requirements-dev.txt`의 pytest를 추가합니다. 패키지 설치 시 PyPI 또는 준비된 wheel 저장소가 필요합니다. SDK가 요구하는 Pillow 9.5.0을 Python 3.12에서 소스로 빌드할 수 있도록 위 목록에 Python·JPEG·zlib 개발 헤더를 포함했습니다.

공식 Indy 소스는 [Neuromeka indy-ros2](https://github.com/neuromeka-robotics/indy-ros2/tree/ca0353f077620c877c1edff2e26c8cd976773f27)의 `jazzy-indyDCP3` 계열 고정 Commit `ca0353f077620c877c1edff2e26c8cd976773f27`입니다. Bootstrap은 기존 Submodule이 다른 Commit이면 중단합니다. 이 Capstone은 `capstone_teleop`, `capstone_mark7`, `indy_driver`, `indy_interfaces`, `indy_description`을 일반 설치 방식으로 빌드합니다. 빌드는 시스템 Python, colcon과 ROSIDL용 시스템 EmPy를 사용합니다. 이 구성의 기본 빌드는 일반 설치이며 `--symlink-install`은 사용하지 않습니다.

`scripts/setup_env.sh`는 공식 Jazzy underlay, 프로젝트 `.venv`, 이 워크스페이스의 overlay를 현재 셸에 로드합니다. 프로젝트 Python 패키지 경로를 `PYTHONPATH`에 추가해 시스템 Python shebang을 가진 ROS 실행 파일도 SDK와 NumPy를 찾습니다. CLI 스크립트가 이 설정을 자동으로 로드합니다. 다른 워크스페이스를 소싱하지 않은 셸에서 시작하세요. Bootstrap과 Clone은 명령어와 사용자 Alias를 자동 등록하지 않습니다. [가상환경과 선택 등록](cli.md#가상환경과-선택-등록)

## 장비 설정

| 설정 | 파일 및 적용 |
| --- | --- |
| Indy7 IP, D435 시리얼, 카메라 기본 Namespace | `ros2_ws/src/capstone_teleop/config/devices.yaml`. Indy IP 기본값은 `192.168.1.114`. 카메라별 값과 인자는 [CLI 문서](cli.md#카메라)에 있습니다. |
| Mark7 시리얼 포트, 속도, 전류, 프리셋 | `ros2_ws/src/capstone_mark7/config/mark7.yaml`. 기본 장치는 `/dev/ttyACM0`. 운영 시 장치 권한을 확인하고 고정된 `/dev/serial/by-id/…` 경로를 `mark7_device:=…`로 전달할 수 있습니다. |
| Xbox, QP, 제어 주기와 Home | `ros2_ws/src/capstone_teleop/config/indy7.yaml`. [조작과 설정](teleop.md) 참조. |

소스 YAML 변경 후 Bootstrap으로 다시 설치합니다. 단일 실행에만 적용할 값은 Launch 인자로 지정합니다.

## 경로 이동 및 빌드 복구

다른 폴더나 PC에는 Git 소스와 Submodule로 새 환경을 구성하세요. `.venv`에는 활성화 경로와 실행 파일에 기존 위치가 들어갈 수 있고, ROS `build`, `install`, `log`에는 기존 소스 위치, CMake 캐시, 설치 링크와 기록이 포함됩니다. 파일이 이미 있는 경로라면 사용자 백업은 보존하고 새 Clone에 재구축하세요.

이전 재구축 검증에서는 같은 PC의 새 폴더에 소스를 복제해 새 `.venv`를 만들었습니다. 공식 Submodule은 로컬 Git 객체에서 고정 Commit을 체크아웃했고, Python 의존성은 PyPI에서 확보했습니다. 다른 PC 및 GitHub 원격 Clone은 [미검증 범위](../index.md#검증-기록)에 포함됩니다.

`setup.py develop --uninstall` 오류나 끊어진 링크가 나타나면 실패한 패키지의 `ros2_ws/log/latest_build/<패키지>/stderr.log`, 설치 링크, CMake 캐시를 확인합니다. 이전 symlink-install 산출물이 원인이면 해당 패키지의 `build/<패키지>`와 `install/<패키지>`만 `tmp/`의 새 백업 폴더로 이동한 뒤 Bootstrap을 재실행합니다. 설치 전체가 `--merge-install`로 생성되었다면 새 Clone에서 격리 빌드를 사용하세요. 패키지 탐색 오류가 나면 새 셸에서 환경을 다시 로드하고 `ros2 pkg prefix capstone_teleop`으로 현재 경로를 확인합니다.
