from launch._base import normalize_to_list_of_substitutions


class ComposableNode:
    def __init__(self, *, package, plugin, name=None, namespace=None, parameters=None,
                 remappings=None, extra_arguments=None, condition=None):
        self.package = normalize_to_list_of_substitutions(package)
        self.plugin = normalize_to_list_of_substitutions(plugin)
        self.name = name
        self.parameters = parameters
