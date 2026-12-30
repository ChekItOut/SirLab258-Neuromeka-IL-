"""Audit IL-version1 numeric conversion, phase distributions, and saved field traces."""
import argparse
from collections import defaultdict
from hashlib import sha256
import csv
import json
from pathlib import Path

import cv2
import h5py
from helper.math_utils import MathFunc
import matplotlib.pyplot as plt
import numpy as np

from tools.diagnostics.act_multiplacement_eval import ALL_DATA, DATA, PROCESSED, RUNS_DIR, RUNS, reversals


ROOT = Path("tmp/act")
SOURCE = ROOT / "datasets/d8972519492c"
CAMERAS = ("cam1", "cam2")


def range_stats(x):
    return np.quantile(x, [0, 0.5, 1], axis=0).tolist()


def rotations(euler):
    return np.array([MathFunc.euler_to_rotMat(*np.deg2rad(rpy)) for rpy in euler])


def so3_error(first, second):
    trace = np.sum(first.astype("float64") * second, axis=(-2, -1))
    return np.rad2deg(np.arccos(np.clip((trace - 1) / 2, -1, 1)))


def read(path):
    return json.loads(path.read_bytes())


def collect_numeric():
    placement = read(ALL_DATA.parents[2] / "placement_audit.json")
    groups = defaultdict(list)
    digests = defaultdict(list)
    approaches = defaultdict(list)
    source_eps = {row["episode"]: row for row in read(SOURCE / "manifest.json")["episodes"]}
    split_checks = {}
    folders = [RUNS_DIR / run for run, name in RUNS.values()] + [ALL_DATA.parents[2]]
    for run in folders:
        config = read(run / "run.json")
        with (run / "splits.tsv").open() as stream:
            rows = list(csv.DictReader(stream, delimiter="\t"))
        src, staged, frames = (np.array([int(row[key]) for row in rows])
                               for key in ("source_episode", "staged_episode", "frames"))
        assert src.tolist() == config["episodes"]["train"] and src.tolist() == staged.tolist()
        assert int(frames.sum()) == config["frames"]
        assert sha256((run / "source_manifest.json").read_bytes()).hexdigest() == config["source_manifest_sha256"]
        assert {p.stem for p in (run / PROCESSED).glob("*.h5")} == set(map(str, staged))
        split_checks[config["model_id"]] = {"episodes": len(rows), "frames": int(frames.sum()),
                                           "drop_last": int(frames.sum()) % config["batch_size"],
                                           "padded_chunks": 19 * len(rows),
                                           "padding_slots": 190 * len(rows)}
    conversion_max = defaultdict(float)
    for row in placement:
        ep, group = row["episode"], row["group"]
        entry = source_eps[ep]
        assert entry["start_pose"] == "home"
        with h5py.File(SOURCE / entry["hdf5"], "r") as src:
            length = entry["frames"]
            measured, target = src["p_0"][:], src["tele_abs_control_0"][:]
            qpos, qvel = src["q_0"][:], src["qdot_0"][:]
            grip = src["gripper_command_0"][:, 0]
            assert grip[0] == 1 and grip[-1] == 1
            close, release = np.flatnonzero(np.diff(grip)) + 1
            digests[sha256(target.tobytes() + qpos.tobytes() + grip.tobytes()).hexdigest()].append(ep)
            ref = {"action.end_pos": target[:, :3] / 1000, "action.end_ori": rotations(target[:, 3:])[:, None],
                   "observation.end_position": measured[:, :3] / 1000,
                   "observation.qpos": np.deg2rad(qpos), "observation.qvel": np.deg2rad(qvel),
                   "action.gripper_command": grip[:, None],
                   "observation.prev_gripper_command": np.r_[1, grip[:-1]][:, None]}
            files = [ALL_DATA / f"{ep}.h5"]
            if ep < 60:
                files.append(DATA / f"{ep}.h5")
            if ep < 30:
                files.append(RUNS_DIR / RUNS["left30"][0] / PROCESSED / f"{ep}.h5")
            frames = {tick: {cam: cv2.resize(src["images.rgb."+cam][tick], (224, 224))
                             for cam in CAMERAS} for tick in (0, length//2, length-1)}
            for path in files:
                with h5py.File(path, "r") as processed:
                    assert all(np.isfinite(processed[k][:]).all() for k in ref)
                    assert all(v.shape[0] == length for v in processed.values())
                    for key, ref_values in ref.items():
                        stored = processed[key][:]
                        np.testing.assert_allclose(stored, ref_values, rtol=2e-5, atol=2e-6)
                        conversion_max[key] = max(conversion_max[key], float(np.max(np.abs(stored-ref_values))))
                    for tick, cam_frames in frames.items():
                        for cam, frame in cam_frames.items():
                            np.testing.assert_array_equal(processed["observation.images.rgb."+cam][tick], frame)
        timing = read(SOURCE / entry["timing"])["frames"]
        assert len(timing) == length
        time = np.array([v["frame_host_s"] for v in timing])
        time -= time[0]
        obs = np.array([v["robot_observed_host_s"] for v in timing])
        received = np.array([[v["camera"][c]["received_host_s"] for c in CAMERAS] for v in timing])
        source_time = np.array([[v["camera"][c]["source_ms"] for c in CAMERAS] for v in timing])
        acked = np.array([v["arm_accepted_host_s"] is not None for v in timing])
        # Compare at fixed task position as well as equal time from recording start.
        xyz = target[:, :3]
        x_indices = {x: int(np.flatnonzero(xyz[:close, 0] > x)[0]) for x in (350, 400, 500, 650, 800)}
        pose_delta = np.linalg.norm(xyz - xyz[0], axis=1)
        groups[group].append({
            "frames": length, "home_xyz_mm": measured[0, :3], "home_q_deg": qpos[0],
            "marker_u": row["marker_uv"][0], "initial_target_minus_observed_mm": xyz[0]-measured[0, :3],
            "delta_t_p95_ms": np.quantile(np.diff(time), .95)*1000, "max_gap_ms": np.max(np.diff(time))*1000,
            "held_percent": (1-acked.mean())*100, "first_5mm_s": time[np.flatnonzero(pose_delta>5)[0]],
            "camera_source_skew_p95_ms": np.quantile(np.abs(np.diff(source_time, axis=1)), .95),
            "camera_skew_p95_ms": np.quantile(np.abs(np.diff(received, axis=1)), .95)*1000,
            "camera_to_observation_p95_ms": np.quantile(np.abs(received - obs[:, None]), .95, axis=0)*1000,
            "recorded_xyz_gap_mm": np.median(np.linalg.norm(xyz - measured[:, :3], axis=1)),
            "first_20_delta_xyz_mm": xyz[19]-xyz[0], "first_30_delta_xyz_mm": xyz[29]-xyz[0],
            "close_xyz_mm": measured[close, :3], "close_s": time[close], "open_s": time[release],
            **{f"xyz_at_x{x}": xyz[t] for x, t in x_indices.items()},
        })
        if group in ("left", "center"):
            ticks = np.arange(0, min(240, close-19), 3)
            approaches[group].append((qpos[ticks], qvel[ticks], xyz[ticks, 0], xyz[ticks+19], xyz[ticks]))
    grouped = {g: {"episodes": len(rows), "frames_total": sum(row["frames"] for row in rows),
                   **{k: range_stats([row[k] for row in rows]) for k in rows[0]}} for g, rows in groups.items()}
    return {"splits": split_checks, "conversion_max_abs": dict(conversion_max),
            "duplicate_numeric_episodes": [v for v in digests.values() if len(v)>1],
            "groups": grouped, "state_neighbors_left_to_center": nearest(approaches)}


def nearest(approaches):
    # Euclidean neighbor in q/qdot with a practical relative scale, followed by per-axis calipers.
    left, center = [[np.concatenate([row[i] for row in approaches[g]]) for i in range(5)]
                    for g in ("left", "center")]
    result = {}
    for phase, (lo, hi) in {"near_home": (280, 320), "early": (320, 400),
                            "branch": (400, 500), "after_branch": (500, 700)}.items():
        query = np.flatnonzero((left[2] >= lo) & (left[2] < hi))
        position_delta = left[0][query, None] - center[0]
        velocity_delta = left[1][query, None] - center[1]
        distance = np.sum(position_delta**2 + (velocity_delta/5)**2, axis=2)
        neighbors = distance.argmin(axis=1)
        i = np.arange(len(query))
        mask = (np.max(abs(position_delta[i, neighbors]), axis=1)<=1) & (np.max(abs(velocity_delta[i, neighbors]), axis=1)<=5)
        query, neighbors = query[mask], neighbors[mask]
        result[phase] = {"candidates": int(len(mask)), "caliper_matches": len(query)}
        if len(query):
            result[phase].update(today_y_delta_mm=range_stats(left[4][query, 1]-center[4][neighbors, 1]),
                                 horizon_y_delta_mm=range_stats(left[3][query, 1]-center[3][neighbors, 1]))
    return result


def field(output):
    traces = {}
    fig, axes = plt.subplots(2, 2, figsize=(12, 7), sharex="col", layout="constrained")
    selected = {"Y1bHshTG": ("single / labeled success", 0), "3U2L5Luj": ("merged / stays near Home", 1),
                "74TveUny": ("merged / delayed", 1), "FlyC0GRt": ("merged / advances", 1)}
    for path in sorted(ROOT.glob("field-infer-left-*/action-tcp.json")):
        if not path.parent.name.startswith(("field-infer-left-30", "field-infer-left-60", "field-infer-left-center")):
            continue
        row = read(path)
        rows = [frame for frame in row["frames"] if frame.get("phase") == "policy"
                and "sdk_target_tcp_mm_deg" in frame]
        name = path.parent.name
        labels = row["metadata"].get("field_trial")
        traces[name] = record = {"policy_commands": len(rows), "field_trial": labels}
        if not rows:
            continue
        measured = np.array([r["observed_tcp_mm_deg"] for r in rows])
        target = np.array([r["sdk_target_tcp_mm_deg"] for r in rows])
        sent = np.array([r["sdk_sent_host_s"] for r in rows])
        observed = np.array([r["observation_host_s"] for r in rows])
        at = sent - sent[0]
        precompute = np.array([r["policy_finished_host_s"]-r["policy_started_host_s"] for r in rows])
        ack_ms = np.array([r["sdk_reply_host_s"]-r["sdk_sent_host_s"] for r in rows])*1000
        step_rot = so3_error(rotations(target[1:, 3:]), rotations(target[:-1, 3:]))
        first_rot = so3_error(rotations(target[:1, 3:]), rotations(measured[:1, 3:]))[0]
        big_euler = np.max(np.abs(np.diff(target[:, 3:], axis=0)), axis=1) > 90
        record.update({
            "first_xyz_delta_mm": (target[0, :3]-measured[0, :3]).tolist(),
            "first_euler_delta_deg": (target[0, 3:]-measured[0, 3:]).tolist(),
            "first_rotation_deg": float(first_rot), "first_forward_ms": float(precompute[0]*1000),
            "policy_ms_median_p95": np.quantile(precompute[1:]*1000, [0.5, .95]).tolist(),
            "actual_rate_hz": float((len(at)-1)/at[-1]), "ack_count": sum(r.get("sdk_acknowledged") is True for r in rows),
            "ack_ms_median_p95": np.quantile(ack_ms, [.5, .95]).tolist(),
            "obs_to_send_ms_median_p95": np.quantile((sent[1:]-observed[1:])*1000, [.5, .95]).tolist(),
            "joint_rows": sum("observed_q_deg" in r for r in rows),
            "raw_slot0_rows": sum("latest_raw_action" in r for r in rows),
            "target_euler_jumps_gt_90": int(big_euler.sum()),
            "target_euler_jumps_gt_90_with_so3_lt_3": int((big_euler & (step_rot<3)).sum()),
            "x_max": float(measured[:, 0].max()), "segments": {},
            "x_crossing_s": {x: float(at[np.flatnonzero(measured[:, 0]>x)[0]])
                             if np.any(measured[:, 0]>x) else None for x in (300, 400, 650, 800)},
        })
        for low, high in ((0, 2), (2, 5), (5, 10), (10, 15)):
            mask = (at >= low) & (at < high)
            if mask.sum() < 2:
                continue
            # Nonoverlapping 5-tick steps suppress stationary quantization.
            p, q = measured[mask], target[mask]
            record["segments"][f"{low}-{high}s"] = {
                "x_measured_mm": range_stats(p[:, 0]), "x_target_mm": range_stats(q[:, 0]),
                "tracking_mm": np.quantile(np.linalg.norm(q[:, :3] - p[:, :3], axis=1), [.5, .95]).tolist(),
                "x_target_reversals_5tick_1mm": reversals(q[::5, 0], 1),
                "x_measured_reversals_5tick_1mm": reversals(p[::5, 0], 1),
                "xz_measured_range_mm": np.ptp(p[:, (0, 2)], axis=0).tolist(),
            }
        commands = np.array([r["gripper_command"] for r in rows])
        events = np.flatnonzero(np.diff(commands, prepend=1))
        record["gripper_events"] = [{"time_s": float(at[i]), "command": int(commands[i]),
                                     "measured_xyz_mm": measured[i, :3].tolist()} for i in events]
        token = name.rsplit(".", 1)[-1]
        if token in selected:
            label, col = selected[token]
            mask = at < 15
            line, = axes[0, col].plot(at[mask], measured[mask, 0], label=token + " " + label)
            axes[0, col].plot(at[mask], target[mask, 0], "--", color=line.get_color(), alpha=.65)
            axes[1, col].plot(at[mask], measured[mask, 1], color=line.get_color())
            axes[1, col].plot(at[mask], target[mask, 1], "--", color=line.get_color(), alpha=.65)
    axes[0, 0].set_title("Single checkpoint")
    axes[0, 1].set_title("Merged checkpoint")
    axes[0, 0].set_ylabel("TCP X (mm)")
    axes[1, 0].set_ylabel("TCP Y (mm)")
    for ax in axes[1]:
        ax.set_xlabel("Seconds from first SDK command")
    for ax in axes[0]:
        ax.legend(fontsize=8)
    for ax in axes.flat:
        ax.grid(alpha=.25)
    fig.suptitle("Field traces · measured (solid), SDK target (dashed)")
    fig.savefig(output / "field-tcp.png", dpi=150)
    plt.close(fig)
    return traces


def offline_plots(output):
    models = {k: read(output / f"{k}-full.json")["results"] for k in RUNS}
    fig, axes = plt.subplots(2, 3, figsize=(13, 8), layout="constrained")
    for row, (ep, site) in enumerate((("17", "Left"), ("37", "Center"))):
        ref = models["mix60"][ep]
        target = np.asarray(ref["reference_first100_xyz_mm"])
        long = np.asarray(ref["reference_full_xyz_mm"])
        ax0, ax1, ax2 = axes[row]
        time = np.arange(len(target))/30
        ax0.plot(time, target[:, 0], "k", label="Demonstration")
        ax1.plot(time, target[:, 1], "k")
        ax2.plot(long[:, 0], long[:, 1], "k")
        for name, records in models.items():
            mode = records[ep]["modes"]["temporal"]
            startup = np.asarray(mode["first100_xyz_mm"])
            full = np.asarray(mode["sparse_full_xyz_mm"])
            line, = ax0.plot(time, startup[:, 0], label=name)
            ax1.plot(time, startup[:, 1], color=line.get_color())
            ax2.plot(full[:, 0], full[:, 1], color=line.get_color(), alpha=.8)
            close = ref["reference_events"][0]
            ax2.scatter(*full[close//10, :2], color=line.get_color(), s=24)
        ax0.set_title(f"{site} · episode {ep}")
        ax1.set_title(f"{site} · early lateral position")
        ax2.set_title(f"{site} · full sequence in base frame")
        ax0.set_ylabel("TCP X (mm)")
        ax1.set_ylabel("TCP Y (mm)")
        ax2.set_ylabel("TCP Y (mm)")
        for ax in (ax0, ax1):
            ax.set_xlabel("Seconds from recording start")
        ax2.set_xlabel("TCP X (mm)")
        ax0.legend(fontsize=8)
        for ax in axes[row]:
            ax.grid(alpha=.25)
    fig.suptitle("Teacher-forced TCP targets · Temporal Ensembling 0.01")
    fig.savefig(output / "offline-tcp.png", dpi=150)
    plt.close(fig)

    fig, axes = plt.subplots(2, 5, figsize=(15, 6), layout="constrained")
    for col, ep in enumerate((17, 37, 77, 107, 137)):
        with h5py.File(path_for_plot(ep), "r") as file:
            for row, cam in enumerate(CAMERAS):
                axes[row, col].imshow(file[f"images.rgb.{cam}"][0])
                axes[row, col].set_title(f"{cam} · episode {ep}")
                axes[row, col].axis("off")
    fig.savefig(output / "home-rgb.png", dpi=130)
    plt.close(fig)


def path_for_plot(episode):
    return SOURCE / f"data/capstone_act_rgb/{episode}.h5"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output_dir", type=Path)
    parser.add_argument("--offline-plots", action="store_true")
    args = parser.parse_args()
    if args.offline_plots:
        offline_plots(args.output_dir)
        return
    result = {"dataset": collect_numeric(), "field": field(args.output_dir)}
    with (args.output_dir / "data-field.json").open("x") as stream:
        json.dump(result, stream, indent=2, allow_nan=False)
        stream.write("\n")


if __name__ == "__main__":
    main()
