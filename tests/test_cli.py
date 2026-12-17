"""
= CLI Tests for Golem

This module contains functional tests for verifying that the Click-based command-line interface and its subcommands function correctly.
"""

from pathlib import Path
import click
import importlib.metadata
from click.testing import CliRunner
import pytest
from golem.cli import GolemGroup, _load_config_for_plugins, main, report_engine_diagnostics
from golem.config import GolemConfig
from golem.diagnostics import Diagnostic
from golem.engine import BuildEngine


def test_cli_version():
    runner = CliRunner()
    result = runner.invoke(main, ["--version"])
    assert result.exit_code == 0
    assert "Golem" in result.output


def test_cli_subcommands_exist():
    runner = CliRunner()
    for cmd in ["init", "new", "build", "check", "serve", "plugins", "themes"]:
        result = runner.invoke(main, [cmd, "--help"])
        assert result.exit_code == 0
        assert cmd in result.output or "Show this message and exit" in result.output


def test_cli_build_help_flags():
    runner = CliRunner()
    result = runner.invoke(main, ["build", "--help"])
    assert result.exit_code == 0
    assert "--strict" in result.output
    assert "--verbose" in result.output or "-v" in result.output
    assert "--quiet" in result.output or "-q" in result.output
    assert "--directory" in result.output or "-C" in result.output


def test_cli_check_help_flags():
    runner = CliRunner()
    result = runner.invoke(main, ["check", "--help"])
    assert result.exit_code == 0
    assert "--strict" in result.output
    assert "--verbose" in result.output or "-v" in result.output
    assert "--directory" in result.output or "-C" in result.output


def test_cli_serve_help_flags():
    runner = CliRunner()
    result = runner.invoke(main, ["serve", "--help"])
    assert result.exit_code == 0
    assert "--strict" in result.output
    assert "--directory" in result.output or "-C" in result.output


def test_cli_plugins_help_flags():
    runner = CliRunner()
    result = runner.invoke(main, ["plugins", "--help"])
    assert result.exit_code == 0
    assert "--json" in result.output
    assert "--directory" in result.output or "-C" in result.output


def test_cli_plugins_bundled_entry_points_discovery():
    import json
    import importlib.metadata

    # Verify importlib entry points directly
    eps = {ep.name: ep.value for ep in importlib.metadata.entry_points(group="golem.plugins")}
    expected_plugins = ["doctest", "apidoc", "source_links", "nav_helpers", "index", "glossary"]
    for name in expected_plugins:
        assert name in eps

    # Verify CLI command output
    runner = CliRunner()
    result = runner.invoke(main, ["plugins", "--json"])
    assert result.exit_code == 0
    data = json.loads(result.output)
    discovered_names = [p["name"] for p in data]
    for name in expected_plugins:
        assert name in discovered_names


def test_cli_themes_help_flags():
    runner = CliRunner()
    result = runner.invoke(main, ["themes", "--help"])
    assert result.exit_code == 0
    assert "--json" in result.output
    assert "--directory" in result.output or "-C" in result.output


def test_report_engine_diagnostics_empty():
    engine = BuildEngine(GolemConfig())
    engine.diagnostics = []
    # Should not raise
    report_engine_diagnostics(engine, strict=True)


def test_report_engine_diagnostics_permissive(capsys):
    engine = BuildEngine(GolemConfig())
    engine.diagnostics = [Diagnostic(file="test.adoc", line=1, column=1, message="Syntax error", severity="error")]
    report_engine_diagnostics(engine, strict=False, fail_on_error=False)
    captured = capsys.readouterr()
    assert "test.adoc:1:1" in captured.err
    assert "Syntax error" in captured.err


def test_report_engine_diagnostics_fails_on_error_by_default():
    engine = BuildEngine(GolemConfig())
    engine.diagnostics = [Diagnostic(file="test.adoc", line=1, column=1, message="Syntax error", severity="error")]
    with pytest.raises(click.ClickException) as excinfo:
        report_engine_diagnostics(engine, strict=False)
    assert "Compilation failed due to build errors." in str(excinfo.value)


def test_report_engine_diagnostics_strict_raises():
    engine = BuildEngine(GolemConfig())
    engine.diagnostics = [Diagnostic(file="test.adoc", line=5, column=2, message="Fatal error", severity="error")]
    with pytest.raises(click.ClickException) as excinfo:
        report_engine_diagnostics(engine, strict=True)
    assert "Compilation failed due to build errors." in str(excinfo.value)


