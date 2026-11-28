"""Exercise the Home and ARM callbacks with no ROS node or SDK client constructed."""

from concurrent.futures import Future
from math import radians
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest

from capstone_teleop import qp_teleop as teleop
from capstone_teleop.input_profile import MotionProfile


@pytest.fixture
def controller(monkeypatch):
    clock = SimpleNamespace(now=100.0)
    monkeypatch.setattr(teleop, 'time', SimpleNamespace(monotonic=lambda: clock.now))

    node = teleop.QPTeleop.__new__(teleop.QPTeleop)
    node.get_logger = Mock(return_value=Mock())
    node.indy = Mock()
    node.indy.get_control_data.return_value = {'op_state': teleop.common_msgs.OP_IDLE}
    node.indy.get_motion_data.return_value = {
        'is_in_motion': False, 'is_stopping': False, 'motion_queue_size': 0,
    }
    node.indy.movej.return_value = {'code': '0'}
    node.indy.set_teleop_params.return_value = {'code': 0}
    node.indy_service_client = Mock()
    node.indy_service_client.service_is_ready.return_value = True
    commands = []

    def call_async(request):
        future = Future()
        commands.append(request.data)
        return future

    node.indy_service_client.call_async.side_effect = call_async
    node.armed = True
    node.arming = node.waiting_for_fresh_joint = False
    node.arm_token = 0
    node.stop_required = True
    node.mode_future = node.command_future = None
    node.auto_arm_pending = False
    node.auto_arm_enabled = True
    node.auto_arm_reason = 'startup'
    node.home_deadline = node.home_move_accepted_at = None
    node.auto_arm_deadline = node.arm_confirmed_at = None
    node.operator_disarmed = False
    node.latest_joy = node.last_joy_time = None
    node.joint_deg = node.last_joint_time = None
    node.relative_joint = np.zeros(6)
    node.motion_profile = MotionProfile(30.0, 5.0, 0.3, 0.18, 2.0, 0.08, 2.0, 600.0, 1.5)
    node.capstone_home_joint_deg = [0.0, 40.0, -130.0, 90.0, 0.0, 90.0]
    node.capstone_home_vel_ratio = 18.0
    node.capstone_home_acc_ratio = 100.0
    node.teleop_smooth_factor = 0.5
    node.teleop_cutoff_freq = 8.0
    node.teleop_error_gain = 10.0
    node.last_share = node.last_a = node.last_b = node.last_lb = node.last_rb = 0
    return node, clock, commands


def publish_sample(node, clock, *, stick=0.0, share=0, offset=0.0, joy=True):
    clock.now += 0.1
    if joy:
        buttons = [0] * 12
        buttons[11] = share
        node.joy_callback(SimpleNamespace(axes=[stick, 0, 1, 0, 0, 1, 0, 0], buttons=buttons))
    node.joint_callback(SimpleNamespace(
        name=[f'joint{i}' for i in range(6)],
        position=[radians(angle + offset) for angle in node.capstone_home_joint_deg],
    ))


def accept(future):
    future.set_result(SimpleNamespace(success=True, message=''))


def start_home(node):
    node.request_capstone_home()
    assert not node.armed
    accept(node.command_future)


def test_home_waits_for_idle_stop_pose_and_neutral_input(controller):
    node, clock, commands = controller
    publish_sample(node, clock)
    start_home(node)
    node.indy.movej.assert_called_once_with(
        jtarget=node.capstone_home_joint_deg, vel_ratio=18.0, acc_ratio=100.0,
    )
    # A pre-move joint sample can already be at the target.
    node.check_auto_arm()
    assert commands == [teleop.MSG_TELE_STOP]
    node.indy.get_control_data.return_value['op_state'] = teleop.common_msgs.OP_MOVING
    publish_sample(node, clock)
    node.check_auto_arm()
    assert node.auto_arm_pending and commands == [teleop.MSG_TELE_STOP]

    node.indy.get_control_data.return_value['op_state'] = teleop.common_msgs.OP_IDLE
    node.indy.get_motion_data.return_value['is_stopping'] = True
    node.check_auto_arm()
    assert node.auto_arm_pending and commands == [teleop.MSG_TELE_STOP]

    node.indy.get_motion_data.return_value['is_stopping'] = False
    publish_sample(node, clock, offset=1.0)
    node.check_auto_arm()
    publish_sample(node, clock, stick=0.8)
    node.check_auto_arm()
    assert node.auto_arm_pending and commands == [teleop.MSG_TELE_STOP]

    publish_sample(node, clock)
    node.check_auto_arm()
    assert commands == [teleop.MSG_TELE_STOP, teleop.MSG_TELE_JOINT_RLT]
    accept(node.mode_future)
    publish_sample(node, clock, joy=False)
    assert node.arming and not node.armed
    publish_sample(node, clock)
    assert node.armed and not node.auto_arm_pending


