"""Regression tests for launch file generation (#8, #9, #10)."""

import ast

from nos.compiler.pipeline import CompilerPipeline
from tests.helpers import assert_valid_python


def compile_launch(source: str) -> str:
    result = CompilerPipeline().compile_string(source, "t.node")
    assert result.success, result.errors
    assert_valid_python(result.files)
    (name,) = [n for n in result.files if n.endswith("_launch.py")]
    return result.files[name]


def returned_actions_include(code: str, call_name: str) -> bool:
    """True if a ``name = Call(...)`` assignment is appended to ``actions``."""
    tree = ast.parse(code)
    assigned = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Call):
            func = node.value.func
            if isinstance(func, ast.Name) and func.id == call_name:
                assigned[node.targets[0].id] = True
    appended = {
        n.value.args[0].id
        for n in ast.walk(tree)
        if isinstance(n, ast.Expr)
        and isinstance(n.value, ast.Call)
        and isinstance(n.value.func, ast.Attribute)
        and n.value.func.attr == "append"
        and isinstance(n.value.args[0], ast.Name)
    }
    return bool(assigned) and all(name in appended for name in assigned)


INCLUDE_ARGS = """package a
launch L {
  include "other.launch.py" { args: { speed: 2 } }
}
"""

INCLUDE_PLAIN = """package a
launch L {
  include "other.launch.py" { }
}
"""


class TestInclude:
    def test_include_with_args_is_valid_python(self):
        code = compile_launch(INCLUDE_ARGS)
        assert "launch_arguments={'speed': \"2\"}.items()" in code

    def test_include_without_args_is_valid_python(self):
        compile_launch(INCLUDE_PLAIN)

    def test_include_uses_real_package_not_empty_string(self):
        code = compile_launch(INCLUDE_ARGS)
        assert "FindPackageShare('a')" in code
        assert "FindPackageShare('')" not in code


class TestArguments:
    SRC = """package a
launch L {
  arguments { speed: float = 1.5  name: string = "x" }
}
"""

    def test_arguments_are_returned_in_launch_description(self):
        code = compile_launch(self.SRC)
        assert returned_actions_include(code, "DeclareLaunchArgument")
        assert "actions.append(declare_speed)" in code
        assert "actions.append(declare_name)" in code

    def test_defaults_are_strings(self):
        code = compile_launch(self.SRC)
        assert 'default_value="1.5"' in code
        assert 'default_value="x"' in code


class TestPackageAndExecutableNames:
    SRC = """package my_pkg
launch L {
  group g @namespace("ns") {
    x1: LidarDriver { parameters: { rate: 10 } }
  }
}
"""

    def test_uses_generated_package_and_entry_point(self):
        code = compile_launch(self.SRC)
        assert "package='my_pkg'" in code
        assert "executable='lidar_driver_node'" in code
        assert "package='lidar_driver'" not in code

    def test_namespace_pushed_into_group(self):
        code = compile_launch(self.SRC)
        assert 'PushRosNamespace("ns")' in code

    def test_imported_node_uses_its_package(self):
        src = """package my_pkg
import other_pkg::Planner
launch L {
  group g @namespace("ns") { p: Planner { } }
}
"""
        code = compile_launch(src)
        assert "package='other_pkg'" in code
        assert "executable='planner_node'" in code

    def test_lifecycle_manager_uses_real_package(self):
        src = """package a
launch L {
  lifecycle mgr manager { manages: [x] }
}
"""
        code = compile_launch(src)
        assert "package='nav2_lifecycle_manager'" in code
        assert "package='lifecycle_manager'" not in code


class _Stub:
    """Records the call it stands in for."""

    def __init__(self, *args, **kwargs):
        self.args = args
        self.kwargs = kwargs


class _LaunchConfiguration(_Stub):
    def perform(self, context):
        return context[self.args[0]]


def _run_launch_with_stubs(code: str):
    """Execute a generated launch file against stand-ins for the launch packages."""
    import sys
    import types

    names = {
        "launch": ["LaunchDescription", "Condition"],
        "launch.actions": ["DeclareLaunchArgument", "GroupAction", "IncludeLaunchDescription"],
        "launch.conditions": ["IfCondition", "UnlessCondition"],
        "launch.substitutions": ["LaunchConfiguration"],
        "launch.launch_description_sources": ["PythonLaunchDescriptionSource"],
        "launch_ros.actions": ["Node", "ComposableNodeContainer", "PushRosNamespace"],
        "launch_ros.descriptions": ["ComposableNode"],
        "launch_ros.substitutions": ["FindPackageShare"],
    }
    saved = {m: sys.modules.get(m) for m in names}
    try:
        for module, classes in names.items():
            mod = types.ModuleType(module)
            for cls in classes:
                base = _LaunchConfiguration if cls == "LaunchConfiguration" else _Stub
                setattr(mod, cls, type(cls, (base,), {}))
            sys.modules[module] = mod
        namespace: dict = {}
        exec(compile(code, "launch.py", "exec"), namespace)
        return namespace["generate_launch_description"]()
    finally:
        for module, old in saved.items():
            if old is None:
                sys.modules.pop(module, None)
            else:
                sys.modules[module] = old