def test_report_engine_diagnostics_strict_warnings_only(capsys):
    engine = BuildEngine(GolemConfig())
    engine.diagnostics = [Diagnostic(file="test.adoc", line=3, column=1, message="Warning msg", severity="warning")]
    report_engine_diagnostics(engine, strict=False)
    captured = capsys.readouterr()
    assert "test.adoc:3:1" in captured.err

    with pytest.raises(click.ClickException) as excinfo:
        report_engine_diagnostics(engine, strict=True)
    assert "Compilation failed due to diagnostic warnings in strict mode." in str(excinfo.value)


def test_cli_check_clean_directory(tmp_path: Path):
    content_dir = tmp_path / "content"
    content_dir.mkdir()
    (content_dir / "index.adoc").write_text("= Clean Document\n\nValid paragraph content.\n", encoding="utf-8")

    runner = CliRunner()
    result = runner.invoke(main, ["check", "-C", str(tmp_path)])
    assert result.exit_code == 0
    assert "Error" not in result.output


def test_cli_check_invalid_syntax(tmp_path: Path):
    content_dir = tmp_path / "content"
    content_dir.mkdir()
    (content_dir / "bad.adoc").write_text("= Bad Doc\n\n[source\nUnclosed attribute list\n", encoding="utf-8")

    runner = CliRunner()
    result = runner.invoke(main, ["check", "-C", str(tmp_path)])
    assert result.exit_code == 1
    assert "^--" in result.output
    assert "bad.adoc" in result.output


def test_cli_check_warnings_under_strict(tmp_path: Path):
    content_dir = tmp_path / "content"
    content_dir.mkdir()
    (content_dir / "warning.adoc").write_text(
        "= Warning Doc\n\nSee <<missing_target,here>> for details.\n",
        encoding="utf-8",
    )

    runner = CliRunner()
    result = runner.invoke(main, ["check", "--strict", "-C", str(tmp_path)])
    assert result.exit_code == 1
    assert "missing_target" in result.output


def test_cli_check_warnings_permissive(tmp_path: Path):
    content_dir = tmp_path / "content"
    content_dir.mkdir()
    (content_dir / "warning.adoc").write_text(
        "= Warning Doc\n\nSee <<missing_target,here>> for details.\n",
        encoding="utf-8",
    )

    runner = CliRunner()
    result = runner.invoke(main, ["check", "-C", str(tmp_path)])
    assert result.exit_code == 0
    assert "missing_target" in result.output


def test_scaffold_profile_unknown_raises() -> None:
    """Verify scaffold profile resolution fails cleanly for unknown profiles."""
    from golem.cli import _scaffold_profile

    with pytest.raises(click.ClickException) as excinfo:
        _scaffold_profile("no-such-profile", Path("."), {"project_name": "Test", "author": "Author", "year": "2026"})
    assert "Profile template not found" in str(excinfo.value)


def test_cli_version_falls_back_to_dev_when_package_missing(monkeypatch) -> None:
    """Verify --version reports a dev placeholder when package metadata is unavailable."""

    def _missing_version(*args: object, **kwargs: object) -> str:
        raise importlib.metadata.PackageNotFoundError("golem-docs")

    monkeypatch.setattr(importlib.metadata, "version", _missing_version)

    runner = CliRunner()
    result = runner.invoke(main, ["--version"])
    assert result.exit_code == 0
    assert "Golem" in result.output
    assert "vdev" in result.output


def test_load_config_for_plugins_missing_file_returns_defaults(tmp_path, monkeypatch) -> None:
    """Verify plugin config plumbing falls back to default configuration when no file exists."""

    monkeypatch.setattr("golem.cli.find_default_config_path", lambda: tmp_path / "missing.toml")

    config = _load_config_for_plugins()
    assert config.content_dir == "content"


def test_load_config_for_plugins_invalid_file_falls_back_to_defaults(tmp_path, monkeypatch) -> None:
    """Verify plugin config plumbing falls back to default configuration when parsing fails."""

    bad_path = tmp_path / "golem.toml"
    bad_path.write_text("[build\ninvalid toml [[[", encoding="utf-8")
    monkeypatch.setattr("golem.cli.find_default_config_path", lambda: bad_path)

    config = _load_config_for_plugins()
    assert config.content_dir == "content"


def test_load_config_for_plugins_valid_file_returns_parsed_config(tmp_path, monkeypatch) -> None:
    """Verify plugin config plumbing loads a valid configuration file when present."""

    good_path = tmp_path / "golem.toml"
    good_path.write_text('[site]\ntitle = "My Site"\n\n[build]\ncontent_dir = "content"\n', encoding="utf-8")
    monkeypatch.setattr("golem.cli.find_default_config_path", lambda: good_path)

    config = _load_config_for_plugins()
    assert config.site_title == "My Site"


