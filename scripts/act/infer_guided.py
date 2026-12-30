"""Opt-in guidance for the existing local ACT runner, optionally with --temporal."""

import argparse
from functools import partial
from pathlib import Path
import sys
from unittest.mock import patch

import numpy as np
import torch
from middle_level_controller.act_il import model as deploy_model
from nrmk_il.policies import ACTPolicy
from nrmk_il.policies.selection import ControlMode, GripperMode

from scripts.act import infer
from scripts.act.infer_temporal import TemporalPolicy


class _CommandClock:
    """Time from the last successful changed write to the current observation."""

    def __init__(self):
        self.reset()

    def reset(self):
        self.command = 1  # The policy and demonstrations start open.
        self.changed_at = None
        self.elapsed = -1.0

    def sent(self, command, done):
        # Initial open and repeated commands do not count as transitions.
        if command != self.command:
            self.command = command
            self.changed_at = done

    def observe(self, observed):
        if self.changed_at is not None:
            if observed < self.changed_at:
                raise RuntimeError("Gripper transition postdates observation")
            self.elapsed = observed - self.changed_at


class _TimedPolicy:
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.command_clock = _CommandClock()

    def reset(self):
        super().reset()
        # Keep the same observer object already bound to the robot.
        self.command_clock.reset()
        self.policy.model.gripper_clock.set_elapsed(self.command_clock.elapsed)

    def __call__(self, **kwargs):
        # In base mode only a new chunk consumes this observation. Temporal
        # mode predicts a new chunk every tick. Neither updates the clock.
        if not self.policy._action_queue:
            self.policy.model.gripper_clock.set_elapsed(self.command_clock.elapsed)
        return super().__call__(**kwargs)


class _TimedBase(_TimedPolicy, infer._TracedPolicy):
    pass


class _TimedTemporal(_TimedPolicy, TemporalPolicy):
    pass


class _ReferenceTrial:
    """Lock one training route on the first live shelf view, including a no-match."""

    def __init__(self, reference):
        self.reference = reference
        self.keys = reference.keys.detach().cpu().numpy().copy()
        if not np.isfinite(self.keys).all():
            raise ValueError("Invalid v8 retrieval keys")
        # Prepare device-resident indices before ARM. Avoid two host-to-device
        # scalar copies for every chunk after locking the initial match.
        device = reference.keys.device
        self.rows = torch.arange(-1, len(self.keys), device=device)
        self.flags = torch.tensor([False, True], device=device)
        self.reset()

    def reset(self):
        self.route = None
        self.aligned = False
        self.reference.set_route(self.rows[:1], self.flags[:1])

    def supply(self, images, live, trace):
        if live and self.route is None:
            import cv2
            from scripts.act.reference_route import same_layout, select

            # The v8 checkpoint uses uncropped RGB. Match bind_training_rgb_resize
            # without consuming another camera frame or calling a debug capture hook.
            rgb = cv2.resize(np.asarray(images["images.rgb.cam2"], dtype=np.uint8), (224, 224))
            self.route = int(select(rgb, self.keys))
            if not -1 <= self.route < len(self.keys):
                raise ValueError("Invalid v8 route index")
            self.aligned = self.route >= 0 and bool(same_layout(rgb, self.keys[self.route]))
            if trace is not None:
                selection = dict(path_reference_row=self.route, path_reference_same_layout=self.aligned)
                trace.metadata.update(selection)
                if trace.experiment is not None:
                    trace.experiment.row.update(selection)
        idx = 0 if self.route is None else self.route + 1
        flag = int(self.aligned)
        self.reference.set_route(self.rows[idx:idx+1], self.flags[flag:flag+1])


class _HistoryPolicy:
    """Supply real observations and prior successful writes to v7 and v8."""

    def __init__(self, *args, **kwargs):
        from scripts.act.task_history import OnlineHistory

        super().__init__(*args, **kwargs)
        self.task_history = OnlineHistory()
        self.reference_trial = None
        self.pose_residual = getattr(self.policy.model, "pose_residual", None)
        reference = getattr(self.policy.model, "path_reference", None)
        if reference is not None:
            if self.image_crop:
                raise ValueError("v8 needs the full shelf camera image")
            self.reference_trial = _ReferenceTrial(reference)

    def reset(self):
        super().reset()
        # Keep the arm's reference and clear all context between trials.
        self.task_history.reset()
        self.policy.model.task_context.set_history(self.task_history.features())
        if self.reference_trial is not None:
            self.reference_trial.reset()
        if self.pose_residual is not None:
            # The vendor may warm up before the first owned state. A real
            # policy invocation always overrides this placeholder below.
            self.pose_residual.set_rotation(np.eye(3, dtype=np.float32)[None])

    def __call__(self, **kwargs):
        if not self.policy._action_queue:
            history = self.task_history.features()
            if self.pose_residual is not None:
                # The controller supplies this same tick's measured "p", in
                # millimetres and degrees. Match the pinned NN_policy exactly.
                pose = np.asarray(kwargs["end_pose"], dtype=np.float32)
                if pose.shape != (6,) or not np.isfinite(pose).all():
                    raise ValueError("v8-b requires a finite measured TCP pose")
                angles = deploy_model.MathFunc.degree_to_rad(pose[3:])
                rotation = deploy_model.MathFunc.euler_to_rotMat(*angles)
                self.pose_residual.set_rotation(rotation[None])
            self.policy.model.task_context.set_history(history)
            if self.reference_trial is not None:
                # The latest row's validity bit stays zero until teleoperation owns the arm.
                self.reference_trial.supply(kwargs, bool(history[0, 0, -1]), self.trace)
        return super().__call__(**kwargs)