def _condition_result(condition, values):
    """Resolve a condition the way launch would, for the given argument values."""
    if type(condition).__name__ == "Condition":
        return condition.kwargs["predicate"](values)
    inner = condition.args[0]
    text = values[inner.args[0]] if type(inner).__name__ == "LaunchConfiguration" else inner
    result = text.lower() in ("true", "1")
    return not result if type(condition).__name__ == "UnlessCondition" else result


CONDITIONS = """package a
node Cam { }
launch L {
  arguments {
    use_sim: bool = false
    mode: string = "real"
    speed: float = 1.0
  }
  group g @namespace("ns") {
    a: Cam { } @when(use_sim)
    b: Cam { } @when(!use_sim)
    c: Cam { } @when(mode == "sim")
    d: Cam { } @when(speed > 2.5)
    e: Cam { } @when(use_sim && mode != "sim")
    f: Cam { } @when(!(mode == "sim") || speed <= 1)
    g: Cam { } @when(speed * 2 + 1 > 4)
  }
}
"""


class TestLaunchConditions:
    def _conditions(self, values):
        description = _run_launch_with_stubs(compile_launch(CONDITIONS))
        (group,) = [a for a in description.args[0] if type(a).__name__ == "GroupAction"]
        nodes = [a for a in group.args[0] if type(a).__name__ == "Node"]
        return {n.kwargs["name"]: _condition_result(n.kwargs["condition"], values) for n in nodes}

    def test_conditions_are_deferred_to_launch_time(self):
        code = compile_launch(CONDITIONS)
        assert "IfCondition(use_sim)" in code
        assert "UnlessCondition(use_sim)" in code
        assert "Condition(predicate=lambda context: " in code
        assert "PythonExpression" not in code

    def test_defaults(self):
        got = self._conditions({"use_sim": "false", "mode": "real", "speed": "1.0"})
        assert got == {"a": False, "b": True, "c": False, "d": False, "e": False, "f": True, "g": False}

    def test_overrides(self):
        got = self._conditions({"use_sim": "True", "mode": "sim", "speed": "3"})
        assert got == {"a": True, "b": False, "c": True, "d": True, "e": False, "f": False, "g": True}

    def test_mixed(self):
        got = self._conditions({"use_sim": "true", "mode": "real", "speed": "0.5"})
        assert got == {"a": True, "b": False, "c": False, "d": False, "e": True, "f": True, "g": False}

    def test_argument_text_is_never_evaluated_as_code(self):
        """A quote or backslash in an argument is data, not expression source."""
        got = self._conditions({"use_sim": "false", "mode": "O'Reilly\\", "speed": "1"})
        assert got["c"] is False and got["f"] is True


class TestLifecycleManagerNames:
    SRC = """package a
node Cam { lifecycle: managed }
launch L {
  group sensors @namespace("sensors") {
    camera: Cam { }
  }
  group fixed @namespace("/robot/arm") {
    gripper: Cam { }
  }
  lifecycle manager m {
    manages: [camera, gripper]
  }
}
"""

    def _parameters(self):
        description = _run_launch_with_stubs(compile_launch(self.SRC))
        (manager,) = [a for a in description.args[0] if a.kwargs.get("name") == "m"]
        return manager.kwargs["parameters"][0]

    def test_managed_nodes_are_named_with_their_group_namespace(self):
        assert self._parameters()["node_names"] == ["sensors/camera", "/robot/arm/gripper"]

    def test_manager_does_not_wait_for_bonds(self):
        """NOS lifecycle nodes create no bond, so Nav2 would abort the bringup."""
        assert self._parameters()["bond_timeout"] == 0.0


class TestExternalLaunchTargets:
    SRC = """package a
launch L {
  group g @namespace("g") {
    rect: Rectifier { } @ros_package("image_proc") @executable("rectify_node")
  }
  container c @container("vision") {
    resize: ResizeNode @load_component @ros_package("image_proc") @plugin("image_proc::ResizeNode")
  }
}
"""

    def test_node_and_component_from_another_package(self):
        code = compile_launch(self.SRC)
        assert "package='image_proc',\n            executable='rectify_node'" in code
        assert "package='image_proc',\n                plugin='image_proc::ResizeNode'" in code

    def test_unknown_or_misplaced_instance_constraints_are_reported(self):
        from nos.compiler.pipeline import CompilerPipeline

        src = self.SRC.replace('@executable("rectify_node")', '@plugin("x") @bogus')
        result = CompilerPipeline().compile_string(src, "t.node")
        assert any("@plugin cannot be applied" in e for e in result.errors), result.errors
        assert any("@bogus" in w for w in result.warnings), result.warnings


def test_include_of_a_launch_declaration_uses_its_generated_file():
    result = CompilerPipeline().compile_string("package a\nlaunch Chat { }\nlaunch Up { include Chat { } }\n", "t.node")
    assert result.success, result.errors
    code = result.files["up_launch.py"]
    assert "'/launch/', \"chat_launch.py\"" in code
