"""Provide static HTML rendering and Table of Contents generation for Golem.

== Rendering Pipeline

Golem's rendering pipeline converts structured document models (either raw
`asciidoctrine` AST nodes or resolved ASG dictionaries) into semantic HTML5 markup:

1. Section ID Normalization:: Ensures every section heading possesses a unique,
   deterministic slug identifier for stable anchor linking (`_ensure_section_ids`).
2. Template Delegation:: Delegates AST/ASG node translation directly to
   `asciidoctype.AsciiDoctypeRenderer`, supporting custom template search paths
   for layout and block component overrides.
3. Document & Footnote Assembly:: For root `document` nodes, sequentially renders
   top-level block nodes and generates a dedicated HTML5 `<div id="footnotes">`
   section containing backlinked footnote references.
4. Node Type Discovery:: Scans node trees to discover active node types (`collect_node_types`),
   enabling fine-grained cache invalidation and template mapping.

== AsciiDoctype Integration

Document and block translation delegates to `asciidoctype.AsciiDoctypeRenderer`.
Custom template directories can be passed via `search_paths` to override default
template mappings for specific AsciiDoc AST/ASG node types (such as paragraphs, listings,
admonitions, and tables).

== Table of Contents (TOC) Extraction

Table of Contents generation (`generate_toc_html`) traverses document sections,
normalizes headings using slugified anchor targets, and constructs a nested `<nav class="toc">`
HTML structure that mirrors the hierarchical document outline.
"""

import re
from pathlib import Path
from collections.abc import Callable, Sequence
from typing import Any
import asciidoctype
from asciidoctrine import extract_plain_text
from asciidoctrine.nodes import Node
from golem.highlighting import make_highlighter
from golem.metadata import slugify as _slugify
from golem.views import extract_listing_views


DEFAULT_TEMPLATES_DIR: Path = Path(__file__).parent / "templates" / "default"
_DEFAULT_RENDERER: "GolemRenderer | None" = None


def _listing_view_provider(node: dict[str, Any], ctx: dict[str, Any] | None = None) -> list[dict[str, str]]:
    """``asciidoctype`` ``ViewProvider`` adapter for Golem derived listing views."""
    return extract_listing_views(node, highlighter=make_highlighter(), renderer=render_body)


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

    def get_listing_roles(self, node: dict[str, Any]) -> list[str]:
        """Extract and sanitize role identifiers for listing badges.

        Filters role attributes to permit only safe alphanumeric characters,
        hyphens, and underscores to prevent CSS/HTML injection.
        """
        if not isinstance(node, dict):
            return []
        attrs = node.get("attributes")
        role_attr = attrs.get("role") if isinstance(attrs, dict) else node.get("role")
        if not role_attr:
            return []
        if isinstance(role_attr, str):
            raw_roles = role_attr.split()
        elif isinstance(role_attr, (list, tuple, set)):
            raw_roles = [str(r) for r in role_attr]
        else:
            raw_roles = [str(role_attr)]

        sanitized: list[str] = []
        for r in raw_roles:
            cleaned = re.sub(r"[^a-zA-Z0-9_-]", "", r)
            if cleaned and cleaned not in sanitized:
                sanitized.append(cleaned)
        return sanitized

    @asciidoctype.trusted_markup
    def render_view_content(self, view: dict[str, Any]) -> str:
        """Render raw HTML content for a validated derived view tab."""
        return str(view.get("content", ""))

    @asciidoctype.trusted_markup
    def render_signature_html(self, node: dict[str, Any]) -> str:
        """Return pre-tokenised signature HTML for ``apidoc-signature`` nodes."""
        if not isinstance(node, dict):
            return ""
        return str(node.get("attributes", {}).get("signature_html", ""))


