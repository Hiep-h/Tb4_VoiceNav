"""Nav2 parameters for the delivery robot (no ROS): TurtleBot 4's own nav2.yaml, slower.

The robot carries goods between people, so it drives slower than TurtleBot 4's default
(0.26 m/s, 1.0 rad/s). The original file is read from turtlebot4_navigation and only
these values change:

  controller_server  FollowPath.max_vel_x, max_speed_xy        <= max_speed
                     FollowPath.max_vel_theta                   <= max_turn
                     FollowPath.trans_stopped_velocity          <= max_speed / 2
  behavior_server    max_rotational_vel                         <= max_turn
                     min_rotational_vel                         <= max_turn (Spin clamps
                                                                  between them: lo <= hi)
  velocity_smoother  max_velocity [x, y, theta] (when present)  <= max_speed, max_turn
                     min_velocity [x, y, theta] (reverse, turn right) >= -max_speed, -max_turn
  acceleration       FollowPath acc/decel_lim_x, acc/decel_lim_theta, velocity_smoother
                     max_accel/max_decel, behavior_server rotational_acc_lim
                                                                <= max_accel, max_turn_accel
                     (a tray of goods tips over when the robot starts/brakes at 2.5 m/s²)
                     FollowPath.debug_trajectory_details -> False (CPU on the laptop)
  costmaps           robot_radius, inflation_radius (only when given: a tray makes the
                     robot wider than 0.175 m)

Values are only ever lowered, never raised.
"""

from __future__ import annotations

import os

import yaml

DEFAULT_MAX_SPEED = 0.15   # m/s
DEFAULT_MAX_TURN = 0.5     # rad/s
DEFAULT_MAX_ACCEL = 0.5    # m/s²   (TB4: 2.5)
DEFAULT_MAX_TURN_ACCEL = 1.0   # rad/s² (TB4: 3.2)


def tb4_nav2_yaml():
    from ament_index_python.packages import get_package_share_directory
    return os.path.join(get_package_share_directory('turtlebot4_navigation'),
                        'config', 'nav2.yaml')


def _params(data, node):
    return (data.get(node) or {}).get('ros__parameters')


def _lower(table, key, limit):
    if table is None or key not in table or limit is None:
        return False
    old = table[key]
    if isinstance(old, (int, float)) and old > limit:
        table[key] = round(float(limit), 4)
        return True
    return False


def _raise_neg(table, key, limit):
    """Decelerations are negative: move them up to -limit (never further from 0)."""
    if not table or limit is None or not isinstance(table.get(key), (int, float)):
        return False
    if table[key] < -limit:
        table[key] = -round(float(limit), 4)
        return True
    return False


