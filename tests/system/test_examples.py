"""Full-system tests: compile the example programs with the `nos` CLI, check
the generated ROS 2 packages, and run the generated nodes and launch files
against the ROS 2 test doubles in ``tests/ros_stubs``.
"""

import ast
import io
import json
import os
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
STUBS = REPO / "tests" / "ros_stubs"
DRIVERS = Path(__file__).with_name("drivers.py")
EXAMPLES = sorted((REPO / "examples").glob("*.node"))


def _doc_examples():
    """```node blocks from the README and the turtlesim guide that start with `package`."""
    found = []
    for doc in (REPO / "README.md", REPO / "docs" / "turtlesim_guide.md"):
        blocks = re.findall(r"```node\n(.*?)```", doc.read_text(encoding="utf-8"), re.S)
        for i, block in enumerate(b for b in blocks if b.lstrip().startswith("package")):
            found.append((f"{doc.stem}_{i}", block))
    return found


DOC_EXAMPLES = _doc_examples()


def _env(home, extra_paths=(), **extra):
    env = dict(os.environ)
    env["HOME"] = str(home)  # keep the CLI's VS Code auto-install out of the real home
    env["PYTHONPATH"] = os.pathsep.join([str(STUBS), *map(str, extra_paths), str(REPO)])
    env["NOS_STUB_SPIN_SECONDS"] = "0.6"
    env.update(extra)
    return env


def _run(args, env, cwd=None, timeout=60):
    return subprocess.run([sys.executable, *args], env=env, cwd=cwd, capture_output=True,
                          text=True, timeout=timeout)


class Package:
    def __init__(self, root: Path):
        self.root = root
        self.name = root.name
        self.src = root  # contains the python package directory <name>/

    @property
    def console_scripts(self):
        setup = (self.root / "setup.py").read_text(encoding="utf-8")
        return dict(re.findall(r"'(\w+) = " + re.escape(self.name) + r"\.(\w+):main'", setup))

    @property
    def exec_depends(self):
        tree = ET.parse(self.root / "package.xml")
        return {e.text for e in tree.getroot().iter("exec_depend")}

    @property
    def node_modules(self):
        return sorted(p.stem for p in (self.root / self.name).glob("*_node.py"))

    @property
    def launch_files(self):
        return sorted((self.root / "launch").glob("*_launch.py"))

    def python_files(self):
        return sorted(self.root.rglob("*.py"))


@pytest.fixture(scope="session")
def home(tmp_path_factory):
    return tmp_path_factory.mktemp("home")


@pytest.fixture(scope="session")
def built(tmp_path_factory, home):
    """Compile every example (and docs example) with the CLI, like a user would."""
    sources = tmp_path_factory.mktemp("sources")
    out = tmp_path_factory.mktemp("generated")
    files = {p.stem: p for p in EXAMPLES}
    for stem, text in DOC_EXAMPLES:
        path = sources / f"{stem}.node"
        path.write_text(text, encoding="utf-8")
        files[stem] = path

    results = {}
    for stem, path in files.items():
        proc = _run(["-m", "nos.compiler.main", str(path), "--no-build", "-o", str(out / stem)],
                    env=_env(home))
        packages = list((out / stem / "ros2_ws" / "src").glob("*")) if proc.returncode == 0 else []
        results[stem] = (proc, [Package(p) for p in packages])
    return results


ALL_STEMS = [p.stem for p in EXAMPLES] + [s for s, _ in DOC_EXAMPLES]


@pytest.mark.parametrize("stem", ALL_STEMS)
def test_cli_compiles_example(built, stem):
    proc, packages = built[stem]
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "Warning" not in proc.stdout
    assert len(packages) == 1


@pytest.mark.parametrize("stem", ALL_STEMS)
def test_generated_python_is_valid_and_lint_clean(built, stem):
    pyflakes_api = pytest.importorskip("pyflakes.api")
    from pyflakes import reporter

    _, (package,) = built[stem]
    for path in package.python_files():
        code = path.read_text(encoding="utf-8")
        compile(code, str(path), "exec")
        out, err = io.StringIO(), io.StringIO()
        pyflakes_api.check(code, str(path), reporter.Reporter(out, err))
        assert out.getvalue() + err.getvalue() == "", path


