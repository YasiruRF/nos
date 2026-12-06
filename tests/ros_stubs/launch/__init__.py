"""launch test double (see tests/ros_stubs/README.md)."""

from ._base import Action, Substitution, LaunchDescriptionEntity, normalize_to_list_of_substitutions  # noqa: F401


class LaunchDescription(LaunchDescriptionEntity):
    def __init__(self, initial_entities=None, *, deprecated_reason=None):
        self.entities = list(initial_entities or [])
        for entity in self.entities:
            if not isinstance(entity, LaunchDescriptionEntity):
                raise TypeError(f"LaunchDescription entities must be launch actions, got {entity!r}")

    def add_action(self, action):
        if not isinstance(action, LaunchDescriptionEntity):
            raise TypeError(f"expected a launch action, got {action!r}")
        self.entities.append(action)
