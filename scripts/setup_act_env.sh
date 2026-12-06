#!/usr/bin/env bash
set -euo pipefail

source "$(dirname "${BASH_SOURCE[0]}")/act/workspace.sh"
cd "$ACT_ROOT"
act_check_commit

uv --system-certs python install --no-bin 3.10.16
uv --system-certs sync --project "$ACT_ROOT/scripts/act" --python 3.10.16 \
    --managed-python --no-python-downloads --locked

# Setuptools builds in the source directory. Build from the pinned commit in tmp/.
ACT_COPY_DEST="$(mktemp -d "$TMPDIR/il-build.XXXXXXXX")"
trap 'rm -rf -- "$ACT_COPY_DEST"' EXIT
act_copy_official train/nrmk_il
uv --system-certs pip install --python "$ACT_VENV/bin/python" \
    --no-deps --no-build-isolation "$ACT_COPY_DEST/train/nrmk_il"
uv pip check --python "$ACT_VENV/bin/python"
"$ACT_VENV/bin/python" - <<'PY'
import sys

import nrmk_il
from torchvision.models import ResNet18_Weights

print(sys.executable, sys.version)
print(nrmk_il.__file__)
ResNet18_Weights.IMAGENET1K_V1.get_state_dict(progress=True, check_hash=True)
PY
