"""Measure how the robot behaves around people during a run (simulation or real robot).

    ros2 run robot_bringup hri_metrics --ros-args -p label:=proxemics -p use_sim_time:=true
    (sim.launch.py starts it with label = proxemics / stop_only)

Every 0.1 s it takes the robot pose (TF map -> base_link) and the people:
- simulation: their true positions from /sim/people (sim_people);
- real robot: /person_detections placed on the map from the robot pose (what the camera
  saw; nobody outside the camera's view is counted).
On Ctrl+C (or after duration_s) it writes
  <out_dir>/<label>_<time>.csv       one row per sample (t, robot x/y, nearest person, zone)
  <out_dir>/summary.csv              one row per run, appended (see SUMMARY_FIELDS)
and prints the summary. Compare runs with: ros2 run robot_bringup hri_eval.

Metrics (Hall's zones: intimate < 0.45 m, personal < 1.2 m):
  min_person_m          closest the robot came to anyone
  time_intimate_s       time with someone closer than 0.45 m
  time_personal_s       time with someone closer than 1.2 m (incl. intimate)
  path_m                distance driven
  stops                 times the robot stopped (< 0.03 m/s for >= 1 s) while an order
                        was moving (TO_PICKUP / TO_DROPOFF / BLOCKED)
  blocked_events        times an order went to BLOCKED (mission_manager stopped for someone)
  orders_done / failed  orders that ended COMPLETED / FAILED during the run
  delivery_s_mean       mean time from TO_PICKUP to COMPLETED
"""

import csv
import json
import math
import os
import time

from robot_bringup import robot_ns

SUMMARY_FIELDS = ['label', 'started', 'duration_s', 'samples', 'min_person_m',
                  'time_intimate_s', 'time_personal_s', 'path_m', 'stops', 'blocked_events',
                  'orders_done', 'orders_failed', 'delivery_s_mean']
MOVING = ('TO_PICKUP', 'TO_DROPOFF', 'BLOCKED')


class Recorder:
    """The metrics without ROS: feed samples and order states, read summary()."""

    def __init__(self, label, dt=0.1, stop_speed=0.03, stop_s=1.0):
        self.label, self.dt = label, dt
        self.stop_speed, self.stop_s = stop_speed, stop_s
        self.rows = []
        self.min_person = None
        self.t_intimate = self.t_personal = 0.0
        self.path = 0.0
        self.stops = 0
        self._last = None
        self._still_since = None
        self._stopped = False
        self.order_state = {}
        self.order_start = {}
        self.blocked = 0
        self.done, self.failed = 0, 0
        self.delivery_times = []

    def sample(self, t, robot, people):
        """robot: (x, y) or None; people: [(x, y)] in the map frame."""
        if robot is None:
            return
        rx, ry = robot
        near = min((math.hypot(x - rx, y - ry) for x, y in people), default=None)
        if near is not None:
            self.min_person = near if self.min_person is None else min(self.min_person, near)
            if near < 0.45:
                self.t_intimate += self.dt
            if near < 1.2:
                self.t_personal += self.dt
        speed = 0.0
        if self._last is not None:
            lt, lx, ly = self._last
            step = math.hypot(rx - lx, ry - ly)
            self.path += step
            speed = step / max(t - lt, 1e-6)
        self._last = (t, rx, ry)
        moving_order = any(s in MOVING for s in self.order_state.values())
        if moving_order and speed < self.stop_speed:
            if self._still_since is None:
                self._still_since = t
            if not self._stopped and t - self._still_since >= self.stop_s:
                self._stopped = True
                self.stops += 1
        else:
            self._still_since, self._stopped = None, False
        zone = None if near is None else ('intimate' if near < 0.45 else
                                          'personal' if near < 1.2 else 'social')
        self.rows.append([round(t, 2), round(rx, 3), round(ry, 3),
                          None if near is None else round(near, 3), zone, round(speed, 3)])

    def order(self, t, delivery_id, state):
        old = self.order_state.get(delivery_id)
        if old == state:
            return
        self.order_state[delivery_id] = state
        if state == 'TO_PICKUP' and delivery_id not in self.order_start:
            self.order_start[delivery_id] = t
        if state == 'BLOCKED':
            self.blocked += 1
        if state == 'COMPLETED':
            self.done += 1
            if delivery_id in self.order_start:
                self.delivery_times.append(t - self.order_start[delivery_id])
        if state == 'FAILED':
            self.failed += 1

    def summary(self, started):
        dur = self.rows[-1][0] - self.rows[0][0] if len(self.rows) > 1 else 0.0
        mean = (sum(self.delivery_times) / len(self.delivery_times)
                if self.delivery_times else None)
        r = lambda v, n=2: None if v is None else round(v, n)  # noqa: E731
        return {'label': self.label, 'started': started, 'duration_s': r(dur, 1),
                'samples': len(self.rows), 'min_person_m': r(self.min_person),
                'time_intimate_s': r(self.t_intimate, 1),
                'time_personal_s': r(self.t_personal, 1), 'path_m': r(self.path),
                'stops': self.stops, 'blocked_events': self.blocked,
                'orders_done': self.done, 'orders_failed': self.failed,
                'delivery_s_mean': r(mean, 1)}


