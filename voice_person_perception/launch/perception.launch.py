"""Real pipeline: microphone + speech recognition + intent + person detection."""

from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument, OpaqueFunction
from launch.conditions import IfCondition
from launch.substitutions import EnvironmentVariable, LaunchConfiguration
from launch_ros.actions import Node
from launch_ros.parameter_descriptions import ParameterValue


GESTURE_CAM_TOPIC = '/gesture_cam/image_raw'


def gesture_source(camera, image_topic, robot_ns_value):
    """gesture_camera -> (image topic, robot_ns for gesture_node, webcam device or None).
    robot: the same OAK-D picture as the person detector (under the robot namespace);
    webcam / webcam:1: a camera of its own on the laptop (USB webcam at the drop-off
    point), never namespaced; /some/topic: any other image topic, as given."""
    cam = (camera or 'robot').strip()
    if cam.lower() == 'robot':
        return image_topic, robot_ns_value, None
    if cam.lower().startswith('webcam'):
        _, _, dev = cam.partition(':')
        return GESTURE_CAM_TOPIC, 'none', int(dev or 0)
    if cam.startswith('/'):
        return cam, 'none', None
    raise ValueError(f'gesture_camera không hiểu: {camera} (robot | webcam | webcam:1 | /topic)')


def _person(context):
    """person_backend
    auto (default): the OAK-D's own detector when the robot camera runs it
        (scripts/oakd_nn_robot.sh on), else YOLO on this computer, switching by itself;
    oakd: only the OAK-D; yolo: only YOLO on this computer (person_detector_node)."""
    get = lambda name: context.launch_configurations[name]  # noqa: E731
    backend = get('person_backend').strip().lower()
    if backend not in ('auto', 'oakd', 'yolo'):
        raise ValueError(f'person_backend: auto | oakd | yolo, không phải {backend}')
    debug = get('debug_image') == 'true'
    nodes = []
    if backend in ('auto', 'oakd'):
        nodes.append(Node(package='voice_person_perception', executable='oakd_person_node',
                          name='oakd_person_node', output='screen',
                          parameters=[{'image_topic': get('image_topic'),
                                       'robot_ns': get('robot_ns'), 'debug_image': debug,
                                       'quiet_when_stale': backend == 'auto'}]))
    if backend in ('auto', 'yolo'):
        nodes.append(Node(package='voice_person_perception', executable='person_detector_node',
                          name='person_detector_node', output='screen',
                          parameters=[{'image_topic': get('image_topic'),
                                       'depth_topic': get('depth_topic'),
                                       'camera_info_topic': get('camera_info_topic'),
                                       'debug_image': debug, 'robot_ns': get('robot_ns'),
                                       'defer_to_oakd': backend == 'auto'}]))
    return nodes


def _gesture(context):
    get = lambda name: context.launch_configurations[name]  # noqa: E731
    topic, ns, device = gesture_source(get('gesture_camera'), get('image_topic'),
                                       get('robot_ns'))
    actions = []
    if device is not None:
        actions.append(Node(
            package='voice_person_perception', executable='webcam_node',
            name='gesture_webcam', output='screen',
            parameters=[{'device': device, 'frame_id': 'gesture_cam'}],
            remappings=[('/webcam/image_raw', GESTURE_CAM_TOPIC),
                        ('/webcam/camera_info', '/gesture_cam/camera_info')]))
    actions.append(Node(
        package='voice_person_perception', executable='gesture_node', name='gesture_node',
        output='screen', parameters=[{'image_topic': topic, 'robot_ns': ns}]))
    return actions


