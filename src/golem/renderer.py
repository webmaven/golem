"""Provide static HTML rendering and Table of Contents generation for Golem.

== Rendering Pipeline

Golem's rendering pipeline converts structured `asciidoctrine.nodes.Node` document
models into semantic HTML5 markup:

1. Section ID Normalization:: Ensures every section heading possesses a unique,
   deterministic slug identifier for stable anchor linking (`slugify_id`).
2. Template Delegation:: Delegates `Node` translation directly to
   `asciidoctype.AsciiDoctypeRenderer`, supporting custom template search paths
   for layout and block component overrides.
3. Document & Footnote Assembly:: For root `Document` nodes, sequentially renders
   top-level block nodes and generates a dedicated HTML5 `<div id="footnotes">`
   section containing backlinked `FootnoteEntry` references.
4. Node Type Discovery:: Scans `Node` trees to discover active node types (`collect_node_types`),
   enabling fine-grained cache invalidation and template mapping.

== AsciiDoctype Integration

Document and block translation delegates to `asciidoctype.AsciiDoctypeRenderer`.
Custom template directories can be passed via `search_paths` to override default
template mappings for specific AsciiDoc `Node` types (such as paragraphs, listings,
admonitions, and tables).

== Table of Contents (TOC) Extraction

Table of Contents generation (`generate_toc_html`) traverses `Section` nodes,
normalizes headings using slugified anchor targets, and constructs a nested `<nav class="toc">`
HTML structure that mirrors the hierarchical document outline.
"""

from __future__ import annotations

import copy
import functools
import html
import re
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

import asciidoctype
from asciidoctype import ViewSpec
from asciidoctrine import slugify_id as _slugify
from asciidoctrine.nodes import ExtensionBlock, Node, Ref, Section
from golem.highlighting import make_highlighter
from golem.views import extract_listing_views

__all__ = [
    "DEFAULT_TEMPLATES_DIR",
    "GolemRenderer",
    "collect_node_types",
    "generate_toc_html",
    "render_body",
]


DEFAULT_TEMPLATES_DIR: Path = Path(__file__).parent / "templates" / "default"
_DEFAULT_RENDERER: "GolemRenderer | None" = None


def _listing_view_provider(node: Node, ctx: Mapping[str, Any] | None = None) -> list[ViewSpec]:
    """``asciidoctype`` ``ViewProvider`` adapter for Golem derived listing views."""
    vt = bool(ctx.get("_validate_templates", True)) if ctx else True
    return extract_listing_views(
        node,
        highlighter=make_highlighter(),
        renderer=functools.partial(render_body, validate_templates=vt),
    )


def _get_default_renderer() -> "GolemRenderer":
    """Retrieve or initialize the cached singleton GolemRenderer for default settings.

    [returns]
    `GolemRenderer`:: The default renderer instance, initialized once and cached.
    """
    global _DEFAULT_RENDERER
    if _DEFAULT_RENDERER is None:
        active_search_paths: list[Path] = []
        if DEFAULT_TEMPLATES_DIR.exists():
            active_search_paths.append(DEFAULT_TEMPLATES_DIR)
        _DEFAULT_RENDERER = GolemRenderer(
            embedded=True,
            search_paths=active_search_paths,
            highlighter=make_highlighter(),
            view_providers=[_listing_view_provider],
        )
    return _DEFAULT_RENDERER


class GolemRenderer(asciidoctype.AsciiDoctypeRenderer):
    """AsciiDoctypeRenderer subclass with Golem-specific multi-view extensions."""

    def get_listing_roles(self, node: Node) -> list[str]:
        """Extract and sanitize role identifiers for listing badges.

        Filters role attributes to permit only safe alphanumeric characters,
        hyphens, and underscores to prevent CSS/HTML injection.
        """
        if not isinstance(node, Node):
            return []
        raw_roles = node.roles
        if not raw_roles:
            return []

        sanitized: list[str] = []
        for r in raw_roles:
            cleaned = re.sub(r"[^a-zA-Z0-9_-]", "", r)
            if cleaned and cleaned not in sanitized:
                sanitized.append(cleaned)
        return sanitized

    def sanitize_css_classes(self, raw_classes: Any) -> str:
        """Sanitize space-separated CSS class tokens to safe alphanumeric/hyphen/underscore names."""
        if not isinstance(raw_classes, str):
            return ""
        cleaned: list[str] = []
        for part in raw_classes.split():
            token = re.sub(r"[^a-zA-Z0-9_-]", "", part)
            if token and token not in cleaned:
                cleaned.append(token)
        return " ".join(cleaned)

    @asciidoctype.trusted_markup
    def render_view_content(self, view: ViewSpec) -> str:
        """Render raw HTML content for a validated derived view tab."""
        if not isinstance(view, ViewSpec):
            raise TypeError(f"Expected ViewSpec, got {type(view).__name__}")
        if view.content_type == "text":
            return html.escape(view.content)
        return view.content

    @asciidoctype.trusted_markup
    def render_signature_html(self, node: Node) -> str:
        """Return pre-tokenised signature HTML for ``apidoc-signature`` nodes."""
        if not isinstance(node, Node):
            return ""
        return str(node.attributes.get("signature_html", ""))

    @asciidoctype.trusted_markup
    def render(self, node: Node, context: dict[str, Any] | None = None) -> str:
        """Render *node* without mutating it in place.

        Supplies deterministic slugged section IDs and ``.html`` interdocument
        xref targets via shallow copies when rendering unresolved standalone nodes.
        """
        effective_node = node
        if isinstance(node, Section) and not node.id and node.title is not None:
            title_str = node.title.plain_text
            if title_str:
                effective_node = copy.copy(node)
                effective_node.attributes = dict(node.attributes)
                effective_node.id = _slugify(title_str)
        elif isinstance(node, Ref) and node.variant == "xref" and isinstance(node.target, str):
            rewritten = _rewrite_adoc_xref_target(node.target)
            if rewritten != node.target:
                effective_node = copy.copy(node)
                effective_node.target = rewritten

        if effective_node is not node:
            visited: set[int] = set(context.get("_visited", ())) if context else set()
            if id(node) in visited:
                raise asciidoctype.AsciiDoctypeRenderingError(
                    "Recursion depth limit exceeded / Cycle detected in ASG structure.",
                    node=node,
                )
            visited.add(id(node))
            context = {**(context or {}), "_visited": visited}

        return super().render(effective_node, context=context)


