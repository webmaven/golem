"""
= CLI Functional Tests for Golem

This module contains functional tests verifying Golem's Click command-line interface,
including template scaffolding initialization and clean build options.
"""

from pathlib import Path
from click.testing import CliRunner
from golem.cli import main


def test_cli_init_command_creates_scaffold(tmp_path):
    runner = CliRunner()
    with runner.isolated_filesystem(temp_dir=tmp_path):
        result = runner.invoke(main, ["init"])
        assert result.exit_code == 0
        assert "Initializing" in result.output
        assert "golem.toml" in [f.name for f in Path(".").iterdir()]
        assert Path("content/index.adoc").exists()


def test_cli_build_respects_clean_flag(tmp_path):
    runner = CliRunner()
    with runner.isolated_filesystem(temp_dir=tmp_path):
        runner.invoke(main, ["init"])

        # Manually write an old artifact inside the output dist folder
        dist_dir = Path("dist")
        dist_dir.mkdir(exist_ok=True)
        old_file = dist_dir / "old_stale.html"
        old_file.write_text("stale", encoding="utf-8")

        # Build with --clean flag
        build_result = runner.invoke(main, ["build", "--clean"])
        assert build_result.exit_code == 0

        # Stale file must be cleaned, but active index compiled
        assert not old_file.exists()
        assert Path("dist/index.html").exists()


def test_cli_build_clean_rebuilds_all(tmp_path):
    runner = CliRunner()
    with runner.isolated_filesystem(temp_dir=tmp_path):
        runner.invoke(main, ["init"])

        # 1. First build (creates cache.json and dist/index.html)
        res_1 = runner.invoke(main, ["build"])
        assert res_1.exit_code == 0
        assert Path("dist/index.html").exists()

        # 2. Second build with --clean (empties output folder, MUST rebuild index.html)
        res_2 = runner.invoke(main, ["build", "--clean"])
        assert res_2.exit_code == 0
        assert Path("dist/index.html").exists()


def test_cli_build_elapsed_time(tmp_path):
    runner = CliRunner()
    with runner.isolated_filesystem(temp_dir=tmp_path):
        runner.invoke(main, ["init"])
        res = runner.invoke(main, ["build"])
        assert res.exit_code == 0
        import re

        assert re.search(r"Compilation finished\. Built \d+ pages in \d+\.\d+s\.", res.output)


def test_cli_build_quiet_flag(tmp_path, monkeypatch):
    import logging

    # Keep logging noise (and handler-level stream errors) out of CLI runner output.
    monkeypatch.setattr(logging.getLogger(), "level", logging.WARNING)

    def _swallow(self: logging.Logger, record: logging.LogRecord) -> bool:
        return True

    monkeypatch.setattr(logging.Logger, "handle", _swallow)

    runner = CliRunner()
    with runner.isolated_filesystem(temp_dir=tmp_path):
        runner.invoke(main, ["init"])
        res = runner.invoke(main, ["build", "--quiet"])
        assert res.exit_code == 0
        # Output should be completely silent on success
        assert res.output.strip() == ""
        assert Path("dist/index.html").exists()

        # Test short option -q with --clean
        res_short = runner.invoke(main, ["build", "-q", "--clean"])
        assert res_short.exit_code == 0
        assert res_short.output.strip() == ""
        assert Path("dist/index.html").exists()


def test_cli_serve_startup_output(tmp_path, monkeypatch):
    runner = CliRunner()
    with runner.isolated_filesystem(temp_dir=tmp_path):
        runner.invoke(main, ["init"])

        saved_server = []

        class MockServer:
            def __init__(self, **kwargs):
                self.rebuild_func = kwargs.get("rebuild_func")
                saved_server.append(self)

            def run(self):
                pass

        monkeypatch.setattr("golem.server.LiveReloadServer", MockServer)

        res = runner.invoke(main, ["serve"])
        assert res.exit_code == 0
        assert "Building static site before serving..." in res.output
        assert "Compilation finished." in res.output
        assert "Ready! Serving 'dist' at http://127.0.0.1:8000" in res.output
        assert "Press Ctrl+C to stop." in res.output

        # Verify rebuild_func reporting
        assert saved_server and saved_server[0].rebuild_func is not None
        # Call rebuild
        saved_server[0].rebuild_func()


def test_cli_version():
    runner = CliRunner()
    result = runner.invoke(main, ["--version"])
    assert result.exit_code == 0
    # Should contain "Golem static site generator v"
    assert "Golem static site generator v" in result.output


