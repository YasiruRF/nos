# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Changed

- NOS source files use the `.node` extension only. The CLI now rejects `.nos`
  and `.interface` files with an "Invalid file type" error, the codeblock
  editor saves `.node` files, and the VS Code extension associates only `.node`.
  (#7)
- Launch files are generated only by `LaunchTranspiler`; `PythonGenerator`
  generates nodes. Expression and naming code is shared, and two generators
  writing the same file is an internal error. (#11)
- Launch `Node` actions use the generated package and the node's console
  script (`<type>_node`); `@ros_package`/`@executable`/`@plugin` name nodes and
  components from other packages; namespaces use `PushRosNamespace`; the
  lifecycle manager is `nav2_lifecycle_manager`. (#10)
- Managed nodes: communications are created on configure and destroyed on
  cleanup/shutdown, publishers are lifecycle publishers, and the user's
  `on_shutdown` runs as `on_user_shutdown`. Plain nodes now call the user's
  `on_shutdown` when they stop. (#12)
- Generated nodes import every name they use explicitly (no `import *`, no
  unused imports) and use a `MultiThreadedExecutor` when a `@reentrant`
  callback group exists. Interface types must be package-qualified. (#17)
- `package.xml` lists the interface and launch packages the code depends on.

### Fixed

- `include` with `args` generated invalid Python; include paths used an empty
  package name; include arguments were not strings. (#8)
- Declared launch arguments were never added to the `LaunchDescription`, and
  their defaults were not strings; `@description` is now supported. (#9)
- The AST builder crashed on `list<T>` types; nested lists and message types
  are rejected as parameter types. (#13)
- Invalid Python for duration literals, Python-keyword identifiers, qualified
  names and string escapes. (#16)
- Binary expressions (`2 * 5`) were truncated to their left operand, and the
  arguments of `@range(...)`, `@qos(...)` and other constraints were dropped.
  `@qos` settings are now applied and validated.
- Security errors from several nodes or callbacks overwrote each other and
  had no location; each is now reported with `file:line`. (#18)
- The lifecycle manager name and `PackageDecl` were mis-parsed.

### Added

- `examples/` with runnable example programs, ROS 2 test doubles in
  `tests/ros_stubs`, and system tests that compile, lint and run the examples.

## [0.1.0] - 2026-04-20

### Phase 1: Core Language Implementation

This release establishes the foundational compiler infrastructure for NOS (Node Orchestration System), a declarative DSL for ROS2 robotics development.

### Added

- **ANTLR4 Grammar** (`nos/grammar/`)
  - Complete lexer and parser for NOS syntax
  - Support for `.nos`, `.node`, and `.interface` file extensions
  - Auto-generated parser files from grammar definitions

- **AST Construction** (`nos/ast/`)
  - Typed AST node hierarchy with 40+ node types
  - Source location tracking for accurate error reporting
  - Visitor pattern implementation for AST traversal
  - ASTBuilder for converting ANTLR4 parse trees to typed AST

- **Semantic Analysis** (`nos/semantic/`)
  - Symbol table with scoped symbol resolution
  - Multi-pass semantic analyzer (symbol building, reference resolution)
  - Type checking for ROS2 message types
  - Constraint validation (range, one_of, etc.)
  - Comprehensive diagnostic reporting with error codes

- **Python Code Generation** (`nos/codegen/`)
  - PythonGenerator: Generates ROS2 Python nodes from AST
  - LaunchTranspiler: Converts NOS launch to ROS2 Python launch
  - Support for lifecycle-managed nodes
  - QoS profile generation
  - Automatic parameter declaration with validation

- **Runtime Library** (`nos/runtime/`)
  - NOSNode: Enhanced base class for ROS2 nodes
  - NOSLifecycleNode: Lifecycle-managed node base class
  - Decorators for declarative parameter/subscription/service definitions
  - QoS utility functions (reliable, best_effort, sensor, parameter profiles)

- **Compilation Pipeline** (`nos/compiler/`)
  - End-to-end compiler pipeline (parse -> analyze -> generate)
  - CLI entry point with argparse interface
  - Support for file and string-based compilation
  - Batch compilation for multiple files
  - Dry-run mode for validation without generation

- **Security Validation** (`nos/security/`)
  - PythonCodeSanitizer with defense-in-depth validation
  - AST allowlist-based validation
  - Dangerous builtin detection (eval, exec, compile, etc.)
  - Import restriction to safe modules only
  - Pattern-based detection of obfuscation attempts
  - Comprehensive audit logging

- **Test Suite** (`tests/`)
  - Unit tests for AST nodes and builder
  - Semantic analysis tests
  - Code generation tests
  - Security validation tests
  - Integration tests for full compilation pipeline

### Known Limitations

- C++ code generator is planned but not yet implemented
- IDE/language server support not yet available
- Visual diagram generation not yet implemented
- Some advanced constraint types not yet enforced at runtime
- No incremental compilation support
- Limited error recovery in parser (fails on first syntax error)

### Security

- Implemented security validation for all embedded Python code
- Blocked dangerous builtins (eval, exec, __import__, etc.)
- Restricted imports to safe module allowlist
- Added detection for code obfuscation attempts
- All callback code is wrapped in try/except for runtime safety

[0.1.0]: https://github.com/your-org/nos/releases/tag/v0.1.0
