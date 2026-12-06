from launch._base import Action, normalize_to_list_of_substitutions
from launch_ros.descriptions import ComposableNode

_PARAM_SCALARS = (str, int, float, bool)


def _check_parameters(parameters):
    if parameters is None:
        return
    for entry in parameters:
        if isinstance(entry, dict):
            for key, value in entry.items():
                normalize_to_list_of_substitutions(key)
                _check_param_value(key, value)
        else:
            normalize_to_list_of_substitutions(entry)  # a parameter file path


def _check_param_value(key, value):
    from launch._base import Substitution
    if isinstance(value, (_PARAM_SCALARS, Substitution)):
        return
    if isinstance(value, (list, tuple)):
        for v in value:
            _check_param_value(key, v)
        return
    if isinstance(value, dict):
        for k, v in value.items():
            _check_param_value(f"{key}.{k}", v)
        return
    raise TypeError(f"Unsupported parameter value for '{key}': {value!r}")


class Node(Action):
    def __init__(self, *, executable, package=None, name=None, namespace=None, exec_name=None,
                 parameters=None, remappings=None, ros_arguments=None, arguments=None,
                 output="log", emulate_tty=False, respawn=False, respawn_delay=0.0, **kwargs):
        super().__init__(**kwargs)
        self.executable = normalize_to_list_of_substitutions(executable)
        self.package = None if package is None else normalize_to_list_of_substitutions(package)
        self.node_name = name
        self.namespace = namespace
        _check_parameters(parameters)
        self.parameters = parameters
        self.remappings = [
            (normalize_to_list_of_substitutions(a), normalize_to_list_of_substitutions(b))
            for a, b in (remappings or [])
        ]


class LifecycleNode(Node):
    def __init__(self, *, name, namespace, **kwargs):
        normalize_to_list_of_substitutions(name)
        normalize_to_list_of_substitutions(namespace)
        super().__init__(name=name, namespace=namespace, **kwargs)


class ComposableNodeContainer(Node):
    def __init__(self, *, name, namespace, composable_node_descriptions=None, **kwargs):
        super().__init__(name=name, namespace=namespace, **kwargs)
        for desc in composable_node_descriptions or []:
            if not isinstance(desc, ComposableNode):
                raise TypeError("composable_node_descriptions must contain ComposableNode objects")
        self.composable_node_descriptions = list(composable_node_descriptions or [])


class PushRosNamespace(Action):
    def __init__(self, namespace, **kwargs):
        super().__init__(**kwargs)
        self.namespace = normalize_to_list_of_substitutions(namespace)


PushROSNamespace = PushRosNamespace