class _HistoryBase(_HistoryPolicy, infer._TracedPolicy):
    pass


class _HistoryTemporal(_HistoryPolicy, TemporalPolicy):
    pass


def _guided_act(config, stats, *, timed=False, contextual=False, referenced=False, residual=False,
                grasp=False):
    from scripts.act.guided_action import install_guidance

    if (config.control_mode != ControlMode.TASK_SPACE or config.num_robots != 1
            or GripperMode.robot_mode_to_gripper_mode(config.robot_mode) != GripperMode.BINARY
            or config.use_success_detector or config.temporal_ensemble_momentum is not None):
        raise ValueError("Expected single-arm absolute TCP with binary Mark7 and the local ACT queue")
    if timed and contextual:
        raise ValueError("Task context and the gripper clock cannot be combined")
    if referenced and not contextual:
        raise ValueError("v8 requires the v7 task context")
    if residual and not referenced:
        raise ValueError("v8-b requires a v8 training reference")
    policy = ACTPolicy(config, stats)
    install_guidance(policy)
    if timed:
        from scripts.act.gripper_features import install_clock

        install_clock(policy).set_elapsed(-1.0)  # No prior transition at warm-up.
    if contextual:
        from scripts.act.task_context import install_context

        install_context(policy)
    if referenced:
        from scripts.act.path_reference import install_reference

        install_reference(policy)
    if residual:
        from scripts.act.pose_residual import install_residual

        install_residual(policy)
    if grasp:
        from scripts.act.grasp_refinement import install_grasp
        install_grasp(policy)
    return policy


def guided_policy(robot_config, task_config, trace=None, *, temporal=False, allow_plain=False):
    """Select the trained modules before strict loading. The guided-only CLI stays strict."""
    cfg = task_config.model_config
    path = Path(cfg.model_dir) / cfg.model_file
    # Inspect names without allocating a second model or initializing the GPU.
    keys = torch.load(path, map_location="meta", weights_only=True)
    if not any(key.startswith("model.handle_guidance.") for key in keys):
        if not allow_plain:
            raise ValueError(f"Expected a guided ACT checkpoint with model.handle_guidance.* in {path}")
        if temporal:
            return TemporalPolicy(robot_config, task_config, trace)
        if trace is not None:
            return infer._TracedPolicy(robot_config, task_config, trace)
        return infer.NN_policy(robot_config, task_config)
    # Only the deploy wrapper's constructor reference changes, before any device
    # clients or controller threads are created. Restore it even on a load error.
    timed = any(key.startswith("model.gripper_clock.") for key in keys)
    contextual = any(key.startswith("model.task_context.") for key in keys)
    referenced = any(key.startswith("model.path_reference.") for key in keys)
    residual = any(key.startswith("model.pose_residual.") for key in keys)
    grasp = any(key.startswith("model.grasp_refinement.") for key in keys)
    factory = partial(_guided_act, timed=timed, contextual=contextual, referenced=referenced,
                      residual=residual, grasp=grasp)
    with patch.object(deploy_model, "ACTPolicy", factory):
        if contextual:
            wrapper = _HistoryTemporal if temporal else _HistoryBase
            policy = wrapper(robot_config, task_config, trace)
        elif temporal:
            wrapper = _TimedTemporal if timed else TemporalPolicy
            policy = wrapper(robot_config, task_config, trace)
        elif timed:
            policy = _TimedBase(robot_config, task_config, trace)
        elif trace is not None:
            policy = infer._TracedPolicy(robot_config, task_config, trace)
        else:
            policy = infer.NN_policy(robot_config, task_config)
    if trace is not None:
        trace.metadata.update(handle_guidance=True)
        if timed:
            trace.metadata["gripper_clock"] = "last_changed_write_to_observation_s"
        if contextual:
            from scripts.act.task_context import FORMAT

            trace.metadata["task_context"] = FORMAT
        if referenced:
            from scripts.act.path_reference import FORMAT as REFERENCE_FORMAT

            trace.metadata["path_reference"] = REFERENCE_FORMAT
        if residual:
            from scripts.act.pose_residual import FORMAT as RESIDUAL_FORMAT

            trace.metadata["pose_residual"] = RESIDUAL_FORMAT
        if grasp:
            from scripts.act.grasp_refinement import FORMAT as GRASP_FORMAT
            trace.metadata["grasp_refinement"] = GRASP_FORMAT
    return policy


def main():
    parser = argparse.ArgumentParser(add_help=False, allow_abbrev=False)
    parser.add_argument("--temporal", action="store_true")
    args, remaining = parser.parse_known_args()
    if "-h" in remaining or "--help" in remaining:
        print("Guided checkpoint required. Add --temporal to ensemble overlapping ACT chunks.")
    original = sys.argv
    try:
        sys.argv = [original[0], *remaining]
        infer.main(policy_factory=partial(guided_policy, temporal=args.temporal))
    finally:
        sys.argv = original


if __name__ == "__main__":
    main()
