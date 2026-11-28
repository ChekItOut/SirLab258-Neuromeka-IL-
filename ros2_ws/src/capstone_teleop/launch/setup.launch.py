from launch import LaunchDescription
from launch.actions import (
    DeclareLaunchArgument,
    IncludeLaunchDescription,
)
from launch.launch_description_sources import PythonLaunchDescriptionSource
from launch.substitutions import LaunchConfiguration, PathJoinSubstitution
from launch_ros.substitutions import FindPackageShare

from capstone_teleop.device_config import load_devices


def include_launch(name, arguments):
    return IncludeLaunchDescription(
        PythonLaunchDescriptionSource(
            PathJoinSubstitution([
                FindPackageShare('capstone_teleop'),
                'launch',
                name,
            ])
        ),
        launch_arguments=arguments.items(),
    )


def generate_launch_description():
    indy_ip = LaunchConfiguration('indy_ip')

    return LaunchDescription([
        DeclareLaunchArgument(
            'indy_ip',
            default_value=load_devices()['indy_ip'],
            description='Indy7 controller IP',
        ),

        include_launch(
            'indy.launch.py',
            {'indy_ip': indy_ip},
        ),

        include_launch(
            'grip.launch.py',
            {},
        ),

        include_launch(
            'xbox.launch.py',
            {'indy_ip': indy_ip},
        ),
    ])
