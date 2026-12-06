"""Individual regression tests for the fixed GitHub issues.

Each class reproduces the issue's example and checks the generated code
statically (``ast.parse`` / pyflakes). Running the generated code against the
ROS 2 test doubles is covered by ``tests/system``.
"""

import ast

import pytest

from nos.ast.nodes import ListType, PrimitiveType, QualifiedType, StructType
from nos.compiler.pipeline import CompilerPipeline
from nos.codegen import LaunchTranspiler, PythonGenerator


def compile_ok(source, name="test.node"):
    result = CompilerPipeline().compile_string(source, name)
    assert result.success, f"compilation failed: {result.errors}"
    for path, code in result.files.items():
        ast.parse(code, filename=path)  # every generated file must be valid Python
    return result


def compile_fail(source, name="test.node"):
    result = CompilerPipeline().compile_string(source, name)
    assert not result.success
    return result


def pyflakes_messages(code, filename="gen.py"):
    pyflakes_api = pytest.importorskip("pyflakes.api")
    from pyflakes import reporter as pyflakes_reporter
    import io

    out, err = io.StringIO(), io.StringIO()
    pyflakes_api.check(code, filename, pyflakes_reporter.Reporter(out, err))
    return out.getvalue().splitlines() + err.getvalue().splitlines()


def launch_function(code):
    """The body statements of generate_launch_description()."""
    tree = ast.parse(code)
    func = next(n for n in tree.body if isinstance(n, ast.FunctionDef)
                and n.name == "generate_launch_description")
    return func


def calls(tree, name):
    return [n for n in ast.walk(tree) if isinstance(n, ast.Call)
            and isinstance(n.func, ast.Name) and n.func.id == name]


def kwarg(call, name):
    for kw in call.keywords:
        if kw.arg == name:
            return kw.value
    return None


def literal(node):
    return ast.literal_eval(node)


# ---------------------------------------------------------------------------
# #8 include with args
# ---------------------------------------------------------------------------

class TestIssue8IncludeArgs:
    SOURCE = '''package a
launch L {
  include "other.launch.py" { args: { speed: 2  name: "n"  fast: true  dt: 50ms } }
  include "nav2_bringup/launch/navigation_launch.py" { }
  include Other { args: { x: 1.5 } }
}
launch Other {
  arguments { x: float = 1.0 }
}
'''

    def test_generates_valid_python(self):
        compile_ok(self.SOURCE)

    def test_include_without_args_is_valid(self):
        result = compile_ok('package a\nlaunch L { include "x.launch.py" { } }\n')
        assert "launch_arguments" not in result.files["l_launch.py"]

    def test_launch_argument_values_are_strings(self):
        code = compile_ok(self.SOURCE).files["l_launch.py"]
        includes = calls(ast.parse(code), "IncludeLaunchDescription")
        args = literal(kwarg(includes[0], "launch_arguments"))
        assert args == [("speed", "2"), ("name", "n"), ("fast", "true"), ("dt", "0.05")]

    def test_include_paths_resolve_to_real_packages(self):
        code = compile_ok(self.SOURCE).files["l_launch.py"]
        assert "FindPackageShare('')" not in code and 'FindPackageShare("")' not in code
        # bare file name -> this package's share/launch
        assert 'PathJoinSubstitution([FindPackageShare("a"), \'launch\', "other.launch.py"])' in code
        # pkg/path -> that package's share directory
        assert 'PathJoinSubstitution([FindPackageShare("nav2_bringup"), "launch/navigation_launch.py"])' in code
        # identifier -> another NOS launch of this package
        assert 'PathJoinSubstitution([FindPackageShare("a"), \'launch\', "other_launch.py"])' in code

    def test_external_include_package_is_an_exec_depend(self):
        result = compile_ok(self.SOURCE)
        assert "nav2_bringup" in result.metadata["exec_depends"]


# ---------------------------------------------------------------------------
# #9 declared launch arguments
# ---------------------------------------------------------------------------

