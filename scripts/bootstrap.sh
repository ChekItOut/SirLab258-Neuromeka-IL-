#!/usr/bin/env bash
set -eo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
ROS_SETUP=/opt/ros/jazzy/setup.bash
VENV="$ROOT/.venv"
WS="$ROOT/ros2_ws"

usage() {
    echo "Usage: bash scripts/bootstrap.sh [--dev]"
}

with_dev=false
case "${1:-}" in
    '') ;;
    --dev) with_dev=true ;;
    -h|--help) usage; exit 0 ;;
    *) usage >&2; exit 2 ;;
esac
if (( $# > 1 )); then
    usage >&2
    exit 2
fi

prerequisite_error() {
    echo "필수 환경 누락: $1" >&2
    echo "docs/project/setup.md의 Ubuntu/ROS 2 Jazzy 설치 명령을 확인하세요." >&2
    exit 1
}

[[ -f "$ROS_SETUP" ]] || prerequisite_error "$ROS_SETUP"
[[ -x /usr/bin/colcon ]] || prerequisite_error python3-colcon-common-extensions
for cmd in git cmake c++ flock; do
    command -v "$cmd" >/dev/null || prerequisite_error "$cmd"
done
# Keep the ROS build on the Ubuntu Python toolchain even when a venv was active.
unset VIRTUAL_ENV PYTHONHOME PYTHONPATH
export PATH="/usr/bin:/bin:$PATH"
export PYTHONNOUSERSITE=1 PIP_DISABLE_PIP_VERSION_CHECK=1
source "$ROS_SETUP"

if ! /usr/bin/python3 - <<'PY'
import sys
from importlib.util import find_spec

from ament_index_python.packages import get_package_prefix, PackageNotFoundError

if sys.version_info[:2] != (3, 12):
    sys.exit('Ubuntu Python 3.12 is required')
modules = ('ensurepip', 'tkinter', 'setuptools', 'catkin_pkg', 'em', 'lark', 'yaml')
packages = (
    'ament_cmake_python', 'rosidl_default_generators', 'rosidl_default_runtime',
    'ros2launch', 'launch_ros', 'rclpy', 'action_msgs', 'control_msgs',
    'trajectory_msgs', 'sensor_msgs', 'std_msgs', 'std_srvs', 'joy',
    'robot_state_publisher', 'joint_state_publisher', 'joint_state_publisher_gui',
    'xacro', 'urdf', 'rviz2', 'joint_trajectory_controller', 'realsense2_camera',
    'image_tools',
)
missing = [name for name in modules if find_spec(name) is None]
for package in packages:
    try:
        get_package_prefix(package)
    except PackageNotFoundError:
        missing.append(package)
if missing:
    sys.exit('Missing modules or ROS packages: ' + ', '.join(missing))
PY
then
    prerequisite_error 'Python/ROS 의존성'
fi
echo "[1/5] Ubuntu Python 및 ROS 의존성 확인"

cd "$ROOT"
# Reuse the exact initialized checkout. Never switch an existing vendor tree.
vendor=ros2_ws/src/external/indy-ros2
read -r state _ < <(git submodule status -- "$vendor")
case "$state" in
    -*) git submodule update --init --recursive -- "$vendor" ;;
    +*|U*) echo "공식 submodule의 Commit을 Git에 기록된 값과 일치시켜야 합니다." >&2; exit 1 ;;
esac
echo "[2/5] 공식 Indy submodule 확인"

if [[ ! -x "$VENV/bin/python" ]] ||
    ! grep -q '^include-system-site-packages = true$' "$VENV/pyvenv.cfg"; then
    /usr/bin/python3 -m venv --system-site-packages "$VENV"
fi
mkdir -p "$ROOT/tmp"
export TMPDIR="$ROOT/tmp"
"$VENV/bin/python" -m pip --no-cache-dir install -r "$ROOT/requirements.txt"
if [[ "$with_dev" == true ]]; then
    "$VENV/bin/python" -m pip --no-cache-dir install -r "$ROOT/requirements-dev.txt"
fi
"$VENV/bin/python" -c 'import tkinter, numpy, rclpy; from neuromeka import IndyDCP3, EtherCAT'
echo "[3/5] 프로젝트 Python 환경 구성"

cd "$WS"
/usr/bin/colcon build --packages-up-to capstone_teleop --cmake-args \
    -DBUILD_TESTING=OFF -DPython3_EXECUTABLE=/usr/bin/python3
echo "[4/5] ROS Workspace 빌드"

echo "[5/5] 선택 명령어 등록은 별도 실행"
printf '직접 사용  %q --help\n' "$ROOT/scripts/bin/indy"
printf '환경 설정  source %q\n' "$ROOT/scripts/setup_env.sh"
printf '선택 등록  bash %q\n' "$ROOT/scripts/install_commands.sh"
printf '문서       %s/docs/index.md\n' "$ROOT"
