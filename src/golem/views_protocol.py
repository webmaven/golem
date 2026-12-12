"""Protocols and shared utilities for Golem multi-view rendering pipeline."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, Protocol, runtime_checkable

from asciidoctrine import (
    extract_plain_text as _asciidoc_extract_plain_text,
    get_document_title,
    partition_table_rows,
)

__all__ = [
    "BodyRendererProtocol",
    "extract_plain_text",
    "get_default_renderer",
    "get_document_title",
    "partition_table_rows",
    "set_default_renderer",
]


@runtime_checkable
class BodyRendererProtocol(Protocol):
    """Protocol specifying the interface for rendering body HTML from ASG nodes.

    Implementations accept an ASG dictionary or AST Node and render it into
    an HTML5 body fragment string.
    """

    def __call__(
        self,
        asg_root: Any,
        search_paths: Any = None,
        highlighter: Callable[[str, str], str | None] | None = None,
    ) -> str:
        """Render an ASG node or AST structure into HTML markup.

        [parameters]
        `asg_root` (Any):: AST Node or ASG dictionary representation of document or fragment.
        `search_paths` (Any, optional):: Optional directory paths containing template overrides. Defaults to `None`.
        `highlighter` (Callable[[str, str], str | None] | None, optional):: Syntax highlighter callable. Defaults to `None`.

        [returns]
        `str`:: Rendered HTML5 body markup.
        """
        ...


_default_renderer: BodyRendererProtocol | Callable[..., str] | None = None


def set_default_renderer(
    renderer: BodyRendererProtocol | Callable[..., str],
) -> None:
    """Register the default body renderer callable for views synthesis.

    [parameters]
    `renderer` (BodyRendererProtocol | Callable[..., str]):: Body renderer callable or protocol implementation.
    """
    global _default_renderer
    _default_renderer = renderer


def get_default_renderer() -> BodyRendererProtocol | Callable[..., str] | None:
    """Retrieve the currently registered default body renderer callable.

    [returns]
    `BodyRendererProtocol | Callable[..., str] | None`:: Registered default renderer, or `None` if unconfigured.
    """
    return _default_renderer


def extract_plain_text(node: Any) -> str:
    """Recursively extract plain string representations from nested inlines or AST nodes.

    Traverses string literals, lists, dictionaries, or AST `Node` instances to extract
    and concatenate plain text content while ignoring structural markup.
    Delegates to `asciidoctrine.extract_plain_text` for AST nodes and standard ASG
    structures, falling back to legacy dict/object attributes (`text`, `value`, `children`)
    for ad-hoc mock objects.

    [parameters]
    `node` (Any):: AST Node, ASG dictionary, list of nodes, string, or primitive value to extract text from.

    [returns]
    `str`:: Concatenated plain text string extracted from the node hierarchy.
    """
    if not node:
        return ""
    if isinstance(node, str):
        return node
    text = _asciidoc_extract_plain_text(node)
    if text:
        return text
    if isinstance(node, (list, tuple)):
        return "".join(extract_plain_text(child) for child in node)
    if isinstance(node, dict):
        if "text" in node and isinstance(node["text"], (str, int, float)):
            return str(node["text"])
        if "children" in node and isinstance(node["children"], (list, dict, str)):
            return extract_plain_text(node["children"])
    if hasattr(node, "value") and node.value is not None:
        return str(node.value)
    if hasattr(node, "text") and node.text is not None:
        return str(node.text)
    if hasattr(node, "inlines") and node.inlines:
        return extract_plain_text(node.inlines)
    if hasattr(node, "terms") and node.terms:
        return extract_plain_text(node.terms)
    if hasattr(node, "blocks") and node.blocks:
        return "\n\n".join(extract_plain_text(child) for child in node.blocks)
    if hasattr(node, "title") and node.title:
        return extract_plain_text(node.title)
    if hasattr(node, "children") and node.children:
        return "".join(extract_plain_text(child) for child in node.children)
    if hasattr(node, "get_child_collections"):
        res = []
        for collection in node.get_child_collections().values():
            for child in collection:
                res.append(extract_plain_text(child))
        return "".join(res)
    return ""
