"""
= Diagnostics & CLI Enhancement Tests for Golem

This module contains unit and integration tests for:
- Formatted compiler diagnostics (source coordinates and context snippets)
- CLI --strict flag and permissive fallback behavior
- CLI -v / --verbose flag
- CLI -C / --directory flag on init, build, and serve
- Server errors_func integration
"""

from pathlib import Path
from click.testing import CliRunner
from golem.cli import main
from golem.diagnostics import Diagnostic, format_diagnostic
import asciidoctrine


def test_format_diagnostic_with_coordinates_and_context(tmp_path):
    docs_dir = tmp_path / "docs"
    docs_dir.mkdir()
    doc_file = docs_dir / "02-architecture.adoc"

    # Create 14-line file
    lines = [
        "= System Documentation",
        "Author Name",
        "",
        "Intro paragraph here.",
        "",
        "Line 6 content",
        "Line 7 content",
        "Line 8 content",
        "Line 9 content",
        "Line 10 content",
        "Line 11 content",
        "= Architecture",
        "",
        "[source,python",
    ]
    doc_file.write_text("\n".join(lines), encoding="utf-8")

    err = Diagnostic(
        file=str(doc_file),
        line=14,
        column=5,
        message="Unclosed attribute list",
    )

    formatted = format_diagnostic(err)
    assert f"Error in {doc_file}:14:5" in formatted
    assert "12 | = Architecture" in formatted
    assert "13 |" in formatted
    assert "14 | [source,python" in formatted
    assert "^-- Unclosed attribute list" in formatted


def test_format_diagnostic_first_line_of_file(tmp_path):
    doc_file = tmp_path / "index.adoc"
    doc_file.write_text("= Broken Header", encoding="utf-8")

    err = Diagnostic(
        file=str(doc_file),
        line=1,
        column=3,
        message="Invalid header syntax",
    )

    formatted = format_diagnostic(err)
    assert f"Error in {doc_file}:1:3" in formatted
    assert "1 | = Broken Header" in formatted
    assert "  |   ^-- Invalid header syntax" in formatted


def test_format_diagnostic_missing_file_fallback():
    err = Diagnostic(
        file="missing/file.adoc",
        line=5,
        column=2,
        message="File not found",
    )
    formatted = format_diagnostic(err)
    assert "Error in missing/file.adoc:5:2" in formatted
    assert "File not found" in formatted


def test_format_diagnostic_from_exception():
    class SyntaxException(Exception):
        def __init__(self, msg, line, column):
            super().__init__(msg)
            self.line = line
            self.column = column

    exc = SyntaxException("Unexpected token", line=10, column=4)
    err = Diagnostic(
        file="test.adoc",
        exception=exc,
        message=str(exc),
    )
    formatted = format_diagnostic(err)
    assert "Error in test.adoc:10:4" in formatted
    assert "Unexpected token" in formatted


def test_cli_build_permissive_mode_emits_diagnostics_and_continues(tmp_path, monkeypatch):
    runner = CliRunner()
    with runner.isolated_filesystem(temp_dir=tmp_path):
        runner.invoke(main, ["init"])

        # Valid page
        content_dir = Path("content")
        (content_dir / "valid.adoc").write_text("= Valid Page\n\nAll good here.", encoding="utf-8")

        # Broken page
        (content_dir / "broken.adoc").write_text("= Broken Page\n\n[broken_syntax", encoding="utf-8")

        orig_parse = asciidoctrine.parse_ast

        def mock_parse(text, base_dir=None, **kwargs):
            if "[broken_syntax" in text:
                err = ValueError("Unclosed block macro delimiter")
                err.line = 3  # type: ignore[attr-defined]
                err.column = 1  # type: ignore[attr-defined]
                raise err
            return orig_parse(text, base_dir=base_dir, **kwargs)

        monkeypatch.setattr(asciidoctrine, "parse_ast", mock_parse)

        res = runner.invoke(main, ["build"])
        assert res.exit_code != 0
        # Valid pages are still built (collect-all)
        assert Path("dist/valid.html").exists()
        assert Path("dist/index.html").exists()
        # Diagnostics are emitted in the CLI output and fail the build
        assert "Error in " in res.output
        assert "broken.adoc" in res.output
        assert "Unclosed block macro delimiter" in res.output
        assert "Compilation failed due to build errors." in res.output