def _resolve_renderer(
    search_paths: Sequence[Path | str] | Path | str | None = None,
    highlighter: Callable[[str, str], str | None] | None = None,
    plugin_search_paths: Sequence[Path | str] | Path | str | None = None,
    *,
    strict_security: bool = False,
    strict_nodes: bool = False,
    validate_templates: bool = True,
) -> GolemRenderer:
    """Return the cached default `GolemRenderer` or build one for custom options."""
    if isinstance(search_paths, (str, Path)):
        search_paths = [search_paths]
    if isinstance(plugin_search_paths, (str, Path)):
        plugin_search_paths = [plugin_search_paths]

    is_default_search_paths = (
        search_paths is None or (len(search_paths) == 1 and Path(search_paths[0]).resolve() == DEFAULT_TEMPLATES_DIR.resolve())
    ) and not plugin_search_paths
    if (
        is_default_search_paths
        and highlighter is None
        and not strict_security
        and not strict_nodes
        and (validate_templates or _DEFAULT_RENDERER is not None)
    ):
        return _get_default_renderer()

    active_highlighter = highlighter if highlighter is not None else make_highlighter()
    active_search_paths: list[Path] = [Path(p) for p in search_paths] if search_paths else []
    active_plugin_paths: list[Path] = [Path(p) for p in plugin_search_paths] if plugin_search_paths else []
    if DEFAULT_TEMPLATES_DIR.exists():
        default_resolved = DEFAULT_TEMPLATES_DIR.resolve()
        if default_resolved not in {p.resolve() for p in active_search_paths} and default_resolved not in {
            p.resolve() for p in active_plugin_paths
        }:
            active_plugin_paths.append(DEFAULT_TEMPLATES_DIR)

    def _vp(node: Node, ctx: Mapping[str, Any] | None = None) -> list[ViewSpec]:
        _ = ctx
        return extract_listing_views(
            node,
            highlighter=active_highlighter,
            renderer=functools.partial(render_body, validate_templates=validate_templates),
        )

    return GolemRenderer(
        embedded=True,
        search_paths=active_search_paths,
        plugin_search_paths=active_plugin_paths,
        highlighter=active_highlighter,
        strict_security=strict_security,
        strict_nodes=strict_nodes,
        validate_templates=validate_templates,
        view_providers=[_vp],
    )


