"""message / service / action declarations become ROS 2 interface definitions (#14)."""

import re
from pathlib import Path

import pytest

from nos.compiler.pipeline import CompilationResult, CompilerPipeline
from nos.semantic import SemanticAnalyzer

# The address check catkin_pkg runs on package.xml (ament_cmake fails the build on it).
CATKIN_EMAIL = re.compile(r"^[-a-zA-Z0-9_%+]+(\.[-a-zA-Z0-9_%+]+)*@[-a-zA-Z0-9%]+(\.[-a-zA-Z0-9%]+)*\.[a-zA-Z]{2,}$")

EXAMPLE = Path(__file__).resolve().parents[2] / "examples" / "robot_interfaces.node"


def compile_src(src: str) -> CompilationResult:
    return CompilerPipeline().compile_string(src, "t.node")


def error_codes(src: str) -> list:
    ast = CompilerPipeline()._parse_string(src, "t.node")
    return [d.code for d in SemanticAnalyzer().analyze(ast).errors]


class TestDefinitions:
    def test_primitive_list_and_builtin_types(self):
        result = compile_src(
            "package p\n"
            "message M @id(1) { a: bool  b: int  c: float  d: double  e: string\n"
            "  f: duration  g: time  h: list<int> }"
        )
        assert result.success, result.errors
        assert result.files["msg/M.msg"] == (
            "bool a\nint64 b\nfloat64 c\nfloat64 d\nstring e\n"
            "builtin_interfaces/Duration f\nbuiltin_interfaces/Time g\nint64[] h\n"
        )
        assert result.dependencies == ["builtin_interfaces"]

    def test_defaults(self):
        result = compile_src(
            "package p\n"
            'message M @id(1) { enabled: bool = true  n: int = 3  x: float = 1.5  s: string = "say \\"hi\\""\n'
            '  xs: list<float> = [1.0, 2.5]  names: list<string> = ["a", "b"] }'
        )
        assert result.success, result.errors
        assert result.files["msg/M.msg"] == (
            "bool enabled true\nint64 n 3\nfloat64 x 1.5\n"
            'string s "say \\"hi\\""\nfloat64[] xs [1.0, 2.5]\nstring[] names ["a", "b"]\n'
        )

    def test_local_and_external_types(self):
        result = compile_src(
            'package p depends: ["geometry_msgs"]\n'
            "message A @id(1) { x: int }\n"
            "message B @id(2) { a: A  same: p::A  many: list<A>  pt: geometry_msgs::Point }"
        )
        assert result.success, result.errors
        assert not result.warnings
        assert result.files["msg/B.msg"] == "A a\nA same\nA[] many\ngeometry_msgs/Point pt\n"
        assert result.dependencies == ["geometry_msgs"]

    def test_action_sections_are_written_in_ros_order(self):
        result = compile_src("package p\naction Go @id(1) { goal { g: int } feedback { f: int } result { r: int } }")
        assert result.files["action/Go.action"] == "int64 g\n---\nint64 r\n---\nint64 f\n"
        assert result.dependencies == ["action_msgs"]

    def test_empty_sections(self):
        result = compile_src("package p\nservice Ping @id(1) { request { } response { } }\nmessage E @id(2) { }")
        assert result.success, result.errors
        assert result.files == {"srv/Ping.srv": "---\n", "msg/E.msg": ""}

    def test_example_compiles(self):
        result = CompilerPipeline().compile_file(str(EXAMPLE))
        assert result.success, result.errors
        assert sorted(result.files) == [
            "action/Drive.action",
            "msg/Path2D.msg",
            "msg/Pose2D.msg",
            "srv/SetGoal.srv",
        ]
        assert result.dependencies == ["builtin_interfaces", "geometry_msgs", "action_msgs"]


class TestDiagnostics:
    @pytest.mark.parametrize(
        "src,code",
        [
            ("message m @id(1) { x: int }", "E016"),
            ("message My_Msg @id(1) { x: int }", "E016"),
            ("message M @id(1) { X: int }", "E016"),
            ("message M @id(1) { a__b: int }", "E016"),
            ("message M @id(1) { a_: int }", "E016"),
            ("message M @id(1) { x: int  x: float }", "E016"),
            ("message M @id(1) { x: int }\nmessage M @id(2) { y: int }", "E016"),
            ("message M @id(1) { s: struct { y: int } }", "E017"),
            ("message M @id(1) { xs: list<list<int>> }", "E017"),
            ("message M @id(1) { d: duration = 1s }", "E017"),
            ('message M @id(1) { x: int = "no" }', "E015"),
            ("message M @id(1) { p: nope_msgs::P }", "E008"),
            ("message M @id(1) { x: int }\nnode N { }", "E010"),
        ],
    )
    def test_error(self, src, code):
        assert not compile_src("package p\n" + src).success
        assert code in error_codes("package p\n" + src)

    def test_sections_may_repeat_field_names(self):
        result = compile_src("package p\nservice S @id(1) { request { x: int } response { x: int } }")
        assert result.success, result.errors

    def test_default_on_a_message_field_is_rejected(self):
        assert error_codes("package p\nmessage A @id(1) { x: int }\nmessage B @id(2) { a: A = 1 }") == ["E017"]


