"""Fabricates ROS interface packages (``<pkg>.msg/.srv/.action``) on import."""

import importlib.abc
import importlib.machinery
import sys
import types

INTERFACE_PACKAGES = {
    "std_msgs", "geometry_msgs", "sensor_msgs", "nav_msgs", "std_srvs",
    "example_interfaces", "action_tutorials_interfaces", "turtlesim",
    "turtlesim_msgs", "nav2_msgs", "diagnostic_msgs", "visualization_msgs",
    "trajectory_msgs", "builtin_interfaces", "lifecycle_msgs",
    "test_msgs", "shape_msgs", "stereo_msgs", "tf2_msgs",
}
_KINDS = ("msg", "srv", "action")
_SUBTYPES = {
    "srv": ("Request", "Response"),
    "action": ("Goal", "Result", "Feedback"),
}


class Message:
    """Base class of every fabricated interface type.

    Unknown fields spring into existence as nested messages, so that
    ``msg.linear.x = 2.0`` works for any message.
    """

    _ros_type = "pkg/msg/Message"

    def __init__(self, **fields):
        for key, value in fields.items():
            setattr(self, key, value)

    def __getattr__(self, name):
        if name.startswith("_"):
            raise AttributeError(name)
        value = Message()
        object.__setattr__(self, name, value)
        return value

    def __repr__(self):
        fields = {k: v for k, v in vars(self).items()}
        return f"{type(self)._ros_type}({fields})"


def _make_type(package, kind, name):
    attrs = {"_ros_type": f"{package}/{kind}/{name}", "__module__": f"{package}.{kind}"}
    cls = type(name, (Message,), attrs)
    for sub in _SUBTYPES.get(kind, ()):
        setattr(cls, sub, type(f"{name}_{sub}", (Message,),
                               {"_ros_type": f"{package}/{kind}/{name}_{sub}",
                                "__module__": f"{package}.{kind}"}))
    return cls


def _make_kind_module(package, kind):
    module = types.ModuleType(f"{package}.{kind}")
    cache = {}

    def __getattr__(name):
        # Only CamelCase names are interface types; everything else is missing,
        # and there is deliberately no __all__ (so "import *" imports nothing).
        if name[:1].isupper() and name.isidentifier():
            if name not in cache:
                cache[name] = _make_type(package, kind, name)
            return cache[name]
        raise AttributeError(f"module '{package}.{kind}' has no attribute '{name}'")

    module.__getattr__ = __getattr__
    return module


class _Loader(importlib.abc.Loader):
    def create_module(self, spec):
        package, _, kind = spec.name.partition(".")
        if kind:
            return _make_kind_module(package, kind)
        module = types.ModuleType(package)
        module.__path__ = []
        return module

    def exec_module(self, module):
        pass


class _Finder(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path, target=None):
        package, _, kind = fullname.partition(".")
        if package not in INTERFACE_PACKAGES or (kind and kind not in _KINDS):
            return None
        return importlib.machinery.ModuleSpec(fullname, _Loader(), is_package=not kind)


if not any(isinstance(f, _Finder) for f in sys.meta_path):
    sys.meta_path.append(_Finder())
