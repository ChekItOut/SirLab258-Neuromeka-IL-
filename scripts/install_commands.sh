#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
VENV_BIN="$ROOT/.venv/bin"

usage() {
    echo "Usage: scripts/install_commands.sh [indy=<name> camera=<name> cam1=<name> cam2=<name>]"
}

if [[ "${1:-}" == --help || "${1:-}" == -h ]]; then
    usage
    exit 0
fi

if [[ ! -x "$VENV_BIN/python" ]]; then
    echo "Capstone .venv가 필요합니다. 먼저 scripts/bootstrap.sh를 실행하세요." >&2
    exit 1
fi

commands=(indy camera cam1 cam2)
declare -A names=([indy]=indy [camera]=camera [cam1]=cam1 [cam2]=cam2)
for assignment in "$@"; do
    if [[ ! "$assignment" =~ ^(indy|camera|cam1|cam2)=([[:alnum:]_][[:alnum:]_.-]*)$ ]]; then
        echo "잘못된 명령어 이름 지정: $assignment" >&2
        usage >&2
        exit 2
    fi
    names["${BASH_REMATCH[1]}"]="${BASH_REMATCH[2]}"
done

declare -A used=()
for command in "${commands[@]}"; do
    name="${names[$command]}"
    if [[ -v "used[$name]" ]]; then
        echo "중복 명령어 이름: $name" >&2
        exit 1
    fi
    used["$name"]=1

    source_path="$ROOT/scripts/bin/$command"
    destination="$VENV_BIN/$name"
    if [[ ! -x "$source_path" ]]; then
        echo "실행할 수 없는 파일: $source_path" >&2
        exit 1
    fi

    # Resolve the immediate link target without following cam1/cam2 to camera.
    if [[ -L "$destination" ]]; then
        target="$(readlink "$destination")"
        if [[ "$target" != /* ]]; then
            target="$VENV_BIN/$target"
        fi
        if [[ "$(realpath -ms -- "$target")" == "$source_path" ]]; then
            continue
        fi
    fi
    if [[ -e "$destination" || -L "$destination" ]]; then
        echo "기존 명령어와 충돌: $destination" >&2
        exit 1
    fi
done

for command in "${commands[@]}"; do
    name="${names[$command]}"
    destination="$VENV_BIN/$name"
    if [[ ! -L "$destination" ]]; then
        ln -sT "../../scripts/bin/$command" "$destination"
    fi
    echo "$name -> scripts/bin/$command"
done

printf 'source %q\nhash -r\ntype -a' "$ROOT/.venv/bin/activate"
printf ' %q' "${names[indy]}" "${names[camera]}" "${names[cam1]}" "${names[cam2]}"
printf '\n'
