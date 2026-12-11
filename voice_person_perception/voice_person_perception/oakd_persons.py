"""People from the OAK-D's own neural network (spatial detections) -> the person contract.

The OAK-D Pro on the TurtleBot 4 has an Intel Myriad X chip: with the depthai_ros_driver
set to i_nn_type: spatial (robot_bringup/config/oakd_pro_spatial.yaml) the camera itself
runs the detector (YOLO / MobileNet) and measures each box's 3D position from its stereo
depth. It publishes vision_msgs/Detection3DArray on /oakd/nn/spatial_detections; this
module keeps the people, gives them stable ids and works out distance, bearing and
"walking towards the robot", exactly as person_detector_node does with YOLO on the host.

Camera frame of the detections: x right, z forward (metres); y (up/down) is not used.
"""

import math

from voice_person_perception.person_math import PersonSmoother

# class ids that mean "person": COCO (YOLO) 0, VOC (MobileNet-SSD) 15
PERSON_LABELS = ('0', 'person')


def to_polar(x, z):
    """(distance on the floor, bearing in degrees, left positive) of a point in the
    camera frame; distance None when the stereo had no depth for it (z ~ 0)."""
    bearing = -math.degrees(math.atan2(x, z)) if z > 1e-3 else \
        (-90.0 if x > 0 else 90.0 if x < 0 else 0.0)
    distance = math.hypot(x, z) if z > 0.05 else None
    return distance, bearing


class SpatialPersons:
    """Ids by nearest neighbour (the driver gives no tracker), smoothing and approach
    from PersonSmoother. update() -> contract persons (dicts)."""

    def __init__(self, labels=PERSON_LABELS, min_score=0.5, max_jump_m=0.8, ttl_s=1.0,
                 approach_speed=0.2, min_m=0.2, max_m=8.0):
        self.labels = {str(x).strip().lower() for x in labels}
        self.min_score = min_score
        self.max_jump_m = max_jump_m
        self.ttl_s = ttl_s
        self.min_m, self.max_m = min_m, max_m
        self._smoother = PersonSmoother(approach_speed=approach_speed, ttl_s=ttl_s)
        self._tracks = {}           # id -> (t, x, z)
        self._next_id = 1

    def is_person(self, label):
        return str(label).strip().lower() in self.labels

    def update(self, now, detections):
        """detections: [(label, score, x, y, z)] in metres. -> [(person dict, index of the
        detection)] nearest first."""
        from voice_person_perception import contract
        for tid in [t for t, (seen, _, _) in self._tracks.items() if now - seen > self.ttl_s]:
            del self._tracks[tid]
        people = [(i, d) for i, d in enumerate(detections)
                  if self.is_person(d[0]) and d[1] >= self.min_score]
        free = dict(self._tracks)
        out = []
        # the most certain detections pick their track first
        for i, (_, score, x, _, z) in sorted(people, key=lambda p: -p[1][1]):
            tid, best = None, self.max_jump_m
            for t, (_, tx, tz) in free.items():
                d = math.hypot(x - tx, z - tz)
                if d < best:
                    tid, best = t, d
            if tid is None:
                tid, self._next_id = self._next_id, self._next_id + 1
            else:
                free.pop(tid)
            self._tracks[tid] = (now, x, z)
            distance, bearing = to_polar(x, z)
            if distance is not None and not (self.min_m <= distance <= self.max_m):
                distance = None
            distance, bearing, approaching = self._smoother.update(tid, now, distance, bearing)
            out.append((contract.make_person(tid, distance, bearing, score, approaching,
                                             'oakd'), i))
        out.sort(key=lambda p: (p[0]['distance_m'] is None, p[0]['distance_m'] or 0.0))
        return out


def box_on_image(center_x, center_y, size_x, size_y, nn_size, image_w, image_h):
    """The detection's 2D box (pixels of the NN input, as the driver writes it into
    Detection3D.bbox) on the preview picture; None if the driver gave no 2D size."""
    if size_x <= 1 or size_y <= 1 or nn_size <= 0:
        return None
    sx, sy = image_w / nn_size, image_h / nn_size
    return ((center_x - size_x / 2) * sx, (center_y - size_y / 2) * sy,
            (center_x + size_x / 2) * sx, (center_y + size_y / 2) * sy)
