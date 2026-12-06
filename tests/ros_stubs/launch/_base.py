class LaunchDescriptionEntity:
    pass


class Substitution:
    pass


class Condition:
    pass


class Action(LaunchDescriptionEntity):
    def __init__(self, *, condition=None):
        if condition is not None and not isinstance(condition, Condition):
            raise TypeError(f"condition must be a launch Condition, got {condition!r}")
        self.condition = condition


def normalize_to_list_of_substitutions(subs):
    """Mirror of launch.utilities.normalize_to_list_of_substitutions."""
    def check(x):
        if isinstance(x, str):
            return x
        if isinstance(x, Substitution):
            return x
        raise TypeError(
            f"Failed to normalize given item of type '{type(x)}', when only 'str' or "
            f"'launch.Substitution' were expected.")

    if isinstance(subs, (str, Substitution)):
        return [check(subs)]
    try:
        items = list(subs)
    except TypeError:
        raise TypeError(
            f"Failed to normalize given item of type '{type(subs)}', when only 'str' or "
            f"'launch.Substitution' were expected.")
    return [check(x) for x in items]
