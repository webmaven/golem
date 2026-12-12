"""Pure rendering primitives shared across the AsciiDoc API doc generator.

These constants and module-level helpers used to live directly in
:mod:`golem.plugins.apidoc.core.api`. They were moved here so that
:class:`golem.plugins.apidoc.core.api.AsciiDocApi` can focus on orchestration and
node assembly while the rendering primitives stay independently importable and
testable.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from typing import Any, Literal, cast
from collections.abc import Sequence

from asciidoctrine import extract_plain_text
from asciidoctrine.nodes import Node
from asciidoctrine.serializer import serialize_to_asciidoc


_HEADING_RE = re.compile(r"^(=+)( )", re.MULTILINE)

# Block types that always carry an example, regardless of any role.
_EXAMPLE_BLOCKS = frozenset({"listing", "example"})

# Dual-coding glyph badges (#19): Griffe kind -> (letter, CSS class, aria-label).
GLYPH_MAP: dict[str, tuple[str, str, str]] = {
    "class": ("C", "glyph-class", "Class"),
    "function": ("F", "glyph-function", "Function"),
    "method": ("M", "glyph-method", "Method"),
    "attribute": ("V", "glyph-constant", "Variable"),
}

# Refinements layered on top of the kind map for classes.
_GLYPH_EXCEPTION = ("X", "glyph-exception", "Exception")
_GLYPH_INTERFACE = ("I", "glyph-interface", "Interface")
_GLYPH_TYPE = ("T", "glyph-type", "Type")

_DECORATOR_RE = re.compile(r"^\s*@([A-Za-z_][\w.]*)", re.MULTILINE)

# Docstring styles golem accepts. Everything except `asciidoc` is delegated to
# asciidocstring's Griffe bridge.
DocstringStyle = Literal["asciidoc", "auto", "google", "numpy", "sphinx"]
_SUPPORTED_STYLES: frozenset[str] = frozenset({"asciidoc", "auto", "google", "numpy", "sphinx"})
# Styles asciidocstring's Griffe bridge accepts. `asciidoc` is native and must not
# be forwarded, so it is deliberately absent.
BridgeStyle = Literal["auto", "google", "numpy", "sphinx"]
# Block names that carry a deprecation's own text rather than its version label.
_DEPRECATED_LABELS: frozenset[str] = frozenset({"admonition"})

# Docstrings whose cleaned content spans more than this many rows are auto-collapsed
# into a collapsible <details> element when emitted as object documentation.
# This only applies to source drawers (sources.py); member-level docstrings are now
# always rendered inline.
_MAX_COLLAPSED_DOCSTRING_ROWS = 3
# One-line collapsed-state label substituted for docstrings longer than the
# collapse threshold inside source listings (source drawers). The label carries
# the collapsed line count; the state-driven disclosure chevron marks the folded
# vs. expanded state, so no bespoke +/- toggle affordance is needed.
_COLLAPSED_DOCSTRING_MARKER_TEMPLATE = "Docstring ({count} lines)"

# The aliases golem accepts for each semantic docstring section. Mirrors the set
# asciidocstring recognises, so golem can classify a block the same way it does.
_SECTION_ALIASES: dict[str, str] = {
    "parameters": "parameters",
    "params": "parameters",
    "args": "parameters",
    "arguments": "parameters",
    "parameter": "parameters",
    "attributes": "attributes",
    "attribute": "attributes",
    "attrs": "attributes",
    "returns": "returns",
    "return": "returns",
    "yields": "yields",
    "yield": "yields",
    "receives": "receives",
    "receive": "receives",
    "raises": "raises",
    "raise": "raises",
    "exceptions": "raises",
    "exception": "raises",
    "warns": "warns",
    "warn": "warns",
    "warnings": "warns",
    "warning": "warns",
    "examples": "examples",
    "example": "examples",
    "deprecated": "deprecated",
    "deprecation": "deprecated",
}


def _shift_headings(text: str, offset: int) -> str:
    """Shift every AsciiDoc heading in *text* down by *offset* levels.

    Also pins each shifted heading to an explicit `absolute-level` so a docstring
    opened with `=== Title` cannot produce a second document-root heading when the
    docstring is spliced inside a document that already has a root heading.
    """
    if offset <= 0:
        return text

    matches = list(_HEADING_RE.finditer(text))
    if not matches:
        return text

    min_eq = min(len(m.group(1)) for m in matches)

    def _bump(m: re.Match[str]) -> str:
        eq_count = len(m.group(1))
        rel_depth = eq_count - min_eq
        abs_level = min(6, max(1, offset + 1 + rel_depth))
        new_equals = "=" * (eq_count + offset)
        return f"[absolute-level={abs_level}]\n{new_equals}{m.group(2)}"

    return _HEADING_RE.sub(_bump, text)


def _attributes(node: Any) -> dict[str, Any]:
    """Return a node's attribute map, tolerating missing or non-dict values."""
    attributes = getattr(node, "attributes", None)
    return attributes if isinstance(attributes, dict) else {}


