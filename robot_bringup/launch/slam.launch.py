"""Draw a map (SLAM) on the TurtleBot 4 (Humble).

    ros2 launch robot_bringup slam.launch.py
    ros2 run voice_person_perception station_marker_gui --ros-args -p file:=$DEST

Uses config/slam_clean.yaml (shorter lidar range, more frequent scan matching, stricter
loop closure) unless slam_params:=default. Drive slowly and turn slowly; come back to
the start so the loop closes. Save the map and mark the stations in station_marker_gui,
then switch to Nav2 with its "Chạy Nav2" button (or navigation.launch.py map:=...).
"""

import os

from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument, IncludeLaunchDescription, OpaqueFunction
from launch.launch_description_sources import PythonLaunchDescriptionSource
from launch.substitutions import EnvironmentVariable, LaunchConfiguration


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
    args = {'sync': get('sync'), 'use_sim_time': get('use_sim_time')}
    ns = robot_namespace(get('namespace'))
    if ns:
        args['namespace'] = ns                       # TurtleBot 4 started with a namespace
    params = get('slam_params')
    if params == 'clean':
        from ament_index_python.packages import get_package_share_directory
        params = os.path.join(get_package_share_directory('robot_bringup'), 'config',
                              'slam_clean.yaml')
    if params not in ('', 'default'):
        args['params'] = os.path.expanduser(params)
    actions = [include('turtlebot4_navigation', 'slam.launch.py', args)]
    if get('rviz').lower() == 'true':
        actions.append(include('turtlebot4_viz', 'view_robot.launch.py', {}))
    return actions


def generate_launch_description():
    return LaunchDescription([
        DeclareLaunchArgument('sync', default_value='true',
                              description='true: chính xác hơn; false: nhẹ máy hơn'),
        DeclareLaunchArgument('slam_params', default_value='clean',
                              description='clean = config/slam_clean.yaml (ít nhiễu); '
                                          'default = của turtlebot4_navigation; hoặc đường dẫn'),
        DeclareLaunchArgument('use_sim_time', default_value='false'),
        DeclareLaunchArgument('namespace', default_value=EnvironmentVariable(
            'ROBOT_NAMESPACE', default_value=''),
            description='Namespace của robot, vd. /robot2; mặc định $ROBOT_NAMESPACE, '
                        'none = không có'),
        DeclareLaunchArgument('rviz', default_value='false', description='Mở RViz'),
        OpaqueFunction(function=setup),
    ])