def test_cli_build_strict_flag_fails_on_error(tmp_path, monkeypatch):
    runner = CliRunner()
    with runner.isolated_filesystem(temp_dir=tmp_path):
        runner.invoke(main, ["init"])

        content_dir = Path("content")
        (content_dir / "broken.adoc").write_text("= Broken Page\n\n[broken_syntax", encoding="utf-8")

        orig_parse = asciidoctrine.parse_ast

        def mock_parse(text, base_dir=None, **kwargs):
            if "[broken_syntax" in text:
                err = ValueError("Unclosed block macro delimiter")
                err.line = 3  # type: ignore[attr-defined]
                err.column = 1  # type: ignore[attr-defined]
                raise err
            return orig_parse(text, base_dir=base_dir, **kwargs)

        monkeypatch.setattr(asciidoctrine, "parse_ast", mock_parse)

        res = runner.invoke(main, ["build", "--strict"])
        assert res.exit_code != 0
        assert "Compilation failed due to build errors." in res.output
        assert "broken.adoc" in res.output


def test_cli_build_strict_config_fails_on_error(tmp_path, monkeypatch):
    runner = CliRunner()
    with runner.isolated_filesystem(temp_dir=tmp_path):
        runner.invoke(main, ["init"])

        # Configure strict mode in golem.toml
        golem_toml = Path("golem.toml")
        golem_toml.write_text(
            """
[site]
title = "Strict Site"

[build]
content_dir = "content"
output_dir = "dist"
strict = true
""",
            encoding="utf-8",
        )

        content_dir = Path("content")
        (content_dir / "broken.adoc").write_text("= Broken Page\n\n[broken_syntax", encoding="utf-8")

        orig_parse = asciidoctrine.parse_ast

        def mock_parse(text, base_dir=None, **kwargs):
            if "[broken_syntax" in text:
                raise ValueError("Fatal syntax error")
            return orig_parse(text, base_dir=base_dir, **kwargs)

        monkeypatch.setattr(asciidoctrine, "parse_ast", mock_parse)

        res = runner.invoke(main, ["build"])
        assert res.exit_code != 0
        assert "Compilation failed due to build errors." in res.output


def test_cli_build_verbose_flag(tmp_path):
    runner = CliRunner()
    with runner.isolated_filesystem(temp_dir=tmp_path):
        runner.invoke(main, ["init"])

        res_short = runner.invoke(main, ["build", "-v"])
        assert res_short.exit_code == 0
        assert "Building static site..." in res_short.output

        res_long = runner.invoke(main, ["build", "--verbose"])
        assert res_long.exit_code == 0
        assert "Building static site..." in res_long.output


def test_cli_directory_flag_build(tmp_path):
    runner = CliRunner()
    with runner.isolated_filesystem(temp_dir=tmp_path):
        proj_dir = Path("my_project")
        proj_dir.mkdir()

        # Init inside subfolder
        res_init = runner.invoke(main, ["init", "-C", "my_project"])
        assert res_init.exit_code == 0
        assert (proj_dir / "golem.toml").exists()
        assert (proj_dir / "content" / "index.adoc").exists()

        # Build from outside using -C
        res_build = runner.invoke(main, ["build", "-C", "my_project"])
        assert res_build.exit_code == 0
        assert (proj_dir / "dist" / "index.html").exists()

        # Build using --directory
        res_build_dir = runner.invoke(main, ["build", "--directory", "my_project", "--clean"])
        assert res_build_dir.exit_code == 0
        assert (proj_dir / "dist" / "index.html").exists()


