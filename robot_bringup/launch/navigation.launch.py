"""AMCL on a saved map + Nav2, slowed down for carrying goods (TurtleBot 4, Humble).

    ros2 launch robot_bringup navigation.launch.py map:=$HOME/maps/lab.yaml
    ros2 launch robot_bringup navigation.launch.py map:=$HOME/maps/lab.yaml \
        max_speed:=0.2 robot_radius:=0.22 rviz:=true

Uses turtlebot4_navigation's localization.launch.py and nav2.launch.py; the Nav2
parameters are TurtleBot 4's own nav2.yaml with lower speed limits (robot_bringup/
nav_params.py), written to ~/.ros/robot_bringup/nav2_limited.yaml. AMCL uses TB4's
localization.yaml with more particles, a smaller turn step and laser_min_range 0.18
(~/.ros/robot_bringup/localization_tuned.yaml; amcl_tune:=false keeps it as is, and a
file given as localization_params:= is used unchanged). After start, give the
robot's position once: station_marker_gui ("Robot ở trạm" / I), demo.launch.py
initial_station:=A, or 2D Pose Estimate in RViz.
"""

import os

from launch import LaunchDescription
from launch.actions import (DeclareLaunchArgument, IncludeLaunchDescription, LogInfo,
                            OpaqueFunction, TimerAction)
from launch.launch_description_sources import PythonLaunchDescriptionSource
from launch.substitutions import EnvironmentVariable, LaunchConfiguration, PathJoinSubstitution

from robot_bringup import nav_params as nav


def include(package, launch_file, arguments):
    from ament_index_python.packages import get_package_share_directory
    path = os.path.join(get_package_share_directory(package), 'launch', launch_file)
    return IncludeLaunchDescription(PythonLaunchDescriptionSource(path),
                                    launch_arguments=list(arguments.items()))


def robot_namespace(value):
    """'/robot2' (TurtleBot 4's launch files want the leading slash: localization and slam
    put it straight into RewrittenYaml(root_key=...)), or '' for none."""
    text = str(value or '').strip().strip('/')
    return '' if text.lower() in ('', 'none') else '/' + text


def setup(context):
    get = lambda name: LaunchConfiguration(name).perform(context)  # noqa: E731
    map_yaml = os.path.abspath(os.path.expanduser(get('map')))
    if not os.path.isfile(map_yaml):
        # fail the launch: a silent "nothing started" looked like Nav2 hanging
        raise RuntimeError(f'[robot_bringup] KHÔNG THẤY MAP {map_yaml}: lưu map trước '
                           '(station_marker_gui, phím M) hoặc sửa map:=')
    source = get('nav2_params')
    source = nav.tb4_nav2_yaml() if source in ('', 'default') else os.path.expanduser(source)
    target = os.path.expanduser('~/.ros/robot_bringup/nav2_limited.yaml')
    ns = robot_namespace(get('namespace'))
    # people's personal space as a costmap layer (proxemics_node must run: demo.launch.py
    # proxemics:=true starts both)
    prox = f'{ns}/proxemics_grid' if get('proxemics').lower() == 'true' else None
    changed = nav.write_limited(
        source, target, proxemics_topic=prox, max_speed=nav.optional_float(get('max_speed')),
        max_turn=nav.optional_float(get('max_turn')),
        max_accel=nav.optional_float(get('max_accel')),
        max_turn_accel=nav.optional_float(get('max_turn_accel')),
        robot_radius=nav.optional_float(get('robot_radius')),
        inflation_radius=nav.optional_float(get('inflation_radius')))
    sim = get('use_sim_time')
    loc_args = {'map': map_yaml, 'use_sim_time': sim}
    nav_args = {'params_file': target, 'use_sim_time': sim}
    if ns:
        loc_args['namespace'] = nav_args['namespace'] = ns
    amcl_note = 'AMCL: localization.yaml của TB4'
    if get('localization_params') not in ('', 'default'):
        loc_args['params'] = os.path.expanduser(get('localization_params'))
        amcl_note = 'AMCL: ' + loc_args['params']
    elif get('amcl_tune').lower() != 'false':
        loc_target = os.path.expanduser('~/.ros/robot_bringup/localization_tuned.yaml')
        particles = nav.optional_float(get('amcl_max_particles'))
        amcl_changed = nav.write_amcl(
            nav.tb4_localization_yaml(), loc_target,
            max_particles=int(particles) if particles else nav.AMCL_MAX_PARTICLES)
        loc_args['params'] = loc_target
        amcl_note = f'AMCL {loc_target}: ' + (', '.join(amcl_changed) or 'không đổi')
    actions = [
        LogInfo(msg=f'[robot_bringup] map {map_yaml}; Nav2 {target}: ' + ', '.join(changed)),
        LogInfo(msg='[robot_bringup] ' + amcl_note),
        include('turtlebot4_navigation', 'localization.launch.py', loc_args),
        # Nav2 a moment later, once the map server and AMCL are up
        TimerAction(period=3.0, actions=[include('turtlebot4_navigation', 'nav2.launch.py',
                                                 nav_args)]),
    ]
    if get('rviz').lower() == 'true':
        actions.append(include('turtlebot4_viz', 'view_robot.launch.py', {}))
    return actions