def limit_params(data, max_speed=DEFAULT_MAX_SPEED, max_turn=DEFAULT_MAX_TURN,
                 robot_radius=None, inflation_radius=None, max_accel=DEFAULT_MAX_ACCEL,
                 max_turn_accel=DEFAULT_MAX_TURN_ACCEL):
    """Change the Nav2 parameter dict in place. Returns a list of what changed."""
    if max_speed is not None and max_speed <= 0:
        raise ValueError('max_speed phải > 0')
    if max_turn is not None and max_turn <= 0:
        raise ValueError('max_turn phải > 0')
    if max_accel is not None and max_accel <= 0:
        raise ValueError('max_accel phải > 0')        # a negative one flips accel/decel
    if max_turn_accel is not None and max_turn_accel <= 0:
        raise ValueError('max_turn_accel phải > 0')
    changed = []

    ctrl = _params(data, 'controller_server') or {}
    for name, cfg in ctrl.items():
        if not isinstance(cfg, dict) or 'plugin' not in cfg:
            continue
        for key in ('max_vel_x', 'max_speed_xy'):
            if _lower(cfg, key, max_speed):
                changed.append(f'controller_server.{name}.{key}={cfg[key]}')
        if _lower(cfg, 'max_vel_theta', max_turn):
            changed.append(f'controller_server.{name}.max_vel_theta={cfg["max_vel_theta"]}')
        if max_speed is not None and _lower(cfg, 'trans_stopped_velocity', max_speed / 2):
            changed.append(f'controller_server.{name}.trans_stopped_velocity='
                           f'{cfg["trans_stopped_velocity"]}')
        for key, limit in (('acc_lim_x', max_accel), ('acc_lim_theta', max_turn_accel)):
            if _lower(cfg, key, limit):
                changed.append(f'controller_server.{name}.{key}={cfg[key]}')
        for key, limit in (('decel_lim_x', max_accel), ('decel_lim_theta', max_turn_accel)):
            if _raise_neg(cfg, key, limit):
                changed.append(f'controller_server.{name}.{key}={cfg[key]}')
        if cfg.get('debug_trajectory_details') is True:
            cfg['debug_trajectory_details'] = False
            changed.append(f'controller_server.{name}.debug_trajectory_details=False')

    behavior = _params(data, 'behavior_server')
    if _lower(behavior, 'max_rotational_vel', max_turn):
        changed.append(f'behavior_server.max_rotational_vel={behavior["max_rotational_vel"]}')
    if behavior and isinstance(behavior.get('max_rotational_vel'), (int, float)) and \
            _lower(behavior, 'min_rotational_vel', behavior['max_rotational_vel']):
        changed.append(f'behavior_server.min_rotational_vel={behavior["min_rotational_vel"]}')

    if _lower(behavior, 'rotational_acc_lim', max_turn_accel):
        changed.append(f'behavior_server.rotational_acc_lim={behavior["rotational_acc_lim"]}')

    smoother = _params(data, 'velocity_smoother')
    for key, sign in (('max_accel', 1), ('max_decel', -1)):
        vals = smoother.get(key) if smoother else None
        if isinstance(vals, list) and len(vals) == 3:
            ax, ay, at = vals
            lim_x = max_accel if max_accel is not None else abs(ax)
            lim_t = max_turn_accel if max_turn_accel is not None else abs(at)
            new = [sign * min(abs(ax), lim_x), ay, sign * min(abs(at), lim_t)]
            if new != vals:
                smoother[key] = new
                changed.append(f'velocity_smoother.{key}={new}')
    if smoother and isinstance(smoother.get('max_velocity'), list) and \
            len(smoother['max_velocity']) == 3:
        vx, vy, vt = smoother['max_velocity']
        new = [min(vx, max_speed or vx), vy, min(vt, max_turn or vt)]
        if new != [vx, vy, vt]:
            smoother['max_velocity'] = new
            changed.append(f'velocity_smoother.max_velocity={new}')
    if smoother and isinstance(smoother.get('min_velocity'), list) and \
            len(smoother['min_velocity']) == 3:
        vx, vy, vt = smoother['min_velocity']          # negative: reversing, turning right
        new = [max(vx, -(max_speed or -vx)), vy, max(vt, -(max_turn or -vt))]
        if new != [vx, vy, vt]:
            smoother['min_velocity'] = new
            changed.append(f'velocity_smoother.min_velocity={new}')

    for costmap in ('local_costmap', 'global_costmap'):
        cfg = ((data.get(costmap) or {}).get(costmap) or {}).get('ros__parameters')
        if cfg is None:
            continue
        if robot_radius is not None and 'robot_radius' in cfg:
            cfg['robot_radius'] = float(robot_radius)
            changed.append(f'{costmap}.robot_radius={robot_radius}')
        layer = cfg.get('inflation_layer')
        if inflation_radius is not None and isinstance(layer, dict):
            layer['inflation_radius'] = float(inflation_radius)
            changed.append(f'{costmap}.inflation_layer.inflation_radius={inflation_radius}')
    return changed


PROXEMICS_LAYER = 'proxemics_layer'


def add_proxemics(data, topic='/proxemics_grid'):
    """Lay the people's personal space (voice_person_perception proxemics_node) over
    both costmaps: a StaticLayer reading `topic` (an OccupancyGrid with the /map geometry,
    costs 0..100, updates on `topic`_updates), right after the map layer so inflation
    and the obstacle layers still apply. `topic` is absolute (with the robot namespace):
    a relative name would resolve under the costmap node's own namespace."""
    changed = []
    for costmap in ('global_costmap', 'local_costmap'):
        cfg = ((data.get(costmap) or {}).get(costmap) or {}).get('ros__parameters')
        if cfg is None or not isinstance(cfg.get('plugins'), list):
            continue
        plugins = cfg['plugins']
        if PROXEMICS_LAYER not in plugins:
            at = plugins.index('static_layer') + 1 if 'static_layer' in plugins else 0
            plugins.insert(at, PROXEMICS_LAYER)
        cfg[PROXEMICS_LAYER] = {
            'plugin': 'nav2_costmap_2d::StaticLayer',
            'enabled': True,
            'map_topic': topic,
            'map_subscribe_transient_local': True,
            'subscribe_to_updates': True,
        }
        # Humble's StaticLayer reads these two from the costmap node, not from the layer's
        # section, where they are ignored.
        # Over the map: never lowers a wall; without it the grid replaces the map (every wall
        # the lidar does not see right now is gone).
        cfg['use_maximum'] = True
        # Keep 1..99 as graded costs; without it all of them become free and only the lethal
        # core is left, so Nav2 passes people as if the layer were off. /map itself only has
        # 0, 100 and unknown, so it stays as it is.
        cfg['trinary_costmap'] = False
        changed.append(f'{costmap}.plugins += {PROXEMICS_LAYER} ({topic}), use_maximum, graded')
    return changed