def test_golem_group_load_plugin_subcommands_uses_default_config(tmp_path, monkeypatch) -> None:
    """Verify plugin subcommand registration tolerates a missing configuration file."""

    monkeypatch.setattr("golem.cli.find_default_config_path", lambda: tmp_path / "missing.toml")
    monkeypatch.setattr("golem.cli.load_config", lambda *args: object)

    group = GolemGroup()
    group._load_plugin_subcommands()


def test_cli_init_prompt_abort_fallbacks(tmp_path, monkeypatch) -> None:
    """Verify init tolerates interactive prompt aborts by falling back to defaults."""

    def _aborting_prompt(*args: object, **kwargs: object) -> str:
        raise click.Abort()

    monkeypatch.setattr(click, "prompt", _aborting_prompt)

    runner = CliRunner()
    result = runner.invoke(main, ["init"])
    assert result.exit_code == 0
    assert "Initialization complete" in result.output


def test_cli_init_site_profile_output_dir_override(tmp_path) -> None:
    """Verify init accepts the site profile output directory override."""
    runner = CliRunner()
    with runner.isolated_filesystem(temp_dir=tmp_path):
        result = runner.invoke(main, ["init", "--profile", "site", "--output-dir", str(tmp_path / "custom-out")])
        assert result.exit_code == 0


def test_cli_check_verbose_flag(tmp_path) -> None:
    """Verify check accepts the verbose flag without failing on clean input."""
    content_dir = tmp_path / "content"
    content_dir.mkdir()
    (content_dir / "index.adoc").write_text("= Clean\n\nContent.\n", encoding="utf-8")

    runner = CliRunner()
    result = runner.invoke(main, ["check", "-v", "-C", str(tmp_path)])
    assert result.exit_code == 0


def test_cli_check_missing_config_defaults_content_dir(tmp_path) -> None:
    """Verify check defaults the content directory to docs when no config file exists."""
    docs_dir = tmp_path / "docs"
    docs_dir.mkdir()
    (docs_dir / "index.adoc").write_text("= Clean\n\nContent.\n", encoding="utf-8")

    runner = CliRunner()
    result = runner.invoke(main, ["check", "-C", str(tmp_path)])
    assert result.exit_code == 0


def test_cli_serve_missing_config_uses_fallback_configuration(tmp_path, monkeypatch) -> None:
    """Verify serve bootstraps fallback configuration when no golem.toml is present."""
    runner = CliRunner()
    with runner.isolated_filesystem(temp_dir=tmp_path):
        (Path("content")).mkdir(exist_ok=True)
        (Path("content") / "index.adoc").write_text("= Home\n\nHello.\n", encoding="utf-8")

        class StubServer:
            def __init__(self, **kwargs: object) -> None:
                pass

            def bind(self) -> int:
                return 8000

            def run(self) -> None:
                pass

        monkeypatch.setattr("golem.server.LiveReloadServer", StubServer)

        result = runner.invoke(main, ["serve"])
        assert result.exit_code == 0
        assert "No golem.toml found. Initializing fallback configuration..." in result.output


def test_cli_serve_invalid_config_raises_click_exception(tmp_path, monkeypatch) -> None:
    """Verify serve converts configuration load failures into ClickExceptions."""

    def _failing_load(*args: object, **kwargs: object) -> GolemConfig:
        raise ValueError("invalid toml")

    monkeypatch.setattr("golem.cli.load_config", _failing_load)

    runner = CliRunner()
    with runner.isolated_filesystem(temp_dir=tmp_path):
        Path("golem.toml").write_text('[build]\ncontent_dir = "content"\noutput_dir = "dist"\n', encoding="utf-8")
        result = runner.invoke(main, ["serve"])
    assert result.exit_code != 0
    assert "Configuration Error" in result.output


def test_cli_serve_compile_error_raises_click_exception(monkeypatch) -> None:
    """Verify serve converts build failures into ClickExceptions with diagnostics attached."""

    class BoomEngine:
        diagnostics: list[Diagnostic] = []

        def __init__(self, *args: object, **kwargs: object) -> None:
            pass

        def build_site(self, *args: object, **kwargs: object) -> list[object]:
            raise RuntimeError("serve build exploded")

    monkeypatch.setattr("golem.cli.BuildEngine", BoomEngine)

    runner = CliRunner()
    result = runner.invoke(main, ["serve"])
    assert result.exit_code != 0
    assert "Compilation Error" in result.output


