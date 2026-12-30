"""Run the local ACT controller with original ACT temporal ensembling."""

import torch
from helper.math_utils import MathFunc
from nrmk_il.helper.utils import decode_6d_action_head
from nrmk_il.policies.selection import ControlMode, GripperMode

from scripts.act.infer import NN_policy, _TracedPolicy, main


COEFFICIENT = 0.01


class _TemporalEnsembler:
    """Average overlapping predictions for the same execution tick."""

    # Original ACT weighting: https://github.com/tonyzhaozh/act/blob/main/imitate_episodes.py#L225-L240
    # Online update reference: https://github.com/huggingface/lerobot/blob/main/src/lerobot/policies/act/modeling_act.py#L153-L235
    def __init__(self, chunk_size):
        self.chunk_size = chunk_size
        weights = torch.exp(-COEFFICIENT * torch.arange(chunk_size, dtype=torch.float32))
        self.new_weight = weights / weights.cumsum(dim=0)
        self.max_previous_count = torch.arange(chunk_size - 1, 0, -1)
        self.reset()

    def reset(self):
        self.count = 0
        self.pending = None

    def update(self, chunk):
        if chunk.ndim != 3 or chunk.shape[1] != self.chunk_size:
            raise ValueError(f"Expected a batch of {self.chunk_size}-step ACT chunks")
        if self.pending is None:
            self.new_weight = self.new_weight.to(chunk)
            self.max_previous_count = self.max_previous_count.to(chunk.device)
            action = chunk[:, :1]
            self.pending = chunk[:, 1:].clone()
        else:
            # The first pending slot is due now. Later slots have fewer prior predictions.
            counts = self.max_previous_count.clamp(max=self.count)
            averaged = torch.lerp(self.pending, chunk[:, :-1], self.new_weight[counts][None, :, None])
            action = averaged[:, :1]
            self.pending = torch.cat((averaged[:, 1:], chunk[:, -1:]), dim=1)
        self.count = min(self.count + 1, self.chunk_size)
        return action


class TemporalPolicy(_TracedPolicy):
    """Ensemble raw actions before the pinned Neuromeka decoder and dispatcher."""

    def __init__(self, robot_config, task_config, trace=None):
        super().__init__(robot_config, task_config, trace)
        config = self.policy.config
        if (self.control_mode != ControlMode.TASK_SPACE or self.gripper_mode != GripperMode.BINARY
                or config.num_robots != 1 or config.use_success_detector):
            raise ValueError("Temporal ensembling expects single-robot absolute TCP and binary Mark7 actions")
        if trace is not None:
            trace.metadata.update(inference_mode="temporal_ensembling",
                                  temporal_ensemble_coeff=COEFFICIENT,
                                  checkpoint_n_action_steps=config.n_action_steps)
        self.ensembler = _TemporalEnsembler(config.chunk_size)
        # Keep the official queue and decoder, with one action consumed per model call.
        config.n_action_steps = 1
        self.policy.model.register_forward_hook(self._ensemble_output)
        self.latest_predictions = None
        if trace is not None and trace.field is not None and trace.experiment is None:
            self.latest_predictions = []
            trace.export_predictions = self._export_latest_predictions

    def _ensemble_output(self, _model, _inputs, result):
        output, latent = result
        actions = output["actions"]
        averaged = self.ensembler.update(actions)
        if self.trace is not None and self.trace.experiment is not None and self.trace.current is not None:
            self.trace.current.update(latest_raw_action=actions[0, 0].detach(),
                                      ensembled_raw_action=averaged[0, 0].detach())
        if self.latest_predictions is not None and self.trace.current is not None:
            # Keep predictions on the model device until the robot is stopped.
            raw = actions[0] if self.trace.policy_inputs is not None else actions[0, 0]
            self.latest_predictions.append((self.trace.current, raw.detach(), averaged[0, 0].detach()))
        return {**output, "actions": averaged}, latent

    @torch.no_grad()
    def _export_latest_predictions(self):
        if not self.latest_predictions:
            return
        rows, actions, averaged = zip(*self.latest_predictions)
        raw = torch.stack(actions)
        if self.trace.policy_inputs is not None:
            for row, chunk, action in zip(rows, raw.cpu().tolist(), torch.stack(averaged).cpu().tolist()):
                row.update(raw_action_chunk=chunk, ensembled_raw_action=action)
            raw = raw[:, 0]
        latest = raw.unsqueeze(0)
        for row, action in zip(rows, latest[0].cpu().tolist()):
            row["latest_raw_action"] = action

        # Match the official task-space decoder for the diagnostic copy.
        decoded = decode_6d_action_head(latest[:, :, :9], num_robots=1)
        pos_key = ControlMode.mode_to_action_name(self.control_mode)["pos"]
        position = self.policy.unnormalize_outputs({pos_key: decoded[:, :, :3]})[pos_key]
        positions = MathFunc.m_to_mm(position[0].cpu().numpy())
        rotations = decoded[0, :, 3:].cpu().numpy().reshape(-1, 3, 3)
        grippers = latest[0, :, -1].clamp(0, 1).round().int().cpu().tolist()
        for row, xyz, rotation, gripper in zip(rows, positions, rotations, grippers):
            euler = MathFunc.rad_to_degree(MathFunc.rotMat_to_euler(rotation))
            row["latest_prediction_tcp_mm_deg"] = xyz.tolist() + euler.tolist()
            row["latest_prediction_gripper_command"] = gripper

    def reset(self):
        super().reset()
        self.ensembler.reset()

    def __call__(self, **kwargs):
        if self.trace is None:
            return NN_policy.__call__(self, **kwargs)
        output = super().__call__(**kwargs)
        if self.trace.current is not None:
            self.trace.current.update(temporal_ensemble_count=self.ensembler.count,
                                      gripper_command=int(output["gripper_action_0"]))
        return output


if __name__ == "__main__":
    main(temporal=True)
