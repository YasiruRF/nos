from ._base import Condition, normalize_to_list_of_substitutions


class IfCondition(Condition):
    def __init__(self, predicate_expression):
        self.predicate = normalize_to_list_of_substitutions(predicate_expression)


class UnlessCondition(Condition):
    def __init__(self, predicate_expression):
        self.predicate = normalize_to_list_of_substitutions(predicate_expression)
