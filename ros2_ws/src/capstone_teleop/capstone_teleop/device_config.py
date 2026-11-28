from pathlib import Path

from ament_index_python.packages import get_package_share_directory
import yaml


def load_devices():
    path = Path(get_package_share_directory('capstone_teleop')) / 'config' / 'devices.yaml'
    with path.open(encoding='utf-8') as config:
        return yaml.safe_load(config)
