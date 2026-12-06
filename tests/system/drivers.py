"""Drivers run in a subprocess with tests/ros_stubs first on PYTHONPATH.

Usage:
    python drivers.py launch <launch_file.py>
    python drivers.py lifecycle <module> <ClassName>
    python drivers.py chat <talker_module> <TalkerClass> <listener_module> <ListenerClass>

Each command prints one JSON document on stdout (logs go to stderr).
"""

import importlib
import importlib.util
import json
import sys


def _load_file(path):
    spec = importlib.util.spec_from_file_location("generated_launch", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _subs(value):
    """Render a normalized substitution list as text (for assertions)."""
    from launch._base import Substitution
    if value is None:
        return None
    if isinstance(value, str):
        return value
    if isinstance(value, Substitution):
        name = type(value).__name__
        if name == "LaunchConfiguration":
            return "$(var " + _subs(value.variable_name) + ")"
        if name == "FindPackageShare":
            return "$(find-pkg-share " + _subs(value.package) + ")"
        if name == "PathJoinSubstitution":
            return "/".join(_subs(s) for s in value.substitutions)
        return f"<{name}>"
    return "".join(_subs(v) for v in value)


def _params(parameters):
    out = []
    for entry in parameters or []:
        if isinstance(entry, dict):
            out.append({k: (v if isinstance(v, (int, float, str, bool, list)) else _subs(v))
                        for k, v in entry.items()})
        else:
            out.append(_subs(entry))
    return out


def cmd_launch(path):
    from launch import LaunchDescription
    from launch.actions import DeclareLaunchArgument, GroupAction, IncludeLaunchDescription
    from launch_ros.actions import ComposableNodeContainer, Node, PushRosNamespace

    description = _load_file(path).generate_launch_description()
    assert isinstance(description, LaunchDescription)
    report = {"arguments": [], "nodes": [], "includes": [], "components": []}

    def walk(entities, namespace):
        for entity in entities:
            if isinstance(entity, DeclareLaunchArgument):
                report["arguments"].append({
                    "name": entity.name,
                    "default": _subs(entity.default_value),
                    "description": entity.description,
                })
            elif isinstance(entity, PushRosNamespace):
                namespace = namespace + [_subs(entity.namespace)]
            elif isinstance(entity, GroupAction):
                walk(entity.actions, list(namespace))
            elif isinstance(entity, IncludeLaunchDescription):
                report["includes"].append({
                    "path": _subs(entity.launch_description_source.location),
                    "arguments": [[_subs(k), _subs(v)] for k, v in entity.launch_arguments],
                })
            elif isinstance(entity, Node):
                report["nodes"].append({
                    "kind": type(entity).__name__,
                    "package": _subs(entity.package),
                    "executable": _subs(entity.executable),
                    "name": entity.node_name,
                    "namespace": "/".join(namespace),
                    "parameters": _params(entity.parameters),
                    "remappings": [[_subs(a), _subs(b)] for a, b in entity.remappings],
                    "condition": None if entity.condition is None else _subs(entity.condition.predicate),
                })
                if isinstance(entity, ComposableNodeContainer):
                    for comp in entity.composable_node_descriptions:
                        report["components"].append({"package": _subs(comp.package),
                                                     "plugin": _subs(comp.plugin), "name": comp.name})
    walk(description.entities, [])
    return report


def cmd_lifecycle(module_name, class_name):
    import rclpy
    from rclpy.lifecycle import TransitionCallbackReturn
    from std_msgs.msg import Empty

    rclpy.init()
    node = getattr(importlib.import_module(module_name), class_name)()
    report = {"after_init": {"publishers": len(node.publishers), "subscriptions": len(node.subscriptions)}}

    def step(name):
        result = getattr(node, f"trigger_{name}")()
        assert result == TransitionCallbackReturn.SUCCESS, (name, result)
        report[name] = {"state": node.current_state.label, "publishers": len(node.publishers),
                        "subscriptions": len(node.subscriptions)}

    def trigger_frame():
        # Deliver a message on the trigger topic and run the callbacks.
        from rclpy import _core
        for sub in _core.BUS.get("trigger", []):
            sub.callback(Empty())

    step("configure")
    trigger_frame()  # inactive: lifecycle publisher must not publish
    report["published_while_inactive"] = sum(len(p.published) for p in node.publishers)
    step("activate")
    trigger_frame()
    report["published_while_active"] = sum(len(p.published) for p in node.publishers)
    step("deactivate")
    step("cleanup")
    step("configure")   # a second configure must not duplicate entities
    step("activate")
    step("shutdown")
    node.destroy_node()
    rclpy.shutdown()
    report["log"] = [m for _, _, m in rclpy.LOG]
    return report


def cmd_chat(talker_module, talker_class, listener_module, listener_class):
    import rclpy
    from rclpy.executors import SingleThreadedExecutor

    rclpy.init()
    talker = getattr(importlib.import_module(talker_module), talker_class)()
    listener = getattr(importlib.import_module(listener_module), listener_class)()
    executor = SingleThreadedExecutor()
    executor.add_node(talker)
    executor.add_node(listener)
    try:
        executor.spin()
    except KeyboardInterrupt:
        pass
    talker.on_shutdown()
    listener.on_shutdown()
    report = {"sent": sum(len(p.published) for p in talker.publishers),
              "log": [m for _, _, m in rclpy.LOG]}
    rclpy.shutdown()
    return report


if __name__ == "__main__":
    command, *args = sys.argv[1:]
    print(json.dumps(globals()[f"cmd_{command}"](*args)))
