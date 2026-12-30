"""CPU-only check of guided ACT on two saved frames. No controller or hardware clients."""

import argparse
from contextlib import redirect_stdout
import json
import os
from pathlib import Path
import sys


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("checkpoint", type=Path, help="Trusted guided fixture with CPU tensors")
    parser.add_argument("episode", type=Path, help="Raw capstone_act_rgb HDF5 episode")
    args = parser.parse_args()

    os.environ["CUDA_VISIBLE_DEVICES"] = ""
    # Install the project's audit hook blocking network and device opens before SDK imports.
    from tools.diagnostics import deploy_check  # noqa: F401
    import h5py
    import numpy as np
    import torch
    from helper.config_utils import CAMERA_CONFIG, MODEL_CONFIG, ROBOT_CONFIG, TASK_CONFIG
    from scripts.act.infer_guided import ACTPolicy, deploy_model, guided_policy
    from scripts.act.integration import bind_training_rgb_resize

    torch.set_num_threads(min(4, torch.get_num_threads()))
    cameras = ("cam1", "cam2")
    robot = ROBOT_CONFIG(control_dt=1 / 30)
    task = TASK_CONFIG(
        name="offline_guided_check", data_config=None,
        camera_config=CAMERA_CONFIG(cam_params={name: {"serial": "offline"} for name in cameras}),
        model_config=MODEL_CONFIG(model_dir=str(args.checkpoint), device="cpu"),
    )
    with h5py.File(args.episode, "r") as f:
        samples = [dict(
            qpos=f["q_0"][t], qvel=f["qdot_0"][t], end_pose=f["p_0"][t], end_vel=f["pdot_0"][t],
            gripper_pos=np.zeros(1), grasp_state=np.zeros(1),
            **{f"images.rgb.{name}": f[f"images.rgb.{name}"][t] for name in cameras},
        ) for t in range(2)]

    @torch.inference_mode()
    def run(temporal):
        with redirect_stdout(sys.stderr):
            local = guided_policy(robot, task, temporal=temporal)
        assert deploy_model.ACTPolicy is ACTPolicy
        policy = local.policy
        assert not policy.training and all(p.device.type == "cpu" for p in policy.parameters())
        assert policy.expected_image_keys == [f"observation.images.rgb.{name}" for name in cameras]
        bind_training_rgb_resize(local)
        local.reset()
        guide = policy.model.handle_guidance
        assert torch.isfinite(guide.to_state.weight).all() and torch.count_nonzero(guide.to_state.weight)
        calls = []

        def record(_module, _inputs, result):
            assert guide.last.shape == (1, 6) and torch.isfinite(guide.last).all()
            calls.append(result[0]["actions"].clone())

        hook = policy.model.register_forward_hook(record)
        # NN_policy invokes select_action with the official unit conversions, queue and decoder.
        results = [local(**obs) for obs in samples]
        actions = np.stack([output["action"] for output in results])
        assert actions.shape == (2, 13) and np.isfinite(actions).all()
        for output in results:
            assert np.isfinite(output["robot_action_0"]).all() and output["gripper_action_0"] in (0, 1)
        expected = 2 if temporal or policy.config.n_action_steps == 1 else 1
        assert len(calls) == expected
        if temporal:
            assert local.ensembler.count == 2
        info = {"model_calls": len(calls), "first_tcp_mm": results[0]["robot_action_0"][:3].tolist()}
        # Silence only the guidance contribution for one replay. No checkpoint tensors change.
        local.reset()
        with guide.to_state.register_forward_hook(lambda _m, _args, out: torch.zeros_like(out)):
            local(**samples[0])
        hook.remove()
        delta = (calls[0] - calls[-1]).abs().max().item()
        if not np.isfinite(delta) or delta <= 0:
            raise ValueError("Fixture must supply a nonzero guidance effect on the first sample")
        info["max_abs_raw_guidance_delta"] = delta
        return info, actions[0]

    normal, first = run(False)
    temporal, first_temporal = run(True)
    np.testing.assert_allclose(first_temporal, first, atol=1e-6, rtol=1e-5)
    print(json.dumps({"normal": normal, "temporal": temporal, "first_action_matches": True},
                     indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
