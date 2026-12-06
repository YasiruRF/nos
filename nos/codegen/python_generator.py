"""Python code generator for NOS.

Generates ROS2 Python nodes from NOS AST. Launch files are produced by
:class:`~nos.codegen.launch_transpiler.LaunchTranspiler` only.
"""

import keyword
import logging
import re
import textwrap
from typing import Dict, Any, Optional, Set, Tuple

from .generator import CodeGenerator, GenerationOutput
from . import naming
from ..ast import nodes
from ..semantic import SymbolTable
from ..security import validate_callback_code

# Configure audit logging
logger = logging.getLogger(__name__)


class _ImportSet:
    """Collects the imports a generated module actually needs."""

    def __init__(self) -> None:
        self._modules: Set[str] = set()
        self._names: Dict[str, Set[str]] = {}

    def add_module(self, module: str) -> None:
        self._modules.add(module)

    def add(self, module: str, name: str, alias: Optional[str] = None) -> None:
        entry = f"{name} as {alias}" if alias and alias != name else name
        self._names.setdefault(module, set()).add(entry)

    def render(self) -> str:
        lines = [f"import {m}" for m in sorted(self._modules)]
        for module in sorted(self._names):
            lines.append(f"from {module} import {', '.join(sorted(self._names[module]))}")
        return "\n".join(lines)


