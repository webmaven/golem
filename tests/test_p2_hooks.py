"""Tests for Phase 5 Task 5.2 multi-document hooks and WorkspaceCatalog wiring."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from asciidoctrine.nodes import Paragraph, Text

from golem.config import GolemConfig
from golem.engine import BuildEngine
from golem.plugins import VirtualPage, hookimpl


def test_workspace_catalog_macro_handlers_virtual_pages_and_nav_hook(tmp_path: Path) -> None:
    content_dir = tmp_path / "content"
    output_dir = tmp_path / "dist"
    content_dir.mkdir()
    (content_dir / "index.adoc").write_text("= Home\n\nshout::golem[]\n", encoding="utf-8")

    events: list[str] = []

    class P2HookPlugin:
        @hookimpl
        def on_workspace_indexed(self, catalog: Any, config: Any) -> None:
            events.append("workspace_indexed")
            assert catalog is not None

        @hookimpl
        def golem_macro_handlers(self, config: Any) -> dict[str, Any]:
            events.append("macro_handlers")

            def shout(macro: Any, _resolver: Any) -> Paragraph:
                target = getattr(macro, "target", None) or macro.attributes.get("target", "")
                return Paragraph(inlines=[Text(value=f"SHOUT:{target}")])

            return {"shout": shout}

        @hookimpl
        def golem_discover_virtual_pages(self, config: Any, cache: Any) -> list[VirtualPage]:
            events.append("virtual_pages")
            return [VirtualPage(rel_path="virtual/hello.adoc", source_or_ast="= Hello\n\nWorld\n")]

        @hookimpl
        def on_navigation_built(self, nav_tree: list[dict[str, Any]], config: Any) -> list[dict[str, Any]]:
            events.append("navigation_built")
            return [*nav_tree, {"title": "Virtual", "url": "virtual/hello.html", "children": []}]

    config = GolemConfig(
        content_dir=str(content_dir),
        output_dir=str(output_dir),
        plugins=[],
    )
    engine = BuildEngine(config=config, cache_file=tmp_path / ".golem" / "cache.json")
    engine.pm.register(P2HookPlugin())

    engine.build_site()
    html = (output_dir / "index.html").read_text(encoding="utf-8")
    assert "SHOUT:golem" in html
    assert "workspace_indexed" in events
    assert "macro_handlers" in events

    vpages = engine._discover_virtual_pages()
    assert len(vpages) == 1
    assert vpages[0].rel_path == "virtual/hello.adoc"

    nav = engine._get_cached_nav_tree()
    assert any(item["title"] == "Virtual" for item in nav)
    assert "navigation_built" in events


def test_virtual_page_body_html_inline_macro_and_doctest_mode_validation(tmp_path: Path) -> None:
    """Verify virtual pages render body_html, custom inline macros expand, and invalid doctest modes fail fast."""
    import pytest
    from asciidoctrine.nodes import Text
    from golem.config import GolemConfig
    from golem.engine import BuildEngine
    from golem.plugins import VirtualPage, hookimpl
    from golem.plugins.doctest.runner import _normalize_mode

    content_dir = tmp_path / "docs"
    content_dir.mkdir()
    (content_dir / "index.adoc").write_text("= Home\n\nSee chip:gold[] now.\n", encoding="utf-8")

    class _InlineAndVirtualPlugin:
        @hookimpl
        def golem_macro_handlers(self, config: GolemConfig) -> dict:
            return {"chip": lambda node, resolver: Text(f"[CHIP:{node.target}]")}

        @hookimpl
        def golem_discover_virtual_pages(self, config: GolemConfig, cache) -> list[VirtualPage]:
            return [
                VirtualPage(
                    rel_path="virtual/hello.adoc",
                    source_or_ast="= Virtual Page\n\nHello from chip:virtual[]!\n",
                )
            ]

    cfg = GolemConfig(content_dir=str(content_dir), output_dir=str(tmp_path / "dist"), plugins=[])
    engine = BuildEngine(cfg, cache_file=tmp_path / ".golem" / "cache.json")
    engine.pm.register(_InlineAndVirtualPlugin())
    compiled = engine.build_site()

    index_html = (tmp_path / "dist" / "index.html").read_text(encoding="utf-8")
    assert "[CHIP:gold]" in index_html

    vp_out = tmp_path / "dist" / "virtual" / "hello.html"
    assert vp_out in compiled
    vp_html = vp_out.read_text(encoding="utf-8")
    assert "Hello from [CHIP:virtual]!" in vp_html

    # Invalid doctest mode fails fast with ValueError
    with pytest.raises(ValueError, match="Invalid doctest execution mode"):
        _normalize_mode("auto")
