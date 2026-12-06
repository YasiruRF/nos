"""Tests for issue #7: NOS source files use the .node extension only."""

import http.server
import json
import threading
import urllib.request
from pathlib import Path

import pytest

import importlib

cli = importlib.import_module("nos.compiler.main")

REPO_ROOT = Path(__file__).resolve().parents[2]
MINIMAL_SOURCE = "package ext_test\nnode Ping {\n}\n"


@pytest.fixture(autouse=True)
def isolated_home(tmp_path, monkeypatch):
    """Keep the CLI's VS Code auto-install away from the real home directory."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    return home


def _write(tmp_path, name, text=MINIMAL_SOURCE):
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return str(path)


class TestCliExtension:
    def test_node_file_is_accepted(self, tmp_path):
        src = _write(tmp_path, "ping.node")
        assert cli.main([src, "--dry-run"]) == 0

    @pytest.mark.parametrize("name", ["ping.nos", "ping.interface", "ping.txt", "ping"])
    def test_other_extensions_are_rejected(self, tmp_path, capsys, name):
        src = _write(tmp_path, name)
        assert cli.main([src, "--dry-run"]) == 1
        err = capsys.readouterr().err
        assert "Invalid file type" in err
        assert "'.node'" in err

    def test_rejection_happens_before_any_compilation(self, tmp_path, capsys):
        good = _write(tmp_path, "good.node")
        bad = _write(tmp_path, "bad.nos")
        assert cli.main([good, bad, "--dry-run", "-v"]) == 1
        out = capsys.readouterr().out
        assert "good.node" not in out  # nothing was compiled

    def test_help_mentions_only_node(self, capsys):
        with pytest.raises(SystemExit):
            cli.main(["--help"])
        out = capsys.readouterr().out
        assert ".node" in out
        assert ".nos" not in out
        assert ".interface" not in out


class TestVSCodeExtension:
    EXT_DIR = REPO_ROOT / "nos" / "extensions" / "vscode-nos"

    def test_language_associates_only_node(self):
        pkg = json.loads((self.EXT_DIR / "package.json").read_text(encoding="utf-8"))
        langs = pkg["contributes"]["languages"]
        assert [lang["extensions"] for lang in langs] == [[".node"]]

    def test_auto_install_refreshes_stale_copy(self, isolated_home):
        installed = isolated_home / ".vscode" / "extensions" / "vscode-nos"
        installed.mkdir(parents=True)
        (installed / "package.json").write_text(
            json.dumps({"version": "0.0.1", "contributes": {"languages": [
                {"extensions": [".nos", ".node", ".interface"]}]}}),
            encoding="utf-8",
        )
        cli.setup_vscode_extension()
        pkg = json.loads((installed / "package.json").read_text(encoding="utf-8"))
        assert pkg["contributes"]["languages"][0]["extensions"] == [".node"]

    def test_auto_install_fresh(self, isolated_home):
        cli.setup_vscode_extension()
        assert (isolated_home / ".vscode" / "extensions" / "vscode-nos" / "package.json").exists()


class TestCodeblockSave:
    @pytest.fixture
    def server(self, tmp_path, monkeypatch):
        from nos.codeblock.main import CodeBlockHandler

        monkeypatch.chdir(tmp_path)
        srv = http.server.HTTPServer(("127.0.0.1", 0), CodeBlockHandler)
        thread = threading.Thread(target=srv.serve_forever, daemon=True)
        thread.start()
        yield f"http://127.0.0.1:{srv.server_address[1]}"
        srv.shutdown()
        srv.server_close()

    def _save(self, base, filename):
        body = json.dumps({"code": MINIMAL_SOURCE, "filename": filename}).encode()
        req = urllib.request.Request(base + "/api/save", data=body,
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req) as resp:
            return json.loads(resp.read())

    @pytest.mark.parametrize("filename,expected", [
        ("robot.node", "robot.node"),
        ("robot.nos", "robot.node"),
        ("robot", "robot.node"),
        ("../../escape.nos", "escape.node"),
    ])
    def test_save_always_writes_node_file(self, server, tmp_path, filename, expected):
        data = self._save(server, filename)
        assert data["success"] is True
        assert Path(data["path"]) == tmp_path / expected
        assert (tmp_path / expected).read_text(encoding="utf-8") == MINIMAL_SOURCE

    def test_editor_html_uses_node(self):
        from nos.codeblock.main import HTML_CONTENT
        assert ".nos" not in HTML_CONTENT
        assert "Save .node" in HTML_CONTENT


def test_no_nos_extension_left_in_sources():
    """Only the CHANGELOG/README may still mention '.nos' (to document its removal)."""
    allowed = {"CHANGELOG.md", "README.md"}
    offenders = []
    for path in REPO_ROOT.rglob("*"):
        if not path.is_file() or path.suffix not in {".py", ".md", ".json"}:
            continue
        rel = path.relative_to(REPO_ROOT)
        if any(part.startswith(".") or part in {"build", "dist", "venv", "site-packages"}
               or part.endswith(".egg-info") for part in rel.parts[:-1]) \
                or rel.name in allowed or rel == Path("tests/unit/test_file_extension.py"):
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        for lineno, line in enumerate(text.splitlines(), 1):
            # TextMate scope names (e.g. source.nos, keyword.control.nos) are not file extensions.
            if ".nos" in line and "source.nos" not in line and not line.strip().startswith('"name"'):
                import re
                if re.search(r"\.nos\b", line):
                    offenders.append(f"{rel}:{lineno}: {line.strip()}")
    assert offenders == []