def test_cli_directory_flag_init(tmp_path):
    runner = CliRunner()
    with runner.isolated_filesystem(temp_dir=tmp_path):
        res = runner.invoke(main, ["init", "-C", "nested/site"])
        assert res.exit_code == 0
        assert Path("nested/site/golem.toml").exists()
        assert Path("nested/site/content/index.adoc").exists()


def test_cli_serve_passes_errors_func_and_directory(tmp_path, monkeypatch):
    runner = CliRunner()
    with runner.isolated_filesystem(temp_dir=tmp_path):
        runner.invoke(main, ["init"])

        passed_kwargs = {}

        class MockLiveReloadServer:
            def __init__(self, **kwargs):
                passed_kwargs.update(kwargs)

            def run(self):
                pass

        monkeypatch.setattr("golem.server.LiveReloadServer", MockLiveReloadServer)

        res = runner.invoke(main, ["serve"])
        assert res.exit_code == 0
        assert "errors_func" in passed_kwargs
        assert callable(passed_kwargs["errors_func"])


def test_cli_serve_strict_fails_on_compilation_error(tmp_path, monkeypatch):
    runner = CliRunner()
    with runner.isolated_filesystem(temp_dir=tmp_path):
        runner.invoke(main, ["init"])
        content_dir = Path("content")
        (content_dir / "broken.adoc").write_text("= Broken\n\n[broken", encoding="utf-8")

        orig_parse = asciidoctrine.parse_ast

        def mock_parse(text, base_dir=None, **kwargs):
            if "[broken" in text:
                raise ValueError("Fatal parse error")
            return orig_parse(text, base_dir=base_dir, **kwargs)

        monkeypatch.setattr(asciidoctrine, "parse_ast", mock_parse)

        captured_kwargs: dict = {}

        class MockLiveReloadServer:
            def __init__(self, **kwargs):
                captured_kwargs.update(kwargs)

            def run(self):
                pass

        monkeypatch.setattr("golem.server.LiveReloadServer", MockLiveReloadServer)

        res = runner.invoke(main, ["serve", "--strict"])
        assert res.exit_code == 0
        assert "Fatal parse error" in res.output
        assert any("Fatal parse error" in d.message for d in captured_kwargs["errors_func"]())


def test_cli_serve_permissive_emits_diagnostics_and_runs(tmp_path, monkeypatch):
    runner = CliRunner()
    with runner.isolated_filesystem(temp_dir=tmp_path):
        runner.invoke(main, ["init"])
        content_dir = Path("content")
        (content_dir / "broken.adoc").write_text("= Broken\n\n[broken", encoding="utf-8")

        orig_parse = asciidoctrine.parse_ast

        def mock_parse(text, base_dir=None, **kwargs):
            if "[broken" in text:
                raise ValueError("Syntax warning intercepted")
            return orig_parse(text, base_dir=base_dir, **kwargs)

        monkeypatch.setattr(asciidoctrine, "parse_ast", mock_parse)

        class MockLiveReloadServer:
            def __init__(self, **kwargs):
                pass

            def run(self):
                pass

        monkeypatch.setattr("golem.server.LiveReloadServer", MockLiveReloadServer)

        res = runner.invoke(main, ["serve"])
        assert res.exit_code == 0
        assert "Error in " in res.output
        assert "Syntax warning intercepted" in res.output


def test_format_diagnostic_regex_extraction_from_message():
    err = Diagnostic(
        file="manual.adoc",
        message="Syntax issue at line 25, column 12: invalid macro",
    )
    formatted = format_diagnostic(err)
    assert "Error in manual.adoc:25:12" in formatted
    assert "invalid macro" in formatted


