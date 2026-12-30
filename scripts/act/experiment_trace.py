"""Post-stop conversion of control rows into aligned, non-pickled numeric arrays."""

import numpy as np


_TIMES = (
    "observation_requested_host_s", "observation_host_s", "policy_started_host_s",
    "policy_finished_host_s", "sdk_sent_host_s", "sdk_reply_host_s",
    "processing_end_s", "gripper_sent_s",
)
_VECTORS = (
    "observed_tcp_mm_deg", "observed_tcp_velocity_mm_deg_s", "observed_q_deg",
    "observed_qdot_deg_s", "sdk_target_tcp_mm_deg",
)


def _action(rows, key):
    """One transfer per stored action column. No per-tick GPU readbacks."""
    data = np.full((len(rows), 10), np.nan, dtype=np.float32)
    pairs = [(i, row[key]) for i, row in enumerate(rows) if key in row]
    if pairs:
        indices, values = zip(*pairs)
        if hasattr(values[0], "detach"):
            import torch
            values = torch.stack(values).cpu().numpy()
        data[list(indices)] = values
    return data


def compact(rows, *, temporal):
    """Preserve every policy and soft-stop row, including partial final rows."""
    n = len(rows)
    a = {"phase": np.asarray([{"policy": 0, "soft_stop": 1}[r["phase"]] for r in rows], dtype="u1")}
    for key in _TIMES:
        a[key] = np.asarray([r.get(key, np.nan) for r in rows], dtype="<f8")
    for key in _VECTORS:
        a[key] = np.full((n, 6), np.nan, dtype="<f8")
    for key, dtype in (("observed_op_state", "i4"), ("observed_locked_joint", "i4"),
                       ("gripper_command", "i1"), ("sdk_acknowledged", "i1"),
                       ("chunk_start", "i1"), ("action_slot", "i4"), ("send_op_state", "i4")):
        a[key] = np.full(n, -1, dtype=dtype)
    a["sdk_code"] = np.full(n, np.iinfo(np.int64).min, dtype="<i8")
    a["gripper_error"] = np.zeros(n, dtype="u1")
    a["camera_frame_number"] = np.full((n, 2), -1, dtype="<i8")
    a["camera_received_s"] = np.full((n, 2), np.nan, dtype="<f8")
    a["camera_source_ms"] = np.full((n, 2), np.nan, dtype="<f8")
    # Timestamp domain names are stored only once per trace.
    domains = {}
    a["camera_domain"] = np.full((n, 2), -1, dtype="i2")
    for i, r in enumerate(rows):
        for key in _VECTORS:
            if key in r:
                a[key][i] = r[key]
        for key in ("observed_op_state", "observed_locked_joint", "chunk_start",
                    "action_slot", "gripper_command", "gripper_error"):
            if r.get(key) is not None:
                a[key][i] = r[key]
        gate = r.get("send_gate", {}).get("op_state")
        if isinstance(gate, int):
            a["send_op_state"][i] = gate
        if "sdk_sent_host_s" in r:
            a["sdk_acknowledged"][i] = r.get("sdk_acknowledged", -1)
        if r.get("sdk_code") is not None:
            try:
                a["sdk_code"][i] = int(r["sdk_code"])
            except (ValueError, TypeError, OverflowError):
                pass  # The unmodified rejection is retained in controller_error.
        for j, name in enumerate(("cam1", "cam2")):
            cam = r.get("camera", {}).get(name)
            if not cam:
                continue
            a["camera_frame_number"][i, j] = cam.get("frame_number", -1)
            a["camera_received_s"][i, j] = cam.get("received_host_s", np.nan)
            a["camera_source_ms"][i, j] = cam.get("source_ms", np.nan)
            if "source_domain" in cam:
                domain = cam["source_domain"]
                a["camera_domain"][i, j] = domains.setdefault(domain, len(domains))
    a["camera_domain_names"] = np.asarray(list(domains), dtype=str)
    a["latest_raw_action"] = _action(rows, "latest_raw_action")
    if temporal:
        a["ensembled_raw_action"] = _action(rows, "ensembled_raw_action")
        a["temporal_ensemble_count"] = np.asarray([r.get("temporal_ensemble_count", -1) for r in rows],
                                                   dtype="i4")
    return a