class TestIssue9LaunchArguments:
    SOURCE = '''package a
launch L {
  arguments {
    speed: float = 1.5 @description("Max speed")
    name: string = "x"
    enabled: bool = false
    period: duration = 2s
    required: int
  }
  group g @namespace("ns") { x1: Foo { parameters: { a: speed  b: ${name} } } }
}
'''

    def _declarations(self):
        code = compile_ok(self.SOURCE).files["l_launch.py"]
        func = launch_function(code)
        return code, func, calls(func, "DeclareLaunchArgument")

    def test_every_argument_is_added_to_the_description(self):
        code, func, decls = self._declarations()
        assert [literal(d.args[0]) for d in decls] == ["speed", "name", "enabled", "period", "required"]
        # each declaration is appended to `actions`, which is what is returned
        for decl in decls:
            parent = next(n for n in ast.walk(func) if isinstance(n, ast.Call)
                          and isinstance(n.func, ast.Attribute) and decl in n.args)
            assert parent.func.attr == "append" and parent.func.value.id == "actions"
        ret = next(n for n in ast.walk(func) if isinstance(n, ast.Return))
        assert ast.unparse(ret.value) == "LaunchDescription(actions)"

    def test_defaults_are_strings(self):
        _, _, decls = self._declarations()
        defaults = {literal(d.args[0]): kwarg(d, "default_value") for d in decls}
        assert literal(defaults["speed"]) == "1.5"
        assert literal(defaults["name"]) == "x"
        assert literal(defaults["enabled"]) == "false"
        assert literal(defaults["period"]) == "2.0"
        assert defaults["required"] is None  # no default -> required argument

    def test_description_from_constraint(self):
        _, _, decls = self._declarations()
        descriptions = {literal(d.args[0]): literal(kwarg(d, "description")) for d in decls}
        assert descriptions["speed"] == "Max speed"
        assert descriptions["name"] == ""

    def test_node_parameters_use_launch_configurations(self):
        code, _, _ = self._declarations()
        assert 'speed = LaunchConfiguration("speed")' in code
        assert 'parameters=[{"a": speed, "b": name}]' in code


# ---------------------------------------------------------------------------
# #10 package / executable names, lifecycle manager
# ---------------------------------------------------------------------------

class TestIssue10LaunchNames:
    SOURCE = '''package my_robot
node Foo { }
node Cam { lifecycle: managed }
launch L {
  group g @namespace("ns") {
    x1: Foo { }
    cam: Cam { }
    ext: Driver { } @ros_package("vendor_driver") @executable("driver_exe")
  }
  container c @container("comp") {
    rect: RectifyNode @load_component @ros_package("image_proc")
  }
  lifecycle manager mgr { manages: [cam] }
}
'''

    def test_instances_use_generated_package_and_entry_point(self):
        result = compile_ok(self.SOURCE)
        code = result.files["l_launch.py"]
        tree = ast.parse(code)
        node = next(c for c in calls(tree, "Node") if literal(kwarg(c, "name")) == "x1")
        assert literal(kwarg(node, "package")) == "my_robot"
        assert literal(kwarg(node, "executable")) == "foo_node"
        # the executable matches the generated module (= console_script name)
        assert "foo_node.py" in result.files

    def test_external_node_and_component_packages(self):
        result = compile_ok(self.SOURCE)
        tree = ast.parse(result.files["l_launch.py"])
        ext = next(c for c in calls(tree, "Node") if literal(kwarg(c, "name")) == "ext")
        assert literal(kwarg(ext, "package")) == "vendor_driver"
        assert literal(kwarg(ext, "executable")) == "driver_exe"
        comp = calls(tree, "ComposableNode")[0]
        assert literal(kwarg(comp, "package")) == "image_proc"
        assert literal(kwarg(comp, "plugin")) == "image_proc::RectifyNode"
        assert {"vendor_driver", "image_proc"} <= set(result.metadata["exec_depends"])

    def test_component_without_package_is_an_error(self):
        result = compile_fail('package a\nlaunch L { container c @container("x") { r: R @load_component } }\n')
        assert any("@ros_package" in e for e in result.errors)

    def test_lifecycle_nodes_and_manager(self):
        result = compile_ok(self.SOURCE)
        code = result.files["l_launch.py"]
        assert "lifecycle_manager', executable='lifecycle_manager'" not in code
        tree = ast.parse(code)
        cam = calls(tree, "LifecycleNode")[0]
        assert literal(kwarg(cam, "namespace")) == ""
        manager = next(c for c in calls(tree, "Node")
                       if literal(kwarg(c, "package")) == "nav2_lifecycle_manager")
        assert literal(kwarg(manager, "executable")) == "lifecycle_manager"
        params = literal(kwarg(manager, "parameters"))[0]
        assert params["node_names"] == ["ns/cam"] and params["autostart"] is True
        assert "nav2_lifecycle_manager" in result.metadata["exec_depends"]

    def test_manager_of_unknown_node_is_an_error(self):
        result = compile_fail('package a\nlaunch L { lifecycle manager m { manages: [ghost] } }\n')
        assert any("ghost" in e for e in result.errors)

    def test_group_namespace_uses_push_ros_namespace(self):
        code = compile_ok(self.SOURCE).files["l_launch.py"]
        tree = ast.parse(code)
        for group in calls(tree, "GroupAction"):
            assert kwarg(group, "namespace") is None  # GroupAction has no namespace argument
        assert 'PushRosNamespace("ns")' in code


