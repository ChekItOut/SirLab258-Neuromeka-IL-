"""Check the arguments of the official camera node without starting a launch service."""

from pathlib import Path

import pytest
from ament_index_python.packages import get_package_share_directory
from launch import LaunchContext
from launch.actions import LogInfo, OpaqueFunction
from launch.launch_description_sources import PythonLaunchDescriptionSource
from launch.utilities import normalize_to_list_of_substitutions, perform_substitutions
import launch_ros.actions
from launch_ros.utilities import evaluate_parameters, normalize_parameters

from capstone_teleop.device_config import load_devices


@pytest.fixture
def camera_nodes(monkeypatch):
    def get_nodes(display=None, **options):
        streams, previews, messages = [], [], []
        monkeypatch.delenv('DISPLAY', raising=False)
        monkeypatch.delenv('WAYLAND_DISPLAY', raising=False)
        if display:
            monkeypatch.setenv(display, 'capstone-test-display')
        context = LaunchContext()
        context.launch_configurations.update(options)

        def resolve(value):
            return perform_substitutions(context, normalize_to_list_of_substitutions(value))

        def capture(**kwargs):
            parameters = evaluate_parameters(
                context, normalize_parameters(kwargs['parameters'])
            )[0]
            namespace, name = resolve(kwargs['namespace']), resolve(kwargs['name'])
            if kwargs['package'] == 'image_tools':
                assert kwargs['executable'] == 'showimage'
                condition = kwargs['condition']
                if condition.evaluate(context):
                    previews.append((namespace, name, kwargs['remappings'], parameters))
            else:
                assert kwargs['package'] == 'realsense2_camera'
                streams.append((namespace, name, parameters))
            return OpaqueFunction(function=lambda context: None)

        def capture_log(*, msg):
            messages.append(msg)
            return LogInfo(msg=msg)

        def visit(entity):
            for child in entity.visit(context) or ():
                visit(child)

        monkeypatch.setattr(launch_ros.actions, 'Node', capture)
        monkeypatch.setattr(launch_ros.actions, 'LifecycleNode', capture)
        monkeypatch.setattr('launch.actions.LogInfo', capture_log)
        launch_file = (
            Path(get_package_share_directory('capstone_teleop')) / 'launch' / 'camera.launch.py'
        )
        visit(PythonLaunchDescriptionSource(str(launch_file)).get_launch_description(context))
        return streams, previews, messages

    return get_nodes


def test_default_two_rgb_streams(camera_nodes):
    nodes, previews, messages = camera_nodes()
    devices = load_devices()
    assert [name for _, name, _ in nodes] == ['cam1', 'cam2']
    for namespace, name, params in nodes:
        assert namespace == devices['camera_namespace']
        assert params['serial_no'] == f"_{devices[f'{name}_serial']}"
    assert all(params['enable_color'] is True for _, _, params in nodes)
    assert all(params['enable_depth'] is False for _, _, params in nodes)
    assert not previews
    assert any('preview skipped' in message for message in messages)


@pytest.mark.parametrize('selected, disabled', [('cam1', 'cam2'), ('cam2', 'cam1')])
def test_single_camera_accepts_depth(camera_nodes, selected, disabled):
    nodes, previews, _ = camera_nodes(display='WAYLAND_DISPLAY', **{
        f'use_{disabled}': 'false', 'depth': 'true', f'{selected}_namespace': '/workbench/cameras',
    })
    [(namespace, name, params)] = nodes
    assert (namespace, name) == ('/workbench/cameras', selected)
    assert params['enable_depth'] is True
    assert params['enable_sync'] is False
    assert params['enable_rgbd'] is False
    assert previews == [
        (namespace, f'{name}_preview', [('image', f'{name}/color/image_raw')],
         {'reliability': 'reliable'}),
    ]


def test_camera_settings_are_isolated(camera_nodes):
    nodes, previews, _ = camera_nodes(
        display='DISPLAY',
        depth='true',
        cam1_depth='false',
        cam1_color_profile='640x480x30',
        cam1_auto_exposure='false',
        cam2_color_profile='1280x720x30',
        cam2_depth_profile='848x480x30',
        cam2_namespace='workbench',
        cam2_align_depth='true',
        cam2_sync='true',
        cam2_rgbd='true',
        initial_reset='true',
    )
    (_, _, cam1), (namespace, _, cam2) = nodes
    assert namespace == 'workbench'
    assert cam1['enable_depth'] is False
    assert cam1['enable_rgbd'] is False
    assert cam1['rgb_camera.color_profile'] == '640x480x30'
    assert cam1['rgb_camera.enable_auto_exposure'] is False
    assert cam2['enable_depth'] is True
    assert cam2['rgb_camera.color_profile'] == '1280x720x30'
    assert cam2['depth_module.depth_profile'] == '848x480x30'
    assert cam2['rgb_camera.enable_auto_exposure'] is True
    assert cam2['enable_rgbd'] and cam2['enable_sync'] and cam2['align_depth.enable']
    assert cam1['initial_reset'] is False and cam2['initial_reset'] is False
    assert previews == [
        (namespace, f'{name}_preview', [('image', f'{name}/color/image_raw')],
         {'reliability': 'reliable'})
        for namespace, name, _ in nodes
    ]


def test_preview_can_be_disabled_with_a_display(camera_nodes):
    nodes, previews, messages = camera_nodes(display='DISPLAY', show_camera='false')
    assert len(nodes) == 2
    assert not previews
    assert not any('preview skipped' in message for message in messages)


def test_exposure_type_follows_the_serial(camera_nodes):
    devices = load_devices()
    for options, expected_types in [
        ({}, (int, float)),
        ({'cam1_serial': devices['cam2_serial'], 'cam2_serial': devices['cam1_serial']},
         (float, int)),
        ({'cam2_serial': '123456789012'}, (int, int)),
    ]:
        nodes, _, _ = camera_nodes(depth='true', **options)
        for (_, _, parameters), expected_type in zip(nodes, expected_types, strict=True):
            exposure = parameters['depth_module.exposure']
            assert type(exposure) is expected_type and exposure == 8500
            assert parameters['depth_module.enable_auto_exposure'] is True


def test_duplicate_serial_fails_before_including_camera_nodes(camera_nodes):
    with pytest.raises(ValueError, match='Duplicate camera serial'):
        camera_nodes(cam2_serial=f"_{load_devices()['cam1_serial']}")
