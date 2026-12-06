"""Test double for rclpy (see tests/ros_stubs/README.md)."""

import _ros_stub_interfaces  # noqa: F401  (interface packages)

from . import _core
from ._core import ok, init, shutdown, try_shutdown, LOG  # noqa: F401

# Submodules generated code accesses as attributes (e.g. rclpy.executors).
from . import node, executors, qos, lifecycle, duration, time  # noqa: F401,E402