@pytest.mark.parametrize("stem", ALL_STEMS)
def test_package_scaffold_matches_generated_code(built, stem):
    _, (package,) = built[stem]
    # every node module is a console script with the same name
    assert package.console_scripts == {m: m for m in package.node_modules}
    # every imported interface package is an exec_depend
    for path in (package.root / package.name).glob("*_node.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module and \
                    node.module.split(".")[-1] in ("msg", "srv", "action") and \
                    node.module.split(".")[0] != "rcl_interfaces":
                assert node.module.split(".")[0] in package.exec_depends, node.module
            if isinstance(node, ast.ImportFrom):
                assert all(alias.name != "*" for alias in node.names)


@pytest.mark.parametrize("stem", ALL_STEMS)
def test_generated_nodes_run(built, home, stem):
    """Run every generated executable (`python -m <pkg>.<module>`) until it is interrupted."""
    _, (package,) = built[stem]
    for module in package.node_modules:
        proc = _run(["-m", f"{package.name}.{module}"], env=_env(home, [package.src]))
        assert proc.returncode == 0, proc.stderr
        assert "Traceback" not in proc.stderr, proc.stderr
        assert "[ERROR]" not in proc.stderr, proc.stderr


def _launch_report(home, launch_file):
    proc = _run([str(DRIVERS), "launch", str(launch_file)], env=_env(home))
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout)


@pytest.mark.parametrize("stem", ALL_STEMS)
def test_launch_files_resolve(built, home, stem):
    """Every launched node exists: own package -> console script, else an exec_depend."""
    _, (package,) = built[stem]
    for launch_file in package.launch_files:
        report = _launch_report(home, launch_file)
        for node in report["nodes"]:
            if node["package"] == package.name:
                assert node["executable"] in package.console_scripts, node
            else:
                assert node["package"] in package.exec_depends | {"rclcpp_components"}, node
        for comp in report["components"]:
            assert comp["package"] in package.exec_depends


# ---------------------------------------------------------------------------
# Behaviour of specific examples
# ---------------------------------------------------------------------------

def _package(built, stem):
    return built[stem][1][0]


def test_chat_launch(built, home):
    package = _package(built, "talker_listener")
    report = _launch_report(home, package.root / "launch" / "chat_launch.py")
    assert report["arguments"] == [
        {"name": "period", "default": "0.5", "description": "Talker period in seconds"},
        {"name": "greeting", "default": "hi", "description": ""},
        {"name": "verbose", "default": "true", "description": ""},
    ]
    talker, listener = report["nodes"]
    assert (talker["package"], talker["executable"], talker["namespace"]) == \
        ("nos_examples_chat", "talker_node", "chat")
    assert talker["parameters"] == [{"period": "$(var period)", "greeting": "$(var greeting)"}]
    assert talker["remappings"] == [["chatter", "/chat/out"]]
    assert listener["executable"] == "listener_node"


def test_chat_bringup_includes(built, home):
    package = _package(built, "talker_listener")
    report = _launch_report(home, package.root / "launch" / "chat_bringup_launch.py")
    assert report["includes"] == [
        {"path": "$(find-pkg-share nos_examples_chat)/launch/chat_launch.py",
         "arguments": [["period", "0.25"], ["verbose", "false"]]},
        {"path": "$(find-pkg-share demo_nodes_py)/launch/extra.launch.py", "arguments": [["rate", "5"]]},
        {"path": "$(find-pkg-share nos_examples_chat)/launch/local_extras.launch.py", "arguments": []},
    ]
    # the included NOS launch file is installed by the generated package
    assert (package.root / "launch" / "chat_launch.py").exists()
    assert "launch/chat_launch.py" in (package.root / "setup.py").read_text(encoding="utf-8")


def test_talker_and_listener_exchange_messages(built, home):
    package = _package(built, "talker_listener")
    proc = _run([str(DRIVERS), "chat",
                 f"{package.name}.talker_node", "TalkerBase",
                 f"{package.name}.listener_node", "ListenerBase"],
                env=_env(home, [package.src]))
    assert proc.returncode == 0, proc.stderr
    report = json.loads(proc.stdout)
    assert report["sent"] >= 4  # 100ms timer, 2 messages per tick, 0.6s
    assert any(m.startswith('I heard: hello "ROS" #1') for m in report["log"])
    heard = next(m for m in report["log"] if m.startswith("Listener heard"))
    assert int(heard.split()[2]) == report["sent"]


def test_lifecycle_camera_transitions(built, home):
    package = _package(built, "lifecycle_camera")
    proc = _run([str(DRIVERS), "lifecycle", f"{package.name}.camera_node", "CameraBase"],
                env=_env(home, [package.src]))
    assert proc.returncode == 0, proc.stderr
    report = json.loads(proc.stdout)
    assert report["after_init"] == {"publishers": 0, "subscriptions": 0}
    assert report["configure"] == {"state": "inactive", "publishers": 1, "subscriptions": 1}
    assert report["published_while_inactive"] == 0
    assert report["published_while_active"] == 1
    assert report["cleanup"] == {"state": "unconfigured", "publishers": 0, "subscriptions": 0}
    assert report["activate"]["publishers"] == 1  # reconfigured once, not twice
    assert report["shutdown"] == {"state": "finalized", "publishers": 0, "subscriptions": 0}
    assert "Camera user shutdown hook" in report["log"]
    assert "Camera created at 30.0 fps" in report["log"]