class TestPackage:
    def test_writes_an_ament_cmake_interface_package(self, tmp_path):
        pipeline = CompilerPipeline({"auto_build": False})
        result = pipeline.compile_file(str(EXAMPLE))
        assert pipeline.write_outputs(result, str(tmp_path)), result.errors

        root = tmp_path / "ros2_ws" / "src" / "robot_interfaces"
        assert (root / "msg" / "Pose2D.msg").read_text().startswith("float64 x\n")
        assert (root / "action" / "Drive.action").exists()
        assert not (root / "setup.py").exists()

        cmake = (root / "CMakeLists.txt").read_text()
        assert "project(robot_interfaces)" in cmake
        assert "find_package(rosidl_default_generators REQUIRED)" in cmake
        assert '"msg/Pose2D.msg"' in cmake and '"srv/SetGoal.srv"' in cmake
        assert "DEPENDENCIES builtin_interfaces geometry_msgs action_msgs" in cmake

        xml = (root / "package.xml").read_text()
        assert "<version>0.1.0</version>" in xml
        assert "<buildtool_depend>rosidl_default_generators</buildtool_depend>" in xml
        assert "<exec_depend>rosidl_default_runtime</exec_depend>" in xml
        assert "<member_of_group>rosidl_interface_packages</member_of_group>" in xml
        assert "<depend>action_msgs</depend>" in xml
        assert "<build_type>ament_cmake</build_type>" in xml

    def test_package_without_dependencies(self, tmp_path):
        pipeline = CompilerPipeline({"auto_build": False})
        result = pipeline.compile_string("package solo\nmessage M @id(1) { x: int }", "solo.node")
        assert pipeline.write_outputs(result, str(tmp_path)), result.errors
        cmake = (tmp_path / "ros2_ws" / "src" / "solo" / "CMakeLists.txt").read_text()
        assert "DEPENDENCIES" not in cmake

    @pytest.mark.parametrize("src", ["package p\nmessage M @id(1) { x: int }", "package p\nnode N { }"])
    def test_default_maintainer_email_passes_package_xml_validation(self, tmp_path, src):
        pipeline = CompilerPipeline({"auto_build": False})
        result = pipeline.compile_string(src, "p.node")
        assert pipeline.write_outputs(result, str(tmp_path)), result.errors
        xml = (tmp_path / "ros2_ws" / "src" / "p" / "package.xml").read_text()
        email = re.search(r'<maintainer email="([^"]*)"', xml).group(1)
        assert CATKIN_EMAIL.match(email), email

    def test_merging_interfaces_with_nodes_is_an_error(self):
        pipeline = CompilerPipeline()
        interfaces = pipeline.compile_string("package p\nmessage M @id(1) { x: int }", "a.node")
        node = pipeline.compile_string("package p\nnode N { }", "b.node")
        assert interfaces.success and node.success
        merged = CompilationResult.merge([interfaces, node])
        assert not merged.success
        assert any("package of their own" in e for e in merged.errors)

    def test_will_not_overwrite_a_python_package(self, tmp_path):
        pipeline = CompilerPipeline({"auto_build": False})
        node = pipeline.compile_string("package p\nnode N { }", "b.node")
        assert pipeline.write_outputs(node, str(tmp_path))
        interfaces = pipeline.compile_string("package p\nmessage M @id(1) { x: int }", "a.node")
        assert not pipeline.write_outputs(interfaces, str(tmp_path))
        assert any("package of their own" in e for e in interfaces.errors)

    def test_will_not_turn_an_interface_package_into_a_python_package(self, tmp_path):
        pipeline = CompilerPipeline({"auto_build": False})
        interfaces = pipeline.compile_string("package p\nmessage M @id(1) { x: int }", "a.node")
        assert pipeline.write_outputs(interfaces, str(tmp_path))
        node = pipeline.compile_string("package p\nnode N { }", "b.node")
        assert not pipeline.write_outputs(node, str(tmp_path))
        assert any("interface package" in e for e in node.errors)

    def test_node_in_another_package_can_use_the_types(self):
        result = compile_src(
            'package robot_app depends: ["robot_interfaces"]\n'
            'node N { publications { pose: robot_interfaces::Pose2D @topic("/pose") } }'
        )
        assert result.success, result.errors
        code = next(v for k, v in result.files.items() if k.endswith("_node.py"))
        assert "from robot_interfaces.msg import Pose2D" in code
        assert "robot_interfaces" in result.dependencies
