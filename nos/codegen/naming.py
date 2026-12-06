"""Shared naming rules for generated ROS 2 artefacts.

Every name that has to match between two generated files (the ROS package
name, a node's module / console-script / executable name, a launch file name)
is derived here, so the node generator, the launch generator and the package
scaffolding in the compiler pipeline cannot drift apart.
"""

import keyword
import re
from typing import Optional

from ..ast import nodes

DEFAULT_PACKAGE_NAME = "nos_generated"


def camel_to_snake(name: str) -> str:
    """Convert CamelCase to snake_case (``URLParser`` -> ``url_parser``)."""
    s1 = re.sub('(.)([A-Z][a-z]+)', r'\1_\2', name)
    return re.sub('([a-z0-9])([A-Z])', r'\1_\2', s1).lower()


def py_identifier(name: str) -> str:
    """Return ``name`` as a usable Python identifier.

    NOS allows identifiers such as ``class`` or ``from`` that are Python
    keywords; those get a trailing underscore (PEP 8 convention).
    """
    if keyword.iskeyword(name) or name in ('True', 'False', 'None'):
        return f"{name}_"
    return name


def ros_package_name(ast: Optional[nodes.ASTNode]) -> str:
    """The ROS 2 package that the compiled file is generated into."""
    candidate = DEFAULT_PACKAGE_NAME

    if isinstance(ast, nodes.File):
        if ast.package and ast.package.name:
            candidate = ast.package.name
        elif ast.declarations:
            first_decl = ast.declarations[0]
            if getattr(first_decl, 'name', None):
                candidate = first_decl.name
    elif ast is not None and getattr(ast, 'name', None):
        candidate = ast.name

    sanitized = re.sub(r'[^a-zA-Z0-9_]', '_', candidate).lower()
    if not sanitized:
        sanitized = DEFAULT_PACKAGE_NAME
    if sanitized[0].isdigit():
        sanitized = f"nos_{sanitized}"
    return sanitized


def node_executable_name(node_type: str) -> str:
    """Module, console_script and launch ``executable`` name of a node type."""
    return f"{camel_to_snake(node_type)}_node"


def node_file_name(node_type: str) -> str:
    """File generated for a node type."""
    return f"{node_executable_name(node_type)}.py"


def launch_file_name(launch_name: str) -> str:
    """File generated for a launch declaration."""
    return f"{camel_to_snake(launch_name)}_launch.py"