@pytest.mark.parametrize('fault', ['move_rejected', 'sdk_disconnected', 'service_lost', 'trajectory_error'])
def test_failed_home_cannot_arm_after_the_fault_clears(controller, fault):
    node, clock, commands = controller
    if fault == 'move_rejected':
        node.indy.movej.return_value = {'code': '12'}
    start_home(node)
    if fault == 'sdk_disconnected':
        node.indy.get_motion_data.side_effect = OSError('disconnected')
    elif fault == 'service_lost':
        node.indy_service_client.service_is_ready.return_value = False
    elif fault == 'trajectory_error':
        node.indy.get_motion_data.return_value['traj_state'] = teleop.common_msgs.TRAJ_ERROR

    publish_sample(node, clock)
    node.check_auto_arm()
    assert not node.auto_arm_pending and not node.armed
    node.indy.get_motion_data.side_effect = None
    node.indy.get_motion_data.return_value.pop('traj_state', None)
    node.indy_service_client.service_is_ready.return_value = True
    publish_sample(node, clock)
    node.check_auto_arm()
    assert commands == [teleop.MSG_TELE_STOP]


def test_late_stop_reply_cannot_start_home(controller):
    node, clock, commands = controller
    node.request_capstone_home()
    clock.now += teleop.HOME_TIMEOUT_S
    node.check_auto_arm()
    accept(node.command_future)
    node.indy.movej.assert_not_called()
    assert commands == [teleop.MSG_TELE_STOP]
    assert not node.armed


def test_home_timeout_cancels_pending_auto_arm(controller):
    node, clock, commands = controller
    start_home(node)
    clock.now += teleop.HOME_TIMEOUT_S
    publish_sample(node, clock)
    node.check_auto_arm()
    assert commands == [teleop.MSG_TELE_STOP]
    assert not node.armed and not node.auto_arm_pending


@pytest.mark.parametrize('disabled', ['option', 'operator'])
def test_home_preserves_disarmed_mode(controller, disabled):
    node, clock, commands = controller
    if disabled == 'option':
        node.auto_arm_enabled = False
        node.armed = False
    else:
        publish_sample(node, clock, share=1)
        accept(node.mode_future)
        assert node.operator_disarmed

    start_home(node)
    publish_sample(node, clock)
    node.check_auto_arm()
    assert not node.armed and not node.auto_arm_pending
    assert commands == [teleop.MSG_TELE_STOP] * (1 if disabled == 'option' else 2)
    publish_sample(node, clock, share=1)
    accept(node.mode_future)
    publish_sample(node, clock, joy=False)
    assert node.armed and not node.operator_disarmed


@pytest.mark.parametrize('interruption', ['motion_input', 'timeout', 'operator'])
def test_interrupted_automatic_arm_never_enables_qp(controller, interruption):
    node, clock, commands = controller
    node.armed = False
    node.auto_arm_pending = True
    publish_sample(node, clock)
    node.check_auto_arm()
    pending_start = node.mode_future
    assert commands == [teleop.MSG_TELE_JOINT_RLT]

    if interruption == 'motion_input':
        accept(pending_start)
        publish_sample(node, clock, stick=0.8)
    else:
        if interruption == 'timeout':
            clock.now += teleop.AUTO_ARM_TIMEOUT_S
            node.check_auto_arm()
        else:
            publish_sample(node, clock, share=1)
        assert commands == [teleop.MSG_TELE_JOINT_RLT]
        accept(pending_start)

    assert commands == [teleop.MSG_TELE_JOINT_RLT, teleop.MSG_TELE_STOP]
    assert not node.armed and not node.arming and not node.auto_arm_pending