def render_body(
    asg_root: Node | dict[str, Any],
    search_paths: Sequence[Path | str] | Path | str | None = None,
    highlighter: Callable[[str, str], str | None] | None = None,
    plugin_search_paths: Sequence[Path | str] | Path | str | None = None,
) -> str:
    """Render an ASG dictionary or AST Node structure into static HTML5 markup.

    Accepts an `asciidoctrine.nodes.Node` instance or an Abstract Semantic Graph (ASG)
    dictionary, ensures all contained sections possess deterministic slug IDs, and translates
    the node structure into HTML5 markup via `asciidoctype.AsciiDoctypeRenderer`.

    When rendering a root `document` node, individual child blocks are rendered sequentially
    and any collected document footnotes are compiled into a trailing `<div id="footnotes">`
    block with backlinking anchor tags. For non-document nodes or fragments, the node is
    rendered directly.

    [parameters]
    `asg_root` (Node | dict[str, Any]):: AST Node or ASG dictionary representation of the document or fragment.
    `search_paths` (Sequence[Path | str] | Path | str | None, optional):: Optional sequence or scalar directory path containing custom Chameleon template overrides. Defaults to including `src/golem/templates/default`.
    `highlighter` (Callable[[str, str], str | None] | None, optional):: Optional syntax highlighter callable. Defaults to default Fired Clay Pygments highlighter.

    [returns]
    `str`:: Rendered HTML5 markup string.

    [raises]
    `TypeError`:: If `asg_root` is neither an AST `Node` nor a `dict`.
    """
    if isinstance(search_paths, (str, Path)):
        search_paths = [search_paths]
    if isinstance(plugin_search_paths, (str, Path)):
        plugin_search_paths = [plugin_search_paths]

    if hasattr(asg_root, "to_dict"):
        node_dict = asg_root.to_dict()
    elif isinstance(asg_root, dict):
        node_dict = asg_root
    else:
        raise TypeError(f"Expected Node or dict, got {type(asg_root).__name__}")

    _ensure_section_ids(node_dict)
    _rewrite_adoc_xrefs(node_dict)

    is_default_search_paths = (
        search_paths is None or (len(search_paths) == 1 and Path(search_paths[0]).resolve() == DEFAULT_TEMPLATES_DIR.resolve())
    ) and not plugin_search_paths
    if is_default_search_paths and highlighter is None:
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

        def _vp(node: dict[str, Any], ctx: dict[str, Any] | None = None) -> list[dict[str, str]]:
            return extract_listing_views(node, highlighter=active_highlighter, renderer=render_body)

        renderer = GolemRenderer(
            search_paths=active_search_paths,
            plugin_search_paths=active_plugin_paths,
            highlighter=active_highlighter,
            view_providers=[_vp],
        )

    if node_dict.get("name") == "document":
        blocks = node_dict.get("blocks", [])
        shared_ctx: dict[str, Any] = {"_listing_uid_state": {"map": {}, "seq": 0}}
        rendered_blocks = [
            renderer.render(block, context=shared_ctx)
            for block in blocks
            if not (isinstance(block, dict) and block.get("name") in ("attributes", "attribute_entry"))
        ]
        footnotes = node_dict.get("footnotes", [])
        if footnotes:
            fn_parts = ['<div id="footnotes">\n  <hr />']
            for fn in footnotes:
                fn_num = fn.get("index", fn.get("number", ""))
                fn_id = fn.get("id") or fn_num
                if fn.get("inlines"):
                    fn_content = "".join(renderer.render(inl) for inl in fn["inlines"])
                else:
                    fn_content = str(fn.get("text", fn.get("value", "")))
                fn_parts.append(
                    f'  <div class="footnote" id="_footnotedef_{fn_num}">\n'
                    f'    <a href="#_footnote_{fn_id}">{fn_num}</a>. {fn_content}\n'
                    f"  </div>"
                )
            fn_parts.append("</div>")
            rendered_blocks.append("\n".join(fn_parts))
        return "\n".join(rendered_blocks)
    return renderer.render(node_dict)


def _rewrite_adoc_xrefs(node: Any) -> None:
    """Recursively rewrite interdocument ``.adoc`` xref targets to ``.html``.

    Preserves URLs containing ``://`` and any trailing ``#anchor`` fragment.
    """
    if isinstance(node, dict):
        if node.get("name") == "ref" and node.get("variant") == "xref":
            target = node.get("target")
            if isinstance(target, str) and "://" not in target:
                path_part, sep, frag = target.partition("#")
                if path_part.lower().endswith(".adoc"):
                    new_path = path_part[:-5] + ".html"
                    node["target"] = f"{new_path}{sep}{frag}" if sep else new_path
        for val in node.values():
            if isinstance(val, (dict, list)):
                _rewrite_adoc_xrefs(val)
    elif isinstance(node, list):
        for item in node:
            if isinstance(item, (dict, list)):
                _rewrite_adoc_xrefs(item)