def test_cli_init_with_existing_pyproject_toml(tmp_path):
    runner = CliRunner()
    with runner.isolated_filesystem(temp_dir=tmp_path):
        # 1. Create a mock pre-existing pyproject.toml
        pyproject = Path("pyproject.toml")
        pyproject.write_text(
            """[tool.poetry]
name = "my_package"
version = "0.1.0"
""",
            encoding="utf-8",
        )

        # 2. Run golem init
        result = runner.invoke(main, ["init"])
        assert result.exit_code == 0
        assert "Found pyproject.toml!" in result.output

        # 3. Assert [tool.golem] configuration is appended
        content = pyproject.read_text(encoding="utf-8")
        assert "[tool.golem.site]" in content
        assert "[tool.golem.build]" in content
        assert 'content_dir = "docs"' in content

        # 4. Assert package docs/ folder is scaffolded instead of content/
        assert not Path("content").exists()
        assert Path("docs/index.adoc").exists()
        assert "Welcome to Golem" in Path("docs/index.adoc").read_text(encoding="utf-8")


def test_cli_init_idempotency(tmp_path):
    runner = CliRunner()
    with runner.isolated_filesystem(temp_dir=tmp_path):
        # --- Standard Mode Idempotency ---
        # 1st execution
        res_std1 = runner.invoke(main, ["init"])
        assert res_std1.exit_code == 0
        golem_toml_content_1 = Path("golem.toml").read_text(encoding="utf-8")
        index_content_1 = Path("content/index.adoc").read_text(encoding="utf-8")

        # 2nd execution
        res_std2 = runner.invoke(main, ["init"])
        assert res_std2.exit_code == 0
        golem_toml_content_2 = Path("golem.toml").read_text(encoding="utf-8")
        index_content_2 = Path("content/index.adoc").read_text(encoding="utf-8")

        # Verify nothing changed/duplicated
        assert golem_toml_content_1 == golem_toml_content_2
        assert index_content_1 == index_content_2

    with runner.isolated_filesystem(temp_dir=tmp_path):
        # --- Pyproject Mode Idempotency ---
        pyproject = Path("pyproject.toml")
        pyproject.write_text(
            """[tool.poetry]
name = "package"
""",
            encoding="utf-8",
        )

        # 1st execution
        res_py1 = runner.invoke(main, ["init"])
        assert res_py1.exit_code == 0
        pyproject_content_1 = pyproject.read_text(encoding="utf-8")

        # 2nd execution
        res_py2 = runner.invoke(main, ["init"])
        assert res_py2.exit_code == 0
        pyproject_content_2 = pyproject.read_text(encoding="utf-8")

        # Verify nothing was appended again
        assert pyproject_content_1 == pyproject_content_2
        assert pyproject_content_1.count("[tool.golem.site]") == 1
        assert pyproject_content_1.count("[tool.golem.build]") == 1


def test_cli_init_non_empty_docs_decline(tmp_path):
    runner = CliRunner()
    with runner.isolated_filesystem(temp_dir=tmp_path):
        # 1. Pre-create a non-empty docs directory
        docs_dir = Path("docs")
        docs_dir.mkdir(exist_ok=True)
        other_file = docs_dir / "custom.adoc"
        other_file.write_text("Hello", encoding="utf-8")

        # Create pyproject.toml to trigger docs/ folder targeting
        pyproject = Path("pyproject.toml")
        pyproject.write_text("[tool.poetry]\nname='lib'", encoding="utf-8")

        # 2. Run golem init and decline the scaffolding prompt
        result = runner.invoke(main, ["init"], input="n\n")
        assert result.exit_code == 0

        # Verify the custom file exists, but standard index.adoc was NOT scaffolded
        assert other_file.exists()
        assert not Path("docs/index.adoc").exists()


def test_cli_init_non_empty_docs_accept_never_overwrite(tmp_path):
    runner = CliRunner()
    with runner.isolated_filesystem(temp_dir=tmp_path):
        # 1. Pre-create a non-empty content directory with a custom index.adoc
        content_dir = Path("content")
        content_dir.mkdir(exist_ok=True)
        custom_index = content_dir / "index.adoc"
        custom_index.write_text("My Sacred Content", encoding="utf-8")

        other_file = content_dir / "other.adoc"
        other_file.write_text("Other content", encoding="utf-8")

        # 2. Run golem init and accept the scaffolding prompt
        result = runner.invoke(main, ["init"], input="y\n")
        assert result.exit_code == 0

        # Verify custom files exist and the existing index.adoc was absolutely NOT overwritten!
        assert custom_index.read_text(encoding="utf-8") == "My Sacred Content"
        assert other_file.read_text(encoding="utf-8") == "Other content"


def test_cli_init_standalone_scaffolds_full_site(tmp_path):
    runner = CliRunner()
    with runner.isolated_filesystem(temp_dir=tmp_path):
        result = runner.invoke(main, ["init"])
        assert result.exit_code == 0

        # Verify standalone configuration and content folder
        assert Path("golem.toml").exists()
        assert Path("content/index.adoc").exists()

        # Verify static and templates directories were scaffolded
        assert Path("static/css/custom.css").exists()
        assert Path("templates/page.pt").exists()

        # Verify golem.toml contains static_dir and templates_dir settings
        golem_toml_content = Path("golem.toml").read_text(encoding="utf-8")
        assert 'static_dir = "static"' in golem_toml_content
        assert 'templates_dir = "templates"' in golem_toml_content


