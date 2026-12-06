#!/usr/bin/env bash
set -euo pipefail

source "$(dirname "${BASH_SOURCE[0]}")/act/workspace.sh"
cd "$ACT_ROOT"
act_check_commit

build="3.10.18-20250808"
deploy_dir="$ACT_ROOT/.act_deploy"
runtime="$deploy_dir/python-$build"
deploy_python="$runtime/bin/python3.10"
active="$ACT_ROOT/.venv_deploy"
export UV_PROJECT_ENVIRONMENT="$deploy_dir/venv-$build"

mkdir -p "$deploy_dir"
ACT_COPY_DEST="$(mktemp -d "$TMPDIR/deploy-build.XXXXXXXX")"
trap 'rm -rf -- "$ACT_COPY_DEST"' EXIT
if [[ ! -x "$deploy_python" ]]; then
    # PBS #676 is included in this release and fixes Linux Tk/XCB startup.
    archive="$ACT_COPY_DEST/python.tar.gz"
    curl -fsSL --retry 2 \
        'https://github.com/astral-sh/python-build-standalone/releases/download/20250808/cpython-3.10.18%2B20250808-x86_64-unknown-linux-gnu-install_only.tar.gz' \
        -o "$archive"
    printf '%s  %s\n' '0b310a73bb9e7a495dbcad5f685e508ca2e7b36ee8f29301a52285730c425789' "$archive" | sha256sum -c -
    mkdir "$ACT_COPY_DEST/python"
    tar -xzf "$archive" --strip-components=1 -C "$ACT_COPY_DEST/python"
    mv -T -- "$ACT_COPY_DEST/python" "$runtime"
fi

uv --system-certs sync --project "$ACT_ROOT/scripts/act/deploy" --python "$deploy_python" \
    --no-python-downloads --link-mode=clone --locked

act_copy_official train/nrmk_il
uv --system-certs pip install --python "$UV_PROJECT_ENVIRONMENT/bin/python" \
    --no-deps --no-build-isolation "$ACT_COPY_DEST/train/nrmk_il"
uv pip check --python "$UV_PROJECT_ENVIRONMENT/bin/python"

if ! [[ "$active" -ef "$UV_PROJECT_ENVIRONMENT" ]]; then
    ln -s -- ".act_deploy/venv-$build" "$ACT_COPY_DEST/deploy-link"
    backup=""
    if [[ -e "$active" || -L "$active" ]]; then
        backup="$(mktemp -d "$deploy_dir/venv-backup.XXXXXXXX")/venv"
        mv -T -- "$active" "$backup"
    fi
    if ! mv -T -- "$ACT_COPY_DEST/deploy-link" "$active"; then
        if [[ -n "$backup" ]]; then
            mv -T -- "$backup" "$active"
        fi
        exit 1
    fi
    if [[ -n "$backup" ]]; then
        printf 'Previous deployment environment preserved at %s\n' "$backup"
    fi
fi
