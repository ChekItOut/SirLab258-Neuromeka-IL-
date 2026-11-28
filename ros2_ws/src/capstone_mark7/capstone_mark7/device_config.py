from pathlib import Path

from ament_index_python.packages import get_package_share_directory
import yaml


def config_path():
    return Path(get_package_share_directory('capstone_mark7')) / 'config' / 'mark7.yaml'


def default_device():
    with config_path().open(encoding='utf-8') as config:
        return yaml.safe_load(config)['mark7_node']['ros__parameters']['device']
