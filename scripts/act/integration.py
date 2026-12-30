"""Object injection at the pinned Neuromeka IL entry points."""

from dataclasses import replace
from threading import Lock


_scheduler_init = Lock()


def bind_mark7(robot, mark7):
    if robot.gripper_client is not None and robot.gripper_client is not mark7:
        raise ValueError("Construct the official Robot with its original gripper disabled")
    robot.gripper_client = mark7


def create_xbox_scheduler(config, *, robot, xbox, mark7, camera=None, scheduler_type=None):
    from data_collector import collector
    from helper.extra_utils import ROBOT_CONTROL_MODE

    (robot_id,) = config.robot_config.robot_ids
    if (xbox.CONTROL_MODE != ROBOT_CONTROL_MODE.TELE_TASK_ABSOLUTE
            or xbox.control_dt != config.robot_config.control_dt):
        raise ValueError("Xbox and official Scheduler must share Task Absolute timing")

    # The official collector accepts device=, but its owning Scheduler omits it.
    # Scope the factory and configuration binding to construction, before any loop.
    options = {key: value for key, value in config.data_to_collect.items() if key != "gripper"}
    if "gripper_command" not in options.get("control", ()):
        raise ValueError("Mark7 collection requires the gripper_command action key")
    config = replace(config, data_to_collect=options)
    with _scheduler_init:
        previous_gripper = robot.gripper_client
        bind_mark7(robot, mark7)
        factory = collector.TeleopDataCollector
        registry = collector.DATA_COLLECTOR_CONFIGS

        def collector_with_xbox(*args, **kwargs):
            if kwargs.get("data_collector_config") is config:
                kwargs["device"] = {robot_id: xbox}
            return factory(*args, **kwargs)

        collector.TeleopDataCollector = collector_with_xbox
        collector.DATA_COLLECTOR_CONFIGS = {**registry, "capstone_xbox": config}
        try:
            scheduler = (scheduler_type or collector.DataCollectionScheduler)(
                config_name="capstone_xbox", robot={robot_id: robot},
                camera={} if camera is None else camera,
            )
        except BaseException:
            robot.gripper_client = previous_gripper
            raise
        finally:
            collector.TeleopDataCollector = factory
            collector.DATA_COLLECTOR_CONFIGS = registry
    return scheduler


def bind_local_mark7_policy(controller, mark7):
    """Validate an already-loaded official local policy before binding Mark7."""
    from nrmk_il.policies.selection import ControlMode, GripperMode

    (robot,) = controller.robot.values()
    policy = controller.nn_policy
    if policy.gripper_mode != GripperMode.BINARY:
        raise ValueError("Mark7 requires a binary gripper policy")
    if policy.control_mode != ControlMode.TASK_SPACE:
        raise ValueError("This integration expects an absolute Task Space policy")
    measured = {"observation.gripper_position", "observation.grasp_state"}
    if measured.intersection(policy.policy.config.input_shapes):
        raise ValueError("The policy requires gripper sensors that Mark7 does not expose")
    bind_mark7(robot, mark7)


def bind_training_rgb_resize(local_policy, *, capture_rgb=None):
    """Use the training loader's resize in the official RGB policy wrapper."""
    import cv2
    import numpy as np
    import torch

    shapes = local_policy.policy.config.input_shapes
    (size,) = {tuple(shapes[key][-2:]) for key in local_policy.policy.expected_image_keys}
    height, width = size

    def resize(chw):
        rgb = chw.permute(1, 2, 0).numpy().astype(np.uint8)
        resized = cv2.resize(rgb, (width, height))
        if capture_rgb is not None:
            capture_rgb(resized)
        return torch.from_numpy(resized).permute(2, 0, 1).float()

    local_policy.image_resize = resize
