"""Edge-case coverage tests for BuildEngine, StalenessTracker, and derived views."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from asciidoctrine import PreprocessorError
from asciidoctrine.nodes import Document, Paragraph, Text, Title

from golem.cache import BuildCache
from golem.config import GolemConfig
from golem.diagnostics import Diagnostic
from golem.engine import BuildEngine
from golem.plugins import VirtualPage, hookimpl
from golem.staleness import StalenessTracker, is_partial
from golem.views import (
    _strip_view_attributes,
    check_listing_views,
    extract_listing_views,
    generate_asciidoc_views,
)


# ---------------------------------------------------------------------------
# BuildEngine edge cases (virtual page checks, strict hook errors, caching)
# ---------------------------------------------------------------------------


def test_engine_generate_canonical_link(tmp_path: Path) -> None:
    """Verify _generate_canonical_link normalizes index and nested paths."""
    config = GolemConfig(content_dir=str(tmp_path / "content"), output_dir=str(tmp_path / "dist"))
    engine = BuildEngine(config)
    assert engine._generate_canonical_link("guides/index.adoc") == "guides/"
    assert engine._generate_canonical_link("about.adoc") == "about.html"


def test_engine_check_virtual_pages_and_hook_diagnostics(tmp_path: Path) -> None:
    """Verify check() parses string VirtualPages, checks AST VirtualPages, and isolates hook errors."""
    content_dir = tmp_path / "content"
    content_dir.mkdir()
    (content_dir / "index.adoc").write_text("= Home\n\nHello.\n", encoding="utf-8")

    class VirtualCheckPlugin:
        @hookimpl
        def on_build_start(self, config: GolemConfig) -> None:
            raise RuntimeError("pre-flight check warning")

        @hookimpl
        def golem_discover_virtual_pages(self, config: GolemConfig, cache: Any) -> list[VirtualPage]:
            return [
                VirtualPage(
                    rel_path="virtual/from_source.adoc",
                    source_or_ast="= Virtual Source\n\nSee <<missing_anchor>>.\n",
                ),
                VirtualPage(
                    rel_path="virtual/from_ast.adoc",
                    source_or_ast=Document(blocks=[Paragraph(inlines=[Text("AST body")])]),
                ),
            ]

        @hookimpl
        def on_check_document(self, asg: Any, doc_path: Path, config: GolemConfig) -> list[Any]:
            if doc_path.name == "from_source.adoc":
                return [
                    Diagnostic(file=str(doc_path), message="custom diag", code="custom-check"),
                    {"file": str(doc_path), "message": "dict diag", "code": "dict-check"},
                ]
            if doc_path.name == "from_ast.adoc":
                raise RuntimeError("virtual check boom")
            return []

    config = GolemConfig(content_dir=str(content_dir), output_dir=str(tmp_path / "dist"))
    engine = BuildEngine(config)
    engine.pm.register(VirtualCheckPlugin(), name="virtual_check_plugin")

    diags = engine.check(collect_all=True)
    codes = {d.code for d in diags}
    messages = [d.message for d in diags]
    assert "plugin-hook-error" in codes
    assert "custom-check" in codes
    assert "dict-check" in codes
    assert any("pre-flight check warning" in m for m in messages)
    assert any("virtual check boom" in m for m in messages)


def test_engine_strict_hook_exceptions_propagate_when_not_collecting_all(tmp_path: Path) -> None:
    """Verify strict=True with collect_all=False re-raises hook failures across lifecycle hooks."""
    content_dir = tmp_path / "content"
    content_dir.mkdir()
    doc_path = content_dir / "page.adoc"
    doc_path.write_text("= Page\n\nBody.\n", encoding="utf-8")

    for hook_name in ("on_ast_created", "on_asg_created", "on_check_document", "on_post_render"):

        class FailingPlugin:
            pass

        def _make_raiser(name: str) -> Any:
            @hookimpl
            def _fail(*args: Any, **kwargs: Any) -> Any:
                raise RuntimeError(f"{name} failure")

            return _fail

        setattr(FailingPlugin, hook_name, _make_raiser(hook_name))
        config = GolemConfig(
            content_dir=str(content_dir),
            output_dir=str(tmp_path / f"dist_{hook_name}"),
            strict=True,
        )
        engine = BuildEngine(config)
        engine.pm.register(FailingPlugin(), name=f"fail_{hook_name}")
        with pytest.raises(RuntimeError, match=f"{hook_name} failure"):
            engine.build_site(collect_all=False)


def test_engine_partial_build_invalid_and_missing_targets(tmp_path: Path) -> None:
    """Verify build_site(targets=...) raises FileNotFoundError for non-.adoc or missing paths."""
    content_dir = tmp_path / "content"
    content_dir.mkdir()
    txt_file = content_dir / "notes.txt"
    txt_file.write_text("plain text", encoding="utf-8")

    config = GolemConfig(content_dir=str(content_dir), output_dir=str(tmp_path / "dist"))
    engine = BuildEngine(config)

    with pytest.raises(FileNotFoundError, match="not an AsciiDoc document"):
        engine.build_site(partial_targets=[txt_file])

    with pytest.raises(FileNotFoundError, match="not found"):
        engine.build_site(partial_targets=[content_dir / "missing.adoc"])


def test_engine_asg_cache_include_disappeared_and_cached_diags(tmp_path: Path) -> None:
    """Verify _get_or_resolve_asg invalidates when an included file disappears and replays cached diags."""
    content_dir = tmp_path / "content"
    content_dir.mkdir()
    inc_file = content_dir / "_inc.adoc"
    inc_file.write_text("Included line.\n", encoding="utf-8")
    doc_path = content_dir / "main.adoc"
    content = "= Main\n\ninclude::_inc.adoc[]\n"
    doc_path.write_text(content, encoding="utf-8")

    class DiagPlugin:
        @hookimpl
        def on_check_document(self, asg: Any, doc_path: Path, config: GolemConfig) -> list[Any]:
            return [{"file": str(doc_path), "message": "cached warning", "code": "cached-warn"}]

    config = GolemConfig(content_dir=str(content_dir), output_dir=str(tmp_path / "dist"))
    engine = BuildEngine(config)
    engine.pm.register(DiagPlugin(), name="diag_plugin")

    # Populate cache
    asg1, includes1 = engine._get_or_resolve_asg(doc_path, content)
    assert isinstance(asg1, Document)
    assert includes1

    # Cache hit replays cached diagnostics
    engine.diagnostics.clear()
    asg2, _ = engine._get_or_resolve_asg(doc_path, content)
    assert asg2 is asg1
    assert any(d.code == "cached-warn" for d in engine.diagnostics)

    # Deleting the included partial triggers OSError -> cache invalidation -> re-parse error
    inc_file.unlink()
    with pytest.raises(PreprocessorError, match="Include file not found"):
        engine._get_or_resolve_asg(doc_path, content)


def test_engine_audit_template_paths_nested_and_empty(tmp_path: Path) -> None:
    """Verify _audit_template_paths handles non-existent dirs and resolves nested templates via rglob."""
    config = GolemConfig(content_dir=str(tmp_path / "content"), output_dir=str(tmp_path / "dist"))
    engine = BuildEngine(config)

    # Non-existent paths return cleanly with no diagnostics
    engine._audit_template_paths([tmp_path / "does_not_exist"])
    assert engine.diagnostics == []

    # Nested template with syntax error is resolved via rglob
    tpl_root = tmp_path / "tpls"
    nested = tpl_root / "sub"
    nested.mkdir(parents=True)
    bad_tpl = nested / "broken_nested.html"
    bad_tpl.write_text('<div tal:attributes="class python:">bad</div>', encoding="utf-8")

    engine._audit_template_paths([tpl_root])
    assert any(d.code == "template-syntax" and "broken_nested.html" in d.file for d in engine.diagnostics)


# ---------------------------------------------------------------------------
# StalenessTracker edge cases
# ---------------------------------------------------------------------------


def test_staleness_is_partial_outside_content_dir_and_config_path_fallback(tmp_path: Path) -> None:
    """Verify is_partial falls back when path is outside content_dir and tracker reads config.config_path."""
    content_dir = tmp_path / "content"
    content_dir.mkdir()
    outside_partial = tmp_path / "other" / "_snippet.adoc"
    outside_normal = tmp_path / "other" / "guide.adoc"
    assert is_partial(outside_partial, content_dir) is True
    assert is_partial(outside_normal, content_dir) is False

    cfg = GolemConfig(content_dir=str(content_dir), output_dir=str(tmp_path / "dist"))
    cfg.config_path = str(tmp_path / "custom_golem.toml")  # type: ignore[attr-defined]
    cache = BuildCache(tmp_path / ".golem" / "cache.json")
    tracker = StalenessTracker(content_dir=content_dir, cache=cache, config=cfg)
    assert tracker.config_path == Path(tmp_path / "custom_golem.toml")


def test_staleness_reverse_deps_non_recursive_and_hidden_templates(tmp_path: Path) -> None:
    """Verify non-recursive reverse deps, hidden/static template filtering, and legacy skeleton_pt key."""
    content_dir = tmp_path / "content"
    content_dir.mkdir()
    a = content_dir / "a.adoc"
    b = content_dir / "_b.adoc"
    c = content_dir / "_c.adoc"
    c.write_text("C\n", encoding="utf-8")
    b.write_text("include::_c.adoc[]\n", encoding="utf-8")
    a.write_text("= A\n\ninclude::_b.adoc[]\n", encoding="utf-8")

    tpl_dir = tmp_path / "templates"
    (tpl_dir / ".hidden").mkdir(parents=True)
    (tpl_dir / "static").mkdir(parents=True)
    (tpl_dir / ".hidden" / "skip.html").write_text("<p/>", encoding="utf-8")
    (tpl_dir / "static" / "skip.html").write_text("<p/>", encoding="utf-8")
    (tpl_dir / "paragraph.html").write_text("<p/>", encoding="utf-8")

    cfg = GolemConfig(
        content_dir=str(content_dir),
        output_dir=str(tmp_path / "dist"),
        templates_dir=str(tpl_dir),
    )
    cache = BuildCache(tmp_path / ".golem" / "cache.json")
    cache.data.setdefault("meta", {})["skeleton_pt"] = "old_hash"
    tracker = StalenessTracker(
        content_dir=content_dir,
        cache=cache,
        config=cfg,
        config_path=tmp_path / "golem.toml",
    )

    tracker.update_cache_for_file(b, included_files=[str(c)])
    tracker.update_cache_for_file(a, included_files=[str(b)], node_types=["paragraph"])
    # Updating without node_types preserves existing node_types
    tracker.update_cache_for_file(a, included_files=[str(b)], node_types=None)
    assert cache.data["metadata"][str(a.resolve())]["node_types"] == ["paragraph"]

    direct = tracker.get_reverse_deps(c, recursive=False)
    assert b.resolve() in direct
    assert a.resolve() not in direct

    fps = tracker._get_template_fingerprints()
    assert "paragraph.html" in fps
    assert not any("skip.html" in k for k in fps)

    global_changed, templates_changed, _ = tracker._detect_global_changes(commit=False)
    assert global_changed or templates_changed


def test_staleness_static_dirs_external_inputs_and_sha_error_fallback(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify golem_static_dirs plugin files are tracked and get_sha256 errors mark files changed."""
    content_dir = tmp_path / "content"
    content_dir.mkdir()
    doc = content_dir / "index.adoc"
    doc.write_text("= Home\n\nHi.\n", encoding="utf-8")
    static_dir = tmp_path / "plugin_static"
    static_dir.mkdir()
    css = static_dir / "extra.css"
    css.write_text("body {}", encoding="utf-8")

    class StaticPlugin:
        @hookimpl
        def golem_static_dirs(self, config: GolemConfig) -> list[Path]:
            return [static_dir]

    cfg = GolemConfig(content_dir=str(content_dir), output_dir=str(tmp_path / "dist"))
    engine = BuildEngine(cfg)
    engine.pm.register(StaticPlugin(), name="static_plugin")

    changed_directly, _ = engine.staleness_tracker._detect_changed_files([doc], deleted_files=set(), commit=True)
    assert css.resolve() in changed_directly

    # Simulate get_sha256 raising OSError -> file treated as changed
    def _boom(_path: Any) -> str:
        raise OSError("unreadable")

    monkeypatch.setattr(engine.cache, "get_sha256", _boom)
    changed_err, changed_docs = engine.staleness_tracker._detect_changed_files([doc], deleted_files=set(), commit=False)
    assert doc.resolve() in changed_err
    assert doc.resolve() in changed_docs


