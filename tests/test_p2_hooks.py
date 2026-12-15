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