# ---------------------------------------------------------------------------
# #11 single launch generator
# ---------------------------------------------------------------------------

class TestIssue11SingleLaunchGenerator:
    def test_python_generator_does_not_emit_launch_files(self):
        result = compile_ok('package a\nnode N { }\nlaunch L { group g @namespace("x") { n: N { } } }\n')
        assert set(result.files) == {"n_node.py", "l_launch.py"}
        assert not any(hasattr(PythonGenerator, m) for m in
                       ("_generate_launch", "_generate_launch_content", "_generate_group",
                        "_generate_node_instance", "_generate_container"))

    def test_expression_and_naming_helpers_are_shared(self):
        assert "_expression_to_python" not in PythonGenerator.__dict__
        assert "_camel_to_snake" not in LaunchTranspiler.__dict__
        assert "_camel_to_snake" not in PythonGenerator.__dict__

    def test_duplicate_output_paths_are_an_internal_error(self, monkeypatch):
        from nos.codegen.generator import GenerationOutput

        def clash(self, ast_, st):
            out = GenerationOutput()
            out.add_file("n_node.py", "x = 1\n")
            return out

        monkeypatch.setattr(LaunchTranspiler, "generate", clash)
        result = CompilerPipeline().compile_string("package a\nnode N { }\n", "t.node")
        assert not result.success
        assert any("n_node.py" in e and "internal error" in e for e in result.errors)


# ---------------------------------------------------------------------------
# #12 lifecycle nodes
# ---------------------------------------------------------------------------