def write_limited(source, target, proxemics_topic=None, **limits):
    """Read `source` nav2.yaml, limit it (and add the proxemics layer when
    proxemics_topic is given), write `target`. Returns the change list."""
    with open(source, encoding='utf-8') as f:
        data = yaml.safe_load(f)
    changed = limit_params(data, **limits)
    if proxemics_topic:
        changed += add_proxemics(data, proxemics_topic)
    os.makedirs(os.path.dirname(os.path.abspath(target)), exist_ok=True)
    with open(target, 'w', encoding='utf-8') as f:
        f.write('# Generated by robot_bringup from ' + source + '\n# ' +
                '\n# '.join(changed or ['(no change)']) + '\n')
        yaml.safe_dump(data, f, sort_keys=False)
    return changed


# ---- AMCL (localization.yaml): find the robot on the whole map more reliably

AMCL_MAX_PARTICLES = 4000   # TB4: 2000, thin when L spreads them over the whole map;
#                             KLD sampling drops back towards min_particles once it is sure
AMCL_UPDATE_MIN_A = 0.1     # rad; TB4: 0.2 - more laser updates while L turns slowly
AMCL_LASER_MIN_RANGE = 0.18  # m; TB4: -1 - points on the robot/tray (= slam_clean.yaml)


def tb4_localization_yaml():
    from ament_index_python.packages import get_package_share_directory
    return os.path.join(get_package_share_directory('turtlebot4_navigation'),
                        'config', 'localization.yaml')


def tune_amcl(data, max_particles=AMCL_MAX_PARTICLES, update_min_a=AMCL_UPDATE_MIN_A,
              laser_min_range=AMCL_LASER_MIN_RANGE):
    """Change the amcl section of a localization.yaml dict in place; each value only
    moves the useful way (more particles, smaller turn step, larger min range), so a
    file already tuned further is kept. Returns a list of what changed."""
    amcl = _params(data, 'amcl')
    if amcl is None:
        return []
    changed = []
    if max_particles is not None:
        if max_particles <= 0:
            raise ValueError('max_particles phải > 0')
        if isinstance(amcl.get('max_particles'), (int, float)) and \
                amcl['max_particles'] < max_particles:
            amcl['max_particles'] = int(max_particles)
            changed.append(f'amcl.max_particles={amcl["max_particles"]}')
    if _lower(amcl, 'update_min_a', update_min_a):
        changed.append(f'amcl.update_min_a={amcl["update_min_a"]}')
    if laser_min_range is not None and \
            isinstance(amcl.get('laser_min_range'), (int, float)) and \
            amcl['laser_min_range'] < laser_min_range:
        amcl['laser_min_range'] = float(laser_min_range)
        changed.append(f'amcl.laser_min_range={laser_min_range}')
    return changed


def write_amcl(source, target, **tuning):
    """Read `source` localization.yaml, tune AMCL, write `target`. Returns the changes."""
    with open(source, encoding='utf-8') as f:
        data = yaml.safe_load(f)
    changed = tune_amcl(data, **tuning)
    os.makedirs(os.path.dirname(os.path.abspath(target)), exist_ok=True)
    with open(target, 'w', encoding='utf-8') as f:
        f.write('# Generated by robot_bringup from ' + source + '\n# ' +
                '\n# '.join(changed or ['(no change)']) + '\n')
        yaml.safe_dump(data, f, sort_keys=False)
    return changed


def optional_float(text):
    """Launch argument -> float or None ('', 'none', 'auto')."""
    text = str(text).strip().lower()
    return None if text in ('', 'none', 'auto', 'default') else float(text)
