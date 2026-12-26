"""Edge-case coverage tests for renderer, config, nav_helpers, source_links, doctest, and apidoc."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import click
import pytest
from asciidoctrine.nodes import Document, ExtensionInline, Paragraph, Section, Text, Title
from asciidoctype import ViewSpec

from golem.config import (
    _parse_api_packages,
    _parse_intersphinx_mapping,
    _parse_nav,
    _parse_plugins,
    _parse_str_list,
    load_config,
)
from golem.plugins.apidoc import _collect_external_py_inputs, _invsphinx_hint, _resolve_api_package_roots
from golem.plugins.doctest import golem_add_subcommands as add_doctest_subcommands
from golem.plugins.nav_helpers import (
    NavigationHelpersPlugin,
    _get,
    _is_home_node,
    _is_home_page,
    _matches,
    _relativize_url,
)
from golem.plugins.source_links import (
    SourceLinksPlugin,
    _find_git_dir,
    _generated_api_source_module,
    _resolve_relative_doc_path,
    detect_branch,
    detect_repo_url,
)
from golem.renderer import GolemRenderer, collect_node_types, generate_toc_html, render_body


# ---------------------------------------------------------------------------
# NavigationHelpersPlugin helpers
# ---------------------------------------------------------------------------


def test_nav_helpers_get_matches_home_and_relativize() -> None:
    """Verify _get, _matches, _is_home_page, _is_home_node, _relativize_url, and home-first breadcrumbs."""

    class MappingLike:
        def __getitem__(self, key: str) -> Any:
            if key == "title":
                return "Mapped"
            raise KeyError(key)

    assert _get(MappingLike(), "title") == "Mapped"
    assert _get(MappingLike(), "missing", "fallback") == "fallback"

    # _matches with bare doc_path and ./ url
    assert _matches({"url": "./guide.html"}, None, Path("guide.adoc")) is True
    assert _matches({"path": "guide.adoc"}, None, Path("guide.adoc")) is True
    assert _matches({"url": "other.html"}, None, Path("guide.adoc")) is False

    # _is_home_page and _is_home_node
    assert _is_home_page(None, Path("index.adoc"), None, "Home") is True
    assert _is_home_page(None, Path("intro.adoc"), "Home", "Home") is True
    assert _is_home_node({"path": "index.adoc"}, "Home", "./") is True

    # _relativize_url
    assert _relativize_url("https://example.com", "../") == "https://example.com"
    assert _relativize_url("./", "../") == "../"

    # from_config(None)
    plugin = NavigationHelpersPlugin.from_config(None)
    assert isinstance(plugin, NavigationHelpersPlugin)

    # Breadcrumbs when chain starts with a home node
    nav_tree = [
        {
            "title": "Home",
            "url": "index.html",
            "children": [{"title": "Guide", "url": "guide.html", "path": "guide.adoc"}],
        }
    ]
    ctx: dict[str, Any] = {
        "nav_tree": nav_tree,
        "current_path": "guide.html",
        "title": "Guide",
        "root_path": "./",
    }
    enriched = plugin.on_template_context(ctx, Path("guide.adoc"))  # type: ignore[arg-type]
    crumbs = enriched["breadcrumbs"]
    assert crumbs[0]["title"] == "Home"
    assert crumbs[-1]["title"] == "Guide"


# ---------------------------------------------------------------------------
# SourceLinksPlugin helpers
# ---------------------------------------------------------------------------


def test_source_links_git_fallbacks_and_config_variants(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify worktree .git file pointer, .git/config & HEAD fallbacks, API source path, and template fallback."""
    import golem.plugins.source_links as sl_mod

    # Worktree .git file pointer
    real_git = tmp_path / "real_gitdir"
    real_git.mkdir()
    (real_git / "config").write_text(
        '[remote "origin"]\n\turl = https://github.com/org/repo.git\n',
        encoding="utf-8",
    )
    (real_git / "HEAD").write_text("ref: refs/heads/develop\n", encoding="utf-8")

    worktree = tmp_path / "wt"
    worktree.mkdir()
    (worktree / ".git").write_text("gitdir: ../real_gitdir\n", encoding="utf-8")

    assert _find_git_dir(worktree) == real_git.resolve()

    monkeypatch.setattr(sl_mod, "_run_git_cmd", lambda *a, **kw: None)
    assert detect_repo_url(worktree) == "https://github.com/org/repo.git"
    assert detect_branch(worktree) == "develop"

    # Relative path outside root_dir falls back cleanly
    outside = tmp_path / "elsewhere" / "page.adoc"
    assert (
        _resolve_relative_doc_path(outside, docs_dir="docs", root_dir=worktree, current_path="page.adoc") == "docs/page.adoc"
    )

    # _generated_api_source_module edge cases
    assert _generated_api_source_module("api", api_output_dir="api", root_dir=tmp_path) is None
    assert _generated_api_source_module("api/readme.txt", api_output_dir="api", root_dir=tmp_path) is None
    assert _generated_api_source_module("api/index.adoc", api_output_dir="api", root_dir=tmp_path) is None
    assert _generated_api_source_module("api/pkg/mod.adoc", api_output_dir="api", root_dir=tmp_path) == "src/pkg/mod.py"

    # from_config variants and malformed custom template fallback
    assert isinstance(SourceLinksPlugin.from_config(None), SourceLinksPlugin)
    p_dict = SourceLinksPlugin.from_config({"source_links": {"repo_url": "https://github.com/a/b", "branch": "main"}})
    assert p_dict.repo_url == "https://github.com/a/b"
    p_non_dict = SourceLinksPlugin.from_config({"source_links": "not-a-dict"})
    assert isinstance(p_non_dict, SourceLinksPlugin)

    p_bad_tpl = SourceLinksPlugin(
        repo_url="https://github.com/a/b",
        branch="main",
        edit_url_template="{missing_key}",
    )
    url = p_bad_tpl._format_url(p_bad_tpl.edit_url_template, "{repo_url}/edit/{branch}/{doc_path}", "docs/a.adoc")
    assert url == "https://github.com/a/b/edit/main/docs/a.adoc"