class TestIssue12Lifecycle:
    SOURCE = '''package a
node N {
  publications { out: std_msgs::String @topic("out") }
  lifecycle: managed
  on_shutdown -> { self.get_logger().info("bye") }
}
'''

    def _class(self):
        code = compile_ok(self.SOURCE).files["n_node.py"]
        tree = ast.parse(code)
        cls = next(n for n in tree.body if isinstance(n, ast.ClassDef))
        return code, {f.name: f for f in cls.body if isinstance(f, ast.FunctionDef)}

    def test_no_duplicate_or_shadowing_methods(self):
        code, methods = self._class()
        names = [line.strip() for line in code.splitlines() if line.strip().startswith("def ")]
        assert len(names) == len(set(names)), names
        # transitions come from NOSLifecycleNode; the user hook has its own name
        for transition in ("on_configure", "on_activate", "on_deactivate", "on_cleanup", "on_shutdown"):
            assert transition not in methods
        assert "on_user_shutdown" in methods

    def test_communications_are_set_up_on_configure_only(self):
        _, methods = self._class()
        init_src = ast.unparse(methods["__init__"])
        assert "_setup_communications" not in init_src
        assert "create_lifecycle_publisher" in ast.unparse(methods["_setup_communications"])
        assert "destroy_lifecycle_publisher" in ast.unparse(methods["_teardown_communications"])

    def test_no_undefined_names(self):
        code, _ = self._class()
        assert pyflakes_messages(code) == []

    def test_unmanaged_node_is_a_plain_node(self):
        code = compile_ok("package a\nnode N { lifecycle: unmanaged }\n").files["n_node.py"]
        assert "NOSLifecycleNode" not in code and "(NOSNode)" in code

    def test_plain_node_user_shutdown_runs_from_main(self):
        code = compile_ok('package a\nnode N { on_shutdown -> { pass } }\n').files["n_node.py"]
        main = next(n for n in ast.parse(code).body if isinstance(n, ast.FunctionDef) and n.name == "main")
        assert "node.on_shutdown()" in ast.unparse(main)


# ---------------------------------------------------------------------------
# #13 list<T>
# ---------------------------------------------------------------------------

class TestIssue13ListTypes:
    SOURCE = '''package a
node N {
  parameters {
    xs: list<int> = [1, 2]
    names: list<string>
    cfg: struct { ys: list<float> = [1.0] }
  }
  on foo(x: list<float>, pts: list<geometry_msgs::Point>, grid: list<list<float>>) -> { pass }
}
'''

    def test_parse_parameters_struct_fields_and_callback_params(self):
        result = compile_ok(self.SOURCE)
        node = result.ast.declarations[0]
        xs, names, cfg = node.parameters
        assert isinstance(xs.type, ListType) and isinstance(xs.type.element_type, PrimitiveType)
        assert isinstance(names.type, ListType)
        assert isinstance(cfg.type, StructType) and isinstance(cfg.type.fields[0].type, ListType)
        x, pts, grid = node.callbacks[0].parameters
        assert isinstance(pts.type.element_type, QualifiedType)
        assert pts.type.element_type.package == "geometry_msgs"
        assert isinstance(grid.type.element_type, ListType)

    def test_generated_annotations_are_imported(self):
        code = compile_ok(self.SOURCE).files["n_node.py"]
        assert "def foo(self, x: List[float], pts: List[Point], grid: List[List[float]]):" in code
        assert "from typing import List" in code
        assert "from geometry_msgs.msg import Point" in code
        assert pyflakes_messages(code) == []
        assert 'self.declare_parameter("xs", [1, 2])' in code

    @pytest.mark.parametrize("type_", ["list<list<int>>", "list<geometry_msgs::Point>", "geometry_msgs::Point"])
    def test_parameter_types_ros_cannot_hold_are_rejected(self, type_):
        result = compile_fail(f"package a\nnode N {{ parameters {{ p: {type_} }} }}\n")
        assert any("parameter 'p'" in e for e in result.errors)


# ---------------------------------------------------------------------------
# #16 invalid Python for literals, keywords, qualified names, @range
# ---------------------------------------------------------------------------