def _ensure_section_ids(node: Any) -> None:
    """Recursively ensure every section node has an id attribute based on its title.

    Traverses an AST Node, ASG dictionary, or collection of nodes in-place. When a `section`
    node without an existing `id` attribute is encountered, its title text is extracted
    via `extract_plain_text` and converted into a slugified identifier via `_slugify`.

    NOTE: Modifies node attribute dictionaries or object attributes in-place.

    [parameters]
    `node` (Any):: AST Node, ASG dictionary, list of nodes, or nested node tree to process.
    """
    if not node:
        return
    if isinstance(node, list):
        for item in node:
            _ensure_section_ids(item)
        return
    if isinstance(node, dict):
        if node.get("name") == "section":
            attrs = node.setdefault("attributes", {})
            if isinstance(attrs, dict) and not attrs.get("id"):
                title_nodes = node.get("title", [])
                title_str = extract_plain_text(title_nodes)
                if title_str:
                    attrs["id"] = _slugify(title_str)
        for key in ("blocks", "children", "items"):
            if key in node and isinstance(node[key], list):
                for child in node[key]:
                    _ensure_section_ids(child)
        return

    name = getattr(node, "name", "") or node.__class__.__name__.lower()
    if name == "section":
        attrs = getattr(node, "attributes", None)
        if isinstance(attrs, dict) and not attrs.get("id"):
            title_nodes = getattr(node, "title", [])
            title_str = extract_plain_text(title_nodes)
            if title_str:
                attrs["id"] = _slugify(title_str)
    if hasattr(node, "blocks") and node.blocks:
        for child in node.blocks:
            _ensure_section_ids(child)
    elif hasattr(node, "children") and node.children:
        for child in node.children:
            _ensure_section_ids(child)
    elif hasattr(node, "items") and node.items:
        for child in node.items:
            _ensure_section_ids(child)


def _collect_sections(node: Any, sections: list) -> None:
    """Recursively traverse node trees and collect section elements.

    Traverses an AST Node, ASG dictionary, or list structure in document order,
    identifying all `section` elements across blocks, children, items, and collections,
    and appending them to the provided accumulator list.

    [parameters]
    `node` (Any):: AST Node, ASG dictionary, or list representing the root or branch of the node tree.
    `sections` (list[Any]):: Mutable list to which encountered section nodes are appended.
    """
    if not node:
        return
    if isinstance(node, list):
        for item in node:
            _collect_sections(item, sections)
        return
    if isinstance(node, dict):
        if node.get("name") == "section":
            sections.append(node)
        for key in ("blocks", "children", "items"):
            if key in node and isinstance(node[key], list):
                for child in node[key]:
                    _collect_sections(child, sections)
        return

    name = getattr(node, "name", "") or node.__class__.__name__.lower()
    if name == "section":
        sections.append(node)
    if hasattr(node, "blocks") and node.blocks:
        for child in node.blocks:
            _collect_sections(child, sections)
    elif hasattr(node, "children") and node.children:
        for child in node.children:
            _collect_sections(child, sections)
    elif hasattr(node, "items") and node.items:
        for child in node.items:
            _collect_sections(child, sections)
    elif hasattr(node, "get_child_collections"):
        for collection in node.get_child_collections().values():
            for child in collection:
                _collect_sections(child, sections)