# ---------------------------------------------------------------------------
# Derived views edge cases
# ---------------------------------------------------------------------------


def test_views_error_and_fallback_branches(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify check_listing_views, _strip_view_attributes, extract_listing_views, and fallback rendering."""
    with pytest.raises(TypeError, match="Expected Node"):
        check_listing_views("not-a-node", "doc.adoc")  # type: ignore[arg-type]

    assert extract_listing_views("not-a-node") == []  # type: ignore[arg-type]
    _strip_view_attributes("not-a-node")  # type: ignore[arg-type]

    para = Paragraph(inlines=[Text("hi")], attributes={"views": "html"})
    para.title = Title(inlines=[Text("T")], attributes={"render": "source"})
    _strip_view_attributes(para)
    assert "views" not in para.attributes
    assert para.title is not None and "render" not in para.title.attributes

    assert generate_asciidoc_views("NOTE: Hi.", []) == []

    # String views + highlighter returning None exercises fallback <pre><code> wrapping
    views = generate_asciidoc_views(
        "NOTE: Hi.",
        "source,asg,html,preview",
        highlighter=lambda _code, _lang: None,
    )
    assert [v.id for v in views] == ["source", "asg", "html", "preview"]
    assert '<code class="language-json">' in views[1].content
    assert '<code class="language-html">' in views[2].content

    # Renderer raising exception produces error div
    def _broken_renderer(*args: Any, **kwargs: Any) -> str:
        raise RuntimeError("render failed")

    err_views = generate_asciidoc_views("NOTE: Hi.", ["preview"], renderer=_broken_renderer)
    assert "render failed" in err_views[0].content

    # Parse raising exception produces error div + error JSON
    import golem.views as views_mod

    def _broken_parse(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("parse failed")

    monkeypatch.setattr(views_mod, "parse", _broken_parse)
    parse_err_views = generate_asciidoc_views("bad", ["asg", "preview"])
    assert "parse failed" in parse_err_views[0].content
    assert "parse failed" in parse_err_views[1].content