class TestIssue16ValidPython:
    def test_duration_literals(self):
        code = compile_ok('package a\nnode N { parameters { d: duration = 5s  e: duration = 250ms  f: duration = 1.5us } }\n').files["n_node.py"]
        assert 'self.declare_parameter("d", 5.0)' in code
        assert 'self.declare_parameter("e", 0.25)' in code
        assert 'self.declare_parameter("f", 1.5e-06)' in code

    @pytest.mark.parametrize("name", ["class", "from", "lambda", "def", "if", "None"])
    def test_keyword_identifiers(self, name):
        source = f'''package a
node N {{
  parameters {{ {name}: int = 1 }}
  publications {{ {name}: std_msgs::String @topic("t") }}
  on_init -> {{ x = ${{{name}}} }}
  on {name}(value: int) -> {{ pass }}
}}
'''
        result = CompilerPipeline().compile_string(source, "t.node")
        if not result.success:
            # some names are NOS keywords too (e.g. 'from'); then the parser rejects them cleanly
            assert any("Syntax error" in e for e in result.errors)
            return
        code = result.files["n_node.py"]
        ast.parse(code)
        assert f'self.get_parameter("{name}")' in code  # the ROS name is unchanged
        assert f"def {name}_(self" in code

    def test_string_literal_escapes(self):
        result = compile_ok(r'''package a
node N { parameters { s: string = "q\"uote \\ back\nnew" } }
''')
        tree = ast.parse(result.files["n_node.py"])
        call = next(c for c in ast.walk(tree) if isinstance(c, ast.Call)
                    and getattr(c.func, "attr", "") == "declare_parameter")
        assert literal(call.args[1]) == 'q"uote \\ back\nnew'

    def test_binary_expressions_are_not_truncated(self):
        code = compile_ok("package a\nnode N { parameters { x: float = 1.0 + 2.0 * 3.0  b: bool = true && !false } }\n").files["n_node.py"]
        assert 'self.declare_parameter("x", (1.0 + (2.0 * 3.0)))' in code
        assert 'self.declare_parameter("b", (True and (not False)))' in code

    def test_range_with_expression_bounds(self):
        code = compile_ok("package a\nnode N { parameters { n: int = 3 @range(0, 2 * 5)  f: float = 1.0 @range(0, 4) } }\n").files["n_node.py"]
        assert "IntegerRange(from_value=int(0), to_value=int((2 * 5)))" in code
        assert "FloatingPointRange(from_value=float(0), to_value=float(4))" in code
        assert pyflakes_messages(code) == []

    def test_list_and_struct_literals(self):
        code = compile_ok('package a\nnode N { parameters { xs: list<string> = ["a", "b"]  s: struct { a: int } = struct { a: 4 } } }\n').files["n_node.py"]
        assert 'self.declare_parameter("xs", ["a", "b"])' in code
        assert 'self.declare_parameter("s.a", 4)' in code

    def test_qualified_identifier_expression(self):
        from nos.ast.nodes import QualifiedIdentifierExpression, SourceLocation
        gen = PythonGenerator()
        expr = QualifiedIdentifierExpression(location=SourceLocation(1, 0, "t"), parts=["pkg", "Thing", "class"])
        assert gen._expression_to_python(expr) == "pkg.Thing.class_"

    def test_every_expression_type_is_generated(self):
        import inspect
        from nos.ast import nodes
        expression_types = [c for _, c in inspect.getmembers(nodes, inspect.isclass)
                            if issubclass(c, nodes.Expression) and c is not nodes.Expression]
        source = inspect.getsource(type(PythonGenerator())._expression_to_python)
        missing = [t.__name__ for t in expression_types if t.__name__ not in source]
        assert missing == []


# ---------------------------------------------------------------------------
# #17 imports
# ---------------------------------------------------------------------------

