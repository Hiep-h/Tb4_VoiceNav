"""The whole delivery demo in Gazebo (Ignition Fortress, TurtleBot 4 simulator), on the
lab's own map and stations, with virtual people: Nav2 (+ proxemics layer), Mission
Manager, web, voice from the laptop's microphone, metrics.

    sudo apt install ros-humble-turtlebot4-simulator          # once
    # ready-made TurtleBot 4 warehouse world + its map + stations S, A-D: nothing to prepare
    ros2 launch mission_manager sim.launch.py world:=warehouse
    # the lab's own map: walls raised 0.5 m from the 2D map (no 3D scan needed)
    ros2 launch mission_manager sim.launch.py map:=$HOME/maps/lab.yaml stations_file:=$DEST
    # the baseline for comparison: no personal space, the robot only stops for people
    ros2 launch mission_manager sim.launch.py map:=... stations_file:=$DEST proxemics:=false
    # own scenario (map_to_world writes the automatic one next to the world to start from)
    ros2 launch mission_manager sim.launch.py ... people:=$HOME/maps/sim/nguoi.yaml

What it does:
1. map_to_world: map + people -> ~/maps/sim/<map>_sim.sdf (walls 0.5 m from the
   occupied cells, walking people = actors, standing people = cylinders); with
   world:=warehouse|depot|maze: TB4's own world + map, only the people added.
2. Gazebo + TurtleBot 4 Standard spawned ON the dock, 0.4 m behind station S facing it,
   so "Về sạc" / Undock work as on the real robot (needs station S in the stations file;
   otherwise x/y/yaw).
3. After initialpose_delay_s: /initialpose = the spawn pose (no need for RViz).
4. demo.launch.py with use_sim_time, person:=false (sim_people reports the people as
   the camera would), proxemics on/off.
5. hri_metrics (metrics:=true) logs to ~/hri_runs with label proxemics / stop_only;
   compare with `ros2 run robot_bringup hri_eval`.
Walking actors have no collision in Gazebo, so the lidar does not see them: only the
"camera" (sim_people) does, as on the real robot when the lidar is lower than the legs.
"""

import math
import os
from pathlib import Path

from launch import LaunchDescription
from launch.actions import (DeclareLaunchArgument, ExecuteProcess, IncludeLaunchDescription,
                            OpaqueFunction, SetEnvironmentVariable, TimerAction)
from launch.launch_description_sources import PythonLaunchDescriptionSource
from launch_ros.actions import Node


BUILTIN = ('warehouse', 'depot', 'maze')     # worlds of turtlebot4_ignition_bringup


def _share(pkg):
    from ament_index_python.packages import get_package_share_directory
    return get_package_share_directory(pkg)


def _launch(pkg, name, args):
    return IncludeLaunchDescription(
        PythonLaunchDescriptionSource(os.path.join(_share(pkg), 'launch', name)),
        launch_arguments=[(k, str(v)) for k, v in args.items()])