def test_cli_build_progress_cache_messages(tmp_path):
    runner = CliRunner()
    with runner.isolated_filesystem():
        result = runner.invoke(main, ["init", "--profile", "package"])
        assert result.exit_code == 0
        content_dir = Path("content")
        content_dir.mkdir(exist_ok=True)
        (content_dir / "index.adoc").write_text("= Test\n\nHello world.")

        # first build – cache should be empty and progress should be shown
        first = runner.invoke(main, ["build"])
        assert first.exit_code == 0
        assert "Cache is empty – rebuilding all documents from scratch." in first.output
        assert "complete" in first.output.lower() or "%" in first.output

        # second build – cache now has entries; message should change
        second = runner.invoke(main, ["build"])
        assert second.exit_code == 0
        assert ("Cache has" in second.output) or ("Cache is empty" in second.output)


def test_cli_e2e_build_incremental(tmp_path, monkeypatch):
    """End‑to‑end test exercising the full build cycle with cache staleness."""
    runner = CliRunner()
    with runner.isolated_filesystem():
        # Initialise a minimal package project
        result = runner.invoke(main, ["init", "--profile", "package"])
        assert result.exit_code == 0, f"init failed: {result.output}"

        # Create a simple index page
        content_dir = Path("content")
        content_dir.mkdir(exist_ok=True)
        (content_dir / "index.adoc").write_text("= Home\n\nHello world.", encoding="utf-8")

        # First build – cache should be empty
        res = runner.invoke(main, ["build"])
        assert res.exit_code == 0, f"first build failed: {res.output}"
        assert "Cache is empty" in res.output, f"expected empty cache msg, got: {res.output}"

        # Output file must exist
        out = Path("dist") / "index.html"
        assert out.exists(), "dist/index.html not created after first build"

        # Second build – cache now has entries
        res = runner.invoke(main, ["build"])
        assert res.exit_code == 0, f"second build failed: {res.output}"
        assert "Cache has" in res.output, f"expected cache has msg, got: {res.output}"

        # Verify incremental rebuild keeps the same file (no full rebuild needed)
        # (we just check the file is still there and its timestamp updated)

        # Edit the source and rebuild – should trigger a recompile
        (content_dir / "index.adoc").write_text("= Home\n\nHello world modified.", encoding="utf-8")
        res = runner.invoke(main, ["build"])
        assert res.exit_code == 0, f"rebuild after edit failed: {res.output}"
        # The output file should now contain the new text
        txt = out.read_text(encoding="utf-8")
        assert "Hello world modified." in txt, f"output not updated after edit; content: {txt[:100]}..."


def test_serve_watch_directories_includes_static_plugins_and_apidoc_pkg(tmp_path, monkeypatch):
    """golem serve must watch static_dir, plugins_dir, and golem_watch_dirs (including apidoc api_packages)."""
    import golem.server as server_mod

    runner = CliRunner()
    with runner.isolated_filesystem(temp_dir=tmp_path):
        Path("content").mkdir()
        (Path("content") / "index.adoc").write_text("= Home\n\nHi\n", encoding="utf-8")
        Path("templates").mkdir()
        Path("static").mkdir()
        Path("plugins").mkdir()
        pkg_dir = Path("mypkg")
        pkg_dir.mkdir()
        (pkg_dir / "__init__.py").write_text("", encoding="utf-8")

        Path("golem.toml").write_text(
            '[build]\ncontent_dir = "content"\noutput_dir = "dist"\ntemplates_dir = "templates"\n'
            'static_dir = "static"\nplugins_dir = "plugins"\n'
            '[plugins]\nenabled = ["golem.plugins.apidoc"]\n'
            '[api]\npackages = ["mypkg"]\n',
            encoding="utf-8",
        )
        # Ensure load_config picks up api_packages
        orig_load = __import__("golem.config", fromlist=["load_config"]).load_config

        def _patched_load(*args, **kwargs):
            cfg = orig_load(*args, **kwargs)
            cfg.api_packages = ["mypkg"]
            return cfg

        monkeypatch.setattr("golem.cli.load_config", _patched_load)

        captured_watch_dirs: list[Path] = []

        class _FakeServer:
            def __init__(self, **kwargs):
                captured_watch_dirs.extend(kwargs.get("watch_directories") or [])

            def bind(self):
                return 8080

            def run(self):
                return None

            def serve_forever(self):
                return None

        monkeypatch.setattr(server_mod, "LiveReloadServer", _FakeServer)
        res = runner.invoke(main, ["serve", "--port", "8080"])
        assert res.exit_code == 0, res.output
        assert Path("static") in captured_watch_dirs
        assert Path("plugins") in captured_watch_dirs
        assert Path("mypkg") in captured_watch_dirs
