import re

from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument, GroupAction, IncludeLaunchDescription
from launch.actions import LogInfo, OpaqueFunction
from launch.conditions import IfCondition
from launch.launch_description_sources import PythonLaunchDescriptionSource
from launch.substitutions import LaunchConfiguration, PathJoinSubstitution
from launch_ros.actions import Node
from launch_ros.substitutions import FindPackageShare

from capstone_teleop.device_config import load_devices


CAMERA_OPTIONS = {
    'depth': ('enable_depth', LaunchConfiguration('depth'), 'Enable the depth stream'),
    'color_profile': ('rgb_camera.color_profile', '0,0,0', 'RGB width x height x FPS'),
    'depth_profile': ('depth_module.depth_profile', '0,0,0', 'Depth width x height x FPS'),
    'auto_exposure': ('rgb_camera.enable_auto_exposure', 'true', 'RGB auto exposure'),
    'depth_auto_exposure': (
        'depth_module.enable_auto_exposure', 'true', 'Depth auto exposure',
    ),
    'align_depth': ('align_depth.enable', 'false', 'Align depth to RGB coordinates'),
    'sync': ('enable_sync', 'false', 'Synchronize this camera’s RGB and depth frames'),
    'rgbd': ('enable_rgbd', 'false', 'Publish the combined RGBD topic'),
}
CAMERAS = ('cam1', 'cam2')
BOOL_VALUES = ['true', 'false']


def validate_camera_selection(context):
    serials = set()
    for name in CAMERAS:
        if LaunchConfiguration(f'use_{name}').perform(context) == 'false':
            continue

        serial = LaunchConfiguration(f'{name}_serial').perform(context)
        if not re.fullmatch(r'_?[0-9]+', serial):
            raise ValueError(f'{name}_serial must be a numeric D435 serial')
        serial = serial.removeprefix('_')
        if serial in serials:
            raise ValueError(f'Duplicate camera serial: {serial}')
        serials.add(serial)
        # RealSense rs_launch.py expects an underscore before numeric serials.
        context.launch_configurations[f'{name}_serial'] = f'_{serial}'

        def enabled(option):
            return LaunchConfiguration(f'{name}_{option}').perform(context) == 'true'

        if enabled('align_depth') and not enabled('depth'):
            raise ValueError(f'{name}_align_depth requires {name}_depth:=true')
        if enabled('rgbd') and not all(enabled(option) for option in ('depth', 'align_depth', 'sync')):
            raise ValueError(f'{name}_rgbd requires depth, align_depth and sync for {name}')

    if not serials:
        raise ValueError('Select at least one camera with use_cam1 or use_cam2')


def set_depth_exposure_override(context, overrides):
    serial = LaunchConfiguration('serial_no').perform(context).removeprefix('_')
    if serial in overrides:
        context.launch_configurations['depth_module.exposure'] = overrides[serial]


def include_camera(name, exposure_overrides):
    configurations = {
        'camera_name': name,
        'camera_namespace': LaunchConfiguration(f'{name}_namespace'),
        'serial_no': LaunchConfiguration(f'{name}_serial'),
        'initial_reset': 'false',
        'enable_color': 'true',
    }
    for option, (parameter, _, _) in CAMERA_OPTIONS.items():
        configurations[parameter] = LaunchConfiguration(f'{name}_{option}')

    return GroupAction(
        scoped=True,
        forwarding=False,
        launch_configurations=configurations,
        condition=IfCondition(LaunchConfiguration(f'use_{name}')),
        actions=[
            OpaqueFunction(function=set_depth_exposure_override, args=[exposure_overrides]),
            IncludeLaunchDescription(
                PythonLaunchDescriptionSource(
                    PathJoinSubstitution([
                        FindPackageShare('realsense2_camera'), 'launch', 'rs_launch.py',
                    ])
                ),
            ),
        ],
    )


def show_camera_previews(context):
    if not (context.environment.get('DISPLAY') or context.environment.get('WAYLAND_DISPLAY')):
        return [LogInfo(msg='Camera preview skipped: no DISPLAY or WAYLAND_DISPLAY. '
                            'Camera streams are still enabled.')]

    return [
        Node(
            package='image_tools',
            executable='showimage',
            namespace=LaunchConfiguration(f'{name}_namespace'),
            name=f'{name}_preview',
            remappings=[('image', f'{name}/color/image_raw')],
            parameters=[{'reliability': 'reliable'}],
            condition=IfCondition(LaunchConfiguration(f'use_{name}')),
        )
        for name in CAMERAS
    ]


def generate_launch_description():
    devices = load_devices()
    exposure_overrides = devices.get('depth_exposure_overrides', {})
    arguments = [
        DeclareLaunchArgument('depth', default_value='false', choices=BOOL_VALUES,
                              description='Depth default for both cameras'),
        DeclareLaunchArgument('show_camera', default_value='true', choices=BOOL_VALUES,
                              description='Show RGB previews when a graphical session is available'),
    ]
    for name in CAMERAS:
        arguments.extend([
            DeclareLaunchArgument(f'use_{name}', default_value='true', choices=BOOL_VALUES),
            DeclareLaunchArgument(f'{name}_serial', default_value=devices[f'{name}_serial']),
            DeclareLaunchArgument(f'{name}_namespace', default_value=devices['camera_namespace']),
        ])
        for option, (_, default, description) in CAMERA_OPTIONS.items():
            choices = None if option.endswith('_profile') else BOOL_VALUES
            arguments.append(DeclareLaunchArgument(
                f'{name}_{option}', default_value=default, choices=choices,
                description=description,
            ))

    return LaunchDescription([
        *arguments,
        OpaqueFunction(function=validate_camera_selection),
        *(include_camera(name, exposure_overrides) for name in CAMERAS),
        OpaqueFunction(function=show_camera_previews,
                       condition=IfCondition(LaunchConfiguration('show_camera'))),
    ])
