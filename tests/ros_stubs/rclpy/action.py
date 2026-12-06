from enum import IntEnum

from .node import _check_type


class GoalResponse(IntEnum):
    REJECT = 1
    ACCEPT = 2


class CancelResponse(IntEnum):
    REJECT = 1
    ACCEPT = 2


class ActionServer:
    def __init__(self, node, action_type, action_name, execute_callback, *, callback_group=None,
                 goal_callback=None, handle_accepted_callback=None, cancel_callback=None,
                 goal_service_qos_profile=None, result_service_qos_profile=None,
                 cancel_service_qos_profile=None, feedback_pub_qos_profile=None,
                 status_pub_qos_profile=None, result_timeout=900):
        _check_type(action_type, "action_type")
        for cb in (execute_callback, goal_callback, cancel_callback):
            if cb is not None and not callable(cb):
                raise TypeError("action callbacks must be callable")
        self.node, self.action_type, self.action_name = node, action_type, action_name
        self.execute_callback = execute_callback
        self.destroyed = False

    def destroy(self):
        self.destroyed = True


class ActionClient:
    def __init__(self, node, action_type, action_name, *, callback_group=None, **qos):
        _check_type(action_type, "action_type")
        self.node, self.action_type, self.action_name = node, action_type, action_name
        self.destroyed = False

    def wait_for_server(self, timeout_sec=None):
        return False

    def destroy(self):
        self.destroyed = True