def render_body(
    asg_root: Node,
    search_paths: Sequence[Path | str] | Path | str | None = None,
    highlighter: Callable[[str, str], str | None] | None = None,
    plugin_search_paths: Sequence[Path | str] | Path | str | None = None,
    *,
    strict_security: bool = False,
    strict_nodes: bool = False,
    validate_templates: bool = True,
    context: dict[str, Any] | None = None,
) -> str:
    """Render a typed `Node` structure into static HTML5 markup without mutating it.

    Accepts an `asciidoctrine.nodes.Node` instance and translates the node structure into
    HTML5 markup via `GolemRenderer`. Unresolved section IDs and interdocument `.adoc`
    xref targets are normalized non-destructively during rendering for standalone callers;
    `BuildEngine` normalizes them earlier during semantic resolution.

    When rendering a root `Document` node, individual child blocks are rendered sequentially
    and any collected document footnotes (`FootnoteEntry`) are compiled into a trailing
    `<div id="footnotes">` block with backlinking anchor tags. For non-document nodes or
    fragments, the node is rendered directly.

    [parameters]
    `asg_root` (Node):: Typed AST/ASG `Node` representation of the document or fragment.
    `search_paths` (Sequence[Path | str] | Path | str | None, optional):: Optional sequence or scalar directory path containing custom Chameleon template overrides. Defaults to including `src/golem/templates/default`.
    `highlighter` (Callable[[str, str], str | None] | None, optional):: Optional syntax highlighter callable. Defaults to default Fired Clay Pygments highlighter.
    `plugin_search_paths` (Sequence[Path | str] | Path | str | None, optional):: Optional plugin template directories.
    `strict_security` (bool, optional):: Enforce strict template security checks. Defaults to `False`.
    `strict_nodes` (bool, optional):: Raise on unknown node types without templates. Defaults to `False`.
    `validate_templates` (bool, optional):: Audit template search paths during renderer initialization. Defaults to `True`; `BuildEngine` passes `False` after running its per-build audit.
    `context` (dict[str, Any] | None, optional):: Optional template context dictionary (e.g., `static_url_prefix`).

    [returns]
    `str`:: Rendered HTML5 markup string.

    [raises]
    `TypeError`:: If `asg_root` is not an `asciidoctrine.nodes.Node` instance.
    """
    if not isinstance(asg_root, Node):
        raise TypeError(f"Expected Node, got {type(asg_root).__name__}")

    renderer = _resolve_renderer(
        search_paths=search_paths,
        highlighter=highlighter,
        plugin_search_paths=plugin_search_paths,
        strict_security=strict_security,
        strict_nodes=strict_nodes,
        validate_templates=validate_templates,
    )

    shared_ctx: dict[str, Any] = dict(context) if context else {}
    shared_ctx.setdefault("_listing_uid_state", {"map": {}, "seq": 0})
    shared_ctx["_validate_templates"] = validate_templates

    return renderer.render(asg_root, context=shared_ctx)


_ADOC_EXTENSIONS = (".asciidoc", ".adoc", ".asc", ".ad")


def _rewrite_adoc_xref_target(target: str) -> str:
    """Return *target* with an interdocument AsciiDoc path rewritten to ``.html``."""
    if "://" not in target:
        path_part, sep, frag = target.partition("#")
        lower_path = path_part.lower()
        for ext in _ADOC_EXTENSIONS:
            if lower_path.endswith(ext):
                new_path = path_part[: -len(ext)] + ".html"
                return f"{new_path}{sep}{frag}" if sep else new_path
    return target


def generate_toc_html(
    asg_root: Node,
    *,
    max_depth: int | None = None,
    search_paths: Sequence[Path | str] | Path | str | None = None,
    plugin_search_paths: Sequence[Path | str] | Path | str | None = None,
    strict_security: bool = False,
    validate_templates: bool = True,
) -> str:
    """Render an auto-escaped Table of Contents HTML tree for *asg_root*.

    Delegates outline extraction to ``asciidoctrine.extract_outline()`` and
    template rendering to ``GolemRenderer.render_toc()`` (using Golem's
    default ``toc.html`` theme template, which supports optional symbol-glyph
    badges while auto-escaping all titles, IDs, and attributes).

    [parameters]
    `asg_root` (Node):: Typed `Node` representation of the document.
    `max_depth` (int | None, optional):: Maximum outline depth relative to the first section's level (`base_level`).
    `search_paths` (Sequence[Path | str] | Path | str | None, optional):: Optional custom template override directories.
    `plugin_search_paths` (Sequence[Path | str] | Path | str | None, optional):: Optional plugin template directories.
    `strict_security` (bool, optional):: Enforce strict template security checks. Defaults to `False`.
    `validate_templates` (bool, optional):: Audit template search paths during renderer initialization. Defaults to `True`.

    [returns]
    `str`:: Rendered HTML5 Table of Contents markup, or an empty string if no sections exist.
    """
    if not isinstance(asg_root, Node):
        raise TypeError(f"Expected Node, got {type(asg_root).__name__}")

    renderer = _resolve_renderer(
        search_paths=search_paths,
        plugin_search_paths=plugin_search_paths,
        strict_security=strict_security,
        validate_templates=validate_templates,
    )
    return renderer.render_toc(asg_root, max_depth=max_depth)


def collect_node_types(asg_root: Node) -> list[str]:
    """Extract all unique `Node` names found in a document or node tree.

    Recursively walks all child collections, titles, document headers, and footnotes
    on a `Node` tree to collect every distinct node type name.

    [parameters]
    `asg_root` (Node):: Typed `Node` tree to inspect.

    [returns]
    `list[str]`:: Sorted list of unique lowercase node type names present in the tree.
    """
    if not isinstance(asg_root, Node):
        raise TypeError(f"Expected Node, got {type(asg_root).__name__}")

    node_types: set[str] = set()
    for node in asg_root.walk():
        name = node.name
        if name:
            node_types.add(name.lower())
            if isinstance(node, ExtensionBlock) and node.kind:
                node_types.add(node.kind.lower())
            elif name.lower() == "extension":
                kind = getattr(node, "kind", None)
                if isinstance(kind, str) and kind:
                    node_types.add(kind.lower())
    return sorted(node_types)
