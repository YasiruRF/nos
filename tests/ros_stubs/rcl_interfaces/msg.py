class FloatingPointRange:
    def __init__(self, *, from_value=0.0, to_value=0.0, step=0.0):
        for v in (from_value, to_value, step):
            if not isinstance(v, float):
                raise AssertionError("The 'from_value'/'to_value'/'step' fields must be of type 'float'")
        self.from_value, self.to_value, self.step = from_value, to_value, step


class IntegerRange:
    def __init__(self, *, from_value=0, to_value=0, step=0):
        for v in (from_value, to_value, step):
            if not isinstance(v, int) or isinstance(v, bool):
                raise AssertionError("The 'from_value'/'to_value'/'step' fields must be of type 'int'")
        self.from_value, self.to_value, self.step = from_value, to_value, step


class ParameterDescriptor:
    def __init__(self, *, name="", type=0, description="", additional_constraints="",
                 read_only=False, dynamic_typing=False, floating_point_range=None, integer_range=None):
        self.name = name
        self.description = description
        self.read_only = read_only
        self.floating_point_range = floating_point_range or []
        self.integer_range = integer_range or []