class PythonGenerator(CodeGenerator):
    """Generates Python ROS2 code from NOS AST."""

    def __init__(self, options: Dict[str, Any] = None):
        super().__init__(options)
        self.target = 'python'
        self.package_name: Optional[str] = None
        self.symbol_table: Optional[SymbolTable] = None
        self._imports = _ImportSet()
        self._type_names: Dict[str, Tuple[str, str]] = {}

    def _reserved_keywords(self) -> set:
        """Python reserved keywords (including True/False/None)."""
        return set(keyword.kwlist)

    def generate(self, ast: nodes.ASTNode, symbol_table: SymbolTable) -> GenerationOutput:
        """Generate Python code from AST."""
        self.output = GenerationOutput()
        self.symbol_table = symbol_table
        self.package_name = naming.ros_package_name(ast)

        if isinstance(ast, nodes.File):
            for decl in ast.declarations:
                if isinstance(decl, nodes.NodeDecl):
                    self._generate_node(decl)
        elif isinstance(ast, nodes.NodeDecl):
            self._generate_node(ast)

        return self.output

    # ------------------------------------------------------------------
    # Imports and type references
    # ------------------------------------------------------------------

    def _interface_ref(self, qtype: nodes.QualifiedType, kind: str) -> str:
        """Import a ROS interface type explicitly and return its local name.

        ``kind`` is ``msg``, ``srv`` or ``action``.
        """
        if not qtype.package:
            self.output.errors.append(
                f"{qtype.location}: type '{qtype.name}' must be qualified with its "
                f"package (for example 'std_msgs::{qtype.name}')"
            )
            return qtype.name

        module = f"{qtype.package}.{kind}"
        local = qtype.name
        existing = self._type_names.get(local)
        if existing is not None and existing != (module, qtype.name):
            # Same type name from two packages: import the second one under an alias.
            local = f"{qtype.package}_{qtype.name}"
        self._type_names[local] = (module, qtype.name)
        self._imports.add(module, qtype.name, alias=local)
        return local

    def _get_python_type(self, type_node: Optional[nodes.Type]) -> str:
        """Convert a NOS type to a Python annotation, recording its imports."""
        if type_node is None:
            self._imports.add("typing", "Any")
            return "Any"

        if isinstance(type_node, nodes.PrimitiveType):
            kind = type_node.kind.value
            if kind == "duration":
                self._imports.add("rclpy.duration", "Duration")
                return "Duration"
            if kind == "time":
                self._imports.add("rclpy.time", "Time")
                return "Time"
            type_map = {"bool": "bool", "int": "int", "float": "float",
                        "double": "float", "string": "str"}
            if kind in type_map:
                return type_map[kind]
            self._imports.add("typing", "Any")
            return "Any"

        if isinstance(type_node, nodes.QualifiedType):
            if not type_node.package:
                # Not importable; keep it as an (unevaluated) forward reference.
                return repr(type_node.name)
            # Reuse the import of a service/action type of the same name, if any.
            for local, (module, name) in self._type_names.items():
                if name == type_node.name and module.split('.')[0] == type_node.package:
                    return local
            return self._interface_ref(type_node, "msg")

        if isinstance(type_node, nodes.ListType):
            element = self._get_python_type(type_node.element_type)
            self._imports.add("typing", "List")
            return f"List[{element}]"

        if isinstance(type_node, nodes.StructType):
            self._imports.add("typing", "Dict")
            self._imports.add("typing", "Any")
            return "Dict[str, Any]"

        self._imports.add("typing", "Any")
        return "Any"

    # ------------------------------------------------------------------
    # Node
    # ------------------------------------------------------------------

    def _generate_node(self, node: nodes.NodeDecl) -> None:
        """Generate Python code for a node."""
        self._imports = _ImportSet()
        self._type_names = {}

        class_name = node.name
        is_lifecycle = self._is_lifecycle(node)
        base_class = "NOSLifecycleNode" if is_lifecycle else "NOSNode"

        self._imports.add_module("rclpy")
        self._imports.add("nos.runtime", base_class)

        # Class body first: it records which names need importing.
        class_def = self._generate_node_class(node, class_name, base_class)
        main = self._generate_main_function(node, class_name)
        imports = self._imports.render()

        content = f'''# AUTO-GENERATED by NOS - Do not edit manually
# Source: {node.location}

{imports}


{class_def}

{main}
'''
        self.output.add_file(naming.node_file_name(class_name), content)

        for pkg in sorted({module.split('.')[0] for module, _ in self._type_names.values()}):
            deps = self.output.metadata.setdefault('exec_depends', [])
            if pkg not in deps:
                deps.append(pkg)

    @staticmethod
    def _is_lifecycle(node: nodes.NodeDecl) -> bool:
        return bool(node.lifecycle) and getattr(node.lifecycle, 'is_managed', True)

    def _is_client(self, decl) -> bool:
        return any(c.name == 'client' for c in decl.constraints)

    def _is_reentrant(self, decl) -> bool:
        return any(c.name == 'reentrant' for c in decl.constraints)

    def _has_reentrant(self, node: nodes.NodeDecl) -> bool:
        return any(self._is_reentrant(d) for d in
                   [*node.subscriptions, *node.publications, *node.services, *node.actions])

    def _generate_node_class(self, node: nodes.NodeDecl, class_name: str,
                             base_class: str) -> str:
        """Generate node class definition."""
        node_name = self._camel_to_snake(class_name)
        is_lifecycle = self._is_lifecycle(node)

        sections = [
            f'    """Auto-generated base class for {class_name} node."""',
            self._generate_init_method(node, node_name),
            self._generate_parameter_properties(node),
            self._generate_declare_parameters_method(node),
            self._generate_setup_communications_method(node),
        ]
        if is_lifecycle:
            sections.append(self._generate_teardown_communications_method(node))
        sections.append(self._generate_callbacks(node))

        body = "\n\n".join(s.rstrip("\n") for s in sections if s.strip())
        return f"class {class_name}Base({base_class}):\n{body}\n"

    def _parameter_property_name(self, *parts: str) -> str:
        return naming.py_identifier("_".join(parts))

    def _generate_parameter_properties(self, node: nodes.NodeDecl) -> str:
        """Generate property accessors for parameters."""
        lines = []

        def prop(py_name: str, ros_name: str) -> None:
            lines.extend([
                "    @property",
                f"    def {py_name}(self):",
                f"        return self.get_parameter({self._str(ros_name)}).value",
                "",
            ])

        for param in node.parameters:
            if isinstance(param.type, nodes.StructType):
                # Struct parameters are flattened into 'param.field' ROS parameters.
                for fld in param.type.fields:
                    prop(self._parameter_property_name(param.name, fld.name), f"{param.name}.{fld.name}")
            else:
                prop(self._parameter_property_name(param.name), param.name)

        return "\n".join(lines)

    def _generate_init_method(self, node: nodes.NodeDecl, node_name: str) -> str:
        """Generate __init__ method."""
        lines = [
            f"    def __init__(self, node_name: str = {self._str(node_name)}, **kwargs):",
            "        super().__init__(node_name, **kwargs)",
            "",
            "        # Parameter declarations",
            "        self._declare_nos_parameters()",
            "",
        ]
        if self._is_lifecycle(node):
            lines.extend([
                "        # Publishers, subscriptions, services and actions are created",
                "        # in on_configure() and destroyed in on_cleanup()/on_shutdown().",
                "",
            ])
        else:
            lines.extend([
                "        # Setup communications",
                "        self._setup_communications()",
                "",
            ])
        lines.extend([
            "        # Call user initialization",
            "        self.on_init()",
        ])
        return "\n".join(lines)

    _SCALAR_PARAM_KINDS = ("bool", "int", "float", "double", "string", "duration")

    def _check_parameter_type(self, name: str, type_node: Optional[nodes.Type],
                              location: nodes.SourceLocation, allow_struct: bool = True) -> None:
        """Report parameter types that ROS 2 parameters cannot hold."""
        def scalar(t) -> bool:
            return isinstance(t, nodes.PrimitiveType) and t.kind.value in self._SCALAR_PARAM_KINDS

        if type_node is None or scalar(type_node):
            return
        if isinstance(type_node, nodes.ListType) and scalar(type_node.element_type):
            return
        if allow_struct and isinstance(type_node, nodes.StructType):
            for fld in type_node.fields:
                self._check_parameter_type(f"{name}.{fld.name}", fld.type, fld.location, allow_struct=False)
            return
        self.output.errors.append(
            f"{location}: parameter '{name}' has a type ROS 2 parameters cannot hold; use bool, int, "
            f"float, string, duration, a list<> of one of those, or a struct of those"
        )

    def _generate_declare_parameters_method(self, node: nodes.NodeDecl) -> str:
        """Generate parameter declaration method."""
        lines = ["    def _declare_nos_parameters(self):"]
        for param in node.parameters:
            self._check_parameter_type(param.name, param.type, param.location)

        if not node.parameters:
            lines.append("        pass")
            return "\n".join(lines)

        for param in node.parameters:
            if isinstance(param.type, nodes.StructType):
                # Flatten struct parameters for ROS2
                initializer = param.default_value \
                    if isinstance(param.default_value, nodes.StructInitializerExpression) else None
                for fld in param.type.fields:
                    value_expr = None
                    if initializer is not None and fld.name in initializer.fields:
                        value_expr = initializer.fields[fld.name]
                    elif fld.default_value is not None:
                        value_expr = fld.default_value
                    default_value = self._expression_to_python(value_expr)
                    lines.append(
                        f"        self.declare_parameter({self._str(param.name + '.' + fld.name)}, {default_value})"
                    )
            else:
                default_value = self._expression_to_python(param.default_value)

                descriptor = ""
                if param.constraints:
                    constraint_code = self._generate_parameter_constraints(param)
                    if constraint_code:
                        descriptor = f", descriptor={constraint_code}"

                lines.append(f"        self.declare_parameter({self._str(param.name)}, {default_value}{descriptor})")

        return "\n".join(lines)

    def _generate_parameter_constraints(self, param: nodes.ParameterDecl) -> str:
        """Generate parameter constraint descriptor."""
        descriptor_parts = []

        for constraint in param.constraints:
            if constraint.name == "range" and len(constraint.arguments) >= 2:
                min_val = self._expression_to_python(constraint.arguments[0])
                max_val = self._expression_to_python(constraint.arguments[1])
                is_float = isinstance(param.type, nodes.PrimitiveType) and \
                    param.type.kind.value in ("float", "double", "duration")
                if is_float:
                    self._imports.add("rcl_interfaces.msg", "FloatingPointRange")
                    descriptor_parts.append(
                        f"floating_point_range=[FloatingPointRange("
                        f"from_value=float({min_val}), to_value=float({max_val}))]"
                    )
                else:
                    self._imports.add("rcl_interfaces.msg", "IntegerRange")
                    # The bounds are Python expressions; convert at runtime.
                    descriptor_parts.append(
                        f"integer_range=[IntegerRange(from_value=int({min_val}), to_value=int({max_val}))]"
                    )

        if descriptor_parts:
            self._imports.add("rcl_interfaces.msg", "ParameterDescriptor")
            return f"ParameterDescriptor({', '.join(descriptor_parts)})"
        return ""

    # ------------------------------------------------------------------
    # Communications
    # ------------------------------------------------------------------

    def _cb_group(self, decl) -> str:
        return ", callback_group=self._reentrant_group" if self._is_reentrant(decl) else ""

    def _generate_setup_communications_method(self, node: nodes.NodeDecl) -> str:
        """Generate communication setup method."""
        lines = ["    def _setup_communications(self):"]

        if not (node.subscriptions or node.publications or node.services or node.actions):
            lines.append("        pass")
            return "\n".join(lines)

        is_lifecycle = self._is_lifecycle(node)

        if self._has_reentrant(node):
            self._imports.add("rclpy.callback_groups", "ReentrantCallbackGroup")
            lines.append("        self._reentrant_group = ReentrantCallbackGroup()")

        for sub in node.subscriptions:
            msg_type = self._interface_ref(sub.message_type, "msg")
            topic_expr = self._expression_to_python(sub.topic)
            qos = self._generate_qos_config(sub.qos)
            lines.extend([
                f"        self._{sub.name}_sub = self.create_subscription(",
                f"            {msg_type}, {topic_expr}, self._on_{sub.name}_received, {qos}{self._cb_group(sub)}",
                "        )",
            ])

        create_pub = "create_lifecycle_publisher" if is_lifecycle else "create_publisher"
        for pub in node.publications:
            msg_type = self._interface_ref(pub.message_type, "msg")
            topic_expr = self._expression_to_python(pub.topic)
            qos = self._generate_qos_config(pub.qos)
            lines.extend([
                f"        self.{naming.py_identifier(pub.name)} = self.{create_pub}(",
                f"            {msg_type}, {topic_expr}, {qos}{self._cb_group(pub)}",
                "        )",
            ])

        for svc in node.services:
            svc_type = self._interface_ref(svc.service_type, "srv")
            svc_name = self._expression_to_python(svc.service_name)
            if self._is_client(svc):
                lines.extend([
                    f"        self.{naming.py_identifier(svc.name)} = self.create_client(",
                    f"            {svc_type}, {svc_name}{self._cb_group(svc)}",
                    "        )",
                ])
            else:
                lines.extend([
                    f"        self._{svc.name}_srv = self.create_service(",
                    f"            {svc_type}, {svc_name}, self._{svc.name}_callback{self._cb_group(svc)}",
                    "        )",
                ])

        user_events = {cb.event for cb in node.callbacks}
        for act in node.actions:
            action_type = self._interface_ref(act.action_type, "action")
            action_name = self._str(act.name)
            if self._is_client(act):
                self._imports.add("rclpy.action", "ActionClient")
                lines.extend([
                    f"        self.{naming.py_identifier(act.name)} = ActionClient(",
                    f"            self, {action_type}, {action_name}{self._cb_group(act)}",
                    "        )",
                ])
            else:
                self._imports.add("rclpy.action", "ActionServer")
                extra = ""
                for suffix, kwarg, response in (("goal", "goal_callback", "GoalResponse"),
                                                ("cancel", "cancel_callback", "CancelResponse")):
                    for candidate in (f"on_{act.name}_{suffix}", f"{act.name}_{suffix}"):
                        if candidate in user_events:
                            extra += f", {kwarg}=self.{naming.py_identifier(candidate)}"
                            # the user callback returns GoalResponse/CancelResponse
                            self._imports.add("rclpy.action", response)
                            break
                lines.extend([
                    f"        self._{act.name}_action_server = ActionServer(",
                    f"            self, {action_type}, {action_name},",
                    f"            execute_callback=self._on_{act.name}_execute{extra}{self._cb_group(act)}",
                    "        )",
                ])

        return "\n".join(lines)

    def _generate_teardown_communications_method(self, node: nodes.NodeDecl) -> str:
        """Destroy what _setup_communications created (lifecycle nodes only)."""
        lines = ["    def _teardown_communications(self):"]
        body = []
        for sub in node.subscriptions:
            body.append(f"        self.destroy_subscription(self._{sub.name}_sub)")
        for pub in node.publications:
            body.append(f"        self.destroy_lifecycle_publisher(self.{naming.py_identifier(pub.name)})")
        for svc in node.services:
            if self._is_client(svc):
                body.append(f"        self.destroy_client(self.{naming.py_identifier(svc.name)})")
            else:
                body.append(f"        self.destroy_service(self._{svc.name}_srv)")
        for act in node.actions:
            attr = naming.py_identifier(act.name) if self._is_client(act) else f"_{act.name}_action_server"
            body.append(f"        self.{attr}.destroy()")
        lines.extend(body or ["        pass"])
        return "\n".join(lines)

    def _generate_qos_config(self, qos: Optional[nodes.QoSConfig]) -> str:
        """Generate QoS configuration code."""
        if qos is None:
            return "10"

        args = []
        if qos.reliability:
            args.append(f"reliability={self._str(qos.reliability)}")
        if qos.durability:
            args.append(f"durability={self._str(qos.durability)}")
        if qos.history:
            args.append(f"history={self._str(qos.history)}")
        if qos.depth is not None:
            args.append(f"depth={int(qos.depth)}")

        self._imports.add("nos.runtime", "create_qos_profile")
        return f"create_qos_profile({', '.join(args)})"

    # ------------------------------------------------------------------
    # Callbacks
    # ------------------------------------------------------------------

    def _generate_callbacks(self, node: nodes.NodeDecl) -> str:
        """Generate callback method wrappers with security validation."""
        callbacks = []
        is_lifecycle = self._is_lifecycle(node)

        # Get list of events that have user implementations
        user_implemented_events = {cb.event for cb in node.callbacks}

        for sub in node.subscriptions:
            msg_type = self._interface_ref(sub.message_type, "msg")
            callback_name = f"{sub.name}_received"
            user_callback = callback_name
            if f"on_{callback_name}" in user_implemented_events:
                user_callback = f"on_{callback_name}"

            callbacks.append(f'''    def _on_{sub.name}_received(self, msg: {msg_type}):
        """Wrapper for {sub.name} subscription callback."""
        try:
            self.{naming.py_identifier(user_callback)}(msg)
        except Exception as e:
            self.get_logger().error(f"Error in {sub.name} callback: {{e}}")
''')
            if callback_name not in user_implemented_events and f"on_{callback_name}" not in user_implemented_events:
                callbacks.append(f'''    def {naming.py_identifier(callback_name)}(self, msg: {msg_type}):
        """Default implementation for {sub.name} messages."""
        pass
''')

        for svc in node.services:
            if self._is_client(svc):
                continue
            callback_name = f"{svc.name}_callback"
            user_callback_name = f"{svc.name}_request"
            user_callback = user_callback_name
            if f"on_{user_callback_name}" in user_implemented_events:
                user_callback = f"on_{user_callback_name}"

            callbacks.append(f'''    def _{callback_name}(self, request, response):
        """Wrapper for {svc.name} service callback."""
        try:
            return self.{naming.py_identifier(user_callback)}(request, response)
        except Exception as e:
            self.get_logger().error(f"Error in {svc.name} service: {{e}}")
            if hasattr(response, "success"):
                response.success = False
            return response
''')
            if user_callback_name not in user_implemented_events and f"on_{user_callback_name}" not in user_implemented_events:
                callbacks.append(f'''    def {naming.py_identifier(user_callback_name)}(self, request, response):
        """Default implementation for {svc.name} requests."""
        if hasattr(response, "success"):
            response.success = True
        return response
''')

        for act in node.actions:
            if self._is_client(act):
                continue
            action_type = self._interface_ref(act.action_type, "action")
            callback_name = f"{act.name}_execute"
            user_callback = callback_name
            if f"on_{callback_name}" in user_implemented_events:
                user_callback = f"on_{callback_name}"

            callbacks.append(f'''    def _on_{act.name}_execute(self, goal_handle):
        """Wrapper for {act.name} action execute callback."""
        try:
            return self.{naming.py_identifier(user_callback)}(goal_handle)
        except Exception as e:
            self.get_logger().error(f"Error in {act.name} action execute callback: {{e}}")
            goal_handle.abort()
            return {action_type}.Result()
''')
            if callback_name not in user_implemented_events and f"on_{callback_name}" not in user_implemented_events:
                callbacks.append(f'''    def {naming.py_identifier(callback_name)}(self, goal_handle):
        """Default implementation for {act.name} action execution."""
        goal_handle.succeed()
        return {action_type}.Result()
''')

        # User callbacks, validated by the security sanitizer
        for cb in node.callbacks:
            wrapped_body = self._validated_callback_body(node, cb)
            callback_body = wrapped_body or "        pass"

            if cb.event == "on_init":
                callbacks.append(f'''    def on_init(self):
        """User initialization callback."""
{callback_body}
''')
            elif cb.event == "on_shutdown":
                # LifecycleNode.on_shutdown(state) is a transition callback, so the
                # user hook of a lifecycle node has its own name (called by the runtime).
                method = "on_user_shutdown" if is_lifecycle else "on_shutdown"
                callbacks.append(f'''    def {method}(self):
        """User shutdown callback."""
{callback_body}
''')
            else:
                method_params = ["self"]
                for p in cb.parameters:
                    method_params.append(f"{naming.py_identifier(p.name)}: {self._get_python_type(p.type)}")
                callbacks.append(f'''    def {naming.py_identifier(cb.event)}({", ".join(method_params)}):
        """User callback: {cb.event}."""
{callback_body}
''')

        logger.info(f"Generated {len(callbacks)} callbacks for node {node.name}")
        return "\n".join(callbacks)

    def _validated_callback_body(self, node: nodes.NodeDecl, cb: nodes.CallbackDecl) -> Optional[str]:
        """Security-check a callback body and return it wrapped in try/except.

        Violations are appended to ``self.output.security_errors`` (never
        overwritten), each with the file/line of the offending statement.
        """
        body = cb.body
        if not body:
            return None

        # Strip leading/trailing newlines but keep the first line's indentation
        # so that textwrap.dedent works; remember how many lines were dropped
        # so violations can be mapped back to source lines.
        leading_newlines = len(body) - len(body.lstrip('\r\n'))
        leading_newlines = body[:leading_newlines].count('\n')
        cleaned_body = textwrap.dedent(body.strip('\r\n'))

        # Interpolate NOS parameters BEFORE validation so the code is valid Python.
        cleaned_body = self._interpolate_nos_parameters(cleaned_body)

        validation_result = validate_callback_code(cleaned_body, strict=True)
        if not validation_result.is_safe:
            lines_by_message = {v.message: v.line for v in validation_result.violations}
            for error in validation_result.errors:
                rel_line = lines_by_message.get(error)
                line = cb.location.line + leading_newlines + (rel_line - 1) if rel_line else cb.location.line
                self.output.security_errors.append(
                    f"{cb.location.file}:{line}: in callback '{cb.event}' of node "
                    f"'{node.name}': {error}"
                )
            logger.warning(
                f"Security validation failed for callback '{cb.event}' of node '{node.name}': "
                f"{validation_result.errors}"
            )
            body = "self.get_logger().error('Security validation failed for callback')"
            return "        # SECURITY ERROR: callback code blocked due to security violations\n" + \
                self._wrap_code_in_try_except(body, cb.event)

        body = cleaned_body
        if validation_result.warnings:
            body = "# SECURITY WARNINGS:\n# " + "\n# ".join(validation_result.warnings) + "\n" + body
            logger.info(
                f"Callback '{cb.event}' passed security validation with warnings: "
                f"{validation_result.warnings}"
            )
        else:
            logger.info(f"Callback '{cb.event}' passed security validation")

        return self._wrap_code_in_try_except(body, cb.event)

    def _wrap_code_in_try_except(self, body: str, callback_name: str) -> str:
        """Wrap callback body in try/except for runtime safety.

        Args:
            body: The callback body code (should be pre-interpolated)
            callback_name: Name of the callback for error messages

        Returns:
            Wrapped code string
        """
        if not body or not body.strip():
            return "        pass"

        # Level 3 (12 spaces) to be nested inside 'try:' which is at level 2 (8 spaces)
        indented_body = self._indent(body.strip(), 3)

        return f'''        try:
{indented_body}
        except Exception as e:
            self.get_logger().error(f"Error in {callback_name} callback: {{e}}")
            raise  # Re-raise to allow upstream handling'''

    def _interpolate_nos_parameters(self, body: str) -> str:
        """Replace NOS parameter interpolation ${...} with self.property_name."""
        pattern = r'\$\{([a-zA-Z0-9_\.]+)\}'

        def replace_param(match):
            parts = match.group(1).split('.')
            return f"self.{self._parameter_property_name(*parts)}"

        return re.sub(pattern, replace_param, body)

    # ------------------------------------------------------------------
    # Entry point
    # ------------------------------------------------------------------

    def _generate_main_function(self, node: nodes.NodeDecl, class_name: str) -> str:
        """Generate main entry point."""
        executor = "MultiThreadedExecutor" if self._has_reentrant(node) else "SingleThreadedExecutor"
        self._imports.add("rclpy.executors", executor)
        self._imports.add("rclpy.executors", "ExternalShutdownException")

        user_shutdown = "" if self._is_lifecycle(node) else "        node.on_shutdown()\n"
        return f'''def main(args=None):
    rclpy.init(args=args)
    node = {class_name}Base()
    executor = {executor}()
    executor.add_node(node)
    try:
        executor.spin()
    except (KeyboardInterrupt, ExternalShutdownException):
        pass
    finally:
{user_shutdown}        executor.shutdown()
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == '__main__':
    main()
'''

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _str(value: str) -> str:
        from .generator import python_string_literal
        return python_string_literal(value)
