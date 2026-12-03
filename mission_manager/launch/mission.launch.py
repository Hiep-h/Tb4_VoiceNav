"""Mission Manager + web page, with the Navigation Client (and fake Nav2 for testing).

    # laptop, no robot: fake Nav2, open http://localhost:8080
    ros2 launch mission_manager mission.launch.py sim:=true
    # robot (Nav2 already running): stations file from station_marker_gui
    ros2 launch mission_manager mission.launch.py stations_file:=$DEST
"""

from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument
from launch.conditions import IfCondition
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node


def generate_launch_description():
    arg = LaunchConfiguration
    return LaunchDescription([
        DeclareLaunchArgument('stations_file', default_value='auto',
                              description='destinations.yaml; auto = bản của '
                                          'voice_person_perception'),
        DeclareLaunchArgument('port', default_value='8080', description='Cổng web'),
        DeclareLaunchArgument('voice_policy', default_value='confirm',
                              description='confirm: lệnh thoại chờ duyệt trên web; '
                                          'trust: chạy luôn (chỉ để demo)'),
        DeclareLaunchArgument('db_path', default_value='~/.tb4_mission/mission.db',
                              description='Tài khoản + lịch sử đơn (SQLite)'),
        DeclareLaunchArgument('stop_distance_m', default_value='0.8',
                              description='Dừng khi có người gần hơn (m) phía trước'),
        DeclareLaunchArgument('ssl_certfile', default_value='none',
                              description='HTTPS (cần để nói lệnh trên điện thoại)'),
        DeclareLaunchArgument('ssl_keyfile', default_value='none'),
        DeclareLaunchArgument('nav_client', default_value='true',
                              description='Chạy luôn navigation_client'),
        DeclareLaunchArgument('sim', default_value='false',
                              description='Nav2 giả (fake_nav2_server), không cần robot'),
        DeclareLaunchArgument('speed', default_value='0.4', description='Tốc độ robot giả (m/s)'),

        Node(package='mission_manager', executable='mission_manager', name='mission_manager',
             output='screen', parameters=[{
                 'stations_file': arg('stations_file'),
                 'port': arg('port'),
                 'voice_policy': arg('voice_policy'),
                 'db_path': arg('db_path'),
                 'stop_distance_m': arg('stop_distance_m'),
                 'ssl_certfile': arg('ssl_certfile'),
                 'ssl_keyfile': arg('ssl_keyfile'),
             }]),
        Node(package='navigation_client', executable='navigation_client',
             name='navigation_client', output='screen',
             condition=IfCondition(arg('nav_client')),
             parameters=[{'stations_file': arg('stations_file')}]),
        Node(package='navigation_client', executable='fake_nav2_server', name='fake_nav2_server',
             output='screen', condition=IfCondition(arg('sim')),
             parameters=[{'speed': arg('speed')}]),
    ])