def generate_launch_description():
    args = [
        DeclareLaunchArgument('backend', default_value='google',
                              description='google | whisper | vosk'),
        DeclareLaunchArgument('fallback', default_value='whisper',
                              description='Dùng khi backend lỗi (Google mất mạng); none = không'),
        DeclareLaunchArgument('whisper_model', default_value='small',
                              description='Cỡ model (small, medium) hoặc thư mục model '
                                          'CTranslate2 (vd. PhoWhisper)'),
        DeclareLaunchArgument('model_path', default_value='none',
                              description='Thư mục model Vosk (bắt buộc khi backend=vosk)'),
        DeclareLaunchArgument('destinations_file', default_value='auto',
                              description='destinations.yaml; auto = bản trong install'),
        DeclareLaunchArgument('vosk_grammar', default_value='false',
                              description='Vosk chỉ nhận câu mẫu sinh từ destinations.yaml'),
        DeclareLaunchArgument('whisper_prompt', default_value='true',
                              description='Gợi ý tên điểm đến cho Whisper (initial_prompt)'),
        DeclareLaunchArgument('device_index', default_value='-1',
                              description='Chỉ số micro (sounddevice); -1 = mặc định'),
        DeclareLaunchArgument('push_to_talk', default_value='false',
                              description='Chỉ nghe sau khi bấm nút (voice_gui / /asr_listen)'),
        DeclareLaunchArgument('mic_on', default_value='true',
                              description='false: micro tắt lúc khởi động, bật bằng nút trên web '
                                          '(hoặc /asr_listen true)'),
        DeclareLaunchArgument('mic_at_station', default_value='false',
                              description='true: micro tắt khi robot chạy, mở khi robot đứng '
                                          '(cần mission_manager gửi /asr_gate)'),
        DeclareLaunchArgument('vad', default_value='silero',
                              description='Tách câu: silero (mặc định, tự về energy nếu chưa '
                                          'cài) | webrtc | energy'),
        DeclareLaunchArgument('denoise', default_value='true',
                              description='Khử ồn nền trước khi nhận dạng'),
        DeclareLaunchArgument('save_audio_dir', default_value='none',
                              description='Lưu từng câu ra WAV để nghe lại; none = không'),
        DeclareLaunchArgument('gui', default_value='false',
                              description='Mở cửa sổ voice_gui'),
        DeclareLaunchArgument('map_yaml', default_value='none',
                              description='Bản đồ cho voice_gui (map_saver .yaml); none = radar'),
        DeclareLaunchArgument('person', default_value='true',
                              description='Chạy person_detector_node (cần camera OAK-D)'),
        DeclareLaunchArgument('person_backend', default_value='auto',
                              description='auto: chip OAK-D nếu camera robot đang chạy NN, '
                                          'không thì YOLO trên máy này; oakd; yolo'),
        DeclareLaunchArgument('robot_audio', default_value='false',
                              description='true: micro USB trên robot (/audio/mic); auto: '
                                          'robot khi đã cắm, không thì laptop; false: laptop'),
        DeclareLaunchArgument('item_check', default_value='false',
                              description='Kiểm tra vật cấm khi bỏ hàng (nút 3) + dạy vật mới '
                                          '(item_check_node)'),
        DeclareLaunchArgument('qr', default_value='false',
                              description='Đọc mã QR người nhận ở trạm giao (qr_node)'),
        DeclareLaunchArgument('gesture', default_value='false',
                              description='Cử chỉ tay 👍/✋ trước camera (cần mediapipe)'),
        DeclareLaunchArgument('gesture_camera', default_value='robot',
                              description='Camera cho cử chỉ: robot (chung OAK-D với nhận diện '
                                          'người) | webcam | webcam:1 (camera riêng cắm '
                                          'laptop) | /topic ảnh khác'),
        DeclareLaunchArgument('image_topic', default_value='/oakd/rgb/preview/image_raw',
                              description='Ảnh màu (lấy theo camera_check)'),
        DeclareLaunchArgument('depth_topic', default_value='/oakd/stereo/image_raw',
                              description='Ảnh độ sâu (lấy theo camera_check); none = không có'),
        DeclareLaunchArgument('camera_info_topic', default_value='/oakd/rgb/preview/camera_info',
                              description='camera_info của ảnh màu'),
        DeclareLaunchArgument('debug_image', default_value='false',
                              description='Phát ảnh có khung người (/person_detections/image)'),
    ]
    return LaunchDescription(args + [
        DeclareLaunchArgument('robot_ns', default_value=EnvironmentVariable(
            'ROBOT_NAMESPACE', default_value=''),
            description='Namespace của robot (vd. robot2); mặc định lấy $ROBOT_NAMESPACE, '
                        'none = không có'),
        Node(package='voice_person_perception', executable='asr_node', name='asr_node',
             output='screen', parameters=[{
                 'backend': LaunchConfiguration('backend'),
                 'fallback': LaunchConfiguration('fallback'),
                 'whisper_model': LaunchConfiguration('whisper_model'),
                 'model_path': LaunchConfiguration('model_path'),
                 'device_index': LaunchConfiguration('device_index'),
                 'vosk_grammar': LaunchConfiguration('vosk_grammar'),
                 'whisper_prompt': LaunchConfiguration('whisper_prompt'),
                 'destinations_file': LaunchConfiguration('destinations_file'),
                 'push_to_talk': LaunchConfiguration('push_to_talk'),
                 'mic_on': LaunchConfiguration('mic_on'),
                 'mic_at_station': LaunchConfiguration('mic_at_station'),
                 'save_audio_dir': LaunchConfiguration('save_audio_dir'),
                 'vad': LaunchConfiguration('vad'),
                 'denoise': LaunchConfiguration('denoise'),
                 # true -> robot, false -> laptop, auto (round 25B)
                 'audio_source': ParameterValue(LaunchConfiguration('robot_audio'),
                                                value_type=str),   # "true" is not a bool here
                 'robot_ns': LaunchConfiguration('robot_ns'),
             }]),
        Node(package='voice_person_perception', executable='intent_resolver_node',
             name='intent_resolver_node', output='screen', parameters=[{
                 'destinations_file': LaunchConfiguration('destinations_file'),
             }]),
        OpaqueFunction(function=_person, condition=IfCondition(LaunchConfiguration('person'))),
        Node(package='voice_person_perception', executable='qr_node', name='qr_node',
             output='screen', condition=IfCondition(LaunchConfiguration('qr')),
             parameters=[{
                 'image_topic': LaunchConfiguration('image_topic'),
                 'robot_ns': LaunchConfiguration('robot_ns'),
             }]),
        Node(package='voice_person_perception', executable='item_check_node',
             name='item_check_node', output='screen',
             condition=IfCondition(LaunchConfiguration('item_check')),
             parameters=[{
                 'image_topic': LaunchConfiguration('image_topic'),
                 'robot_ns': LaunchConfiguration('robot_ns'),
             }]),
        OpaqueFunction(function=_gesture, condition=IfCondition(LaunchConfiguration('gesture'))),
        Node(package='voice_person_perception', executable='voice_gui', name='voice_gui',
             output='screen', condition=IfCondition(LaunchConfiguration('gui')),
             parameters=[{
                 'map_yaml': LaunchConfiguration('map_yaml'),
                 'destinations_file': LaunchConfiguration('destinations_file'),
             }]),
    ])