# ---------------------------------------------------------------------------
# Config parser edge cases
# ---------------------------------------------------------------------------


def test_config_parsers_and_directory_overlap_validation(tmp_path: Path) -> None:
    """Verify TOML list/mapping parsers handle scalar/invalid types and directory overlap raises ValueError."""
    assert _parse_nav([123]) == ["123"]
    assert _parse_nav("not-a-list") is None
    assert _parse_plugins([456]) == ["456"]
    assert _parse_plugins("not-a-list") is None
    assert _parse_api_packages([{"name": "pkg_a"}, 789]) == ["pkg_a", "789"]
    assert _parse_api_packages(123) == []
    assert _parse_str_list(123) == []
    assert _parse_intersphinx_mapping(None) == {}
    assert _parse_intersphinx_mapping("not-a-dict") == {}
    assert _parse_intersphinx_mapping({"py": "https://docs.python.org/3", "num": 42}) == {
        "py": ("https://docs.python.org/3", ""),
        "num": ("42", ""),
    }

    bad_toml = tmp_path / "golem.toml"
    bad_toml.write_text('[build]\ncontent_dir = "dist/content"\noutput_dir = "dist"\n', encoding="utf-8")
    with pytest.raises(ValueError, match="cannot be nested inside"):
        load_config(bad_toml)


# ---------------------------------------------------------------------------
# Renderer edge cases
# ---------------------------------------------------------------------------


def test_renderer_type_guards_toc_clamping_and_node_types(tmp_path: Path) -> None:
    """Verify GolemRenderer type guards, text ViewSpec escaping, TOC level clamping, and ExtensionInline."""
    renderer = GolemRenderer(embedded=True)
    assert renderer.get_listing_roles("not-a-node") == []  # type: ignore[arg-type]
    assert renderer.render_signature_html("not-a-node") == ""  # type: ignore[arg-type]

    with pytest.raises(TypeError, match="Expected ViewSpec"):
        renderer.render_view_content("not-a-view")  # type: ignore[arg-type]

    txt_view = ViewSpec(id="raw", label="Raw", content="<b>x</b>", content_type="text", language="text")
    assert renderer.render_view_content(txt_view) == "&lt;b&gt;x&lt;/b&gt;"

    with pytest.raises(TypeError, match="Expected Node"):
        render_body("not-a-node")  # type: ignore[arg-type]

    with pytest.raises(TypeError, match="Expected Node"):
        generate_toc_html("not-a-node")  # type: ignore[arg-type]

    with pytest.raises(TypeError, match="Expected Node"):
        collect_node_types("not-a-node")  # type: ignore[arg-type]

    # Single Path for plugin_search_paths
    doc = Document(blocks=[Paragraph(inlines=[Text("Hello"), ExtensionInline(kind="badge", target="ok")])])
    html_out = render_body(doc, plugin_search_paths=tmp_path)
    assert "Hello" in html_out

    # collect_node_types picks up ExtensionInline kind
    ntypes = collect_node_types(doc)
    assert "badge" in ntypes

    # generate_toc_html clamps section level < base_level
    sec_deep = Section(level=3, title=Title(inlines=[Text("Deep")]))
    sec_shallow = Section(level=1, title=Title(inlines=[Text("Shallow")]))
    toc_doc = Document(blocks=[sec_deep, sec_shallow])
    toc_html = generate_toc_html(toc_doc)
    assert "Deep" in toc_html and "Shallow" in toc_html


# ---------------------------------------------------------------------------
# Apidoc & Doctest plugin helpers
# ---------------------------------------------------------------------------


