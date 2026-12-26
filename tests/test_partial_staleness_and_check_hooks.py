"""Tests for listing UIDs, partial cache invalidation, and check hooks."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from golem.config import GolemConfig
from golem.engine import BuildEngine
from golem.plugins import hookimpl
from golem.renderer import GolemRenderer


def test_get_listing_uid_does_not_mutate_input_node() -> None:
    from asciidoctrine.nodes import Listing, Text

    renderer = GolemRenderer()
    node = Listing(inlines=[Text("x = 1")])
    node.title = "My Snippet"
    uid1 = renderer.get_listing_uid(node)
    uid2 = renderer.get_listing_uid(node)
    assert uid1 == uid2
    assert "_golem_uid" not in node.attributes


def test_asg_cache_invalidates_when_included_partial_changes(tmp_path: Path) -> None:
    content_dir = tmp_path / "docs"
    output_dir = tmp_path / "dist"
    content_dir.mkdir()
    partial = content_dir / "_part.adoc"
    partial.write_text("Original partial text.\n", encoding="utf-8")
    parent = content_dir / "index.adoc"
    parent.write_text("= Home\n\ninclude::_part.adoc[]\n", encoding="utf-8")

    cfg = GolemConfig(content_dir=content_dir, output_dir=output_dir, plugins=[])
    engine = BuildEngine(cfg)

    asg1, _ = engine._get_or_resolve_asg(parent, parent.read_text(encoding="utf-8"))
    assert "Original partial text." in asg1.plain_text

    partial.write_text("Updated partial text.\n", encoding="utf-8")
    asg2, _ = engine._get_or_resolve_asg(parent, parent.read_text(encoding="utf-8"))
    assert "Updated partial text." in asg2.plain_text


def test_check_invokes_on_build_start_passes_strict_and_records_plugin_errors(
    tmp_path: Path,
) -> None:
    content_dir = tmp_path / "docs"
    output_dir = tmp_path / "dist"
    content_dir.mkdir()
    doc = content_dir / "index.adoc"
    doc.write_text("= Home\n\nHello.\n", encoding="utf-8")

    seen: dict[str, Any] = {"build_start": False, "strict": None}

    class CheckPlugin:
        @hookimpl
        def on_build_start(self, config: Any) -> None:
            seen["build_start"] = True

        @hookimpl
        def on_asg_created(self, asg: Any, doc_path: Any, strict: bool = False) -> Any:
            seen["strict"] = strict
            raise RuntimeError("plugin check failed")

    cfg = GolemConfig(content_dir=content_dir, output_dir=output_dir, plugins=[])
    cfg.strict = True  # type: ignore[attr-defined]
    engine = BuildEngine(cfg)
    engine.pm.register(CheckPlugin(), name="check_test")

    diags = engine.check([doc])
    assert seen["build_start"] is True
    assert seen["strict"] is True
    assert any("plugin check failed" in d.message for d in diags)
