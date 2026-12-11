"""Robot namespace (TurtleBot 4 started with namespace:=/robot2).

A namespaced TurtleBot 4 puts everything of the robot and of Nav2 under /<ns>/:
/robot2/scan, /robot2/dock, /robot2/navigate_to_pose, /robot2/tf ... The project's own
topics between its nodes (/voice/intent, /navigation/command, /person_detections, ...)
stay where they are.

    ns = resolve('')            # '' -> $ROBOT_NAMESPACE (TurtleBot 4 setup.bash) -> no ns
    name(ns, '/scan')           # '/robot2/scan'
    listen_tf(buffer, node, ns) # tf2 from /robot2/tf and /robot2/tf_static
"""

import os


def resolve(value):
    """robot_ns parameter -> 'robot2' or ''. Empty or 'auto': the ROBOT_NAMESPACE
    environment variable that TurtleBot 4's setup.bash exports; 'none' or '/': none."""
    text = str(value or '').strip()
    if text.lower() in ('', 'auto'):
        text = os.environ.get('ROBOT_NAMESPACE', '')
    if text.lower() == 'none':
        return ''
    return text.strip().strip('/')


def name(ns, topic):
    """Put an absolute robot/Nav2 name under the namespace; a name already in it (or a
    relative name) is kept."""
    topic = str(topic)
    if not ns or not topic.startswith('/') or topic.startswith(f'/{ns}/'):
        return topic
    return f'/{ns}{topic}'


def listen_tf(buffer, node, ns):
    """tf2_ros.TransformListener always listens on /tf and /tf_static; a namespaced
    robot publishes /<ns>/tf. Without a namespace: the normal listener."""
    from tf2_ros import TransformListener
    if not ns:
        return TransformListener(buffer, node)
    from rclpy.qos import DurabilityPolicy, HistoryPolicy, QoSProfile
    from tf2_msgs.msg import TFMessage

    def feed(static):
        def cb(msg):
            for t in msg.transforms:
                if static:
                    buffer.set_transform_static(t, 'default_authority')
                else:
                    buffer.set_transform(t, 'default_authority')
        return cb
    dyn = QoSProfile(depth=100)
    static = QoSProfile(depth=100, durability=DurabilityPolicy.TRANSIENT_LOCAL,
                        history=HistoryPolicy.KEEP_LAST)
    return (node.create_subscription(TFMessage, name(ns, '/tf'), feed(False), dyn),
            node.create_subscription(TFMessage, name(ns, '/tf_static'), feed(True), static))
