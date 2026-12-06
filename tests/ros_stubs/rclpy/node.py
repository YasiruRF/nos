"""rclpy.node test double."""

import re

from . import _core
from .parameter import Parameter
from .qos import QoSProfile
from .time import Clock
from _ros_stub_interfaces import Message

_NODE_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_TOPIC_NAME = re.compile(r"^~?/?[A-Za-z_{][A-Za-z0-9_{}]*(/[A-Za-z_{][A-Za-z0-9_{}]*)*$")


class InvalidNodeNameException(ValueError):
    pass


class InvalidTopicNameException(ValueError):
    pass


class ParameterAlreadyDeclaredException(Exception):
    pass


class ParameterNotDeclaredException(Exception):
    pass


class InvalidParameterValueException(Exception):
    pass


class RcutilsLogger:
    def __init__(self, name):
        self.name = name

    def debug(self, msg, **kw):
        _core.log("DEBUG", self.name, msg)

    def info(self, msg, **kw):
        _core.log("INFO", self.name, msg)

    def warning(self, msg, **kw):
        _core.log("WARN", self.name, msg)

    warn = warning

    def error(self, msg, **kw):
        _core.log("ERROR", self.name, msg)

    def fatal(self, msg, **kw):
        _core.log("FATAL", self.name, msg)


def _check_type(type_, what):
    if not (isinstance(type_, type) and issubclass(type_, Message)):
        raise TypeError(f"{what} must be a ROS interface type, got {type_!r}")


def _check_topic(name):
    if not isinstance(name, str) or not _TOPIC_NAME.match(name):
        raise InvalidTopicNameException(f"Invalid topic/service name: {name!r}")


def _check_qos(qos):
    if isinstance(qos, bool) or not isinstance(qos, (int, QoSProfile)):
        raise TypeError(f"Expected QoSProfile or int, but received {type(qos)!r}")


class Entity:
    def __init__(self, node, type_, name, **kwargs):
        self.node = node
        self.type_ = type_
        self.name = name
        self.kwargs = kwargs
        self.destroyed = False

    def destroy(self):
        self.destroyed = True


class Publisher(Entity):
    def __init__(self, node, msg_type, topic, qos, **kw):
        super().__init__(node, msg_type, topic, **kw)
        self.published = []

    def publish(self, msg):
        if self.destroyed:
            raise RuntimeError("publisher has been destroyed")
        if not isinstance(msg, self.type_):
            raise TypeError(f"Expected {self.type_.__name__}, got {type(msg).__name__}")
        self.published.append(msg)
        for sub in list(_core.BUS.get(self.name, [])):
            if not sub.destroyed:
                sub.node._pending.append((sub.callback, (msg,)))

    def get_subscription_count(self):
        return len(_core.BUS.get(self.name, []))


class Subscription(Entity):
    def __init__(self, node, msg_type, topic, callback, qos, **kw):
        super().__init__(node, msg_type, topic, **kw)
        self.callback = callback
        _core.BUS.setdefault(topic, []).append(self)


class Service(Entity):
    def __init__(self, node, srv_type, name, callback, **kw):
        super().__init__(node, srv_type, name, **kw)
        self.callback = callback


class Client(Entity):
    def wait_for_service(self, timeout_sec=None):
        return False

    def service_is_ready(self):
        return False

    def call_async(self, request):
        raise RuntimeError("no service available in the rclpy test double")


class Timer:
    def __init__(self, period, callback):
        if not isinstance(period, (int, float)) or isinstance(period, bool) or period < 0:
            raise TypeError(f"timer_period_sec must be a non-negative number, got {period!r}")
        if not callable(callback):
            raise TypeError("timer callback must be callable")
        self.period = float(period)
        self.callback = callback
        self.next_due = None
        self.cancelled = False

    def cancel(self):
        self.cancelled = True

    def destroy(self):
        self.cancelled = True


