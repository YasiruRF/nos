"""rclpy.executors test double.

spin() runs timers and delivers published messages, then raises
KeyboardInterrupt after NOS_STUB_SPIN_SECONDS (default 1.0), like a user
pressing Ctrl-C.
"""

import os
import time

from . import _core


class ExternalShutdownException(Exception):
    pass


class Executor:
    def __init__(self, *, context=None):
        self._nodes = []
        self._shutdown = False

    def add_node(self, node):
        if node not in self._nodes:
            self._nodes.append(node)
        return True

    def remove_node(self, node):
        if node in self._nodes:
            self._nodes.remove(node)

    def get_nodes(self):
        return list(self._nodes)

    def _run_ready(self):
        now = time.monotonic()
        for node in list(self._nodes):
            for timer in list(node.timers):
                if timer.cancelled:
                    continue
                if timer.next_due is None:
                    timer.next_due = now + timer.period
                elif now >= timer.next_due:
                    timer.next_due = now + timer.period
                    timer.callback()
            while node._pending:
                callback, args = node._pending.pop(0)
                callback(*args)

    def spin_once(self, timeout_sec=None):
        self._run_ready()

    def spin(self):
        if self._shutdown:
            raise RuntimeError("executor has been shut down")
        if not _core.ok():
            raise ExternalShutdownException()
        deadline = time.monotonic() + float(os.environ.get("NOS_STUB_SPIN_SECONDS", "1.0"))
        while time.monotonic() < deadline:
            self._run_ready()
            time.sleep(0.005)
        raise KeyboardInterrupt

    def shutdown(self, timeout_sec=None):
        self._shutdown = True
        return True


class SingleThreadedExecutor(Executor):
    pass


class MultiThreadedExecutor(Executor):
    def __init__(self, num_threads=None, *, context=None):
        super().__init__(context=context)
        self.num_threads = num_threads
