"""Generate ROS 2 interface definitions (.msg, .srv, .action) from NOS.

``message``, ``service`` and ``action`` declarations become the files that
``rosidl_generate_interfaces`` builds in an ament_cmake package::

    message Pose2D @id(1) { x: float  y: float  theta: float = 0.0 }

becomes ``msg/Pose2D.msg``::

    float64 x
    float64 y
    float64 theta 0.0

The ``@id`` of a declaration is not part of the ROS interface and is ignored.
"""

from typing import Any, List, Optional, Set

from ..ast import nodes
from ..semantic import SymbolTable
from .generator import CodeGenerator, GenerationOutput

_PRIMITIVES = {
    nodes.PrimitiveTypeKind.BOOL: "bool",
    nodes.PrimitiveTypeKind.INT: "int64",
    nodes.PrimitiveTypeKind.FLOAT: "float64",
    nodes.PrimitiveTypeKind.DOUBLE: "float64",
    nodes.PrimitiveTypeKind.STRING: "string",
    nodes.PrimitiveTypeKind.DURATION: "builtin_interfaces/Duration",
    nodes.PrimitiveTypeKind.TIME: "builtin_interfaces/Time",
}

INTERFACE_SUFFIXES = (".msg", ".srv", ".action")


def is_interface_file(path: str) -> bool:
    """True for a generated ``msg/``, ``srv/`` or ``action/`` definition."""
    return path.endswith(INTERFACE_SUFFIXES)


class InterfaceGenerator(CodeGenerator):
    """Write one ROS 2 interface definition per NOS interface declaration."""

    def generate(self, ast: nodes.ASTNode, symbol_table: Optional[SymbolTable] = None) -> GenerationOutput:
        output = GenerationOutput()
        if not isinstance(ast, nodes.File):
            return output
        self._package = ast.package.name if ast.package else None

        for decl in ast.declarations:
            if not isinstance(decl, nodes.InterfaceDecl):
                continue
            for item in decl.declarations:
                if isinstance(item, nodes.MessageDecl):
                    output.add_file(f"msg/{item.name}.msg", self._section(item.fields))
                elif isinstance(item, nodes.ServiceInterfaceDecl):
                    body = self._join(item.request_fields, item.response_fields)
                    output.add_file(f"srv/{item.name}.srv", body)
                elif isinstance(item, nodes.ActionInterfaceDecl):
                    # ROS orders an action as goal, result, feedback
                    body = self._join(item.goal_fields, item.result_fields, item.feedback_fields)
                    output.add_file(f"action/{item.name}.action", body)
        return output

    def _join(self, *sections: List[nodes.FieldDecl]) -> str:
        return "---\n".join(self._section(fields) for fields in sections)

    def _section(self, fields: List[nodes.FieldDecl]) -> str:
        return "".join(self._field(f) + "\n" for f in fields)

    def _field(self, fld: nodes.FieldDecl) -> str:
        line = f"{self.ros_type(fld.type)} {fld.name}"
        if fld.default_value is not None:
            line += f" {self._default(fld.default_value)}"
        return line

    def ros_type(self, type_node: nodes.Type) -> str:
        """The ROS 2 interface type for a NOS type."""
        if isinstance(type_node, nodes.PrimitiveType):
            return _PRIMITIVES[type_node.kind]
        if isinstance(type_node, nodes.ListType):
            return f"{self.ros_type(type_node.element_type)}[]"
        if isinstance(type_node, nodes.QualifiedType):
            if not type_node.package or type_node.package == self._package:
                return type_node.name
            return f"{type_node.package}/{type_node.name}"
        raise ValueError(f"type {type(type_node).__name__} cannot be used in a ROS interface")

    def _default(self, expr: nodes.Expression) -> str:
        if isinstance(expr, nodes.ArrayExpression):
            return "[" + ", ".join(self._default(e) for e in expr.elements) + "]"
        if isinstance(expr, nodes.UnaryExpression) and expr.operator == "-":
            return "-" + self._default(expr.operand)
        if isinstance(expr, nodes.LiteralExpression):
            return self._literal(expr.value, expr.literal_type)
        raise ValueError(f"default value {type(expr).__name__} cannot be used in a ROS interface")

    @staticmethod
    def _literal(value: Any, literal_type: str) -> str:
        if literal_type == "bool":
            return "true" if value else "false"
        if literal_type == "string":
            text = str(value).replace("\\", "\\\\").replace('"', '\\"')
            return f'"{text}"'
        return repr(value)


def interface_dependencies(ast: Optional[nodes.ASTNode]) -> List[str]:
    """ROS packages an interface package's definitions depend on."""
    found: List[str] = []
    own = ast.package.name if isinstance(ast, nodes.File) and ast.package else None
    has_action = False
    seen: Set[int] = set()

    def add(name: Optional[str]) -> None:
        if name and name != own and name not in found:
            found.append(name)

    def walk(value: Any) -> None:
        if id(value) in seen:
            return
        seen.add(id(value))
        if isinstance(value, nodes.QualifiedType):
            add(value.package)
        elif isinstance(value, nodes.PrimitiveType):
            if value.kind in (nodes.PrimitiveTypeKind.DURATION, nodes.PrimitiveTypeKind.TIME):
                add("builtin_interfaces")
        elif isinstance(value, nodes.ASTNode):
            for item in vars(value).values():
                walk(item)
        elif isinstance(value, (list, tuple)):
            for item in value:
                walk(item)

    if isinstance(ast, nodes.File):
        for decl in ast.declarations:
            if isinstance(decl, nodes.InterfaceDecl):
                has_action = has_action or any(isinstance(i, nodes.ActionInterfaceDecl) for i in decl.declarations)
                walk(decl)
    if has_action:
        add("action_msgs")
    return found
