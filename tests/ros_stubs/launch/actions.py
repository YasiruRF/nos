from ._base import Action, normalize_to_list_of_substitutions
from .launch_description_sources import PythonLaunchDescriptionSource


class DeclareLaunchArgument(Action):
    def __init__(self, name, *, default_value=None, description=None, choices=None, **kwargs):
        super().__init__(**kwargs)
        if not isinstance(name, str):
            raise TypeError("DeclareLaunchArgument name must be a str")
        self.name = name
        self.default_value = None if default_value is None \
            else normalize_to_list_of_substitutions(default_value)
        self.description = description


class GroupAction(Action):
    def __init__(self, actions, *, scoped=True, forwarding=True, launch_configurations=None, **kwargs):
        super().__init__(**kwargs)
        self.actions = list(actions)
        for action in self.actions:
            if not isinstance(action, Action):
                raise TypeError(f"GroupAction expects launch actions, got {action!r}")


class IncludeLaunchDescription(Action):
    def __init__(self, launch_description_source, *, launch_arguments=None, **kwargs):
        super().__init__(**kwargs)
        if not isinstance(launch_description_source, PythonLaunchDescriptionSource):
            raise TypeError("launch_description_source must be a LaunchDescriptionSource")
        self.launch_description_source = launch_description_source
        self.launch_arguments = [
            (normalize_to_list_of_substitutions(k), normalize_to_list_of_substitutions(v))
            for k, v in (launch_arguments or [])
        ]
