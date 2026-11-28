#!/usr/bin/env python3

import math
import time

import numpy as np
import rclpy

from rclpy.executors import ExternalShutdownException
from rclpy.node import Node
from sensor_msgs.msg import Joy, JointState
from indy_interfaces.srv import IndyService
from std_srvs.srv import Trigger
from std_msgs.msg import Float64, String

from neuromeka import IndyDCP3
from neuromeka.proto import common_msgs

from .qp_core import (
    JOINT_MAX_DEG,
    JOINT_MIN_DEG,
    qp_step,
)
from .device_config import load_devices
from .input_profile import MotionProfile


MSG_RECOVER = 1
MSG_MOVE_ZERO = 3
MSG_TELE_JOINT_RLT = 7
MSG_TELE_STOP = 8
HOME_TIMEOUT_S = 60.0
AUTO_ARM_TIMEOUT_S = 5.0


def require_sdk_success(result, command):
    response = result.get('response', result)
    if str(response.get('code')) != '0':
        raise RuntimeError(f'{command} rejected or unconfirmed: {response}')


class QPTeleop(Node):
    def __init__(self):
        super().__init__('qp_teleop')

        self.declare_parameter('indy_ip', load_devices()['indy_ip'])
        self.auto_arm_enabled = self.declare_parameter('auto_arm', True).value
        self.declare_parameter('control_hz', 30.0)
        self.declare_parameter('linear_step_mm', 5.0)
        self.declare_parameter('linear_step_delta_mm', 0.25)
        self.declare_parameter('min_linear_step_mm', 0.25)
        self.declare_parameter('max_linear_step_mm', 5.0)
        self.declare_parameter('angular_speed_rad_s', 0.3)
        self.declare_parameter('joint_speed_deg_s', 45.0)
        self.declare_parameter('soft_margin_deg', 15.0)
        self.declare_parameter('vel_ratio', 0.8)
        self.declare_parameter('acc_ratio', 1.0)

        # QP tuning
        self.declare_parameter('orientation_weight', 25.0)
        self.declare_parameter('centering_weight', 0.08)
        self.declare_parameter('damping', 0.04)

        # Xbox input shaping
        self.declare_parameter('stick_deadzone', 0.18)
        self.declare_parameter('stick_exponent', 2.0)
        self.declare_parameter('trigger_deadzone', 0.08)
        self.declare_parameter('trigger_exponent', 2.0)
        self.declare_parameter('cartesian_accel_mm_s2', 600.0)
        self.declare_parameter('yaw_accel_rad_s2', 1.5)

        # Indy TELE_OP controller tuning
        self.declare_parameter('teleop_smooth_factor', 0.5)
        self.declare_parameter('teleop_cutoff_freq', 8.0)
        self.declare_parameter('teleop_error_gain', 10.0)

        self.indy_ip = str(self.get_parameter('indy_ip').value)
        self.hz = float(self.get_parameter('control_hz').value)
        self.linear_step = float(
            self.get_parameter('linear_step_mm').value
        )
        self.linear_step_delta = float(
            self.get_parameter('linear_step_delta_mm').value
        )
        self.min_linear_step = float(
            self.get_parameter('min_linear_step_mm').value
        )
        self.max_linear_step = float(
            self.get_parameter('max_linear_step_mm').value
        )
        self.angular_speed = float(
            self.get_parameter('angular_speed_rad_s').value
        )
        self.joint_speed = float(
            self.get_parameter('joint_speed_deg_s').value
        )
        self.soft_margin = float(
            self.get_parameter('soft_margin_deg').value
        )
        self.vel_ratio = float(
            self.get_parameter('vel_ratio').value
        )
        self.acc_ratio = float(
            self.get_parameter('acc_ratio').value
        )

        self.orientation_weight = float(
            self.get_parameter('orientation_weight').value
        )
        self.centering_weight = float(
            self.get_parameter('centering_weight').value
        )
        self.damping = float(
            self.get_parameter('damping').value
        )

        self.stick_deadzone = float(
            self.get_parameter('stick_deadzone').value
        )
        self.stick_exponent = float(
            self.get_parameter('stick_exponent').value
        )
        self.trigger_deadzone = float(
            self.get_parameter('trigger_deadzone').value
        )
        self.trigger_exponent = float(
            self.get_parameter('trigger_exponent').value
        )

        self.teleop_smooth_factor = float(
            self.get_parameter('teleop_smooth_factor').value
        )
        self.teleop_cutoff_freq = float(
            self.get_parameter('teleop_cutoff_freq').value
        )
        self.teleop_error_gain = float(
            self.get_parameter('teleop_error_gain').value
        )

        self._validate_parameters()
        self.motion_profile = MotionProfile(
            self.hz, self.max_linear_step, self.angular_speed,
            self.stick_deadzone, self.stick_exponent,
            self.trigger_deadzone, self.trigger_exponent,
            float(self.get_parameter('cartesian_accel_mm_s2').value),
            float(self.get_parameter('yaw_accel_rad_s2').value),
        )

        self.latest_joy = None
        self.last_joy_time = None

        self.joint_deg = None
        self.last_joint_time = None

        self.armed = False
        self.last_share = 0
        self.last_a = 0
        self.last_b = 0
        self.last_lb = 0
        self.last_rb = 0

        self.origin_joint = None
        self.relative_joint = np.zeros(6)

        self.indy = IndyDCP3(self.indy_ip)

        self.declare_parameter(
            'capstone_home_joint_deg',
            [
                0.005221,
                40.003174,
                -129.996640,
                90.000870,
                0.000435,
                90.507,
            ],
        )
        self.declare_parameter(
            'capstone_home_vel_ratio',
            10.0,
        )
        self.declare_parameter(
            'capstone_home_acc_ratio',
            10.0,
        )

        self.capstone_home_joint_deg = [
            float(v)
            for v in self.get_parameter(
                'capstone_home_joint_deg'
            ).value
        ]

        if len(self.capstone_home_joint_deg) != 6:
            raise ValueError(
                'capstone_home_joint_deg must contain 6 values'
            )

        self.capstone_home_vel_ratio = float(
            self.get_parameter(
                'capstone_home_vel_ratio'
            ).value
        )
        self.capstone_home_acc_ratio = float(
            self.get_parameter(
                'capstone_home_acc_ratio'
            ).value
        )

        self.indy_service_client = self.create_client(
            IndyService,
            '/indy_srv',
        )

        self.gripper_grasp_client = self.create_client(
            Trigger,
            '/gripper/grasp',
        )

        self.gripper_open_client = self.create_client(
            Trigger,
            '/gripper/open',
        )
        self.command_future = None

        self.speed_pub = self.create_publisher(
            Float64,
            '/capstone/teleop_speed_mm',
            10,
        )

        self.status_pub = self.create_publisher(
            String,
            '/capstone/teleop_status',
            10,
        )

        self.create_timer(
            0.5,
            self.publish_speed,
        )

        self.create_timer(
            0.2,
            self.publish_status,
        )
        self.mode_future = None
        self.stop_required = False
        self.arming = False
        self.waiting_for_fresh_joint = False
        self.arm_token = 0

        # Auto-arm is allowed only at startup and after CAPSTONE HOME.
        # Actual ARM waits for fresh robot state and neutral Xbox input.
        self.auto_arm_pending = self.auto_arm_enabled
        self.auto_arm_reason = 'startup'
        self.home_deadline = None
        self.home_move_accepted_at = None
        self.auto_arm_deadline = None
        self.arm_confirmed_at = None
        self.operator_disarmed = False

        self.create_subscription(
            Joy,
            '/joy',
            self.joy_callback,
            10,
        )

        self.create_subscription(
            JointState,
            '/joint_states',
            self.joint_callback,
            10,
        )

        self.timer = self.create_timer(
            1.0 / self.hz,
            self.control_loop,
        )

        self.auto_arm_timer = self.create_timer(
            0.1,
            self.check_auto_arm,
        )

        self.get_logger().info(
            'QP teleop ready | '
            'Left stick=X/Y | '
            'RT/LT=Z | '
            'Right stick X=Rz | '
            'D-pad X=Rx, D-pad Y=Ry | '
            'Share=ARM/DISARM'
        )

    def _validate_parameters(self):
        if self.hz <= 0.0:
            raise ValueError('control_hz must be > 0')

        if self.linear_step_delta <= 0.0:
            raise ValueError(
                'linear_step_delta_mm must be > 0'
            )

        if self.min_linear_step <= 0.0:
            raise ValueError(
                'min_linear_step_mm must be > 0'
            )

        if self.max_linear_step < self.min_linear_step:
            raise ValueError(
                'max_linear_step_mm must be >= '
                'min_linear_step_mm'
            )

        if not (
            self.min_linear_step
            <= self.linear_step
            <= self.max_linear_step
        ):
            raise ValueError(
                'linear_step_mm must be inside '
                '[min_linear_step_mm, max_linear_step_mm]'
            )

        if self.angular_speed < 0.0:
            raise ValueError(
                'angular_speed_rad_s must be >= 0'
            )

        if self.joint_speed <= 0.0:
            raise ValueError(
                'joint_speed_deg_s must be > 0'
            )

        if self.soft_margin < 0.0:
            raise ValueError(
                'soft_margin_deg must be >= 0'
            )

        if not 0.0 <= self.stick_deadzone < 1.0:
            raise ValueError(
                'stick_deadzone must be in [0, 1)'
            )

        if not 0.0 <= self.trigger_deadzone < 1.0:
            raise ValueError(
                'trigger_deadzone must be in [0, 1)'
            )

        if self.stick_exponent <= 0.0:
            raise ValueError(
                'stick_exponent must be > 0'
            )

        if self.trigger_exponent <= 0.0:
            raise ValueError(
                'trigger_exponent must be > 0'
            )

    def joint_callback(self, msg):
        lookup = {
            name: position
            for name, position in zip(msg.name, msg.position)
        }

        names = [
            'joint0',
            'joint1',
            'joint2',
            'joint3',
            'joint4',
            'joint5',
        ]

        if not all(name in lookup for name in names):
            return

        self.joint_deg = np.array([
            math.degrees(lookup[name])
            for name in names
        ])

        self.last_joint_time = time.monotonic()

        # /indy_srv enters TELE_OP synchronously.
        # Joint-state publication can pause during that transition.
        # Finish ARM only after a fresh state arrives again.
        if self.arming and self.waiting_for_fresh_joint:
            if self.auto_arm_deadline is not None:
                if time.monotonic() >= self.auto_arm_deadline:
                    self.disarm('automatic ARM timed out')
                    return
                if self.last_joy_time is None or self.last_joy_time <= self.arm_confirmed_at:
                    return
                if not self.auto_arm_inputs_ready() or not self.indy_service_client.service_is_ready():
                    self.disarm('automatic ARM lost neutral input or controller communication')
                    return
            else:
                self.last_joy_time = time.monotonic()

            self.origin_joint = self.joint_deg.copy()
            self.relative_joint.fill(0.0)
            self.motion_profile.reset()

            self.waiting_for_fresh_joint = False
            self.arming = False
            self.armed = True
            self.auto_arm_deadline = None
            self.arm_confirmed_at = None
            self.operator_disarmed = False

            self.get_logger().warning(
                'QP TELEOP ARMED'
            )

    def joy_callback(self, msg):
        if len(msg.axes) < 8 or len(msg.buttons) < 12:
            return

        self.latest_joy = msg
        self.last_joy_time = time.monotonic()

        share = int(msg.buttons[11])
        view = int(msg.buttons[6])
        a = int(msg.buttons[0])
        b = int(msg.buttons[1])
        y = int(msg.buttons[3])
        lb = int(msg.buttons[4])
        rb = int(msg.buttons[5])

        # View is only a modifier for combo commands.
        # View by itself does not change ARM state.
        if view and not getattr(self, 'last_view', 0):
            self.view_combo_used = False

        # View + LB/RB adjusts Cartesian step.
        # View itself does not change ARM state.
        if view:
            if lb and not self.last_lb:
                self.adjust_speed(-1)

            if rb and not self.last_rb:
                self.adjust_speed(1)

        # System commands are triggered only while View is held.
        if view and not getattr(self, 'view_combo_used', False):
            if a:
                self.view_combo_used = True
                self.request_robot_command(
                    MSG_RECOVER,
                    'Recover',
                )
            elif b:
                self.view_combo_used = True
                self.request_robot_command(
                    MSG_MOVE_ZERO,
                    'Zero',
                )
            elif y:
                self.view_combo_used = True
                self.request_capstone_home()

        # Share remains the normal QP ARM/DISARM button.
        if not view and share and not self.last_share:
            if self.armed or self.arming:
                self.disarm('operator')
            else:
                self.arm()

        # Normal A/B control the Mark7 gripper.
        # View combinations above take priority.
        if not view:
            if a and not self.last_a:
                self.request_gripper(
                    self.gripper_grasp_client,
                    'Grasp',
                )

            if b and not self.last_b:
                self.request_gripper(
                    self.gripper_open_client,
                    'Open',
                )

        self.last_share = share
        self.last_view = view
        self.last_a = a
        self.last_b = b
        self.last_lb = lb
        self.last_rb = rb

    def publish_status(self):
        msg = String()

        if self.armed:
            msg.data = 'ARMED'
        elif self.arming:
            msg.data = 'ARMING'
        else:
            msg.data = 'DISARMED'

        self.status_pub.publish(msg)

    def publish_speed(self):
        msg = Float64()
        msg.data = float(self.linear_step)
        self.speed_pub.publish(msg)

    def adjust_speed(self, direction):
        value = (
            self.linear_step
            + direction * self.linear_step_delta
        )

        value = max(
            self.min_linear_step,
            min(self.max_linear_step, value),
        )

        # Avoid floating-point values such as 3.249999999.
        self.linear_step = round(value, 6)

        speed_mm_s = self.linear_step * self.hz
        scale = self.linear_step / self.max_linear_step

        self.get_logger().warning(
            f'TELEOP SPEED: {self.linear_step:.2f} mm/tick '
            f'(~{speed_mm_s:.1f} mm/s, '
            f'{scale:.0%})'
        )

        self.publish_speed()

    def request_gripper(self, client, label):
        if not client.service_is_ready():
            self.get_logger().error(
                f'Gripper service unavailable: {label}'
            )
            return

        request = Trigger.Request()
        future = client.call_async(request)

        future.add_done_callback(
            lambda f, name=label:
                self.gripper_command_done(f, name)
        )

    def gripper_command_done(self, future, label):
        try:
            response = future.result()

            if response.success:
                self.get_logger().info(
                    f'Gripper {label}: {response.message}'
                )
            else:
                self.get_logger().error(
                    f'Gripper {label} failed: '
                    f'{response.message}'
                )

        except Exception as exc:
            self.get_logger().error(
                f'Gripper {label} service failed: {exc}'
            )

    def transition_pending(self):
        return self.mode_future is not None or self.command_future is not None

    def motion_stopped(self, *, completing_home=False):
        motion = self.indy.get_motion_data()
        # RTDE may omit the optional response on successful reads.
        if 'response' in motion:
            require_sdk_success(motion, 'get_motion_data')
        if completing_home and motion.get('traj_state') in (
            common_msgs.TRAJ_ERROR, common_msgs.TRAJ_CANCELLING,
        ):
            raise RuntimeError('Controller reported a failed or cancelled HOME trajectory')
        return (
            motion['is_in_motion'] is False
            and motion['is_stopping'] is False
            and motion['motion_queue_size'] == 0
        )

    def confirm_teleop_stopped(self, *, completing_home=False):
        state = self.indy.get_control_data()
        if 'response' in state:
            require_sdk_success(state, 'get_control_data')
        mode = state['op_state']
        moving_home = completing_home and mode in (common_msgs.OP_MOVING, common_msgs.TRAJ_MOVING)
        if mode != common_msgs.OP_IDLE and not moving_home:
            raise RuntimeError(f'Controller has not confirmed Idle (op_state={mode})')
        stopped = self.motion_stopped(completing_home=completing_home)
        # The motion flags and controller mode can settle on different samples.
        if moving_home or not stopped:
            if completing_home:
                return False
            raise RuntimeError('Controller has not confirmed idle and stopped')
        self.stop_required = False
        return True

    def clear_auto_arm_request(self):
        self.auto_arm_pending = False
        self.home_deadline = None
        self.home_move_accepted_at = None

    def home_timed_out(self, now):
        if self.home_deadline is None or now < self.home_deadline:
            return False
        self.clear_auto_arm_request()
        self.get_logger().error('HOME timed out; automatic ARM cancelled')
        return True

    def request_capstone_home(self):
        # HOME must run outside TELE_OP.
        # Rearming is scheduled again only after HOME command succeeds.
        if self.transition_pending():
            self.get_logger().warning('Robot command already in progress')
            return
        self.clear_auto_arm_request()
        if not self.indy_service_client.service_is_ready():
            self.get_logger().error('Cannot move HOME: /indy_srv unavailable')
            return

        self.home_deadline = time.monotonic() + HOME_TIMEOUT_S
        if self.armed or self.arming:
            self._set_disarmed_state('capstone home')
        self.stop_required = True

        # First make sure TELE_OP has fully stopped.
        request = IndyService.Request()
        request.data = MSG_TELE_STOP

        self.get_logger().warning(
            'Preparing CAPSTONE HOME...'
        )

        try:
            self.command_future = self.indy_service_client.call_async(request)
            self.command_future.add_done_callback(self.capstone_home_after_stop)
        except Exception as exc:
            self.clear_auto_arm_request()
            self.get_logger().error(f'Could not request TELE_OP stop before HOME: {exc}')

    def capstone_home_after_stop(self, future):
        if self.command_future is not future:
            return
        self.command_future = None
        if self.home_deadline is None or self.home_timed_out(time.monotonic()):
            return
        try:
            response = future.result()

            if not response.success:
                raise RuntimeError(f'Could not stop TELE_OP before HOME: {response.message}')

            self.confirm_teleop_stopped()
            if self.home_timed_out(time.monotonic()):
                return

            self.get_logger().warning(
                'Moving to CAPSTONE HOME: '
                f'{self.capstone_home_joint_deg}'
            )

            result = self.indy.movej(
                jtarget=self.capstone_home_joint_deg,
                vel_ratio=self.capstone_home_vel_ratio,
                acc_ratio=self.capstone_home_acc_ratio,
            )

            require_sdk_success(result, 'movej HOME')
            now = time.monotonic()
            if self.home_timed_out(now):
                return
            if self.auto_arm_enabled and not self.operator_disarmed:
                self.home_move_accepted_at = now
                self.auto_arm_reason = 'CAPSTONE HOME complete'
                self.auto_arm_pending = True
            else:
                self.clear_auto_arm_request()

        except Exception as exc:
            self.clear_auto_arm_request()
            self.get_logger().error(
                f'CAPSTONE HOME failed: {exc}'
            )

    def request_robot_command(self, data, label):
        if self.transition_pending():
            self.get_logger().warning(
                'Robot command already in progress'
            )
            return

        if not self.indy_service_client.service_is_ready():
            self.get_logger().error(
                '/indy_srv is not available'
            )
            return

        # Recover/Zero must not race with active QP TELE_OP.
        self.clear_auto_arm_request()

        if self.armed or self.arming:
            self._set_disarmed_state(
                f'{label.lower()} command'
            )

        self.stop_required = True
        stop_request = IndyService.Request()
        stop_request.data = MSG_TELE_STOP

        self.get_logger().warning(
            f'Preparing {label}: stopping TELE_OP first...'
        )

        try:
            self.command_future = self.indy_service_client.call_async(stop_request)
            self.command_future.add_done_callback(
                lambda future: self.robot_command_after_stop(future, data, label)
            )
        except Exception as exc:
            self.get_logger().error(f'Could not request TELE_OP stop before {label}: {exc}')

    def robot_command_after_stop(self, future, data, label):
        self.command_future = None
        try:
            response = future.result()

            if not response.success:
                self.get_logger().error(
                    f'Could not stop TELE_OP before {label}'
                )
                return

            self.confirm_teleop_stopped()

            request = IndyService.Request()
            request.data = data

            self.get_logger().warning(
                f'Requesting {label}'
            )

            self.command_future = (
                self.indy_service_client.call_async(request)
            )

            self.command_future.add_done_callback(
                lambda done_future, command=label:
                    self.robot_command_done(
                        done_future,
                        command,
                    )
            )

        except Exception as exc:
            self.get_logger().error(
                f'Could not prepare {label}: {exc}'
            )

    def robot_command_done(self, future, label):
        self.command_future = None
        try:
            response = future.result()

            if response.success:
                self.get_logger().warning(
                    f'{label} command accepted'
                )
            else:
                self.get_logger().error(
                    f'{label} failed: {response.message}'
                )

        except Exception as exc:
            self.get_logger().error(
                f'{label} service failed: {exc}'
            )

    def xbox_is_neutral(self):
        joy = self.latest_joy
        return (
            joy is not None
            and self.motion_profile.neutral(joy.axes, joy.buttons)
        )

    def auto_arm_inputs_ready(self):
        now = time.monotonic()
        return (
            self.last_joy_time is not None
            and now - self.last_joy_time <= 0.5
            and self.joint_deg is not None
            and np.all(np.isfinite(self.joint_deg))
            and self.last_joint_time is not None
            and now - self.last_joint_time <= 0.5
            and self.xbox_is_neutral()
        )

    def check_auto_arm(self):
        now = time.monotonic()
        self.home_timed_out(now)
        if self.home_deadline is not None and not self.indy_service_client.service_is_ready():
            self.clear_auto_arm_request()
            self.stop_required = True
            self.get_logger().error('HOME automatic ARM cancelled: /indy_srv unavailable')
            return
        if self.auto_arm_deadline is not None:
            if now >= self.auto_arm_deadline:
                self.disarm('automatic ARM timed out')
            elif not self.indy_service_client.service_is_ready():
                self.disarm('automatic ARM lost /indy_srv')
            return
        if self.auto_arm_enabled and self.auto_arm_pending:
            self.arm(automatic=True)

    def arm(self, *, automatic=False):
        if self.armed or self.arming or self.transition_pending():
            return

        completing_home = self.home_deadline is not None
        if completing_home and not automatic:
            self.get_logger().warning('Cannot arm while HOME completion is pending')
            return
        if automatic and not completing_home and not self.auto_arm_inputs_ready():
            return
        if not automatic and self.joint_deg is None:
            self.get_logger().error(
                'Cannot arm: no /joint_states yet'
            )
            return

        if not automatic and (
            self.last_joint_time is None
            or time.monotonic() - self.last_joint_time > 0.5
        ):
            self.get_logger().error(
                'Cannot arm: stale /joint_states'
            )
            return

        if not self.indy_service_client.service_is_ready():
            if completing_home:
                self.clear_auto_arm_request()
                self.stop_required = True
                self.get_logger().error('HOME automatic ARM cancelled: /indy_srv unavailable')
            elif not automatic:
                self.get_logger().error('Cannot arm: /indy_srv is not available')
            return

        try:
            if not self.confirm_teleop_stopped(completing_home=completing_home):
                return
            if automatic and not self.auto_arm_inputs_ready():
                return
            if completing_home and (
                self.last_joint_time <= self.home_move_accepted_at
                or not np.all(np.abs(self.joint_deg - self.capstone_home_joint_deg) <= 0.5)
            ):
                return
            if self.home_timed_out(time.monotonic()):
                return

            result = self.indy.set_teleop_params(
                smooth_factor=self.teleop_smooth_factor,
                cutoff_freq=self.teleop_cutoff_freq,
                error_gain=self.teleop_error_gain,
            )
            require_sdk_success(result, 'set_teleop_params')
        except Exception as exc:
            if completing_home:
                self.stop_required = True
            if automatic:
                self.clear_auto_arm_request()
            self.get_logger().error(
                f'Cannot arm: {exc}'
            )
            return

        now = time.monotonic()
        if self.home_timed_out(now):
            return
        if automatic:
            if not self.auto_arm_inputs_ready():
                return
            self.auto_arm_deadline = now + AUTO_ARM_TIMEOUT_S
            if completing_home:
                self.auto_arm_deadline = min(self.auto_arm_deadline, self.home_deadline)
            self.get_logger().warning(f'AUTO ARM: {self.auto_arm_reason}')
        self.clear_auto_arm_request()
        self.arming = True
        self.arm_token += 1
        token = self.arm_token

        self.relative_joint.fill(0.0)
        self.motion_profile.reset()

        request = IndyService.Request()
        request.data = MSG_TELE_JOINT_RLT

        self.get_logger().warning(
            'QP TELEOP ARMING...'
        )

        self.stop_required = True
        try:
            self.mode_future = self.indy_service_client.call_async(request)
            self.mode_future.add_done_callback(
                lambda future: self.arm_done(future, token)
            )
        except Exception as exc:
            self._set_disarmed_state('TELE_OP request failed')
            self.get_logger().error(f'Could not request TELE_OP: {exc}')

    def arm_done(self, future, token):
        if self.mode_future is not future:
            return
        self.mode_future = None
        if token != self.arm_token:
            # Share or the automatic timeout cancelled ARM while this request was in flight.
            self.request_teleop_stop()
            return
        if self.auto_arm_deadline is not None and time.monotonic() >= self.auto_arm_deadline:
            self.disarm('automatic ARM timed out')
            return

        try:
            response = future.result()
            if not response.success:
                raise RuntimeError(response.message)
        except Exception as exc:
            self.get_logger().error(f'Could not enter joint-relative TELE_OP: {exc}')
            if self.auto_arm_deadline is not None:
                self.disarm('automatic ARM failed')
            else:
                self._set_disarmed_state('TELE_OP start failed')
            return

        # Do NOT check joint-state freshness here.
        # The official driver may pause its joint-state timer while
        # servicing the TELE_OP transition.
        #
        # Complete ARM after fresh robot state and, for automatic ARM, fresh neutral Joy.
        self.arm_confirmed_at = time.monotonic()
        self.waiting_for_fresh_joint = True

        if self.auto_arm_deadline is not None:
            self.get_logger().info('TELE_OP ready; waiting for fresh /joint_states and neutral Joy')
        else:
            self.get_logger().info('TELE_OP ready; waiting for fresh /joint_states')

    def _set_disarmed_state(self, reason):
        # Invalidate any pending ARM callback immediately.
        self.arm_token += 1
        self.arming = False
        self.waiting_for_fresh_joint = False
        self.auto_arm_deadline = None
        self.arm_confirmed_at = None
        self.armed = False
        self.relative_joint.fill(0.0)
        self.motion_profile.reset()

        self.get_logger().warning(
            f'QP TELEOP DISARMED: {reason}'
        )

    def disarm(self, reason):
        if not self.armed and not self.arming:
            return

        if reason == 'operator':
            self.operator_disarmed = True
        wait_for_arm_reply = self.arming and self.mode_future is not None
        self.clear_auto_arm_request()
        self._set_disarmed_state(reason)
        self.stop_required = True
        if not wait_for_arm_reply:
            self.request_teleop_stop()

    def request_teleop_stop(self):
        if self.indy_service_client.service_is_ready():
            request = IndyService.Request()
            request.data = MSG_TELE_STOP
            try:
                self.mode_future = self.indy_service_client.call_async(request)
                self.mode_future.add_done_callback(self.stop_done)
                return
            except Exception as exc:
                self.get_logger().error(f'Could not request TELE_OP stop: {exc}')
        self.stop_with_sdk()

    def stop_done(self, future):
        self.mode_future = None
        try:
            response = future.result()
            if not response.success:
                raise RuntimeError(response.message)
            self.confirm_teleop_stopped()
        except Exception as exc:
            self.get_logger().error(f'TELE_OP stop could not be verified: {exc}')

    def stop_with_sdk(self):
        try:
            require_sdk_success(self.indy.stop_teleop(), 'stop_teleop')
            if self.transition_pending():
                raise RuntimeError('ROS controller transition is still pending')
            self.confirm_teleop_stopped()
            self.get_logger().info('Controller confirms idle and stopped')
        except Exception as exc:
            self.get_logger().error(f'TELE_OP stop could not be verified: {exc}')

    def control_loop(self):
        if not self.armed:
            return

        now = time.monotonic()

        if (
            self.latest_joy is None
            or self.last_joy_time is None
            or now - self.last_joy_time > 0.5
        ):
            self.disarm('joy timeout')
            return

        if (
            self.joint_deg is None
            or self.last_joint_time is None
            or now - self.last_joint_time > 0.5
        ):
            self.disarm('joint-state timeout')
            return

        joy = self.latest_joy

        # Final operator mapping:
        #
        # Left stick:
        #   forward/back -> Cartesian X
        #   left/right   -> Cartesian Y
        #
        # RT/LT:
        #   up/down      -> Cartesian Z
        #
        # Right stick:
        #   left/right   -> Rz (yaw)
        #
        # D-pad:
        #   left/right   -> Rx
        #   up/down      -> Ry
        #
        # LB/RB:
        #   reserved for View + speed adjustment

        try:
            translation, rotation = self.motion_profile.update(
                joy.axes, self.linear_step
            )
        except ValueError as exc:
            self.get_logger().error(
                f"Invalid Xbox input: {exc}"
            )
            self.disarm("invalid Xbox input")
            return

        if (
            np.linalg.norm(translation) < 1e-6
            and np.linalg.norm(rotation) < 1e-6
        ):
            return

        commanded_joint = (
            self.origin_joint + self.relative_joint
        )

        try:
            step = qp_step(
                commanded_joint,
                translation,
                rotation_rad=rotation,
                control_hz=self.hz,
                soft_margin_deg=self.soft_margin,
                max_joint_speed_deg_s=self.joint_speed,
                orientation_weight=self.orientation_weight,
                centering_weight=self.centering_weight,
                damping=self.damping,
            )

        except Exception as exc:
            self.get_logger().error(
                f'QP failed: {exc}'
            )
            self.disarm('QP error')
            return

        candidate_relative = (
            self.relative_joint + step
        )

        candidate_joint = (
            self.origin_joint + candidate_relative
        )

        # Final hard sanity check before sending.
        if np.any(candidate_joint < JOINT_MIN_DEG):
            self.disarm('joint minimum guard')
            return

        if np.any(candidate_joint > JOINT_MAX_DEG):
            self.disarm('joint maximum guard')
            return

        # Enforce the configured maximum joint step.
        if np.max(np.abs(step)) > (
            self.joint_speed / self.hz + 1e-6
        ):
            self.disarm('joint step guard')
            return

        try:
            result = self.indy.movetelej_rel(
                jpos=candidate_relative.tolist(),
                vel_ratio=self.vel_ratio,
                acc_ratio=self.acc_ratio,
            )
            require_sdk_success(result, 'movetelej_rel')

        except Exception as exc:
            self.get_logger().error(
                f'movetelej_rel failed: {exc}'
            )
            self.disarm('controller error')
            return

        self.relative_joint = candidate_relative

    def shutdown(self):
        self.clear_auto_arm_request()

        if self.armed or self.arming:
            self._set_disarmed_state('node shutdown')
        else:
            # Invalidate an ARM callback that may still be pending.
            self.arm_token += 1
            self.arming = False
            self.waiting_for_fresh_joint = False
            self.armed = False
            self.relative_joint.fill(0.0)
            self.motion_profile.reset()

        if self.stop_required:
            self.stop_with_sdk()


def main(args=None):
    rclpy.init(args=args)

    node = None
    try:
        node = QPTeleop()
        rclpy.spin(node)
    except (KeyboardInterrupt, ExternalShutdownException):
        pass
    finally:
        try:
            if node is not None:
                node.shutdown()
                node.destroy_node()
        finally:
            rclpy.try_shutdown()


if __name__ == '__main__':
    main()
