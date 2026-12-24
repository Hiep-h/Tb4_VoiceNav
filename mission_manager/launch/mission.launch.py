"""Mission Manager + web page, with the Navigation Client (and fake Nav2 for testing).

    # laptop, no robot: fake Nav2, open http://localhost:8080
    ros2 launch mission_manager mission.launch.py sim:=true
    # robot (Nav2 already running): stations file from station_marker_gui
    ros2 launch mission_manager mission.launch.py stations_file:=$DEST
"""

from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument
from launch.conditions import IfCondition
from launch.substitutions import EnvironmentVariable, LaunchConfiguration
from launch_ros.actions import Node
from launch_ros.parameter_descriptions import ParameterValue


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
        DeclareLaunchArgument('stop_distance_m', default_value='0.5',
                              description='Dừng khi có người gần hơn (m) phía trước'),
        DeclareLaunchArgument('approach_stop_distance_m', default_value='1.2',
                              description='Người đang đi về phía robot: dừng sớm hơn (m)'),
        DeclareLaunchArgument('detour_after_s', default_value='10.0',
                              description='Người đứng chắn quá ngần ấy giây thì tự đi vòng; '
                                          '0: chỉ đứng chờ'),
        DeclareLaunchArgument('lightring', default_value='true',
                              description='Vòng đèn Create 3 theo trạng thái (đỏ/vàng/xanh)'),
        DeclareLaunchArgument('ssl_certfile', default_value='none',
                              description='HTTPS (cần để nói lệnh trên điện thoại)'),
        DeclareLaunchArgument('ssl_keyfile', default_value='none'),
        DeclareLaunchArgument('auto_confirm_s', default_value='0.0',
                              description='> 0: tới trạm chờ ngần ấy giây rồi tự đi tiếp '
                                          '(không cần bấm xác nhận)'),
        DeclareLaunchArgument('initial_station', default_value='none',
                              description='Robot bắt đầu ở trạm này (gửi /initialpose)'),
        DeclareLaunchArgument('default_source', default_value='none',
                              description='Trạm lấy hàng khi nói "giao tới B" mà robot '
                                          'không đứng ở trạm nào'),
        DeclareLaunchArgument('camera_topic', default_value='/person_detections/image',
                              description='Ảnh camera cho web'),
        DeclareLaunchArgument('require_login', default_value='false',
                              description='true: phải đăng nhập (3 vai trò); false: ai mở '
                                          'web cũng điều khiển được'),
        DeclareLaunchArgument('dock_station', default_value='auto',
                              description='Trạm ngay trước dock sạc. auto: dùng S nếu S đã '
                                          'có vị trí; none: gọi Dock tại chỗ'),
        DeclareLaunchArgument('low_battery_pct', default_value='15.0',
                              description='Pin dưới mức này: không nhận đơn mới, về sạc'),
        DeclareLaunchArgument('dock_when_idle_s', default_value='0.0',
                              description='> 0: rảnh ngần ấy giây thì tự về sạc'),
        DeclareLaunchArgument('open_browser', default_value='false',
                              description='Tự mở trang web trên máy này'),
        DeclareLaunchArgument('nav_client', default_value='true',
                              description='Chạy luôn navigation_client'),
        DeclareLaunchArgument('sim', default_value='false',
                              description='Nav2 giả (fake_nav2_server), không cần robot'),
        DeclareLaunchArgument('speed', default_value='0.4', description='Tốc độ robot giả (m/s)'),
        DeclareLaunchArgument('use_sim_time', default_value='false',
                              description='true: chạy với Gazebo (đồng hồ mô phỏng)'),
        DeclareLaunchArgument('dock_localize', default_value='false',
                              description='true: dock_localize chạy, trên dock thì bỏ qua '
                                          'initial_station'),
        DeclareLaunchArgument('verify_recipient', default_value='false',
                              description='true: mỗi đơn có mã PIN + QR; chỉ giao hàng sau khi '
                                          'camera đọc được QR (cần qr_node) hoặc nhập / đọc PIN'),
        DeclareLaunchArgument('camera_on_demand', default_value='false',
                              description='true: ở trạm chỉ bật camera (👍 / mã QR) khi bấm nút 4'),
        DeclareLaunchArgument('complete_on_verify', default_value='false',
                              description='true: đúng mã QR / PIN ở trạm giao là xong đơn'),
        DeclareLaunchArgument('cloud_env', default_value='',
                              description='File khoá của robot cho web khách trên cloud '
                                          '(vd. ~/.tb4_mission/cloud.env); trống = tắt'),
        DeclareLaunchArgument('robot_audio', default_value='',
                              description='auto | true | false: micro / loa robot hay laptop '
                                          '(trống: để nguyên như asr_node / tts_node chạy)'),
        DeclareLaunchArgument('inspect_item', default_value='false',
                              description='true: ở trạm lấy hàng phải kiểm tra vật cấm (nút 3, '
                                          'cần item_check_node) trước khi cho đi'),
        DeclareLaunchArgument('dock_after_delivery', default_value='false',
                              description='true: giao xong mà không còn đơn thì về dock'),
        DeclareLaunchArgument('robot_ns', default_value=EnvironmentVariable(
            'ROBOT_NAMESPACE', default_value=''),
            description='Namespace của robot (vd. robot2); mặc định lấy $ROBOT_NAMESPACE, '
                        'none = không có'),

        Node(package='mission_manager', executable='mission_manager', name='mission_manager',
             output='screen', parameters=[{
                 'use_sim_time': ParameterValue(arg('use_sim_time'), value_type=bool),
                 'stations_file': arg('stations_file'),
                 'port': arg('port'),
                 'voice_policy': arg('voice_policy'),
                 'db_path': arg('db_path'),
                 'dock_localize': ParameterValue(arg('dock_localize'), value_type=bool),
                 'verify_recipient': ParameterValue(arg('verify_recipient'), value_type=bool),
                 'camera_on_demand': ParameterValue(arg('camera_on_demand'), value_type=bool),
                 'complete_on_verify': ParameterValue(arg('complete_on_verify'),
                                                      value_type=bool),
                 'dock_after_delivery': ParameterValue(arg('dock_after_delivery'),
                                                       value_type=bool),
                 'inspect_item': ParameterValue(arg('inspect_item'), value_type=bool),
                 'robot_audio': ParameterValue(arg('robot_audio'), value_type=str),
                 'cloud_env': ParameterValue(arg('cloud_env'), value_type=str),
                 'stop_distance_m': arg('stop_distance_m'),
                 'approach_stop_distance_m': arg('approach_stop_distance_m'),
                 'detour_after_s': ParameterValue(arg('detour_after_s'), value_type=float),
                 'lightring': arg('lightring'),
                 'ssl_certfile': arg('ssl_certfile'),
                 'ssl_keyfile': arg('ssl_keyfile'),
                 'auto_confirm_s': arg('auto_confirm_s'),
                 'initial_station': arg('initial_station'),
                 'default_source': arg('default_source'),
                 'camera_topic': arg('camera_topic'),
                 'require_login': arg('require_login'),
                 'dock_station': arg('dock_station'),
                 'low_battery_pct': arg('low_battery_pct'),
                 'dock_when_idle_s': arg('dock_when_idle_s'),
                 'open_browser': arg('open_browser'),
                 'robot_ns': arg('robot_ns'),
             }]),
        Node(package='navigation_client', executable='navigation_client',
             name='navigation_client', output='screen',
             condition=IfCondition(arg('nav_client')),
             parameters=[{'stations_file': arg('stations_file'),
                          'robot_ns': arg('robot_ns'),
                          'use_sim_time': ParameterValue(arg('use_sim_time'),
                                                         value_type=bool)}]),
        Node(package='navigation_client', executable='fake_nav2_server', name='fake_nav2_server',
             output='screen', condition=IfCondition(arg('sim')),
             parameters=[{'speed': arg('speed')}]),
    ])
