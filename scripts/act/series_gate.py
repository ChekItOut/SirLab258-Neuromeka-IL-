"""Offline authorization of one immutable ACT deployment bundle per series run."""

from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path
import re

from .experiment_store import atomic


_GATE = "series-gate.json"
_MARKER = ".series-managed"
_FILES = ("policy_last.ckpt", "config.yaml", "dataset_stats.pkl")


def _fingerprint(bundle):
    result = {}
    for name in _FILES:
        path = bundle / name
        if path.is_symlink() or not path.is_file() or path.stat().st_size == 0:
            raise ValueError(f"Missing or indirect ACT deployment file {path}")
        digest = sha256()
        with path.open("rb") as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(block)
        result[name] = digest.hexdigest()
    return result


def set_gate(run, status, *, selected=None, reason=None):
    """Publish the offline decision before creating the alias. Errors can revoke a pass."""
    run = Path(run).resolve(strict=True)
    if status not in ("pending", "failed", "passed") or (selected is not None) != (status == "passed"):
        raise ValueError("Only a passed series gate may name a selected checkpoint")
    marker, gate = run / _MARKER, run / _GATE
    record = dict(schema=1, status=status, reason=reason,
                  recorded_at=datetime.now().astimezone().isoformat())
    if selected is not None:
        if not marker.is_file() or json.loads(gate.read_text()).get("status") != "pending":
            raise ValueError("Only a pending run can be approved for deployment")
        bundle = Path(selected).resolve(strict=True)
        if bundle.parent != run / "checkpoints" or not re.fullmatch(r"epoch-[1-9]\d*", bundle.name):
            raise ValueError("Selected checkpoint must belong to this series run")
        record.update(selected=str(bundle), sha256=_fingerprint(bundle))
    elif not marker.exists():
        # A missing or interrupted gate write must never make the run look like an old model.
        with atomic(marker) as stream:
            stream.write(b"series-gate-v1\n")
    with atomic(gate) as stream:
        stream.write((json.dumps(record, indent=2, ensure_ascii=False, allow_nan=False) + "\n").encode())
    return record


def _managed_run(bundle):
    for parent in (bundle, *bundle.parents):
        if (parent / _MARKER).exists() or (parent / _GATE).exists():
            return parent
    # The trainer marks the YAML as well, so copying an epoch directory
    # away from its run cannot turn an unapproved bundle into a legacy one.
    config = bundle / "config.yaml"
    if config.is_file() and b"series_managed" in config.read_bytes():
        raise ValueError("ACT deployment blocked. Use the selected checkpoint in its original series run.")
    if bundle.parent.name == "checkpoints":
        metadata = bundle.parent.parent / "run.json"
        if metadata.is_file() and b'"series_managed"' in metadata.read_bytes():
            raise ValueError("ACT deployment blocked. Missing series gate.")
    return None


def check_series_gate(checkpoint, *, preflight=False):
    """Reject blocked paths before prompting and verify all bytes before loading a model."""
    bundle = Path(checkpoint).resolve(strict=True)
    run = _managed_run(bundle)
    if run is None:
        # Existing non-series policies keep their usual inference path.
        weights = bundle / _FILES[0]
        if weights.is_symlink() and _managed_run(weights.resolve(strict=True).parent) is not None:
            raise ValueError("ACT deployment blocked. Use the approved series directory.")
        return bundle
    gate = run / _GATE
    if gate.is_symlink() or not gate.is_file() or not (run / _MARKER).is_file():
        raise ValueError(f"ACT deployment blocked. Incomplete series gate in {run}")
    decision = json.loads(gate.read_text())
    if decision.get("schema") != 1 or decision.get("status") != "passed":
        reason = decision.get("reason") or decision.get("status") or "unverified"
        raise ValueError(f"ACT deployment blocked by offline validation ({reason})")
    if str(bundle) != decision.get("selected") or bundle.parent != run / "checkpoints":
        raise ValueError("ACT deployment blocked. Only the selected epoch is approved.")
    if not preflight and _fingerprint(bundle) != decision.get("sha256"):
        raise ValueError("ACT deployment blocked. Weights, configuration or statistics changed.")
    return bundle