def test_perception_launch(built, home):
    package = _package(built, "lifecycle_camera")
    report = _launch_report(home, package.root / "launch" / "perception_launch.py")
    by_name = {n["name"]: n for n in report["nodes"]}
    assert by_name["camera"]["kind"] == "LifecycleNode"
    assert by_name["camera"]["namespace"] == "sensors"
    assert (by_name["rectifier"]["package"], by_name["rectifier"]["executable"]) == ("image_proc", "rectify_node")
    manager = by_name["perception_lifecycle"]
    assert (manager["package"], manager["executable"]) == ("nav2_lifecycle_manager", "lifecycle_manager")
    assert manager["parameters"][0]["node_names"] == ["sensors/camera"]
    assert report["components"] == [{"package": "image_proc", "plugin": "image_proc::ResizeNode", "name": "resize"}]


def test_typed_params_node_output(built, home):
    package = _package(built, "typed_params")
    proc = _run(["-m", f"{package.name}.planner_node"], env=_env(home, [package.src]))
    assert proc.returncode == 0, proc.stderr
    log = proc.stderr
    assert "class=planner lambda=3 timeout=1.5" in log
    assert "waypoints=[0.5, 1.0, 1.5] names=['a', 'b\\\\c']" in log
    assert "limits=(0.0, 2.0)" in log
    assert "planning 2 points with def=2 grid=[[1.0], [2.0, 3.0]]" in log


def test_readme_run_flag(home, tmp_path):
    """`nos circle.node --run` from the README compiles and runs the node."""
    _, readme_example = next((s, t) for s, t in DOC_EXAMPLES if s.startswith("README"))
    source = tmp_path / "circle.node"
    source.write_text(readme_example, encoding="utf-8")
    proc = _run(["-m", "nos.compiler.main", str(source), "--run", "--no-build", "-o", str(tmp_path / "out")],
                env=_env(home), cwd=tmp_path)
    assert proc.returncode == 0, proc.stderr
    assert "Starting circular motion..." in proc.stderr


def test_turtle_guard_reacts_to_pose(built, home, tmp_path):
    """The docs' TurtleGuard publishes the avoidance command at the boundary."""
    stem = next(s for s, t in DOC_EXAMPLES if "TurtleGuard" in t)
    package = _package(built, stem)
    script = tmp_path / "drive_guard.py"
    script.write_text(f'''
import rclpy
from turtlesim_msgs.msg import Pose
from {package.name}.turtle_guard_node import TurtleGuardBase
rclpy.init()
node = TurtleGuardBase()
node._on_pose_received(Pose(x=1.0, y=5.0))
node._on_pose_received(Pose(x=5.0, y=5.0))
sent = node.cmd_vel.published
print(sent[0].linear.x, sent[0].angular.z, sent[1].linear.x, sent[1].angular.z)
''', encoding="utf-8")
    proc = _run([str(script)], env=_env(home, [package.src]))
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.split() == ["-1.0", "1.5", "2.0", "0.5"]
    assert "Boundary reached! Pose: x=1.00, y=5.00" in proc.stderr


def test_codeblock_editor_default_program_compiles_and_runs(home, tmp_path):
    """The DSL the visual editor produces with its default blocks."""
    import http.server
    import threading
    import urllib.request
    from nos.codeblock.main import CodeBlockHandler

    source = '''package estimating_example
version "0.1.0"
depends: ["std_msgs", "std_srvs"]

node Sensor {
    subscriptions {
        reading_sub: std_msgs::Float64 @topic("reading") 
    }

    publications {
        reading: std_msgs::Float64 @topic("reading") @qos(reliable)
    }

    services {
        reset: std_srvs::Trigger @service("reset")
    }

    on_init -> {
        self.get_logger().info("Init complete")
    }
}
'''
    server = http.server.HTTPServer(("127.0.0.1", 0), CodeBlockHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        out = tmp_path / "estimating_example"
        body = json.dumps({"code": source, "output_dir": str(out)}).encode()
        req = urllib.request.Request(f"http://127.0.0.1:{server.server_address[1]}/api/compile",
                                     data=body, headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req) as resp:
            assert json.loads(resp.read()) == {"success": True}
    finally:
        server.shutdown()
        server.server_close()

    proc = _run([str(out / "sensor_node.py")], env=_env(home))
    assert proc.returncode == 0, proc.stderr
    assert "Init complete" in proc.stderr