def _inline_text(node: Any) -> str:
    """Return the plain text carried by an inline node."""
    if isinstance(node, str):
        return node
    return str(getattr(node, "value", "") or "")


def _node_text(node: Any) -> str:
    """Return the plain text carried by any node, descending into children."""
    if isinstance(node, str):
        return node
    res = extract_plain_text(node)
    if res:
        return res
    value = getattr(node, "value", None)
    if isinstance(value, str):
        return value
    for collection in (getattr(node, "inlines", None), getattr(node, "terms", None)):
        if collection:
            return "".join(_inline_text(child) for child in collection)
    blocks = getattr(node, "blocks", None)
    if blocks:
        return "\n\n".join(_node_text(child) for child in blocks)
    title = getattr(node, "title", None)
    if title is not None:
        return _node_text(title)
    return ""


def _slugify_name(text: str) -> str:
    """Slugify a symbol name for use as a fragment anchor.

    Lowercases, collapses non-alphanumeric runs to a single hyphen, and strips
    leading/trailing hyphens. Mirrors `golem.renderer._slugify` but lives here so
    the apidoc plugin does not import the renderer (avoiding a circular import).
    """
    s = text.lower().strip()
    s = re.sub(r"[^a-z0-9]+", "-", s)
    return s.strip("-")


def _iter_nodes(node: Any) -> Iterator[Any]:
    """Yield *node* and every descendant node, depth first."""
    if not hasattr(node, "get_child_collections"):
        return
    yield node
    for collection in getattr(node, "get_child_collections")().values():
        for child in collection:
            yield from _iter_nodes(child)


def _nodes_to_adoc(nodes: Sequence[Any] | Any) -> str:
    """Serialize rendered ASG nodes back into an AsciiDoc source string.

    The ``render_*`` entry points return structured ASG nodes — a ``Section`` for
    single symbols, a sequence of blocks for modules — rather than AsciiDoc text. Text
    consumers (``.adoc`` file writers, doctest tooling, callers asserting on rendered
    markup) need plain AsciiDoc source, so the nodes are serialized back through the
    asciidoctrine AST.

    `nodes`:: A sequence of rendered nodes, or a single rendered node.
    """
    items: list[Any] = (
        [cast(Node, node) for node in nodes if node is not None]
        if isinstance(nodes, Sequence) and not isinstance(nodes, Node)
        else [nodes]
    )
    parts: list[str] = []
    for item in items:
        text = serialize_to_asciidoc(item).strip()
        if text:
            parts.append(text)
    return "\n\n".join(part.strip("\n") for part in parts if part.strip())


def _semantic_role(node: Any) -> str:
    """Return the semantic section a block represents, or an empty string.

    Mirrors asciidocstring's own resolution order: role, style, first positional
    attribute, then the block title.
    """
    if hasattr(node, "markers"):
        for m in node.markers:
            text = m.strip().lower()
            if text in _SECTION_ALIASES:
                return _SECTION_ALIASES[text]

    attributes = _attributes(node)
    candidates = [
        attributes.get("role"),
        attributes.get("style"),
        attributes.get("1"),
    ]
    title = getattr(node, "title", None)
    if title is not None:
        candidates.append(_node_text(title))
    for candidate in candidates:
        text = str(candidate or "").strip().lower()
        if text in _SECTION_ALIASES:
            return _SECTION_ALIASES[text]
    return ""


def _short_description(member: Any) -> str:
    """Return the first line of *member*'s docstring description, or an empty string."""
    docstring = getattr(member, "docstring", None)
    if docstring is None:
        return ""
    description = getattr(docstring, "description", None)
    if not description:
        return ""
    first = description[0]
    value = getattr(first, "value", "") or ""
    return str(value).strip().split("\n")[0][:140]
