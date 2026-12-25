"""Provide static HTML rendering and Table of Contents generation for Golem.

== Rendering Pipeline

Golem's rendering pipeline converts structured `asciidoctrine.nodes.Node` document
models into semantic HTML5 markup:

1. Section ID Normalization:: Ensures every section heading possesses a unique,
   deterministic slug identifier for stable anchor linking (`_ensure_section_ids`).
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
from asciidoctrine import FootnoteEntry
from asciidoctrine.nodes import AttributeEntry, Document, ExtensionBlock, Node, Ref, Section
from golem.highlighting import make_highlighter
from golem.metadata import slugify as _slugify
from golem.views import extract_listing_views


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
        renderer = _get_default_renderer()
    else:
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

        renderer = GolemRenderer(
            search_paths=active_search_paths,
            plugin_search_paths=active_plugin_paths,
            highlighter=active_highlighter,
            strict_security=strict_security,
            strict_nodes=strict_nodes,
            validate_templates=validate_templates,
            view_providers=[_vp],
        )

    shared_ctx: dict[str, Any] = dict(context) if context else {}
    shared_ctx.setdefault("_listing_uid_state", {"map": {}, "seq": 0})
    shared_ctx["_validate_templates"] = validate_templates

    if isinstance(asg_root, Document):
        rendered_blocks = [
            renderer.render(block, context=shared_ctx)
            for block in asg_root.blocks
            if not isinstance(block, AttributeEntry) and block.name not in ("attributes", "attribute_entry")
        ]
        footnotes: list[FootnoteEntry] = asg_root.footnotes
        if footnotes:
            fn_parts = ['<div id="footnotes">\n  <hr />']
            for fn in footnotes:
                fn_num = fn.index
                fn_id = fn.id or fn_num
                fn_content = "".join(renderer.render(inl, context=shared_ctx) for inl in fn.inlines)
                fn_parts.append(
                    f'  <div class="footnote" id="_footnotedef_{fn_num}">\n'
                    f'    <a href="#_footnote_{fn_id}">{fn_num}</a>. {fn_content}\n'
                    f"  </div>"
                )
            fn_parts.append("</div>")
            rendered_blocks.append("\n".join(fn_parts))
        return "\n".join(rendered_blocks)
    return renderer.render(asg_root, context=shared_ctx)


def _rewrite_adoc_xref_target(target: str) -> str:
    """Return *target* with an interdocument ``.adoc`` path rewritten to ``.html``."""
    if "://" not in target:
        path_part, sep, frag = target.partition("#")
        if path_part.lower().endswith(".adoc"):
            new_path = path_part[:-5] + ".html"
            return f"{new_path}{sep}{frag}" if sep else new_path
    return target


def _rewrite_adoc_xrefs(node: Node) -> None:
    """Recursively rewrite interdocument ``.adoc`` xref targets to ``.html``.

    Preserves URLs containing ``://`` and any trailing ``#anchor`` fragment.
    """
    if not isinstance(node, Node):
        return
    for ref in node.find_all(Ref):
        if ref.variant == "xref" and isinstance(ref.target, str):
            rewritten = _rewrite_adoc_xref_target(ref.target)
            if rewritten != ref.target:
                ref.target = rewritten


def _ensure_section_ids(node: Node) -> None:
    """Recursively ensure every Section node has an id attribute based on its title.

    [parameters]
    `node` (Node):: Root `Node` tree to process in-place.
    """
    if not isinstance(node, Node):
        return
    for sec in node.find_all(Section):
        if not sec.id:
            title_str = sec.title.plain_text if sec.title is not None else ""
            if title_str:
                sec.id = _slugify(title_str)


def generate_toc_html(asg_root: Node) -> str:
    """Traverse `Section` nodes in a `Node` tree and build a Table of Contents HTML tree.

    [parameters]
    `asg_root` (Node):: Typed `Node` representation of the document.

    [returns]
    `str`:: Rendered HTML5 Table of Contents markup, or an empty string if no sections exist.
    """
    if not isinstance(asg_root, Node):
        raise TypeError(f"Expected Node, got {type(asg_root).__name__}")

    sections = asg_root.find_all(Section)
    if not sections:
        return ""

    base_level = sections[0].level
    toc_parts: list[str] = ['<nav class="toc">\n<ul class="toc-list">\n']
    current_level = base_level
    first = True

    for sec in sections:
        level = sec.level
        title_str = sec.title.plain_text if sec.title is not None else ""
        anchor_id = sec.id or _slugify(title_str)

        if level < base_level:
            level = base_level

        glyph_html = ""
        glyph = sec.attributes.get("glyph")
        if isinstance(glyph, dict):
            glyph_html = f'<span class="symbol-glyph small {glyph.get("css_class", "")}" aria-label="{glyph.get("label", "")}">{glyph.get("letter", "")}</span> '

        if first:
            toc_parts.append(f'  <li class="toc-item level-{level}"><a href="#{anchor_id}">{glyph_html}{title_str}</a>')
            first = False
        else:
            if level > current_level:
                while current_level < level:
                    toc_parts.append(f'\n  <ul class="toc-level-{current_level + 1}">\n')
                    current_level += 1
                toc_parts.append(f'  <li class="toc-item level-{level}"><a href="#{anchor_id}">{glyph_html}{title_str}</a>')
            elif level < current_level:
                while current_level > level:
                    toc_parts.append("</li>\n  </ul>\n")
                    current_level -= 1
                toc_parts.append(
                    f'</li>\n  <li class="toc-item level-{level}"><a href="#{anchor_id}">{glyph_html}{title_str}</a>'
                )
            else:
                toc_parts.append(
                    f'</li>\n  <li class="toc-item level-{level}"><a href="#{anchor_id}">{glyph_html}{title_str}</a>'
                )

    while current_level > base_level:
        toc_parts.append("</li>\n  </ul>\n")
        current_level -= 1
    toc_parts.append("</li>\n</ul>\n</nav>")
    return "".join(toc_parts)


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
    visited: set[int] = set()

    def _traverse(node: Node) -> None:
        node_id = id(node)
        if node_id in visited:
            return
        visited.add(node_id)

        name = node.name
        if name:
            node_types.add(name.lower())
            if isinstance(node, ExtensionBlock) and node.kind:
                node_types.add(node.kind.lower())
            elif name.lower() == "extension":
                kind = getattr(node, "kind", None)
                if isinstance(kind, str) and kind:
                    node_types.add(kind.lower())

        for collection in node.get_child_collections().values():
            for child in collection:
                _traverse(child)

        if node.title is not None:
            _traverse(node.title)

        if isinstance(node, Document):
            if node.header is not None:
                _traverse(node.header)
            for fn in node.footnotes:
                for inl in fn.inlines:
                    _traverse(inl)

    _traverse(asg_root)
    return sorted(node_types)