def write(recorder, out_dir, started):
    out_dir = os.path.expanduser(out_dir)
    os.makedirs(out_dir, exist_ok=True)
    stamp = time.strftime('%Y%m%d_%H%M%S', time.localtime(started))
    series = os.path.join(out_dir, f'{recorder.label}_{stamp}.csv')
    with open(series, 'w', newline='', encoding='utf-8') as f:
        w = csv.writer(f)
        w.writerow(['t', 'robot_x', 'robot_y', 'nearest_person_m', 'zone', 'speed'])
        w.writerows(recorder.rows)
    summary = recorder.summary(stamp)
    path = os.path.join(out_dir, 'summary.csv')
    new = not os.path.isfile(path)
    with open(path, 'a', newline='', encoding='utf-8') as f:
        w = csv.DictWriter(f, fieldnames=SUMMARY_FIELDS)
        if new:
            w.writeheader()
        w.writerow(summary)
    return series, path, summary


def main(args=None):
    import rclpy
    from rclpy.node import Node
    from std_msgs.msg import String

    class HriMetrics(Node):
        def __init__(self):
            super().__init__('hri_metrics')
            self.declare_parameter('label', 'run')
            self.declare_parameter('out_dir', '~/hri_runs')
            self.declare_parameter('robot_ns', '')
            self.declare_parameter('people_source', 'sim')   # sim | camera
            self.declare_parameter('duration_s', 0.0)        # > 0: stop by itself
            get = lambda name: self.get_parameter(name).value  # noqa: E731
            self.rec = Recorder(get('label'))
            self.out_dir = get('out_dir')
            self.started = time.time()
            self.duration = float(get('duration_s'))
            self.t0 = None
            self.people = []
            self.persons = []
            from tf2_ros import Buffer
            self.tf = Buffer()
            self.tf_listener = robot_ns.listen_tf(self.tf, self,
                                                  robot_ns.resolve(get('robot_ns')))
            if get('people_source') == 'sim':
                self.create_subscription(String, '/sim/people', self._on_truth, 10)
            else:
                self.create_subscription(String, '/person_detections', self._on_persons, 10)
            self.create_subscription(String, '/delivery/status', self._on_status, 50)
            self.create_timer(0.1, self._tick)
            self.get_logger().info(f"hri_metrics: ghi '{self.rec.label}' vào {self.out_dir} "
                                   '(Ctrl+C để kết thúc lần chạy)')

        def _now(self):
            return self.get_clock().now().nanoseconds * 1e-9

        def _robot(self):
            try:
                from rclpy.time import Time
                t = self.tf.lookup_transform('map', 'base_link', Time())
            except Exception:
                return None
            q = t.transform.rotation
            yaw = math.atan2(2.0 * (q.w * q.z + q.x * q.y),
                             1.0 - 2.0 * (q.y * q.y + q.z * q.z))
            return t.transform.translation.x, t.transform.translation.y, yaw

        def _on_truth(self, msg):
            data = json.loads(msg.data)
            self.people = [(p['x'], p['y']) for p in data.get('people', [])]

        def _on_persons(self, msg):
            self.persons = json.loads(msg.data).get('persons') or []

        def _on_status(self, msg):
            data = json.loads(msg.data)
            if data.get('delivery_id'):
                self.rec.order(self._now(), data['delivery_id'], data.get('state'))

        def _tick(self):
            now = self._now()
            if self.t0 is None:
                self.t0 = now
            robot = self._robot()
            people = self.people
            if self.get_parameter('people_source').value != 'sim' and robot is not None:
                rx, ry, ryaw = robot
                people = []
                for p in self.persons:
                    if p.get('distance_m') is None:
                        continue
                    a = ryaw + math.radians(p.get('bearing_deg') or 0.0)
                    people.append((rx + p['distance_m'] * math.cos(a),
                                   ry + p['distance_m'] * math.sin(a)))
            self.rec.sample(now, None if robot is None else robot[:2], people)
            if self.duration > 0 and now - self.t0 >= self.duration:
                raise KeyboardInterrupt

    rclpy.init(args=args)
    node = HriMetrics()
    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    finally:
        series, path, summary = write(node.rec, node.out_dir, node.started)
        print(f'hri_metrics: {series}\n{path}: ' +
              ', '.join(f'{k}={v}' for k, v in summary.items()))
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == '__main__':
    main()