def test_format_diagnostic_three_digit_line_numbers(tmp_path):
    doc_file = tmp_path / "long_doc.adoc"
    lines = [f"Line {i}" for i in range(1, 105)]
    lines[99] = "= Section 100"
    lines[100] = ""
    lines[101] = "Invalid [token"
    doc_file.write_text("\n".join(lines), encoding="utf-8")

    err = Diagnostic(
        file=str(doc_file),
        line=102,
        column=9,
        message="Unclosed token bracket",
    )
    formatted = format_diagnostic(err)
    assert f"Error in {doc_file}:102:9" in formatted
    assert "100 | = Section 100" in formatted
    assert "101 |" in formatted
    assert "102 | Invalid [token" in formatted
    assert "^-- Unclosed token bracket" in formatted


def test_build_engine_diagnostic_formatting(tmp_path: Path):
    from golem.engine import BuildEngine
    from golem.config import GolemConfig

    docs_dir = tmp_path / "docs"
    docs_dir.mkdir()
    (docs_dir / "bad.adoc").write_text("= Bad Doc\n\n[source\nUnclosed attribute list", encoding="utf-8")

    config = GolemConfig(content_dir=str(docs_dir), output_dir=str(tmp_path / "dist"))
    engine = BuildEngine(config)
    diagnostics = engine.check()
    assert len(diagnostics) > 0
    assert any("bad.adoc" in str(d) for d in diagnostics)


def test_build_engine_diagnostic_resolver_warnings(tmp_path: Path):
    from golem.engine import BuildEngine
    from golem.config import GolemConfig

    docs_dir = tmp_path / "docs"
    docs_dir.mkdir()
    (docs_dir / "xref.adoc").write_text(
        "= Warning Doc\n\nSee <<missing_target,here>> for details.\n",
        encoding="utf-8",
    )

    config = GolemConfig(content_dir=str(docs_dir), output_dir=str(tmp_path / "dist"))
    engine = BuildEngine(config)
    diagnostics = engine.check()
    assert len(diagnostics) == 1
    diag = diagnostics[0]
    assert diag.severity == "warning"
    assert "missing_target" in diag.message
    assert "xref.adoc" in str(diag)
    assert diag.line == 3
    assert diag.column is not None


def test_diagnostic_object_dict_and_attr_compatibility():
    from golem.diagnostics import Diagnostic

    d = Diagnostic(
        file="doc.adoc",
        line=10,
        column=5,
        message="Test error",
        severity="error",
        error_type="SyntaxError",
    )
    # Test attribute access
    assert d.file == "doc.adoc"
    assert d.line == 10
    assert d.column == 5
    assert d.message == "Test error"
    assert d.severity == "error"
    assert d.error_type == "SyntaxError"

    # Test str formatting and repr
    assert "Error in doc.adoc:10:5" in str(d)
    assert repr(d) == "Diagnostic(file='doc.adoc', line=10, column=5, severity='error', message='Test error')"


def test_diagnostic_positional_dict_preserves_severity():
    from golem.diagnostics import Diagnostic

    d = Diagnostic(severity="warning", message="test")
    assert d.severity == "warning"
    assert d.message == "test"


def test_format_diagnostic_from_exception_with_fields() -> None:
    """Verify formatting consumes structured coordinates from raw exception attributes."""

    class BoomError(Exception):
        def __init__(self) -> None:
            super().__init__("boom")
            self.message = "Unclosed attribute list"
            self.filepath = "docs/bad.adoc"
            self.lineno = 14
            self.offset = 5
            self.severity = "error"

    formatted = format_diagnostic(BoomError())
    assert "Error in docs/bad.adoc:14:5" in formatted
    assert "Unclosed attribute list" in formatted


def test_format_diagnostic_context_fallback_without_file_or_lines() -> None:
    """Verify diagnostic formatting falls back to context snippets when no file or line exists."""
    err = Diagnostic(message="Something broke", context="Context detail here")
    formatted = format_diagnostic(err)
    assert formatted.startswith("Error in unknown: Something broke")
    assert "Context detail here" in formatted
    assert "^-- Something broke" in formatted