def test_apidoc_invsphinx_hints_and_package_root_resolution(tmp_path: Path) -> None:
    """Verify _invsphinx_hint covers all failure categories and _resolve_api_package_roots handles files/dirs."""
    assert "valid Sphinx" in _invsphinx_hint("https://ex.com", None)
    assert "404" in _invsphinx_hint("https://ex.com", "HTTP 404 Not Found")
    assert "403" in _invsphinx_hint("https://ex.com", "HTTP 403 Forbidden")
    assert "Cannot reach" in _invsphinx_hint("https://ex.com", "connection refused")
    assert "could not be parsed" in _invsphinx_hint("https://ex.com", "parse error")
    assert "Failed to load" in _invsphinx_hint("https://ex.com", "unexpected error")

    pkg_dir = tmp_path / "mypkg"
    pkg_dir.mkdir()
    (pkg_dir / "__init__.py").write_text("", encoding="utf-8")
    mod_file = tmp_path / "solo.py"
    mod_file.write_text("x = 1\n", encoding="utf-8")

    class FakeCfg:
        api_packages = [str(pkg_dir), str(mod_file)]

    roots = _resolve_api_package_roots(FakeCfg())  # type: ignore[arg-type]
    assert pkg_dir in roots and mod_file in roots
    py_inputs = _collect_external_py_inputs(FakeCfg())  # type: ignore[arg-type]
    assert (pkg_dir / "__init__.py") in py_inputs and mod_file in py_inputs


def test_doctest_cli_quiet_and_verbose_mutually_exclusive() -> None:
    """Verify golem doctest rejects simultaneous --quiet and --verbose flags."""
    from click.testing import CliRunner

    cli = click.Group()
    add_doctest_subcommands(cli)
    runner = CliRunner()
    res = runner.invoke(cli, ["doctest", "--quiet", "--verbose"])
    assert res.exit_code != 0
    assert "mutually exclusive" in res.output


def test_metadata_highlighting_templates_doctest_and_apidoc_edge_cases(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify metadata, highlighting, PageCompiler layout fallback, doctest target discovery, and apidoc errors."""
    import golem.highlighting as hl_mod
    import golem.plugins.apidoc as apidoc_mod
    import golem.plugins.doctest as dt_mod
    from golem.config import GolemConfig
    from golem.metadata import extract_metadata_from_doc, slugify, title_from_filename
    from golem.plugins.apidoc import ApidocPlugin
    from golem.templates import PageCompiler

    # metadata.py
    assert title_from_filename("01-.adoc") == "01"
    assert slugify("Hello, World!") == "hello-world"
    no_toc = tmp_path / "notoc.adoc"
    no_toc.write_text("= Doc\n:toc: none\n\nBody.\n", encoding="utf-8")
    meta = extract_metadata_from_doc(no_toc)
    assert meta["has_toc"] is False

    # highlighting.py: non-ClassNotFound error from get_lexer_by_name
    def _broken_lexer(name: str, **kwargs: Any) -> Any:
        raise RuntimeError(f"lexer boom for {name}")

    monkeypatch.setattr(hl_mod, "get_lexer_by_name", _broken_lexer)
    hl = hl_mod.make_highlighter()
    assert hl("x = 1", "python") is None
    assert hl("x = 1", "py") is None

    # templates.py: default_template without macros["layout"]
    tpl_dir = tmp_path / "tpls"
    tpl_dir.mkdir()
    (tpl_dir / "skeleton.pt").write_text("<html><body>${structure: body_html}</body></html>", encoding="utf-8")
    cfg = GolemConfig(
        content_dir=str(tmp_path / "content"),
        output_dir=str(tmp_path / "dist"),
        templates_dir=str(tpl_dir),
    )
    compiler = PageCompiler(cfg)
    compiler._pkg_default_template = compiler.default_template
    rendered = compiler.compile_page(title="T", body_html="<p>Hi</p>")
    assert "<p>Hi</p>" in rendered

    # apidoc/__init__.py: golem_mark_stale error handling in non-strict and strict modes
    plugin = ApidocPlugin()
    plugin._active_config = GolemConfig(
        content_dir=str(tmp_path / "content"),
        output_dir=str(tmp_path / "dist"),
        api_packages=["golem"],
        strict=False,
    )
    monkeypatch.setattr(
        apidoc_mod,
        "_generate_apidoc_stubs",
        lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("stub gen boom")),
    )
    assert plugin.golem_mark_stale([tmp_path / "mod.py"], {}) == []
    plugin._active_config.strict = True
    with pytest.raises(RuntimeError, match="stub gen boom"):
        plugin.golem_mark_stale([tmp_path / "mod.py"], {})

    # doctest/__init__.py: run_doctests discovers api_packages and handles invalid config
    monkeypatch.chdir(tmp_path)
    (tmp_path / "golem.toml").write_text(
        '[build]\ncontent_dir = "content"\noutput_dir = "dist"\n[api]\npackages = ["json", "nonexistent_pkg_xyz"]\n',
        encoding="utf-8",
    )
    (tmp_path / "content").mkdir(exist_ok=True)
    seen_targets: list[Path] = []
    monkeypatch.setattr(
        dt_mod,
        "run_all",
        lambda paths=(), **kw: (seen_targets.extend(paths), (0, 0, []))[1],
    )
    dt_mod.run_doctests(paths=None)
    assert any("json" in str(p).lower() for p in seen_targets)

    # Invalid golem.toml falls back gracefully
    (tmp_path / "golem.toml").write_text("not valid toml = = =", encoding="utf-8")
    (tmp_path / "docs").mkdir(exist_ok=True)
    dt_mod.run_doctests(paths=None)
