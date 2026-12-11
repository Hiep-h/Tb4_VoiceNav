"""People of the Gazebo simulation as the robot's camera would report them.

    ros2 run robot_bringup sim_people --ros-args -p people:=~/maps/sim/lab_sim_people.yaml \
        -p use_sim_time:=true

The scenario (sim_scenario) gives where every person is at simulation time t; the same
paths drive the actors in the Gazebo world (map_to_world), so this is the ground truth.
Every 0.1 s:
- /person_detections (as person_detector_node): people inside the camera's field of view
  (fov_deg, max_range_m) as distance / bearing from base_link; so mission_manager stops
  for them and proxemics_node lays their personal space over the costmap. Walls are not
  checked (someone behind a wall is still "seen"): keep scenarios in open space.
- /sim/people: everyone's true map position and velocity (for hri_metrics).
"""

import json
import math

from robot_bringup import robot_ns, sim_scenario

PERSON_TOPIC = '/person_detections'
TRUTH_TOPIC = '/sim/people'


def detections(people_now, robot, fov_deg=70.0, max_range_m=6.0, approach_speed=0.2):
    """people_now: [(id, x, y, vx, vy)] map; robot: (x, y, yaw). -> person dicts as in
    voice_person_perception.contract.make_person (source 'sim')."""
    rx, ry, ryaw = robot
    out = []
    for pid, x, y, vx, vy in people_now:
        dx, dy = x - rx, y - ry
        d = math.hypot(dx, dy)
        bearing = math.degrees(math.atan2(dy, dx) - ryaw)
        bearing = (bearing + 180.0) % 360.0 - 180.0
        if d > max_range_m or abs(bearing) > fov_deg / 2:
            continue
        closing = -(dx * vx + dy * vy) / d if d > 1e-6 else 0.0
        out.append({'id': pid, 'distance_m': round(d, 2), 'bearing_deg': round(bearing, 1),
                    'confidence': 1.0, 'approaching': closing > approach_speed,
                    'source': 'sim'})
    out.sort(key=lambda p: p['distance_m'])
    return out


def _node():
    """The ROS node (rclpy imported only here: detections() is testable without ROS)."""
    from rclpy.node import Node
    from std_msgs.msg import String

    class SimPeople(Node):

        def __init__(self):
            super().__init__('sim_people')
            self.declare_parameter('people', '')
            self.declare_parameter('robot_ns', '')
            self.declare_parameter('map_frame', 'map')
            self.declare_parameter('base_frame', 'base_link')
            self.declare_parameter('fov_deg', 70.0)
            self.declare_parameter('max_range_m', 6.0)
            get = lambda name: self.get_parameter(name).value  # noqa: E731
            path = get('people')
            if not path:
                raise SystemExit('sim_people: cần -p people:=<file kịch bản người .yaml>')
            import os
            self._people = sim_scenario.load(os.path.expanduser(path))
            self._fov, self._range = float(get('fov_deg')), float(get('max_range_m'))
            self._map_frame, self._base_frame = get('map_frame'), get('base_frame')
            from tf2_ros import Buffer
            self._tf = Buffer()
            self._tf_listener = robot_ns.listen_tf(self._tf, self,
                                                   robot_ns.resolve(get('robot_ns')))
            self._pub = self.create_publisher(String, PERSON_TOPIC, 10)
            self._truth = self.create_publisher(String, TRUTH_TOPIC, 10)
            self.create_timer(0.1, self._tick)
            self.get_logger().info(f'sim_people: {len(self._people)} người ảo từ {path}')

        def _robot(self):
            try:
                from rclpy.time import Time
                t = self._tf.lookup_transform(self._map_frame, self._base_frame, Time())
            except Exception:
                return None
            q = t.transform.rotation
            yaw = math.atan2(2.0 * (q.w * q.z + q.x * q.y), 1.0 - 2.0 * (q.y * q.y + q.z * q.z))
            return t.transform.translation.x, t.transform.translation.y, yaw

        def _tick(self):
            now = self.get_clock().now().nanoseconds * 1e-9          # simulation time
            people_now = []
            for i, p in enumerate(self._people):
                x, y, _, vx, vy = p.at(now)
                people_now.append((i + 1, x, y, vx, vy))
            self._truth.publish(String(data=json.dumps({'stamp': round(now, 3), 'people': [
                {'id': i, 'name': self._people[i - 1].name, 'x': round(x, 3), 'y': round(y, 3),
                 'vx': round(vx, 3), 'vy': round(vy, 3)} for i, x, y, vx, vy in people_now]})))
            robot = self._robot()
            if robot is None:
                return
            persons = detections(people_now, robot, self._fov, self._range)
            self._pub.publish(String(data=json.dumps({
                'v': 1, 'stamp': round(now, 3), 'healthy': True, 'frame_age_s': 0.0,
                'persons': persons})))

    return SimPeople


def main(args=None):
    import rclpy
    rclpy.init(args=args)
    node = _node()()
    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    finally:
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == '__main__':
    main()
