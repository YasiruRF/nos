"""Evaluate generated @when(...) conditions with the real ROS 2 launch package.

Run in the ROS CI job (needs ``launch`` and ``launch_ros``)::

    python3 tests/ros/check_launch_conditions.py
"""

import importlib.util
import sys
import tempfile
from pathlib import Path

from launch import LaunchContext
from launch.actions import GroupAction

from nos.compiler.pipeline import CompilerPipeline

SOURCE = """package cond_demo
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
    d: Cam { } @when(speed * 2 + 1 > 4)
    e: Cam { } @when(use_sim && mode != "sim")
  }
}
"""

CASES = [
    ({"use_sim": "false", "mode": "real", "speed": "1.0"}, dict(a=False, b=True, c=False, d=False, e=False)),
    ({"use_sim": "true", "mode": "sim", "speed": "3"}, dict(a=True, b=False, c=True, d=True, e=False)),
    # argument text is data: a quote or backslash must not break the condition
    ({"use_sim": "True", "mode": "O'Reilly\\", "speed": "0.5"}, dict(a=True, b=False, c=False, d=False, e=True)),
]


def main() -> int:
    result = CompilerPipeline().compile_string(SOURCE, "cond.node")
    assert result.success, result.errors
    path = Path(tempfile.mkdtemp()) / "l_launch.py"
    path.write_text(result.files["l_launch.py"])
    spec = importlib.util.spec_from_file_location("l_launch", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    description = module.generate_launch_description()
    (group,) = [e for e in description.entities if isinstance(e, GroupAction)]
    # the Node actions in declaration order: a, b, c, d, e
    nodes = [e for e in group.get_sub_entities() if getattr(e, "condition", None) is not None]
    assert len(nodes) == 5, nodes

    for values, expected in CASES:
        context = LaunchContext()
        context.launch_configurations.update(values)
        got = {name: node.condition.evaluate(context) for name, node in zip("abcde", nodes)}
        assert got == expected, (values, got, expected)
    print(f"launch conditions OK ({len(CASES)} cases)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
