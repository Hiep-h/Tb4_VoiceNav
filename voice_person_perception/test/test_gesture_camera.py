"""gesture_camera of perception.launch.py: which picture the hand gestures are read from."""

import importlib.util
import os
import sys
import types

import pytest


def load_launch():
    for name in ('launch', 'launch.actions', 'launch.conditions', 'launch.substitutions',
                 'launch_ros', 'launch_ros.actions', 'launch_ros.parameter_descriptions'):
        mod = sys.modules.setdefault(name, types.ModuleType(name))
        for attr in ('LaunchDescription', 'DeclareLaunchArgument', 'OpaqueFunction',
                     'IfCondition', 'EnvironmentVariable', 'LaunchConfiguration', 'Node',
                     'PythonExpression', 'ParameterValue'):
            if not hasattr(mod, attr):
                setattr(mod, attr, object)
    path = os.path.join(os.path.dirname(__file__), '..', 'launch', 'perception.launch.py')
    spec = importlib.util.spec_from_file_location('perception_launch', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


OAKD = '/oakd/rgb/preview/image_raw'


def test_robot_camera_is_shared_with_the_person_detector():
    m = load_launch()
    assert m.gesture_source('robot', OAKD, 'robot2') == (OAKD, 'robot2', None)


def test_webcam_is_a_camera_of_its_own_never_namespaced():
    m = load_launch()
    assert m.gesture_source('webcam', OAKD, 'robot2') == (m.GESTURE_CAM_TOPIC, 'none', 0)
    assert m.gesture_source('webcam:1', OAKD, '')[2] == 1


def test_other_topic_as_given():
    m = load_launch()
    assert m.gesture_source('/usb_cam/image_raw', OAKD, 'robot2') == \
        ('/usb_cam/image_raw', 'none', None)
    with pytest.raises(ValueError):
        m.gesture_source('phone', OAKD, '')
