"""CLI entry point for NOS compiler.

Provides command-line interface for compiling NOS files.
"""

import argparse
import sys
import subprocess
import os
from pathlib import Path

from .pipeline import CompilerPipeline, CompilationResult

# The only accepted extension for NOS source files.
SOURCE_EXTENSION = '.node'


def create_parser() -> argparse.ArgumentParser:
    """Create argument parser for the CLI."""
    parser = argparse.ArgumentParser(
        prog='nos',
        description='NOS compiler for ROS2'
    )

    parser.add_argument(
        'files',
        nargs='+',
        help='NOS source files (.node)'
    )

    parser.add_argument(
        '-o', '--output',
        default='./generated',
        help='Output directory for generated files (default: ./generated)'
    )

    parser.add_argument(
        '-t', '--target',
        choices=['python', 'cpp'],
        default='python',
        help='Target language (default: python)'
    )

    parser.add_argument(
        '-v', '--verbose',
        action='store_true',
        help='Enable verbose output'
    )

    parser.add_argument(
        '--dry-run',
        action='store_true',
        help='Parse and analyze but do not generate output'
    )

    parser.add_argument(
        '--no-build',
        action='store_true',
        help='Skip automatic colcon build after generation'
    )

    parser.add_argument(
        '--no-build-cache',
        action='store_true',
        help='Disable build cache (forces colcon build every time)'
    )

    parser.add_argument(
        '--run',
        action='store_true',
        help='Automatically run the generated node after compilation'
    )

    try:
        from importlib.metadata import version as get_version
        pkg_version = get_version("nos")
    except Exception:
        pkg_version = "0.1.1"

    parser.add_argument(
        '--version',
        action='version',
        version=f'%(prog)s {pkg_version}'
    )

    return parser


def format_result(result: CompilationResult, file_path: str) -> str:
    """Format compilation result for display."""
    lines = []

    if result.success:
        lines.append(f"✓ {file_path}")
        if result.files:
            lines.append(f"  Generated {len(result.files)} file(s):")
            for f in result.files:
                lines.append(f"    - {f}")
    else:
        lines.append(f"✗ {file_path}")

    if result.warnings:
        lines.append(f"  Warnings ({len(result.warnings)}):")
        for w in result.warnings:
            lines.append(f"    ! {w}")

    if result.errors:
        lines.append(f"  Errors ({len(result.errors)}):")
        for e in result.errors:
            lines.append(f"    ✗ {e}")

    return "\n".join(lines)


def _extension_version(ext_dir: Path) -> str:
    """Return the version in an extension's package.json ('' if unreadable)."""
    try:
        import json
        return json.loads((ext_dir / "package.json").read_text(encoding="utf-8")).get("version", "")
    except Exception:
        return ""


def setup_vscode_extension():
    """Install or update the VS Code syntax highlighting extension.

    The copy is refreshed whenever the packaged extension's version differs
    from the installed one, so changes such as the file association
    (``.node`` only) reach users who installed an older copy.
    """
    try:
        import shutil
        home = Path.home()
        vscode_ext_dir = home / ".vscode" / "extensions" / "vscode-nos"

        # Locate the packaged extensions folder inside the nos package
        src_ext_dir = Path(__file__).parent.parent / "extensions" / "vscode-nos"

        if not src_ext_dir.exists():
            return
        if vscode_ext_dir.is_symlink():
            # A developer linked their checkout; leave it alone.
            return
        if vscode_ext_dir.exists():
            if _extension_version(vscode_ext_dir) == _extension_version(src_ext_dir):
                return
            shutil.rmtree(vscode_ext_dir)
            action = "updated"
        else:
            vscode_ext_dir.parent.mkdir(parents=True, exist_ok=True)
            action = "auto-installed"
        shutil.copytree(src_ext_dir, vscode_ext_dir)
        print(f"[NOS] VS Code syntax highlighting extension {action} successfully!")
    except Exception:
        # Ignore errors if VS Code is not installed or permissions are strict
        pass


def main(args: list = None) -> int:
    """Main entry point for the CLI.

    Args:
        args: Command line arguments (defaults to sys.argv)

    Returns:
        Exit code (0 for success, 1 for failure)
    """
    setup_vscode_extension()
    parser = create_parser()
    parsed = parser.parse_args(args)

    # Validate input files
    invalid_files = []
    for f in parsed.files:
        path = Path(f)
        if not path.exists():
            invalid_files.append(f"File not found: {f}")
        elif path.suffix != SOURCE_EXTENSION:
            invalid_files.append(
                f"Invalid file type: {f} (NOS source files must use the "
                f"'{SOURCE_EXTENSION}' extension)"
            )

    if invalid_files:
        for error in invalid_files:
            print(f"Error: {error}", file=sys.stderr)
        return 1

    # Configure pipeline
    options = {
        'target': parsed.target,
        'verbose': parsed.verbose,
        'auto_build': not parsed.no_build,
        'build_cache': not parsed.no_build_cache
    }

    pipeline = CompilerPipeline(options)

    # Compile files
    success_count = 0
    failure_count = 0
    last_generated_file = None

    for file_path in parsed.files:
        result = pipeline.compile_file(file_path)

        if parsed.verbose or not result.success:
            print(format_result(result, file_path))
            print()

        if result.success:
            success_count += 1
            if not parsed.dry_run:
                wrote = pipeline.write_outputs(result, parsed.output)
                if wrote:
                    # Find a runnable file for --run (prefer non-launch files)
                    for f in result.files:
                        if f.endswith('.py') and not f.endswith('_launch.py'):
                            package_name = pipeline._extract_package_name(result.ast)
                            last_generated_file = Path(parsed.output) / "ros2_ws" / "src" / package_name / package_name / f
                            break
                else:
                    print(format_result(result, file_path))
                    print()
                    success_count -= 1
                    failure_count += 1
        else:
            failure_count += 1

    # Run if requested and successful
    if parsed.run and success_count > 0 and last_generated_file:
        if parsed.verbose:
            print(f"Running: {last_generated_file}")
        
        # Add project root to PYTHONPATH so nos runtime can be found
        env = os.environ.copy()
        project_root = str(Path(__file__).parent.parent.parent)
        if 'PYTHONPATH' in env:
            env['PYTHONPATH'] = f"{project_root}{os.pathsep}{env['PYTHONPATH']}"
        else:
            env['PYTHONPATH'] = project_root
            
        try:
            # We use the current python interpreter to run the generated node
            subprocess.run([sys.executable, str(last_generated_file)], env=env, check=True)
        except KeyboardInterrupt:
            pass
        except subprocess.CalledProcessError as e:
            print(f"Error running node: {e}", file=sys.stderr)
            return 1

    # Summary
    if parsed.verbose:
        print(f"\nSummary: {success_count} succeeded, {failure_count} failed")

    return 0 if failure_count == 0 else 1


if __name__ == '__main__':
    sys.exit(main())