def generate_toc_html(asg_root: Node | dict[str, Any]) -> str:
    """Traverse sections in ASG dictionaries or AST nodes and build a clean Table of Contents HTML navigation tree.

    Recursively discovers all sections within the document tree, ensures section anchor IDs
    are populated, and constructs a structured HTML5 `<nav class="toc">` element containing
    nested unordered lists (`<ul class="toc-list">`, `<ul class="toc-level-N">`) reflecting
    the document's hierarchical section depth.

    If no sections are found in the document, an empty string is returned.

    [parameters]
    `asg_root` (Node | dict[str, Any]):: AST Node or ASG dictionary representation of the document.

    [returns]
    `str`:: Rendered HTML5 Table of Contents markup, or an empty string if no sections exist.
    """
    _ensure_section_ids(asg_root)
    sections: list[Any] = []
    _collect_sections(asg_root, sections)
    if not sections:
        return ""

    base_level = sections[0].get("level", 1) if isinstance(sections[0], dict) else getattr(sections[0], "level", 1)
    toc_parts: list[str] = ['<nav class="toc">\n<ul class="toc-list">\n']
    current_level = base_level
    first = True

    for sec in sections:
        if isinstance(sec, dict):
            level = sec.get("level", 1)
            title_nodes = sec.get("title", [])
            attrs = sec.get("attributes", {})
            anchor_id = attrs.get("id") if isinstance(attrs, dict) else None
        else:
            level = getattr(sec, "level", 1)
            title_nodes = getattr(sec, "title", [])
            attrs = getattr(sec, "attributes", {})
            anchor_id = attrs.get("id") if isinstance(attrs, dict) else None

        title_str = extract_plain_text(title_nodes)
        if not anchor_id:
            anchor_id = _slugify(title_str)

        if level < base_level:
            level = base_level

        # Extract glyph if present
        glyph_html = ""
        if isinstance(sec, dict):
            attrs = sec.get("attributes", {})
        else:
            attrs = getattr(sec, "attributes", {})
        glyph = attrs.get("glyph") if isinstance(attrs, dict) else None
        if glyph:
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


def collect_node_types(asg_root: Node | dict[str, Any]) -> list[str]:
    """Extract all unique AST and ASG node names found in a document or node tree.

    Recursively walks all branches of an AST Node or ASG dictionary tree—including blocks,
    children, items, inlines, title nodes, table rows, cells, headers, and footnotes—to collect
    every distinct node type name.

    The resulting list of node type names is used by the build engine to map template
    dependencies and determine granular cache invalidation triggers.

    [parameters]
    `asg_root` (Node | dict[str, Any]):: AST Node or ASG dictionary tree to inspect.

    [returns]
    `list[str]`:: Sorted list of unique lowercase node type names present in the tree.
    """
    node_types: set[str] = set()
    visited: set[int] = set()

    def _traverse(node: Any) -> None:
        if not node:
            return
        if isinstance(node, list):
            for item in node:
                _traverse(item)
            return
        node_id = id(node)
        if node_id in visited:
            return
        visited.add(node_id)

        if isinstance(node, dict):
            name = node.get("name")
            if name and isinstance(name, str):
                node_types.add(name.lower())
                if name.lower() == "extension":
                    kind = node.get("kind")
                    if kind and isinstance(kind, str):
                        node_types.add(kind.lower())
            for key in ("blocks", "children", "items", "inlines", "title", "rows", "cells", "footnotes", "header"):
                if key in node and node[key] is not None:
                    _traverse(node[key])
            return

        name = getattr(node, "name", "") or (node.__class__.__name__.lower() if hasattr(node, "__class__") else "")
        if name and isinstance(name, str):
            node_types.add(name.lower())
            if name.lower() == "extension":
                kind = getattr(node, "kind", None)
                if kind and isinstance(kind, str):
                    node_types.add(kind.lower())

        if hasattr(node, "get_child_collections"):
            try:
                collections = node.get_child_collections()
                if isinstance(collections, dict):
                    for collection in collections.values():
                        _traverse(collection)
                    for extra in ("title", "footnotes", "header"):
                        val = getattr(node, extra, None)
                        if val is not None:
                            _traverse(val)
                    return
            except Exception:
                pass

        for attr in ("blocks", "children", "items", "inlines", "title", "rows", "cells", "footnotes", "header"):
            if hasattr(node, attr):
                val = getattr(node, attr)
                if val is not None:
                    _traverse(val)

    _traverse(asg_root)
    return sorted(node_types)
