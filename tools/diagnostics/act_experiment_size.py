"""Measure NPZ size in memory only. Never import results into the experiment store."""

import argparse
from io import BytesIO
import json
from pathlib import Path

import numpy as np

from scripts.act.experiment_trace import compact


def compressed_size(arrays):
    buf = BytesIO()
    np.savez_compressed(buf, **arrays)
    buf.seek(0)
    with np.load(buf, allow_pickle=False) as archive:
        for key, values in arrays.items():
            np.testing.assert_array_equal(values, archive[key])
    return buf.getbuffer().nbytes


def measure(path):
    doc = json.loads(path.read_bytes())
    rows = doc["frames"]
    if doc["metadata"].get("inference_mode") != "temporal_ensembling":
        raise ValueError("Use a Temporal debug trace with pre/post raw actions")
    n = sum(r["phase"] == "policy" for r in rows)
    if not n or not any("ensembled_raw_action" in r for r in rows):
        raise ValueError("Expected a populated --trace-policy-inputs trace")
    return n, compressed_size(compact(rows, temporal=True))


def synthetic():
    """Storage stress sample only. Even sparse fields and soft-stop rows are populated."""
    rng = np.random.default_rng(420)
    ticks = np.arange(2106)
    arrays = compact([dict(phase="policy" if i < 2100 else "soft_stop") for i in ticks], temporal=True)
    for key, values in arrays.items():
        if values.dtype.kind != "f":
            continue
        if key == "camera_source_ms":
            values[:] = 100000 + ticks[:, None]*1000/30 + rng.normal(size=values.shape)
        elif key.endswith("_s") and values.ndim == 1:
            values[:] = 100000 + ticks/30 + rng.random(size=values.shape)/1000
        elif key == "camera_received_s":
            values[:] = 100000 + ticks[:, None]/30 + rng.random(size=values.shape)/1000
        else:
            values[:] = rng.normal(size=values.shape)
    arrays["camera_domain_names"] = np.asarray(["hardware_clock"])
    arrays["camera_frame_number"][:] = ticks[:, None]*2
    arrays["camera_domain"][:] = 0
    arrays["gripper_command"][:] = ticks % 2
    arrays["temporal_ensemble_count"][:] = np.minimum(20, ticks+1)
    for key, value in dict(sdk_code=0, sdk_acknowledged=1, chunk_start=1, action_slot=0,
                           observed_op_state=17, send_op_state=17).items():
        arrays[key][:] = value
    yield "temporal", compressed_size(arrays)
    del arrays["ensembled_raw_action"], arrays["temporal_ensemble_count"]
    arrays["action_slot"][:] = ticks % 10
    arrays["chunk_start"][:] = arrays["action_slot"] == 0
    yield "base", compressed_size(arrays)


def report(label, size):
    print(f"{label}  {size:,.0f} B  {size / 2**20:.4f} MiB")
    print("  ".join(f"{count:,} → {count*size/2**30:.3f} GiB" for count in (1000,3000,5000,10000)))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trace", type=Path, nargs="*")
    parser.add_argument("--synthetic", action="store_true", help="Also test fully populated arrays")
    args = parser.parse_args()
    if not args.trace and not args.synthetic:
        parser.error("Specify existing input files or --synthetic")
    sizes = []
    for source in args.trace:
        n, size = measure(source)
        sizes.append(size)
        report(f"{source}  {n} policy rows", size)
    if sizes:
        report("Sample mean", sum(sizes)/len(sizes))
    if args.synthetic:
        for mode, size in synthetic():
            report(f"Synthetic {mode}", size)
