from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument
from launch.substitutions import LaunchConfiguration, PathJoinSubstitution
from launch_ros.actions import Node
from launch_ros.parameter_descriptions import ParameterValue
from launch_ros.substitutions import FindPackageShare

from capstone_teleop.device_config import load_devices


def generate_launch_description():
    indy_ip = LaunchConfiguration('indy_ip')

    teleop_config = PathJoinSubstitution([
        FindPackageShare('capstone_teleop'),
        'config',
        'indy7.yaml',
    ])

    return LaunchDescription([
        DeclareLaunchArgument(
            'indy_ip',
            default_value=load_devices()['indy_ip'],
            description='Indy7 controller IP',
        ),

        DeclareLaunchArgument(
            'auto_arm',
            default_value='true',
            choices=['true', 'false'],
            description='Automatically arm at startup and after verified Home',
        ),

        Node(
            package='joy',
            executable='joy_node',
            name='joy_node',
            output='screen',
        ),

        Node(
            package='capstone_teleop',
            executable='qp_teleop',
            name='qp_teleop',
            output='screen',
            parameters=[
                teleop_config,
                {
                    'indy_ip': indy_ip,
                    'auto_arm': ParameterValue(LaunchConfiguration('auto_arm'), value_type=bool),
                },
            ],
        ),

        Node(
            package='capstone_teleop',
            executable='teleop_gui',
            name='teleop_gui',
            output='screen',
        ),
    ])