def test_format_diagnostic_line_only_regex_fallback() -> None:
    """Verify line coordinates are recovered from message text when omitted."""
    err = Diagnostic(file="x.adoc", message="Syntax error at line 25: bad token")
    formatted = format_diagnostic(err)
    assert "Error in x.adoc:25" in formatted
    assert "bad token" in formatted


def test_format_diagnostic_absolute_path_outside_cwd(tmp_path) -> None:
    """Verify absolute diagnostic paths outside the working directory render verbatim."""
    err = Diagnostic(file=str(tmp_path / "outside" / "x.adoc"), line=3, column=2, message="Missing file")
    formatted = format_diagnostic(err)
    assert str(tmp_path / "outside" / "x.adoc") in formatted
    assert "Error in" in formatted


def test_format_diagnostic_content_dir_fallback(tmp_path) -> None:
    """Verify source snippets are resolved through the content directory when needed."""
    docs_dir = tmp_path / "docs"
    docs_dir.mkdir()
    (docs_dir / "bad.adoc").write_text("Intro\nBody line\n", encoding="utf-8")

    err = Diagnostic(file="bad.adoc", line=2, column=1, message="Broken attribute")
    formatted = format_diagnostic(err, content_dir=docs_dir)
    assert "Error in bad.adoc:2:1" in formatted
    assert "Body line" in formatted


def test_format_diagnostic_file_read_error_falls_back_to_context(tmp_path, monkeypatch) -> None:
    """Verify diagnostic formatting degrades gracefully when source snippets cannot be read."""

    def _failing_open(*args: object, **kwargs: object) -> object:
        raise OSError("read forbidden")

    monkeypatch.setattr("builtins.open", _failing_open)

    err = Diagnostic(
        file=str(tmp_path / "bad.adoc"), line=2, column=1, message="Broken attribute", context="Context detail here"
    )
    (tmp_path / "bad.adoc").write_text("Intro\nBody line\n", encoding="utf-8")

    formatted = format_diagnostic(err)
    assert "Context detail here" in formatted
    assert "^-- Broken attribute" in formatted


def test_diagnostic_default_severity_and_empty_file() -> None:
    """Verify diagnostic defaults normalize empty severity and file values."""
    default_diag = Diagnostic()
    assert default_diag.severity == "error"
    assert default_diag.file == ""

    empty_severity_diag = Diagnostic(severity="", message="test")
    assert empty_severity_diag.severity == "error"
    assert empty_severity_diag.message == "test"


def test_diagnostic_from_exception_coordinate_fallbacks() -> None:
    """Verify Diagnostic.from_exception recovers coordinates from loosely formatted messages."""

    class LooseError(Exception):
        def __init__(self) -> None:
            super().__init__("Broken at line 42")
            self.message = "Broken at line 42"

    loose_diag = Diagnostic.from_exception(LooseError(), file="x.adoc")
    assert loose_diag.line == 42

    class CoordError(Exception):
        def __init__(self) -> None:
            super().__init__("Broken at line 7, column 3")
            self.message = "Broken at line 7, column 3"

    coord_diag = Diagnostic.from_exception(CoordError(), file="x.adoc")
    assert coord_diag.line == 7
    assert coord_diag.column == 3


def test_diagnostic_from_resolver_warning_content_resolution() -> None:
    """Verify typed AsciiDocDiagnostic warnings resolve line and column from source content fallbacks."""
    from asciidoctrine import AsciiDocDiagnostic

    warning = AsciiDocDiagnostic(
        severity="warning",
        code="unresolved-xref",
        message="Unresolved reference",
        target="missing_ref",
        span=None,
    )
    content = "Intro\nSee <<missing_ref, here>> for details.\n"

    diag = Diagnostic.from_resolver_warning(warning, file="x.adoc", content=content)

    assert diag.line == 2
    assert diag.column == 7
    assert diag.severity == "warning"
    assert diag.code == "unresolved-xref"
    assert "Unresolved reference" in diag.message


