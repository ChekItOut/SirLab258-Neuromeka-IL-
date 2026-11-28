#!/usr/bin/env bash
# Source this file from Bash for direct ros2 commands.
_capstone_setup_env() {
    local root ros_setup venv overlay purelib
    root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)" || return
    ros_setup=/opt/ros/jazzy/setup.bash
    venv="$root/.venv"
    overlay="$root/ros2_ws/install/local_setup.bash"

    if [[ ! -f "$ros_setup" || ! -f "$venv/bin/activate" || ! -f "$overlay" ]]; then
        echo "Capstone 환경이 없습니다. docs/project/setup.md를 확인하고 scripts/bootstrap.sh를 실행하세요." >&2
        return 1
    fi

    source "$ros_setup" && source "$venv/bin/activate" || return
    if [[ "$VIRTUAL_ENV" != "$venv" ]]; then
        echo "현재 경로에 맞는 Capstone .venv를 다시 구성하세요." >&2
        return 1
    fi
    source "$overlay" || return

    purelib="$("$venv/bin/python" -c 'import sysconfig; print(sysconfig.get_path("purelib"))')" ||
        return
    if [[ "$purelib" != "$venv/"* || ! -d "$purelib" ]]; then
        echo "현재 경로에 맞는 Capstone .venv를 다시 구성하세요." >&2
        return 1
    fi
    # System-shebang ROS entry points also need the project SDK and NumPy.
    export PYTHONNOUSERSITE=1
    case ":${PYTHONPATH:-}:" in
        *":$purelib:"*) ;;
        *) export PYTHONPATH="$purelib${PYTHONPATH:+:$PYTHONPATH}" ;;
    esac
}

# ROS setup may read unset optional environment variables.
case "$-" in
    *u*) _capstone_restore_nounset=true; set +u ;;
    *) _capstone_restore_nounset=false ;;
esac
if _capstone_setup_env; then
    _capstone_status=0
else
    _capstone_status=$?
fi
unset -f _capstone_setup_env
if [[ "$_capstone_restore_nounset" == true ]]; then
    set -u
fi
unset _capstone_restore_nounset
if [[ "$_capstone_status" != 0 ]]; then
    unset _capstone_status
    return 1
fi
unset _capstone_status