def _setup(context):
    from robot_bringup import map_to_world
    get = lambda name: context.launch_configurations[name]  # noqa: E731
    exp = lambda path: os.path.expanduser(path)  # noqa: E731
    world_dir = exp(get('world_dir'))
    tb4, create = _share('turtlebot4_ignition_bringup'), _share('irobot_create_ignition_bringup')
    world = get('world').strip().lower()
    base = []
    if world in BUILTIN:
        # TurtleBot 4's own world: its map from turtlebot4_navigation, our stations
        map_yaml = os.path.join(_share('turtlebot4_navigation'), 'maps', world + '.yaml')
        stations = get('stations_file')
        if stations in ('', 'auto'):
            stations = os.path.join(_share('robot_bringup'), 'config',
                                    f'sim_{world}_stations.yaml')
            if not os.path.isfile(stations):
                raise RuntimeError(f'Chưa có file trạm cho world {world}: cho stations_file:=')
        base = ['--base-world', os.path.join(tb4, 'worlds', world + '.sdf')]
        name, file_stem = world, world + '_hri'      # the world keeps its name
    else:
        map_yaml, stations = exp(get('map')), get('stations_file')
        if stations in ('', 'auto'):
            raise RuntimeError('Map riêng cần stations_file:=$DEST (file trạm có S)')
        name = file_stem = Path(map_yaml).stem + '_sim'
    stations = exp(stations)
    sdf = os.path.join(world_dir, file_stem + '.sdf')
    people_yaml = os.path.join(world_dir, file_stem + '_people.yaml')
    argv = [map_yaml, '--out', sdf, '--stations', stations, '--people-out', people_yaml] + base
    if get('people').lower() not in ('', 'auto', 'none'):
        argv += ['--people', exp(get('people'))]
    if get('people').lower() == 'none':
        argv += ['--no-people']
    map_to_world.main(argv)

    if get('x').lower() == 'auto':
        spawn = map_to_world.dock_spawn(stations)
        if spawn is None:
            raise RuntimeError(f'{stations} chưa có trạm S: đánh dấu S hoặc cho x:= y:= yaw:=')
    else:
        spawn = (float(get('x')), float(get('y')), float(get('yaw')))
    x, y, yaw = spawn

    resources = ':'.join([world_dir, os.path.join(tb4, 'worlds'), os.path.join(create, 'worlds'),
                          str(Path(_share('turtlebot4_description')).parent),
                          str(Path(_share('irobot_create_description')).parent)])
    gui_plugins = ':'.join([os.path.join(_share('turtlebot4_ignition_gui_plugins'), 'lib'),
                            os.path.join(_share('irobot_create_ignition_plugins'), 'lib')])
    gui = os.path.join(tb4, 'gui', 'standard', 'gui.config')
    ign_args = f'{sdf} -r -v 2 --gui-config {gui}' if get('gazebo_gui') == 'true' \
        else f'{sdf} -r -s -v 2'
    proxemics = get('proxemics').lower() == 'true'
    label = get('label') or ('proxemics' if proxemics else 'stop_only')
    qz, qw = math.sin(yaw / 2), math.cos(yaw / 2)
    pose = ('{header: {frame_id: map}, pose: {pose: {position: {x: %.3f, y: %.3f}, '
            'orientation: {z: %.4f, w: %.4f}}, covariance: [0.04, 0, 0, 0, 0, 0, 0, 0.04, '
            '0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, '
            '0.02]}}' % (x, y, qz, qw))
    sim_time = {'use_sim_time': True}
    actions = [
        SetEnvironmentVariable('IGN_GAZEBO_RESOURCE_PATH', resources),
        SetEnvironmentVariable('IGN_GUI_PLUGIN_PATH', gui_plugins),
        _launch('ros_ign_gazebo', 'ign_gazebo.launch.py', {'ign_args': ign_args}),
        Node(package='ros_gz_bridge', executable='parameter_bridge', name='clock_bridge',
             arguments=['/clock@rosgraph_msgs/msg/Clock[ignition.msgs.Clock']),
        _launch('turtlebot4_ignition_bringup', 'turtlebot4_spawn.launch.py',
                {'world': name, 'model': 'standard', 'namespace': '', 'rviz': 'false',
                 'x': f'{x:.3f}', 'y': f'{y:.3f}', 'z': '0.0', 'yaw': f'{yaw:.4f}'}),
        _launch('mission_manager', 'demo.launch.py', {
            'map': map_yaml, 'stations_file': stations, 'robot_ns': 'none',
            'use_sim_time': 'true', 'proxemics': get('proxemics'), 'person': 'false',
            'localize_on_dock': 'false',             # the spawn pose is sent instead
            'gesture': 'false', 'perception': get('voice'), 'rviz': get('rviz'),
            'auto_confirm_s': get('auto_confirm_s'), 'open_browser': get('open_browser')}),
        Node(package='robot_bringup', executable='sim_people', output='screen',
             parameters=[{'people': people_yaml, **sim_time}]),
        TimerAction(period=float(get('initialpose_delay_s')), actions=[ExecuteProcess(
            cmd=['ros2', 'topic', 'pub', '--once', '/initialpose',
                 'geometry_msgs/msg/PoseWithCovarianceStamped', pose], output='screen')]),
    ]
    if get('metrics').lower() == 'true':
        actions.append(Node(package='robot_bringup', executable='hri_metrics', output='screen',
                            parameters=[{'label': label, 'out_dir': get('out_dir'),
                                         'people_source': 'sim', **sim_time}]))
    print(f'[sim] world {sdf}; robot trên dock tại ({x:.2f}, {y:.2f}, {yaw:.2f}); '
          f'proxemics={proxemics}; nhãn đo={label}')
    return actions


def generate_launch_description():
    home = os.path.expanduser('~')
    args = [
        DeclareLaunchArgument('world', default_value='map',
                              description='map: dựng tường từ map:= ; warehouse / depot / maze: '
                                          'world có sẵn của TurtleBot 4 (kèm map của nó)'),
        DeclareLaunchArgument('map', default_value=os.path.join(home, 'maps', 'lab.yaml')),
        DeclareLaunchArgument('stations_file', default_value='auto',
                              description='destinations.yaml của map này (cần trạm S); '
                                          'warehouse đã có sẵn file trạm'),
        DeclareLaunchArgument('people', default_value='auto',
                              description='auto: tự đặt theo trạm; none: không có người; '
                                          'hoặc file kịch bản .yaml'),
        DeclareLaunchArgument('world_dir', default_value=os.path.join(home, 'maps', 'sim')),
        DeclareLaunchArgument('proxemics', default_value='true',
                              description='false = chỉ dừng khi gặp người (để so sánh)'),
        DeclareLaunchArgument('metrics', default_value='true'),
        DeclareLaunchArgument('label', default_value='',
                              description='nhãn lần đo (mặc định proxemics / stop_only)'),
        DeclareLaunchArgument('out_dir', default_value=os.path.join(home, 'hri_runs')),
        DeclareLaunchArgument('voice', default_value='true',
                              description='bật nghe lệnh thoại bằng micro laptop'),
        DeclareLaunchArgument('auto_confirm_s', default_value='0.0',
                              description='> 0: tự xác nhận ở trạm sau ngần ấy giây'),
        DeclareLaunchArgument('gazebo_gui', default_value='true'),
        DeclareLaunchArgument('rviz', default_value='false'),
        DeclareLaunchArgument('open_browser', default_value='true'),
        DeclareLaunchArgument('initialpose_delay_s', default_value='20.0',
                              description='chờ AMCL bật rồi mới gửi vị trí ban đầu'),
        DeclareLaunchArgument('x', default_value='auto',
                              description='auto: trên dock, sau trạm S 0,4 m'),
        DeclareLaunchArgument('y', default_value='0.0'),
        DeclareLaunchArgument('yaw', default_value='0.0'),
    ]
    return LaunchDescription(args + [OpaqueFunction(function=_setup)])