class TestIssue17Imports:
    SOURCE = '''package a
node N {
  parameters { d: duration = 1s }
  subscriptions { s: sensor_msgs::LaserScan @topic("scan") }
  publications { p: geometry_msgs::Twist @topic("cmd") }
  services { t: std_srvs::Trigger @service("t") }
  on cb(x: duration, y: list<int>, z: geometry_msgs::Point) -> { pass }
}
'''

    def test_explicit_imports_only(self):
        code = compile_ok(self.SOURCE).files["n_node.py"]
        assert "import *" not in code
        for line in ("from sensor_msgs.msg import LaserScan", "from geometry_msgs.msg import Point, Twist",
                     "from std_srvs.srv import Trigger", "from rclpy.duration import Duration",
                     "from typing import List", "from rclpy.executors import ExternalShutdownException, SingleThreadedExecutor"):
            assert line in code

    def test_no_unused_or_undefined_names(self):
        assert pyflakes_messages(compile_ok(self.SOURCE).files["n_node.py"]) == []

    def test_minimal_node_has_no_unused_imports(self):
        code = compile_ok("package a\nnode N { }\n").files["n_node.py"]
        assert pyflakes_messages(code) == []
        assert "ParameterDescriptor" not in code and "QoSProfile" not in code

    def test_unqualified_interface_type_is_an_error(self):
        result = compile_fail('package a\nnode N { publications { p: Twist @topic("x") } }\n')
        assert any("must be qualified" in e for e in result.errors)

    def test_same_type_name_from_two_packages(self):
        code = compile_ok('''package a
node N {
  subscriptions { a: std_msgs::String @topic("a") }
  publications { b: diagnostic_msgs::String @topic("b") }
}
''').files["n_node.py"]
        assert "from std_msgs.msg import String" in code
        assert "from diagnostic_msgs.msg import String as diagnostic_msgs_String" in code
        assert pyflakes_messages(code) == []

    def test_message_packages_are_exec_depends(self):
        result = compile_ok(self.SOURCE)
        assert {"sensor_msgs", "geometry_msgs", "std_srvs"} <= set(result.metadata["exec_depends"])


# ---------------------------------------------------------------------------
# #18 security errors
# ---------------------------------------------------------------------------

class TestIssue18SecurityErrors:
    def test_errors_from_all_nodes_are_reported_with_locations(self):
        source = '''package a
node A { on_init -> { import os } }
node B {
  on_init -> {
    x = 1
    import sys
  }
}
'''
        result = compile_fail(source, "sec.node")
        security = [e for e in result.errors if "Security Error" in e]
        assert len(security) == 2
        assert any(e.startswith("sec.node:2:") and "'os'" in e and "node 'A'" in e for e in security)
        assert any(e.startswith("sec.node:6:") and "'sys'" in e and "node 'B'" in e for e in security)

    def test_multiple_errors_in_one_node_are_all_kept(self):
        source = 'package a\nnode A {\n  on_init -> { import os }\n  on other() -> { import subprocess }\n}\n'
        result = compile_fail(source)
        assert sum("Security Error" in e for e in result.errors) == 2

    def test_pipeline_has_no_hasattr_checks(self):
        import inspect
        from nos.compiler import pipeline
        assert "hasattr(generated, 'security_errors')" not in inspect.getsource(pipeline)


# ---------------------------------------------------------------------------
# Constraint arguments (found while validating #16): @range/@qos arguments
# used to be dropped by the AST builder.
# ---------------------------------------------------------------------------

class TestConstraintArguments:
    def test_qos_settings_are_applied(self):
        code = compile_ok('package a\nnode N { publications { p: std_msgs::String @topic("x") '
                          '@qos(best_effort, transient_local, depth=5) } }\n').files["n_node.py"]
        assert 'create_qos_profile(reliability="best_effort", durability="transient_local", depth=5)' in code
        assert pyflakes_messages(code) == []

    def test_codeblock_default_qos(self):
        code = compile_ok('package a\nnode N { publications { p: std_msgs::Float64 @topic("r") @qos(reliable) } }\n').files["n_node.py"]
        assert 'create_qos_profile(reliability="reliable")' in code

    def test_unknown_qos_settings_are_errors(self):
        result = compile_fail('package a\nnode N { publications { p: std_msgs::String @topic("x") @qos(fast, size=3) } }\n')
        assert sum("@qos" in e for e in result.errors) == 2

    def test_no_qos_means_default_depth(self):
        code = compile_ok('package a\nnode N { publications { p: std_msgs::String @topic("x") } }\n').files["n_node.py"]
        assert 'String, "x", 10' in code
