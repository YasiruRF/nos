from ._base import Substitution, normalize_to_list_of_substitutions


class LaunchConfiguration(Substitution):
    def __init__(self, variable_name, *, default=None):
        self.variable_name = normalize_to_list_of_substitutions(variable_name)
        self.default = default


class TextSubstitution(Substitution):
    def __init__(self, *, text):
        if not isinstance(text, str):
            raise TypeError("TextSubstitution text must be a str")
        self.text = text


class PathJoinSubstitution(Substitution):
    def __init__(self, substitutions):
        self.substitutions = [normalize_to_list_of_substitutions(s) for s in substitutions]


class Command(Substitution):
    def __init__(self, command, *, on_stderr="fail"):
        self.command = normalize_to_list_of_substitutions(command)


class EnvironmentVariable(Substitution):
    def __init__(self, name, *, default_value=""):
        self.name = normalize_to_list_of_substitutions(name)


class FindExecutable(Substitution):
    def __init__(self, *, name):
        self.name = normalize_to_list_of_substitutions(name)


class PythonExpression(Substitution):
    def __init__(self, expression, python_modules=["math"]):
        self.expression = normalize_to_list_of_substitutions(expression)