class Node:
    def __init__(self, node_name, *, context=None, cli_args=None, namespace=None,
                 use_global_arguments=True, enable_rosout=True, start_parameter_services=True,
                 parameter_overrides=None, allow_undeclared_parameters=False,
                 automatically_declare_parameters_from_overrides=False,
                 enable_logger_service=False):
        if not _core.ok():
            raise _core.NotInitializedException("rclpy.init() has not been called")
        if not isinstance(node_name, str) or not _NODE_NAME.match(node_name):
            raise InvalidNodeNameException(f"Invalid node name: {node_name!r}")
        self._name = node_name
        self._namespace = namespace or "/"
        self._parameters = {}
        self._overrides = {p.name: p.value for p in (parameter_overrides or [])}
        self._descriptors = {}
        self.publishers = []
        self.subscriptions = []
        self.services = []
        self.clients = []
        self.timers = []
        self._pending = []
        self._logger = RcutilsLogger(node_name)
        self.destroyed = False

    # -- identity -------------------------------------------------------------
    def get_name(self):
        return self._name

    def get_namespace(self):
        return self._namespace

    def get_fully_qualified_name(self):
        return f"{self._namespace.rstrip('/')}/{self._name}"

    def get_logger(self):
        return self._logger

    def get_clock(self):
        return Clock()

    # -- parameters -----------------------------------------------------------
    def declare_parameter(self, name, value=None, descriptor=None, ignore_override=False):
        if not isinstance(name, str) or not name:
            raise TypeError(f"Parameter name must be a non-empty string, got {name!r}")
        if name in self._parameters:
            raise ParameterAlreadyDeclaredException(name)
        if name in self._overrides and not ignore_override:
            value = self._overrides[name]
        Parameter.Type.from_parameter_value(value)  # raises TypeError on bad types
        if descriptor is not None:
            self._check_range(name, value, descriptor)
            self._descriptors[name] = descriptor
        self._parameters[name] = Parameter(name, value=value)
        return self._parameters[name]

    def _check_range(self, name, value, descriptor):
        for rng in list(getattr(descriptor, "floating_point_range", []) or []) + \
                list(getattr(descriptor, "integer_range", []) or []):
            if value is None:
                continue
            if not (rng.from_value <= value <= rng.to_value):
                raise InvalidParameterValueException(
                    f"{name}: {value} is not within [{rng.from_value}, {rng.to_value}]")

    def get_parameter(self, name):
        if name not in self._parameters:
            raise ParameterNotDeclaredException(name)
        return self._parameters[name]

    def has_parameter(self, name):
        return name in self._parameters

    def set_parameters(self, parameters):
        for p in parameters:
            if p.name not in self._parameters:
                raise ParameterNotDeclaredException(p.name)
            if p.name in self._descriptors:
                self._check_range(p.name, p.value, self._descriptors[p.name])
            self._parameters[p.name] = p
        return [True for _ in parameters]

    # -- entities ---------------------------------------------------------------
    def create_publisher(self, msg_type, topic, qos_profile, *, callback_group=None,
                         event_callbacks=None, qos_overriding_options=None, publisher_class=None):
        _check_type(msg_type, "msg_type")
        _check_topic(topic)
        _check_qos(qos_profile)
        pub = Publisher(self, msg_type, topic, qos_profile, callback_group=callback_group)
        self.publishers.append(pub)
        return pub

    def create_subscription(self, msg_type, topic, callback, qos_profile, *, callback_group=None,
                            event_callbacks=None, qos_overriding_options=None, raw=False):
        _check_type(msg_type, "msg_type")
        _check_topic(topic)
        _check_qos(qos_profile)
        if not callable(callback):
            raise TypeError("subscription callback must be callable")
        sub = Subscription(self, msg_type, topic, callback, qos_profile, callback_group=callback_group)
        self.subscriptions.append(sub)
        return sub

    def create_service(self, srv_type, srv_name, callback, *, qos_profile=None, callback_group=None):
        _check_type(srv_type, "srv_type")
        _check_topic(srv_name)
        if not callable(callback):
            raise TypeError("service callback must be callable")
        srv = Service(self, srv_type, srv_name, callback, callback_group=callback_group)
        self.services.append(srv)
        return srv

    def create_client(self, srv_type, srv_name, *, qos_profile=None, callback_group=None):
        _check_type(srv_type, "srv_type")
        _check_topic(srv_name)
        client = Client(self, srv_type, srv_name, callback_group=callback_group)
        self.clients.append(client)
        return client

    def create_timer(self, timer_period_sec, callback, callback_group=None, clock=None, autostart=True):
        timer = Timer(timer_period_sec, callback)
        self.timers.append(timer)
        return timer

    def _destroy(self, collection, entity):
        if entity in collection:
            collection.remove(entity)
            entity.destroy()
            return True
        return False

    def destroy_publisher(self, publisher):
        return self._destroy(self.publishers, publisher)

    def destroy_subscription(self, subscription):
        topic_subs = _core.BUS.get(subscription.name, [])
        if subscription in topic_subs:
            topic_subs.remove(subscription)
        return self._destroy(self.subscriptions, subscription)

    def destroy_service(self, service):
        return self._destroy(self.services, service)

    def destroy_client(self, client):
        return self._destroy(self.clients, client)

    def destroy_timer(self, timer):
        return self._destroy(self.timers, timer)

    def destroy_node(self):
        for sub in list(self.subscriptions):
            self.destroy_subscription(sub)
        self.destroyed = True
