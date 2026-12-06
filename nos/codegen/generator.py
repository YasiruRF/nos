"""Base code generator interface for NOS.

Defines the contract that all code generators must implement.
"""

import json
import re
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Dict, Any, List, Optional

from ..ast import nodes
from ..semantic import SymbolTable
from . import naming


@dataclass
class GenerationOutput:
    """Output from code generation.

    Attributes:
        files: Dictionary mapping file paths to file contents
        metadata: Build configuration and metadata
        security_errors: Security violations found during generation
        errors: Other errors that make the generated output unusable
        warnings: Problems that do not stop generation
    """
    files: Dict[str, str] = field(default_factory=dict)
    metadata: Dict[str, Any] = field(default_factory=dict)
    security_errors: List[str] = field(default_factory=list)
    errors: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)

    def add_file(self, path: str, content: str):
        """Add a generated file."""
        self.files[path] = content

    def get_file(self, path: str) -> str:
        """Get generated file content."""
        return self.files.get(path, "")


class CodeGenerator(ABC):
    """Abstract base class for code generators.

    Subclasses must implement generate() to produce target code.
    """

    def __init__(self, options: Dict[str, Any] = None):
        self.options = options or {}
        self.output = GenerationOutput()

    @abstractmethod
    def generate(self, ast: nodes.ASTNode, symbol_table: SymbolTable) -> GenerationOutput:
        """Generate code from AST.

        Args:
            ast: Validated AST
            symbol_table: Complete symbol table

        Returns:
            GenerationOutput with all generated files
        """
        pass

    def _indent(self, text: str, level: int = 1) -> str:
        """Indent text by level * 4 spaces."""
        indent = "    " * level
        return "\n".join(indent + line if line.strip() else line
                        for line in text.split("\n"))

    def _camel_to_snake(self, name: str) -> str:
        """Convert CamelCase to snake_case."""
        return naming.camel_to_snake(name)

    def _reserved_keywords(self) -> set:
        """Get reserved keywords for the target language."""
        return set()

    def _escape_identifier(self, name: str) -> str:
        """Escape identifier if it's a reserved keyword."""
        if name in self._reserved_keywords():
            return f"{name}_"
        return name

    # ------------------------------------------------------------------
    # Expressions (shared by every Python-emitting generator)
    # ------------------------------------------------------------------

    _BINARY_OPERATORS = {
        "&&": "and", "||": "or", "==": "==", "!=": "!=",
        "<": "<", ">": ">", "<=": "<=", ">=": ">=",
        "+": "+", "-": "-", "*": "*", "/": "/", "%": "%",
    }

    def _resolve_identifier(self, name: str) -> str:
        """Python code for a bare identifier. Subclasses may map names."""
        return self._escape_identifier(name)

    def _expression_to_python(self, expr: Optional[nodes.Expression]) -> str:
        """Convert a NOS expression to a Python expression."""
        if expr is None:
            return "None"

        if isinstance(expr, nodes.LiteralExpression):
            return self._literal_to_python(expr)

        if isinstance(expr, nodes.IdentifierExpression):
            return self._resolve_identifier(expr.name)

        if isinstance(expr, nodes.QualifiedIdentifierExpression):
            return ".".join(self._escape_identifier(p) for p in expr.parts)

        if isinstance(expr, nodes.BinaryExpression):
            left = self._expression_to_python(expr.left)
            right = self._expression_to_python(expr.right)
            op = self._BINARY_OPERATORS.get(expr.operator, expr.operator)
            return f"({left} {op} {right})"

        if isinstance(expr, nodes.UnaryExpression):
            operand = self._expression_to_python(expr.operand)
            if expr.operator == "!":
                return f"(not {operand})"
            return f"({expr.operator}{operand})"

        if isinstance(expr, nodes.MemberAccessExpression):
            obj = self._expression_to_python(expr.object)
            return f"{obj}.{self._escape_identifier(expr.member)}"

        if isinstance(expr, nodes.IndexExpression):
            return f"{self._expression_to_python(expr.array)}[{self._expression_to_python(expr.index)}]"

        if isinstance(expr, nodes.CallExpression):
            callee = self._expression_to_python(expr.callee)
            args = [self._expression_to_python(arg) for arg in expr.arguments]
            return f"{callee}({', '.join(args)})"

        if isinstance(expr, nodes.InterpolatedExpression):
            return self._expression_to_python(expr.inner)

        if isinstance(expr, nodes.ArrayExpression):
            return "[" + ", ".join(self._expression_to_python(e) for e in expr.elements) + "]"

        if isinstance(expr, nodes.StructInitializerExpression):
            items = ", ".join(f"{json.dumps(k)}: {self._expression_to_python(v)}"
                              for k, v in expr.fields.items())
            return "{" + items + "}"

        raise ValueError(f"Cannot generate Python for expression {type(expr).__name__}")

    def _literal_to_python(self, expr: nodes.LiteralExpression) -> str:
        if expr.literal_type == "string":
            return python_string_literal(decode_string_escapes(str(expr.value)))
        if expr.literal_type == "bool":
            return "True" if expr.value in (True, "true", "True") else "False"
        if expr.literal_type == "duration":
            # ROS 2 parameters and launch values cannot hold Duration objects,
            # so durations are represented as (float) seconds.
            return repr(duration_to_seconds(str(expr.value)))
        if expr.literal_type in ("int", "float"):
            return repr(expr.value)
        if expr.literal_type == "null" or expr.value is None:
            return "None"
        raise ValueError(f"Cannot generate Python for literal {expr.value!r} ({expr.literal_type})")


_DURATION_UNITS = {"ns": 1e-9, "us": 1e-6, "ms": 1e-3, "s": 1.0}
_DURATION_RE = re.compile(r"^([0-9]+(?:\.[0-9]+)?)(ns|us|ms|s)$")


def duration_to_seconds(text: str) -> float:
    """``'250ms'`` -> ``0.25``."""
    match = _DURATION_RE.match(text.strip())
    if not match:
        raise ValueError(f"Invalid duration literal: {text!r}")
    return float(match.group(1)) * _DURATION_UNITS[match.group(2)]


_ESCAPES = {"n": "\n", "t": "\t", "r": "\r", "0": "\0", "\\": "\\", '"': '"', "'": "'"}


def decode_string_escapes(raw: str) -> str:
    """Decode the backslash escapes allowed inside a NOS string literal."""
    out = []
    i = 0
    while i < len(raw):
        ch = raw[i]
        if ch == "\\" and i + 1 < len(raw):
            nxt = raw[i + 1]
            out.append(_ESCAPES.get(nxt, nxt))
            i += 2
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def python_string_literal(value: str) -> str:
    """A double-quoted Python string literal for ``value`` (always valid)."""
    return json.dumps(value, ensure_ascii=False)
