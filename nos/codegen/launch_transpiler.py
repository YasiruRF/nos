"""Launch file transpiler for NOS.

Converts NOS launch declarations to ROS2 Python launch files. This is the
only generator that emits launch files.
"""

import keyword
from typing import Dict, Any, List, Optional, Set

from .generator import CodeGenerator, GenerationOutput, python_string_literal, duration_to_seconds
from . import naming
from ..ast import nodes
from ..semantic import SymbolTable

# nav2's lifecycle manager is the standard ROS 2 tool that drives managed
# nodes through configure -> activate.
LIFECYCLE_MANAGER_PACKAGE = "nav2_lifecycle_manager"
LIFECYCLE_MANAGER_EXECUTABLE = "lifecycle_manager"

# Local names used by the generated function; launch-argument variables
# must not shadow them.
_RESERVED_LOCALS = {
    "actions", "LaunchDescription", "DeclareLaunchArgument", "GroupAction",
    "IncludeLaunchDescription", "IfCondition", "LaunchConfiguration",
    "PathJoinSubstitution", "PythonLaunchDescriptionSource", "Node",
    "LifecycleNode", "ComposableNodeContainer", "ComposableNode",
    "FindPackageShare", "PushRosNamespace", "TextSubstitution", "Command",
}


# Substitutions that may be called by name in NOS launch expressions.
_KNOWN_SUBSTITUTIONS = {
    "LaunchConfiguration": "launch.substitutions",
    "PathJoinSubstitution": "launch.substitutions",
    "TextSubstitution": "launch.substitutions",
    "Command": "launch.substitutions",
    "EnvironmentVariable": "launch.substitutions",
    "FindExecutable": "launch.substitutions",
    "PythonExpression": "launch.substitutions",
    "FindPackageShare": "launch_ros.substitutions",
    "FindPackagePrefix": "launch_ros.substitutions",
}


def _str(value: str) -> str:
    return python_string_literal(value)


