"""rclpy.lifecycle test double: the ROS 2 managed-node state machine."""

from enum import IntEnum

from .node import Node, Publisher


class TransitionCallbackReturn(IntEnum):
    SUCCESS = 97
    FAILURE = 98
    ERROR = 99


class State:
    def __init__(self, state_id, label):
        self.state_id = state_id
        self.label = label

    def __repr__(self):
        return f"State({self.label})"


UNCONFIGURED = State(1, "unconfigured")
INACTIVE = State(2, "inactive")
ACTIVE = State(3, "active")
FINALIZED = State(4, "finalized")


class LifecyclePublisher(Publisher):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.enabled = False

    def on_activate(self, state):
        self.enabled = True
        return TransitionCallbackReturn.SUCCESS

    def on_deactivate(self, state):
        self.enabled = False
        return TransitionCallbackReturn.SUCCESS

    def publish(self, msg):
        if not self.enabled:
            self.node.get_logger().warning(
                f"Trying to publish on the topic '{self.name}', but the publisher is not activated")
            return
        super().publish(msg)


class LifecycleNode(Node):
    _TRANSITIONS = {
        "configure": ("unconfigured", "on_configure", INACTIVE),
        "cleanup": ("inactive", "on_cleanup", UNCONFIGURED),
        "activate": ("inactive", "on_activate", ACTIVE),
        "deactivate": ("active", "on_deactivate", INACTIVE),
    }

    def __init__(self, node_name, *, enable_communication_interface=True, **kwargs):
        super().__init__(node_name, **kwargs)
        self._state = UNCONFIGURED
        self._managed_entities = set()

    @property
    def current_state(self):
        return self._state

    # Default transition callbacks (same behaviour as rclpy).
    def on_configure(self, state):
        return TransitionCallbackReturn.SUCCESS

    def on_cleanup(self, state):
        return TransitionCallbackReturn.SUCCESS

    def on_shutdown(self, state):
        return TransitionCallbackReturn.SUCCESS

    def on_activate(self, state):
        for entity in self._managed_entities:
            entity.on_activate(state)
        return TransitionCallbackReturn.SUCCESS

    def on_deactivate(self, state):
        for entity in self._managed_entities:
            entity.on_deactivate(state)
        return TransitionCallbackReturn.SUCCESS

    def on_error(self, state):
        return TransitionCallbackReturn.SUCCESS

    def _call(self, method, target):
        result = getattr(self, method)(self._state)
        if not isinstance(result, TransitionCallbackReturn):
            raise TypeError(f"{method} must return a TransitionCallbackReturn, got {result!r}")
        if result == TransitionCallbackReturn.SUCCESS:
            self._state = target
        return result

    def _trigger(self, transition):
        source, method, target = self._TRANSITIONS[transition]
        if self._state.label != source:
            raise RuntimeError(f"Transition '{transition}' is not valid from state '{self._state.label}'")
        return self._call(method, target)

    def trigger_configure(self):
        return self._trigger("configure")

    def trigger_cleanup(self):
        return self._trigger("cleanup")

    def trigger_activate(self):
        return self._trigger("activate")

    def trigger_deactivate(self):
        return self._trigger("deactivate")

    def trigger_shutdown(self):
        if self._state.label not in ("unconfigured", "inactive", "active"):
            raise RuntimeError(f"Transition 'shutdown' is not valid from state '{self._state.label}'")
        return self._call("on_shutdown", FINALIZED)

    def create_lifecycle_publisher(self, msg_type, topic, qos_profile, *, callback_group=None,
                                   event_callbacks=None, qos_overriding_options=None):
        from .node import _check_qos, _check_topic, _check_type
        _check_type(msg_type, "msg_type")
        _check_topic(topic)
        _check_qos(qos_profile)
        pub = LifecyclePublisher(self, msg_type, topic, qos_profile, callback_group=callback_group)
        self.publishers.append(pub)
        self._managed_entities.add(pub)
        return pub

    def destroy_lifecycle_publisher(self, publisher):
        self._managed_entities.discard(publisher)
        return self.destroy_publisher(publisher)
