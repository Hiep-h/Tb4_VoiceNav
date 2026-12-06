"""Small helpers shared by the nodes (no ROS imports at module level).

atomic_write: a power cut or a crash while saving leaves either the old file or the new
one, never half of it (stations, last robot pose, cleaned maps).
"""

from __future__ import annotations

import os
import signal
import tempfile


def atomic_write(path, data, mode=0o644):
    """Write str or bytes to `path` through a unique temp file + fsync + rename."""
    path = os.path.abspath(os.path.expanduser(path))
    folder = os.path.dirname(path)
    os.makedirs(folder, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=folder, prefix='.' + os.path.basename(path) + '.',
                               suffix='.tmp')
    try:
        with os.fdopen(fd, 'wb') as f:
            f.write(data.encode('utf-8') if isinstance(data, str) else data)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise
    try:                                   # make the rename itself durable
        dfd = os.open(folder, os.O_RDONLY)
        try:
            os.fsync(dfd)
        finally:
            os.close(dfd)
    except OSError:
        pass


def sigterm_as_ctrl_c():
    """`kill` / systemd / a closing launch send SIGTERM: run the same cleanup as Ctrl+C
    (cancel the Nav2 goal, stop SLAM/Nav2 started by a GUI)."""
    def handler(signum, frame):
        raise KeyboardInterrupt
    try:
        signal.signal(signal.SIGTERM, handler)
    except ValueError:                     # not the main thread
        pass


def shutdown(node, spinner=None):
    """Stop rclpy first (ends a spin thread), then destroy the node; safe after Ctrl+C,
    when rclpy may already be shut down."""
    import rclpy
    if rclpy.ok():
        rclpy.shutdown()
    if spinner is not None:
        spinner.join(timeout=2.0)
    try:
        node.destroy_node()
    except Exception:  # noqa: BLE001 - already gone during shutdown
        pass
