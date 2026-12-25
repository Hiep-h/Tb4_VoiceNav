"""Everything for a delivery run in one command (laptop, robot on the same wifi):
localization on the saved map + Nav2 + voice + person detection + Mission Manager + web.

    ros2 launch mission_manager demo.launch.py stations_file:=$DEST initial_station:=A
    # fully hands-free demo: robot goes on by itself 5 s after arriving
    ros2 launch mission_manager demo.launch.py stations_file:=$DEST initial_station:=A \
        auto_confirm_s:=5
    # noisy corridor: Silero VAD + noise reduction
    ros2 launch mission_manager demo.launch.py stations_file:=$DEST vad:=silero denoise:=true
    # Nav2 already running from Đức's script (his tuned AMCL/Nav2, 0.15 m/s):
    bash scripts/humble.sh navigation real maps/humble/real/lab_v1.yaml   # Đức's folder
    ros2 launch mission_manager demo.launch.py nav:=false stations_file:=$DEST initial_station:=A
    # laptop only (fake Nav2, no camera)
    ros2 launch mission_manager demo.launch.py stations_file:=$HOME/stations_test.yaml \
        sim:=true person:=false

The web page opens by itself on this computer; other computers and phones on the same
wifi open the address printed in the log (also shown at the top of the page).
"""

from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument, IncludeLaunchDescription
from launch.conditions import IfCondition
from launch.launch_description_sources import PythonLaunchDescriptionSource
from launch.substitutions import (EnvironmentVariable, LaunchConfiguration, PathJoinSubstitution,
                                  PythonExpression)
from launch_ros.actions import Node
from launch_ros.parameter_descriptions import ParameterValue
from launch_ros.substitutions import FindPackageShare


def include(package, launch_file, arguments, condition=None):
    return IncludeLaunchDescription(
        PythonLaunchDescriptionSource(
            PathJoinSubstitution([FindPackageShare(package), 'launch', launch_file])),
        launch_arguments=list(arguments.items()), condition=condition)


def nav_actions(arg, condition):
    from ament_index_python.packages import PackageNotFoundError, get_package_share_directory
    try:
        get_package_share_directory('robot_bringup')
    except PackageNotFoundError:
        # TurtleBot 4's own files want namespace:=/robot2 (leading slash) or nothing
        ns = PythonExpression(["('/' + '", arg('robot_ns'), "'.strip('/')) if '",
                               arg('robot_ns'), "'.strip('/').lower() not in ('', 'none') "
                               "else ''"])
        return [include('turtlebot4_navigation', 'localization.launch.py',
                        {'map': arg('map'), 'namespace': ns}, condition),
                include('turtlebot4_navigation', 'nav2.launch.py', {'namespace': ns},
                        condition)]
    return [include('robot_bringup', 'navigation.launch.py',
                    {'map': arg('map'), 'max_speed': arg('max_speed'),
                     'max_turn': arg('max_turn'), 'namespace': arg('robot_ns'),
                     'use_sim_time': arg('use_sim_time'), 'proxemics': arg('proxemics')},
                    condition)]