def test_cli_init_package_scaffolds_full_site_nested(tmp_path):
    runner = CliRunner()
    with runner.isolated_filesystem(temp_dir=tmp_path):
        # Create mock pyproject.toml to signal package setup
        pyproject = Path("pyproject.toml")
        pyproject.write_text("[tool.poetry]\nname='my-lib'\n", encoding="utf-8")

        result = runner.invoke(main, ["init", "--profile", "site"])
        assert result.exit_code == 0

        # Verify docs/ folder and nested docs/index.adoc exist
        assert Path("docs/index.adoc").exists()

        # Verify static and templates directories were scaffolded INSIDE docs/
        assert Path("docs/static/css/custom.css").exists()
        assert Path("docs/templates/page.pt").exists()

        # Verify pyproject.toml was configured with nested paths
        pyproject_content = pyproject.read_text(encoding="utf-8")
        assert 'static_dir = "docs/static"' in pyproject_content
        assert 'templates_dir = "docs/templates"' in pyproject_content


def test_cli_new_scaffolding_e2e(tmp_path):
    runner = CliRunner()
    with runner.isolated_filesystem(temp_dir=tmp_path):
        runner.invoke(main, ["init"])

        # 1. Scaffolding a new file
        res = runner.invoke(main, ["new", "chapter", "Advanced Compilation"])
        assert res.exit_code == 0
        assert "Created" in res.output

        scaffold_file = Path("content/advanced-compilation.adoc")
        assert scaffold_file.exists()

        content = scaffold_file.read_text(encoding="utf-8")
        assert "= Advanced Compilation" in content
        assert ":golem-type: chapter" in content
        assert "Welcome to your newly scaffolded chapter" in content

        # 2. Prevent accidental overwrites
        res_fail = runner.invoke(main, ["new", "chapter", "Advanced Compilation"])
        assert res_fail.exit_code != 0
        assert "already exists" in res_fail.output


def test_cli_suppresses_tracebacks(tmp_path):
    runner = CliRunner()
    with runner.isolated_filesystem(temp_dir=tmp_path):
        runner.invoke(main, ["init"])

        # Write a syntactically invalid golem.toml
        golem_toml = Path("golem.toml")
        golem_toml.write_text(
            """
[site
title = "Malformed
""",
            encoding="utf-8",
        )

        # Run golem build and verify clean traceback suppression
        res = runner.invoke(main, ["build"])
        assert res.exit_code != 0
        assert "Configuration Error" in res.output
        assert "Traceback (most recent call" not in res.output


def test_cli_init_author_from_git_config(tmp_path, monkeypatch):
    import subprocess

    class DummyCompletedProcess:
        stdout = "Ada Lovelace\n"

    monkeypatch.setattr(subprocess, "run", lambda *args, **kwargs: DummyCompletedProcess())

    runner = CliRunner()
    with runner.isolated_filesystem(temp_dir=tmp_path):
        result = runner.invoke(main, ["init"])
        assert result.exit_code == 0

        golem_toml = Path("golem.toml").read_text(encoding="utf-8")
        assert 'author = "Ada Lovelace"' in golem_toml

        index_adoc = Path("content/index.adoc").read_text(encoding="utf-8")
        assert "Ada Lovelace" in index_adoc


def test_cli_init_author_fallback_when_git_fails(tmp_path, monkeypatch):
    import subprocess

    def mock_run_fail(*args, **kwargs):
        raise OSError("git not found")

    monkeypatch.setattr(subprocess, "run", mock_run_fail)

    runner = CliRunner()
    with runner.isolated_filesystem(temp_dir=tmp_path):
        result = runner.invoke(main, ["init"])
        assert result.exit_code == 0

        golem_toml = Path("golem.toml").read_text(encoding="utf-8")
        assert 'author = "Your Name"' in golem_toml

        index_adoc = Path("content/index.adoc").read_text(encoding="utf-8")
        assert "Your Name" in index_adoc


def test_cli_init_pyproject_author_from_git_config(tmp_path, monkeypatch):
    import subprocess

    class DummyCompletedProcess:
        stdout = "Grace Hopper\n"

    monkeypatch.setattr(subprocess, "run", lambda *args, **kwargs: DummyCompletedProcess())

    runner = CliRunner()
    with runner.isolated_filesystem(temp_dir=tmp_path):
        pyproject = Path("pyproject.toml")
        pyproject.write_text("[tool.poetry]\nname = 'my_lib'\n", encoding="utf-8")

        result = runner.invoke(main, ["init"])
        assert result.exit_code == 0

        content = pyproject.read_text(encoding="utf-8")
        assert 'author = "Grace Hopper"' in content

        index_adoc = Path("docs/index.adoc").read_text(encoding="utf-8")
        assert "Grace Hopper" in index_adoc