class LaunchTranspiler(CodeGenerator):
    """Transpiles NOS launch declarations to ROS2 Python launch files."""

    def __init__(self, options: Dict[str, Any] = None):
        super().__init__(options)
        self.launch_counter = 0
        self.package_name = naming.DEFAULT_PACKAGE_NAME
        self._node_decls: Dict[str, nodes.NodeDecl] = {}
        self._arg_vars: Dict[str, str] = {}
        self._imports: Dict[str, Set[str]] = {}

    def generate(self, ast: nodes.ASTNode, symbol_table: SymbolTable) -> GenerationOutput:
        """Generate launch files from AST."""
        self.output = GenerationOutput()
        self.package_name = naming.ros_package_name(ast)

        launches: List[nodes.LaunchDecl] = []
        self._node_decls = {}
        if isinstance(ast, nodes.File):
            for decl in ast.declarations:
                if isinstance(decl, nodes.LaunchDecl):
                    launches.append(decl)
                elif isinstance(decl, nodes.NodeDecl):
                    self._node_decls[decl.name] = decl
        elif isinstance(ast, nodes.LaunchDecl):
            launches.append(ast)

        for launch in launches:
            self._transpile_launch(launch)
        return self.output

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _use(self, module: str, *names: str) -> None:
        self._imports.setdefault(module, set()).update(names)

    def _add_exec_depend(self, package: str) -> None:
        deps = self.output.metadata.setdefault('exec_depends', [])
        if package not in deps:
            deps.append(package)

    def _error(self, location, message: str) -> None:
        self.output.errors.append(f"{location}: {message}")

    def _constraint(self, decl, name: str) -> Optional[nodes.Constraint]:
        for c in getattr(decl, 'constraints', []) or []:
            if c.name == name:
                return c
        return None

    def _constraint_string(self, decl, name: str) -> Optional[str]:
        """Value of a ``@name("text")`` constraint, if present."""
        c = self._constraint(decl, name)
        if c is None:
            return None
        if len(c.arguments) == 1 and isinstance(c.arguments[0], nodes.LiteralExpression) \
                and c.arguments[0].literal_type == "string":
            return str(c.arguments[0].value)
        self._error(c.location, f"@{name} expects one string argument, e.g. @{name}(\"...\")")
        return None

    def _resolve_identifier(self, name: str) -> str:
        """Identifiers that name launch arguments refer to their LaunchConfiguration."""
        if name in self._arg_vars:
            self._used_args.add(name)
            return self._arg_vars[name]
        return self._escape_identifier(name)

    def _reserved_keywords(self) -> set:
        return set(keyword.kwlist)

    def _expression_to_python(self, expr: Optional[nodes.Expression]) -> str:
        if isinstance(expr, nodes.CallExpression) and isinstance(expr.callee, nodes.IdentifierExpression):
            module = _KNOWN_SUBSTITUTIONS.get(expr.callee.name)
            if module and expr.callee.name not in self._arg_vars:
                self._use(module, expr.callee.name)
        return super()._expression_to_python(expr)

    def _launch_string(self, expr: Optional[nodes.Expression]) -> str:
        """Python code for a value that launch requires to be a string or substitution.

        ``DeclareLaunchArgument(default_value=...)``, ``launch_arguments`` and
        namespaces reject ints, floats and bools.
        """
        if isinstance(expr, nodes.InterpolatedExpression):
            return self._launch_string(expr.inner)
        if isinstance(expr, nodes.LiteralExpression):
            if expr.literal_type == "string":
                return self._expression_to_python(expr)
            if expr.literal_type == "bool":
                return _str("true" if expr.value in (True, "true", "True") else "false")
            if expr.literal_type == "duration":
                return _str(repr(duration_to_seconds(str(expr.value))))
            return _str(str(expr.value))
        if isinstance(expr, nodes.IdentifierExpression) and expr.name in self._arg_vars:
            return self._resolve_identifier(expr.name)
        if isinstance(expr, nodes.CallExpression):
            # User-written substitution such as FindPackageShare("pkg").
            return self._expression_to_python(expr)
        return f"str({self._expression_to_python(expr)})"

    # ------------------------------------------------------------------
    # Launch file
    # ------------------------------------------------------------------

    def _transpile_launch(self, launch: nodes.LaunchDecl) -> None:
        """Transpile a single launch declaration."""
        self.launch_counter += 1
        self._imports = {}
        self._use("launch", "LaunchDescription")

        self._arg_vars = {}
        self._used_args = set()
        for arg in launch.arguments:
            var = naming.py_identifier(arg.name)
            if var in _RESERVED_LOCALS:
                var = f"{var}_arg"
            self._arg_vars[arg.name] = var

        body = self._generate_launch_function(launch)
        imports = "\n".join(
            f"from {module} import {', '.join(sorted(names))}"
            for module, names in sorted(self._imports.items())
        )

        content = f'''# AUTO-GENERATED by NOS Launch Transpiler
# Source: {launch.location}
# Launch: {launch.name}

{imports}


{body}
'''
        self._add_exec_depend("launch")
        self._add_exec_depend("launch_ros")
        self.output.add_file(naming.launch_file_name(launch.name), content)

    def _generate_launch_function(self, launch: nodes.LaunchDecl) -> str:
        """Generate the generate_launch_description function."""
        lines = ["    actions = []"]
        lines.append("")

        # Arguments must be declared in the returned description, before use.
        for arg in launch.arguments:
            lines.append(self._indent(self._generate_argument_declaration(arg), 1))
        if launch.arguments:
            lines.append("")

        for group in launch.groups:
            lines.append(self._indent(f"actions.append({self._generate_group_action(group)})", 1))
            lines.append("")

        for container in launch.containers:
            lines.append(self._indent(f"actions.append({self._generate_container_action(container)})", 1))
            lines.append("")

        for include in launch.includes:
            lines.append(self._indent(f"actions.append({self._generate_include_action(include)})", 1))
            lines.append("")

        if launch.lifecycle_manager:
            manager = self._generate_lifecycle_manager(launch.lifecycle_manager, launch)
            lines.append(self._indent(f"actions.append({manager})", 1))
            lines.append("")

        if launch.events:
            self.output.warnings.append(
                f"{launch.events[0].location}: launch event handlers ('on \"...\"') are not "
                f"supported yet and were ignored"
            )

        lines.append("    return LaunchDescription(actions)")

        # Only arguments that are referenced need a LaunchConfiguration variable.
        header = ["def generate_launch_description():"]
        used = [arg for arg in launch.arguments if arg.name in self._used_args]
        if used:
            self._use("launch.substitutions", "LaunchConfiguration")
            header.append("    # Launch arguments")
            for arg in used:
                header.append(f"    {self._arg_vars[arg.name]} = LaunchConfiguration({_str(arg.name)})")
            header.append("")
        return "\n".join(header + lines)

    def _generate_argument_declaration(self, arg: nodes.ArgumentDecl) -> str:
        self._use("launch.actions", "DeclareLaunchArgument")
        parts = [_str(arg.name)]
        if arg.default_value is not None:
            parts.append(f"default_value={self._launch_string(arg.default_value)}")
        description = self._constraint_string(arg, "description")
        parts.append(f"description={_str(description or '')}")
        return f"actions.append(DeclareLaunchArgument({', '.join(parts)}))"

    # ------------------------------------------------------------------
    # Nodes and groups
    # ------------------------------------------------------------------

    def _node_target(self, instance: nodes.NodeInstance):
        """(package, executable) that a node instance launches."""
        package = self._constraint_string(instance, "ros_package") or self.package_name
        executable = self._constraint_string(instance, "executable") \
            or naming.node_executable_name(instance.node_type)
        return package, executable

    def _is_lifecycle_type(self, node_type: str) -> bool:
        decl = self._node_decls.get(node_type)
        return bool(decl and decl.lifecycle and getattr(decl.lifecycle, 'is_managed', True))

    def _generate_node_launch(self, instance: nodes.NodeInstance, indent: int = 0) -> str:
        """Generate the Node (or LifecycleNode) action for an instance."""
        package, executable = self._node_target(instance)
        if package != self.package_name:
            self._add_exec_depend(package)

        is_lifecycle = self._is_lifecycle_type(instance.node_type) and \
            self._constraint_string(instance, "ros_package") is None
        action = "LifecycleNode" if is_lifecycle else "Node"
        self._use("launch_ros.actions", action)

        args = [
            f"package={_str(package)}",
            f"executable={_str(executable)}",
            f"name={_str(instance.name)}",
        ]
        if is_lifecycle:
            # launch_ros requires an explicit namespace for lifecycle nodes;
            # '' is relative to any PushRosNamespace of the enclosing group.
            args.append("namespace=''")
        if instance.parameters:
            pairs = [f"{_str(k)}: {self._expression_to_python(v)}" for k, v in instance.parameters.items()]
            args.append(f"parameters=[{{{', '.join(pairs)}}}]")
        if instance.remaps:
            pairs = [f"({_str(src)}, {_str(dst)})" for src, dst in instance.remaps.items()]
            args.append(f"remappings=[{', '.join(pairs)}]")

        condition = instance.condition
        when = self._constraint(instance, "when")
        if condition is None and when is not None and when.arguments:
            condition = when.arguments[0]
        if condition is not None:
            self._use("launch.conditions", "IfCondition")
            args.append(f"condition=IfCondition({self._launch_string(condition)})")

        inner = ",\n".join(f"    {a}" for a in args)
        return f"{action}(\n{inner},\n)"

    def _group_namespace(self, group: nodes.GroupDecl) -> Optional[str]:
        ns = group.namespace
        if isinstance(ns, nodes.LiteralExpression) and ns.literal_type == "string" and not ns.value:
            return None
        return self._launch_string(ns) if ns is not None else None

    def _generate_group_action(self, group: nodes.GroupDecl) -> str:
        """GroupAction scoping a namespace (via PushRosNamespace) to its nodes."""
        self._use("launch.actions", "GroupAction")
        entries = []
        namespace = self._group_namespace(group)
        if namespace is not None:
            self._use("launch_ros.actions", "PushRosNamespace")
            entries.append(f"PushRosNamespace({namespace})")
        entries.extend(self._generate_node_launch(n) for n in group.nodes)
        inner = self._indent(",\n".join(entries), 1)
        return f"GroupAction([\n{inner},\n])"

    # ------------------------------------------------------------------
    # Containers
    # ------------------------------------------------------------------

    def _generate_container_action(self, container: nodes.ContainerDecl) -> str:
        """Generate ComposableNodeContainer action."""
        self._use("launch_ros.actions", "ComposableNodeContainer")
        self._use("launch_ros.descriptions", "ComposableNode")
        self._add_exec_depend("rclcpp_components")
        container_name = self._launch_string(container.container_name) \
            if container.container_name is not None else _str(container.name)

        components = []
        for comp in container.components:
            package = self._constraint_string(comp, "ros_package")
            if package is None:
                self._error(
                    comp.location,
                    f"component '{comp.name}' needs @ros_package(\"<ros package>\"): NOS only "
                    f"generates Python nodes, so composable components come from other packages"
                )
                package = comp.component_type
            else:
                self._add_exec_depend(package)
            plugin = self._constraint_string(comp, "plugin") or f"{package}::{comp.component_type}"
            args = [f"package={_str(package)}", f"plugin={_str(plugin)}", f"name={_str(comp.name)}"]
            if comp.parameters:
                pairs = [f"{_str(k)}: {self._expression_to_python(v)}" for k, v in comp.parameters.items()]
                args.append(f"parameters=[{{{', '.join(pairs)}}}]")
            inner = ",\n".join(f"    {a}" for a in args)
            components.append(f"ComposableNode(\n{inner},\n)")

        descriptions = self._indent(",\n".join(components), 2)
        return (
            "ComposableNodeContainer(\n"
            f"    name={container_name},\n"
            "    namespace='',\n"
            "    package='rclcpp_components',\n"
            "    executable='component_container',\n"
            "    composable_node_descriptions=[\n"
            f"{descriptions}{',' if components else ''}\n"
            "    ],\n"
            ")"
        )

    # ------------------------------------------------------------------
    # Includes
    # ------------------------------------------------------------------

    def _include_path(self, include: nodes.IncludeDecl) -> str:
        """Python code for the path of an included launch file.

        * ``include OtherLaunch``          -> NOS launch of this package
        * ``include "file.launch.py"``     -> ``share/<this package>/launch/file.launch.py``
        * ``include "pkg/launch/x.py"``    -> ``share/pkg/launch/x.py``
        * ``include "/abs/path/x.py"``     -> used as is
        """
        self._use("launch.substitutions", "PathJoinSubstitution")
        self._use("launch_ros.substitutions", "FindPackageShare")
        target = include.target

        if isinstance(target, nodes.IdentifierExpression):
            file_name = naming.launch_file_name(target.name)
            return f"PathJoinSubstitution([FindPackageShare({_str(self.package_name)}), 'launch', {_str(file_name)}])"

        target = str(target)
        if target.startswith("/"):
            return _str(target)
        if "/" in target:
            package, rel_path = target.split("/", 1)
            self._add_exec_depend(package)
            return f"PathJoinSubstitution([FindPackageShare({_str(package)}), {_str(rel_path)}])"
        return f"PathJoinSubstitution([FindPackageShare({_str(self.package_name)}), 'launch', {_str(target)}])"

    def _generate_include_action(self, include: nodes.IncludeDecl) -> str:
        """Generate IncludeLaunchDescription action."""
        self._use("launch.actions", "IncludeLaunchDescription")
        self._use("launch.launch_description_sources", "PythonLaunchDescriptionSource")

        args = [f"    PythonLaunchDescriptionSource({self._include_path(include)})"]
        if include.arguments:
            pairs = [f"({_str(k)}, {self._launch_string(v)})" for k, v in include.arguments.items()]
            args.append(f"    launch_arguments=[{', '.join(pairs)}]")
        inner = ",\n".join(args)
        return f"IncludeLaunchDescription(\n{inner},\n)"

    # ------------------------------------------------------------------
    # Lifecycle manager
    # ------------------------------------------------------------------

    def _managed_node_name(self, name: str, launch: nodes.LaunchDecl) -> str:
        """Name of a managed node relative to the (root-namespace) manager."""
        for group in launch.groups:
            if any(n.name == name for n in group.nodes):
                ns = group.namespace
                if isinstance(ns, nodes.LiteralExpression) and ns.literal_type == "string" and ns.value:
                    return f"{str(ns.value).strip('/')}/{name}"
        return name

    def _generate_lifecycle_manager(self, manager: nodes.LifecycleManagerDecl,
                                    launch: nodes.LaunchDecl) -> str:
        """Start nav2's lifecycle manager to configure and activate the managed nodes."""
        self._use("launch_ros.actions", "Node")
        self._add_exec_depend(LIFECYCLE_MANAGER_PACKAGE)

        instances = {n.name for g in launch.groups for n in g.nodes}
        for name in manager.managed_nodes:
            if name not in instances:
                self._error(manager.location, f"lifecycle manager '{manager.name}' manages unknown node '{name}'")
        if manager.transitions:
            self.output.warnings.append(
                f"{manager.location}: custom lifecycle transitions are not supported; "
                f"'{LIFECYCLE_MANAGER_PACKAGE}' configures and activates the nodes in the listed order"
            )

        names = ", ".join(_str(self._managed_node_name(n, launch)) for n in manager.managed_nodes)
        return (
            "Node(\n"
            f"    package={_str(LIFECYCLE_MANAGER_PACKAGE)},\n"
            f"    executable={_str(LIFECYCLE_MANAGER_EXECUTABLE)},\n"
            f"    name={_str(manager.name or 'lifecycle_manager')},\n"
            "    parameters=[{\n"
            "        'autostart': True,\n"
            f"        'node_names': [{names}],\n"
            "        # NOS nodes do not create bond connections.\n"
            "        'bond_timeout': 0.0,\n"
            "    }],\n"
            ")"
        )