def generate_launch_description():
    return LaunchDescription([
        DeclareLaunchArgument('map', default_value=PathJoinSubstitution(
            [EnvironmentVariable('HOME'), 'maps', 'lab.yaml']),
            description='Map .yaml đã lưu'),
        DeclareLaunchArgument('max_speed', default_value=str(nav.DEFAULT_MAX_SPEED),
                              description='Tốc độ tối đa (m/s); TurtleBot 4 gốc 0.26'),
        DeclareLaunchArgument('max_turn', default_value=str(nav.DEFAULT_MAX_TURN),
                              description='Tốc độ quay tối đa (rad/s); gốc 1.0'),
        DeclareLaunchArgument('max_accel', default_value=str(nav.DEFAULT_MAX_ACCEL),
                              description='Gia tốc/phanh tối đa m/s² (TB4 gốc 2,5)'),
        DeclareLaunchArgument('max_turn_accel', default_value=str(nav.DEFAULT_MAX_TURN_ACCEL),
                              description='Gia tốc xoay tối đa rad/s² (TB4 gốc 3,2)'),
        DeclareLaunchArgument('robot_radius', default_value='none',
                              description='Bán kính robot kể cả khay (m); none = 0.175 gốc'),
        DeclareLaunchArgument('inflation_radius', default_value='none',
                              description='Vùng đệm quanh vật cản (m); none = 0.45 gốc'),
        DeclareLaunchArgument('nav2_params', default_value='default',
                              description='nav2.yaml gốc; default = của turtlebot4_navigation'),
        DeclareLaunchArgument('localization_params', default_value='default',
                              description='localization.yaml (AMCL); default = của TB4'),
        DeclareLaunchArgument('amcl_tune', default_value='true',
                              description='AMCL: nhiều hạt hơn, update_min_a 0.1, '
                                          'laser_min_range 0.18 (false = TB4 gốc)'),
        DeclareLaunchArgument('amcl_max_particles', default_value=str(nav.AMCL_MAX_PARTICLES),
                              description='Số hạt AMCL tối đa (TB4 gốc 2000)'),
        DeclareLaunchArgument('use_sim_time', default_value='false'),
        DeclareLaunchArgument('proxemics', default_value='false',
                              description='Lớp vùng riêng quanh người trong costmap (cần '
                                          'proxemics_node chạy)'),
        DeclareLaunchArgument('namespace', default_value=EnvironmentVariable(
            'ROBOT_NAMESPACE', default_value=''),
            description='Namespace của robot, vd. /robot2; mặc định $ROBOT_NAMESPACE, '
                        'none = không có'),
        DeclareLaunchArgument('rviz', default_value='false', description='Mở RViz'),
        OpaqueFunction(function=setup),
    ])