def test_diagnostic_from_resolver_warning_uses_typed_span() -> None:
    """Verify typed AsciiDocDiagnostic coordinates are read directly from SourceSpan."""
    from asciidoctrine import AsciiDocDiagnostic, SourceSpan

    warning = AsciiDocDiagnostic(
        severity="warning",
        code="unresolved_xref",
        message="Unresolved cross-reference",
        target="missing",
        span=SourceSpan(start_line=4, start_col=11, end_line=4, end_col=18, file="docs/a.adoc"),
    )
    diag = Diagnostic.from_resolver_warning(warning)

    assert diag.file == "docs/a.adoc"
    assert diag.line == 4
    assert diag.column == 11
    assert diag.severity == "warning"
    assert diag.code == "unresolved_xref"


def test_diagnostic_code_formatting_and_cache_roundtrip() -> None:
    d = Diagnostic(
        file="docs/page.adoc",
        line=12,
        column=3,
        message="Derived multi-view render",
        severity="warning",
        code="invalid-listing-view",
    )
    assert "Warning in docs/page.adoc:12:3 [invalid-listing-view]" in format_diagnostic(d)
    reloaded = Diagnostic.from_cache_dict(d.to_cache_dict())
    assert reloaded.code == "invalid-listing-view"
    assert reloaded.severity == "warning"
    assert reloaded.line == 12


def test_cli_build_strict_replays_cached_warnings_and_respects_ignore_warnings(tmp_path: Path) -> None:
    runner = CliRunner()
    with runner.isolated_filesystem(temp_dir=tmp_path):
        runner.invoke(main, ["init"])
        (Path("content") / "warn.adoc").write_text(
            '= Warn\n\n[source,python,render="source,preview"]\n----\nx = 1\n----\n',
            encoding="utf-8",
        )
        # Cold build --strict fails on warning
        res1 = runner.invoke(main, ["build", "--strict"])
        assert res1.exit_code != 0
        assert "[invalid-listing-view]" in res1.output

        # Warm build --strict replays cached warning and still fails
        res2 = runner.invoke(main, ["build", "--strict"])
        assert res2.exit_code != 0
        assert "[invalid-listing-view]" in res2.output

        # Suppressing the warning code in golem.toml makes build --strict pass
        golem_toml = Path("golem.toml").read_text(encoding="utf-8")
        Path("golem.toml").write_text(
            golem_toml + '\nignore_warnings = ["invalid-listing-view"]\n',
            encoding="utf-8",
        )
        res3 = runner.invoke(main, ["build", "--strict"])
        assert res3.exit_code == 0


def test_engine_captures_upstream_deprecation_warning(tmp_path: Path) -> None:
    from golem.config import GolemConfig
    from golem.engine import BuildEngine

    docs_dir = tmp_path / "docs"
    docs_dir.mkdir()
    (docs_dir / "legacy.adoc").write_text("= Legacy\n\n--\nOpen block\n--\n", encoding="utf-8")

    engine = BuildEngine(GolemConfig(content_dir=str(docs_dir), output_dir=str(tmp_path / "dist")))
    diags = engine.check()
    assert any(d.code == "deprecated-syntax" and d.severity == "warning" for d in diags)


def test_engine_hook_exceptions_record_plugin_hook_error(tmp_path: Path) -> None:
    from golem.config import GolemConfig
    from golem.engine import BuildEngine
    from golem.plugins import hookimpl

    docs_dir = tmp_path / "docs"
    docs_dir.mkdir()
    (docs_dir / "index.adoc").write_text("= Home\n\nHello.\n", encoding="utf-8")

    class BrokenAsgPlugin:
        @hookimpl
        def on_asg_created(self, asg, doc_path=None, strict=False):
            raise RuntimeError("asg hook boom")

        @hookimpl
        def on_post_render(self, html_content, doc_path, out_path, config):
            raise RuntimeError("post render boom")

    engine = BuildEngine(GolemConfig(content_dir=str(docs_dir), output_dir=str(tmp_path / "dist")))
    engine.pm.register(BrokenAsgPlugin())
    engine.build_site(collect_all=True)
    codes = [d.code for d in engine.diagnostics]
    assert codes.count("plugin-hook-error") == 2