def generate_launch_description():
    arg = LaunchConfiguration
    args = [
        DeclareLaunchArgument('map', default_value=PathJoinSubstitution(
            [EnvironmentVariable('HOME'), 'maps', 'lab.yaml']),
            description='Map đã lưu (nút Lưu map), hoặc bản lab_clean.yaml của map_clean'),
        DeclareLaunchArgument('stations_file', default_value='auto',
                              description='destinations.yaml đã đánh dấu trạm trên map này'),
        DeclareLaunchArgument('robot_ns', default_value=EnvironmentVariable(
            'ROBOT_NAMESPACE', default_value=''),
            description='Namespace của robot (vd. robot2); mặc định lấy $ROBOT_NAMESPACE, '
                        'none = không có'),
        DeclareLaunchArgument('initial_station', default_value='none',
                              description='Robot bắt đầu đứng ở trạm này: tự đặt vị trí, '
                                          'không cần RViz'),
        DeclareLaunchArgument('localize_on_dock', default_value='true',
                              description='Robot nằm trên dock lúc bật: tự dò vị trí bằng laser '
                                          '(dock_localize), không cần đặt tay / script'),
        DeclareLaunchArgument('auto_confirm_s', default_value='0.0',
                              description='> 0: tới trạm chờ ngần ấy giây rồi tự đi tiếp'),
        DeclareLaunchArgument('voice_policy', default_value='voice',
                              description='voice: chỉ dùng giọng nói (đơn chạy luôn, nghe '
                                          'không rõ thì robot hỏi lại "đúng không?", xác nhận '
                                          'hàng bằng lời); trust: chạy luôn, nghe không rõ thì '
                                          'chờ duyệt web; confirm: mọi lệnh chờ duyệt web'),
        DeclareLaunchArgument('default_source', default_value='none',
                              description='Trạm lấy hàng khi nói "giao tới B" mà robot '
                                          'không đứng ở trạm nào'),
        DeclareLaunchArgument('perception', default_value='true',
                              description='Chạy perception.launch.py (micro + nhận diện người)'),
        DeclareLaunchArgument('person', default_value='true',
                              description='Nhận diện người bằng OAK-D'),
        DeclareLaunchArgument('person_backend', default_value='auto',
                              description='auto: chip OAK-D khi camera robot chạy NN (bật một '
                                          'lần bằng scripts/oakd_nn_robot.sh), không thì YOLO '
                                          'trên laptop, tự chuyển; oakd; yolo'),
        DeclareLaunchArgument('camera_on_demand', default_value='true',
                              description='Ở trạm camera chỉ đọc 👍 sau khi bấm nút 4, QR tự đọc '
                                          '(false: đọc suốt lúc chờ ở trạm)'),
        DeclareLaunchArgument('complete_on_verify', default_value='true',
                              description='Đúng mã QR / PIN ở trạm giao là xong đơn luôn'),
        DeclareLaunchArgument('dock_after_delivery', default_value='true',
                              description='Giao xong, không còn đơn: robot tự về dock'),
        DeclareLaunchArgument('inspect', default_value='false',
                              description='Kiểm tra vật cấm ở trạm lấy hàng: đưa hàng trước '
                                          'camera, bấm nút 3 (dạy vật mới trên web)'),
        DeclareLaunchArgument('verify', default_value='false',
                              description='Xác thực người nhận: mỗi đơn có mã PIN + QR, ở trạm '
                                          'giao đưa QR trước camera robot hoặc đọc / nhập PIN'),
        DeclareLaunchArgument('gesture', default_value='false',
                              description='Cử chỉ tay trước camera: 👍 = xong, ✋ = chờ '
                                          '(cần mediapipe, thử trước bằng gesture_check)'),
        DeclareLaunchArgument('gesture_camera', default_value='robot',
                              description='robot: cử chỉ đọc chung ảnh OAK-D; webcam / webcam:1: '
                                          'camera riêng cắm laptop, tách khỏi nhận diện người'),
        DeclareLaunchArgument('push_to_talk', default_value='false',
                              description='true: chỉ nghe khi bấm nút trên voice_gui (gui:=true)'),
        DeclareLaunchArgument('mic_on', default_value='true',
                              description='Micro lúc khởi động: false = tắt đến khi bấm '
                                          '"Bật mic" trên web'),
        DeclareLaunchArgument('mic_at_station', default_value='true',
                              description='true: micro tắt khi robot chạy, tự mở khi robot đứng '
                                          '(ở trạm, chờ đơn); false = nghe cả khi chạy'),
        DeclareLaunchArgument('backend', default_value='google',
                              description='Nhận dạng giọng: google | whisper | vosk'),
        DeclareLaunchArgument('fallback', default_value='whisper',
                              description='Dùng khi backend lỗi (mất mạng); none = không'),
        DeclareLaunchArgument('model_path', default_value='none',
                              description='Thư mục model Vosk (khi backend=vosk)'),
        DeclareLaunchArgument('vosk_grammar', default_value='false',
                              description='Vosk chỉ nhận câu mẫu sinh từ file trạm'),
        DeclareLaunchArgument('whisper_prompt', default_value='true',
                              description='Gợi ý tên trạm cho Whisper'),
        DeclareLaunchArgument('vad', default_value='silero',
                              description='Tách câu: silero (mặc định, tự về energy nếu chưa '
                                          'cài) | webrtc | energy'),
        DeclareLaunchArgument('denoise', default_value='true',
                              description='Khử ồn nền trước khi nhận dạng'),
        DeclareLaunchArgument('device_index', default_value='-1',
                              description='Chỉ số micro; -1 = mặc định'),
        DeclareLaunchArgument('gui', default_value='false',
                              description='Mở voice_gui trên laptop (nút nói)'),
        DeclareLaunchArgument('image_topic', default_value='/oakd/rgb/preview/image_raw',
                              description='Lấy theo camera_check'),
        DeclareLaunchArgument('depth_topic', default_value='/oakd/stereo/image_raw'),
        DeclareLaunchArgument('camera_info_topic',
                              default_value='/oakd/rgb/preview/camera_info'),
        DeclareLaunchArgument('port', default_value='8080'),
        DeclareLaunchArgument('open_browser', default_value='true',
                              description='Tự mở trang web trên máy này'),
        DeclareLaunchArgument('tts', default_value='true',
                              description='Robot nói (tts_node, loa của máy chạy lệnh này)'),
        DeclareLaunchArgument('cloud_env', default_value='',
                              description='Web khách trên cloud: file khoá robot '
                                          '(~/.tb4_mission/cloud.env); trống = tắt'),
        DeclareLaunchArgument('robot_audio', default_value='auto',
                              description='auto: micro + loa USB trên robot khi đã cắm '
                                          '(robot_audio trên Pi), rút ra thì dùng của laptop; '
                                          'true: luôn robot; false: luôn laptop. Đổi được '
                                          'trên web'),
        DeclareLaunchArgument('tts_engine', default_value='auto',
                              description='auto | gtts (cần mạng lần đầu) | espeak (offline)'),
        DeclareLaunchArgument('require_login', default_value='false',
                              description='true: phải đăng nhập web'),
        DeclareLaunchArgument('dock_station', default_value='auto',
                              description='Trạm ngay trước dock sạc. auto: dùng S nếu S đã '
                                          'có vị trí; none: gọi Dock tại chỗ'),
        DeclareLaunchArgument('dock_when_idle_s', default_value='0.0',
                              description='> 0: rảnh ngần ấy giây thì tự về sạc'),
        DeclareLaunchArgument('max_speed', default_value='0.15',
                              description='Tốc độ tối đa Nav2 (m/s), cần robot_bringup'),
        DeclareLaunchArgument('max_turn', default_value='0.5',
                              description='Tốc độ quay tối đa (rad/s)'),
        DeclareLaunchArgument('nav', default_value='true',
                              description='true: tự bật localization + Nav2 mặc định của TB4; '
                                          'false: Nav2 đã chạy riêng (vd. script của Đức '
                                          '`humble.sh navigation real <map>`), không bật thêm'),
        DeclareLaunchArgument('sim', default_value='false',
                              description='Nav2 giả trên laptop, không cần robot/map'),
        DeclareLaunchArgument('rviz', default_value='false', description='Mở RViz'),
        DeclareLaunchArgument('detour_after_s', default_value='10.0',
                              description='Người đứng chắn quá ngần ấy giây thì robot tự đi '
                                          'vòng; 0: chỉ đứng chờ'),
        DeclareLaunchArgument('proxemics', default_value='true',
                              description='Robot đi vòng giữ vùng riêng quanh người (lớp '
                                          'proxemics trong costmap Nav2 + proxemics_node)'),
        DeclareLaunchArgument('use_sim_time', default_value='false',
                              description='true: chạy với Gazebo (đồng hồ mô phỏng)'),
    ]
    # start TB4's own localization + Nav2 only on the real robot and when nobody else runs Nav2
    real = IfCondition(PythonExpression(["'", arg('nav'), "'.lower() == 'true' and '",
                                         arg('sim'), "'.lower() != 'true'"]))
    return LaunchDescription(args + [
        # AMCL + Nav2 slowed down for carrying goods (robot_bringup), or TB4's own if missing
        *nav_actions(arg, real),
        include('turtlebot4_viz', 'view_robot.launch.py', {}, IfCondition(arg('rviz'))),
        include('voice_person_perception', 'perception.launch.py', {
            'destinations_file': arg('stations_file'),
            'push_to_talk': arg('push_to_talk'),
            'mic_on': arg('mic_on'),
            'mic_at_station': arg('mic_at_station'),
            'backend': arg('backend'),
            'fallback': arg('fallback'),
            'model_path': arg('model_path'),
            'vosk_grammar': arg('vosk_grammar'),
            'whisper_prompt': arg('whisper_prompt'),
            'vad': arg('vad'),
            'denoise': arg('denoise'),
            'device_index': arg('device_index'),
            'gui': arg('gui'),
            'person': arg('person'),
            'person_backend': arg('person_backend'),
            'qr': arg('verify'),
            'item_check': arg('inspect'),
            'robot_audio': arg('robot_audio'),
            'gesture': arg('gesture'),
            'gesture_camera': arg('gesture_camera'),
            'image_topic': arg('image_topic'),
            'depth_topic': arg('depth_topic'),
            'camera_info_topic': arg('camera_info_topic'),
            'debug_image': 'true',
            'robot_ns': arg('robot_ns'),
        }, IfCondition(arg('perception'))),
        include('mission_manager', 'mission.launch.py', {
            'stations_file': arg('stations_file'),
            'sim': arg('sim'),
            'port': arg('port'),
            'voice_policy': arg('voice_policy'),
            'auto_confirm_s': arg('auto_confirm_s'),
            'initial_station': arg('initial_station'),
            'default_source': arg('default_source'),
            'require_login': arg('require_login'),
            'dock_station': arg('dock_station'),
            'dock_when_idle_s': arg('dock_when_idle_s'),
            'open_browser': arg('open_browser'),
            'robot_ns': arg('robot_ns'),
            'use_sim_time': arg('use_sim_time'),
            'verify_recipient': arg('verify'),
            'camera_on_demand': arg('camera_on_demand'),
            'complete_on_verify': arg('complete_on_verify'),
            'dock_after_delivery': arg('dock_after_delivery'),
            'inspect_item': arg('inspect'),
            'robot_audio': arg('robot_audio'),
            'cloud_env': arg('cloud_env'),
            'detour_after_s': arg('detour_after_s'),
            'dock_localize': PythonExpression(["'true' if '", arg('localize_on_dock'),
                                               "'.lower() == 'true' and '", arg('sim'),
                                               "'.lower() != 'true' else 'false'"]),
        }),
        # on the dock at start: the pose from the laser (replaces dinh_vi_tren_dock.sh)
        Node(package='robot_bringup', executable='dock_localize', name='dock_localize',
             output='screen',
             condition=IfCondition(PythonExpression(["'", arg('localize_on_dock'),
                                                     "'.lower() == 'true' and '", arg('sim'),
                                                     "'.lower() != 'true'"])),
             parameters=[{'robot_ns': arg('robot_ns'), 'stations_file': arg('stations_file'),
                          'use_sim_time': ParameterValue(arg('use_sim_time'),
                                                         value_type=bool)}]),
        Node(package='voice_person_perception', executable='proxemics_node',
             name='proxemics_node', output='screen', condition=IfCondition(arg('proxemics')),
             parameters=[{'robot_ns': arg('robot_ns'),
                          'use_sim_time': ParameterValue(arg('use_sim_time'),
                                                         value_type=bool)}]),
        Node(package='voice_person_perception', executable='tts_node', name='tts_node',
             output='screen', condition=IfCondition(arg('tts')),
             parameters=[{'engine': arg('tts_engine'),
                          'robot_ns': arg('robot_ns'),
                          'output': ParameterValue(arg('robot_audio'), value_type=str)}]),
    ])