def test_engine_build_and_check_audit_templates(tmp_path: Path) -> None:
    """Verify BuildEngine.build_site() and check() emit template-security and template-syntax diagnostics."""
    from golem.config import GolemConfig
    from golem.engine import BuildEngine

    docs_dir = tmp_path / "docs"
    docs_dir.mkdir()
    (docs_dir / "index.adoc").write_text("= Home\n\nHello.\n", encoding="utf-8")

    tpl_dir = tmp_path / "custom_tpls"
    tpl_dir.mkdir()
    # Unsafe structure directive
    (tpl_dir / "paragraph.html").write_text(
        '<p tal:content="structure node.plain_text"></p>',
        encoding="utf-8",
    )
    # Chameleon syntax error
    (tpl_dir / "admonition.html").write_text(
        '<div tal:attributes="class python:">bad</div>',
        encoding="utf-8",
    )

    cfg = GolemConfig(
        content_dir=str(docs_dir),
        output_dir=str(tmp_path / "dist"),
        templates_dir=str(tpl_dir),
    )
    engine = BuildEngine(cfg, cache_file=tmp_path / "cache.json")

    check_diags = engine.check()
    check_codes = {d.code for d in check_diags}
    assert "template-security" in check_codes
    assert "template-syntax" in check_codes

    engine.build_site(collect_all=True)
    build_codes = {d.code for d in engine.diagnostics}
    assert "template-security" in build_codes
    assert "template-syntax" in build_codes


def test_engine_check_preserves_structured_diagnostic_lines_and_ignore_codes(tmp_path: Path):
    """BuildEngine surfaces accurate .adoc line numbers and distinct codes without catch_warnings."""
    from golem.config import GolemConfig
    from golem.engine import BuildEngine

    docs_dir = tmp_path / "docs"
    docs_dir.mkdir()
    (docs_dir / "_open.adoc").write_text("====\nOpened in partial\n", encoding="utf-8")
    (docs_dir / "_close.adoc").write_text("Closed in partial\n====\n", encoding="utf-8")
    doc_file = docs_dir / "index.adoc"
    doc_file.write_text(
        "= Doc\n\n--\nLegacy open block\n--\n\ninclude::_open.adoc[]\ninclude::_close.adoc[]\n",
        encoding="utf-8",
    )

    import warnings

    cfg = GolemConfig(content_dir=str(docs_dir), output_dir=str(tmp_path / "dist"))
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        diags = BuildEngine(cfg, cache_file=tmp_path / "cache.json").check()
    assert not [w for w in caught if w.category.__name__ == "PreprocessorWarning"]
    by_code = {d.code: d for d in diags}
    assert "deprecated-syntax" in by_code
    assert by_code["deprecated-syntax"].line == 3
    assert "unbalanced-delimiters" in by_code
    assert by_code["unbalanced-delimiters"].line in (7, 8)

    # ignore_warnings suppresses per distinct diagnostic code
    cfg_ignored = GolemConfig(
        content_dir=str(docs_dir),
        output_dir=str(tmp_path / "dist"),
        ignore_warnings=["unbalanced-delimiters"],
    )
    filtered = BuildEngine(cfg_ignored, cache_file=tmp_path / "cache2.json").check()
    filtered_codes = {d.code for d in filtered}
    assert "deprecated-syntax" in filtered_codes
    assert "unbalanced-delimiters" not in filtered_codes
