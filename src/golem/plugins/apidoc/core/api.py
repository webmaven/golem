from __future__ import annotations

import logging
import re
import textwrap
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, ClassVar, Literal, Sequence, cast

import asciidocstring
import asciidoctrine
from asciidoctrine.serializer import serialize_to_asciidoc

# Module-level intersphinx inventory shared between generate_all_docs and
# _expand_macro_node (called from on_asg_created hook). The inventory is loaded
# by generate_all_docs and read by _expand_macro_node so that type popovers
# render correctly even when the macro transformer creates a new ApiDocApi.
_intersphinx_inventory: dict[str, dict[str, str]] = {}
from asciidoctrine.nodes import (
    Admonition,
    Collapsible,
    DescriptionList,
    DescriptionListItem,
    DescriptionListTerm,
    Listing,
    Node,
    Open,
    Paragraph,
    Ref,
    Section,
    Sidebar,
    Span,
    Text,
    Title,
)
import griffe

from .extractor import (
    create_griffe_loader,
    get_class_members,
    get_module_members,
    resolve_symbol,
    set_griffe_context,
    clear_griffe_context,
)

logger = logging.getLogger("golem.plugins.apidoc")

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
_BRIDGE_STYLES: frozenset[str] = frozenset({"auto", "google", "numpy", "sphinx"})
# Block names that carry a deprecation's own text rather than its version label.
_DEPRECATED_LABELS: frozenset[str] = frozenset({"admonition"})

# Docstrings whose cleaned content spans more than this many rows are auto-collapsed
# into a collapsible <details> element when emitted as object documentation.
_MAX_COLLAPSED_DOCSTRING_ROWS = 3
# One-line marker substituted for docstrings longer than the collapse threshold inside
# source listings (source drawers). The marker carries the collapsed affordance: an
# expanding `+` glyph, the collapsed line count and the word "docstring".
_COLLAPSED_DOCSTRING_MARKER_TEMPLATE = "[+ {count} line docstring]"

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


def _kind_label(member: Any) -> str:
    """Return a human-readable kind label for *member* (e.g. 'Type', 'Exception')."""
    kind = getattr(member, "kind", None)
    if kind is None:
        return ""
    kind_value = getattr(kind, "value", kind)
    if kind_value == "class":
        bases = AsciiDocApi._base_names(member)
        special = _class_kind_label(bases)
        if special is not None:
            return special
    return str(kind_value).capitalize()


def _class_kind_label(bases: set[str]) -> str | None:
    """Classify a class's base names into a special kind label.

    Returns 'Exception', 'Interface', or 'Type' when the class has a recognizable
    special base, otherwise None so callers fall back to the default 'Class' label.
    Mirrors the classification used by _symbol_glyph so popover kind labels match
    glyph badges exactly.
    """
    if bases & {"Exception", "BaseException"}:
        return "Exception"
    if "Protocol" in bases:
        return "Interface"
    if "TypedDict" in bases:
        return "Type"
    return None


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


@dataclass
class ApiGenOptions:
    """Configuration options for AsciiDoc API documentation generation."""

    docstring_style: str = "auto"
    depth: str = "all"
    include_private: bool = False
    include_special: bool = False
    heading_level_offset: int = 0
    extra_options: dict[str, str] = field(default_factory=dict)


class AsciiDocApi:
    """Standalone engine for extracting Python package structure and formatting it into AsciiDoc."""

    def __init__(
        self,
        search_paths: Sequence[str | Path] | None = None,
        options: ApiGenOptions | None = None,
        intersphinx_inventory: dict[str, dict[str, str]] | None = None,
    ) -> None:
        self.search_paths: list[str | Path] = list(search_paths) if search_paths is not None else []
        self.options: ApiGenOptions = options or ApiGenOptions()
        self._loader: griffe.GriffeLoader = create_griffe_loader(search_paths=self.search_paths)
        self.intersphinx_inventory: dict[str, dict[str, str]] = intersphinx_inventory or {}

    def load_package(self, package_name: str) -> griffe.Module:
        """Load a Python package or module using Griffe."""
        set_griffe_context(module_path=package_name, object_name=package_name)
        try:
            obj = self._loader.load(package_name)
            if not isinstance(obj, griffe.Module):
                raise TypeError(f"Loaded object for '{package_name}' is not a Module: {type(obj).__name__}")
            return obj
        finally:
            clear_griffe_context()

    def resolve_symbol(self, symbol_path: str) -> griffe.Object | griffe.Alias:
        """Resolve a fully qualified symbol path to a Griffe object or alias."""
        return resolve_symbol(self._loader, symbol_path)

    def render_symbol(self, symbol_path: str, depth: str | None = None) -> str:
        """Resolve and render any symbol (module, class, function, attribute) to AsciiDoc."""
        target_depth = depth if depth is not None else self.options.depth
        obj = self.resolve_symbol(symbol_path)

        if isinstance(obj, griffe.Alias):
            obj = obj.target

        if isinstance(obj, griffe.Module):
            return self.render_module(obj, depth=target_depth)
        elif isinstance(obj, griffe.Class):
            return self.render_class(obj, depth=target_depth)
        elif isinstance(obj, griffe.Function):
            return self.render_function(obj)
        elif isinstance(obj, griffe.Attribute):
            return self.render_attribute(obj)
        else:
            raise TypeError(f"Unsupported symbol type for rendering: {type(obj).__name__}")

    def render_module(
        self,
        module: griffe.Module,
        depth: str | None = None,
        heading_level: int = 1,
    ) -> Section:
        """Render a Griffe Module object to an ASG Section node."""
        target_depth = depth if depth is not None else self.options.depth
        level = heading_level + self.options.heading_level_offset
        set_griffe_context(module_path=getattr(module, "path", None), object_name=module.name)
        try:
            return self._module_nodes(module, depth=target_depth, level=level)
        finally:
            clear_griffe_context()

    def render_class(
        self,
        cls: griffe.Class,
        depth: str | None = None,
        heading_level: int = 2,
    ) -> Section:
        """Render a Griffe Class object to an ASG Section node."""
        target_depth = depth if depth is not None else self.options.depth
        level = heading_level + self.options.heading_level_offset
        set_griffe_context(module_path=getattr(cls, "path", None), object_name=cls.name)
        try:
            return self._class_node(cls, depth=target_depth, level=level)
        finally:
            clear_griffe_context()

    def render_function(
        self,
        func: griffe.Function,
        heading_level: int = 2,
    ) -> Section:
        """Render a Griffe Function object to an ASG Section node."""
        level = heading_level + self.options.heading_level_offset
        set_griffe_context(module_path=getattr(func, "path", None), object_name=func.name)
        try:
            return self._function_node(func, depth="full", level=level)
        finally:
            clear_griffe_context()

    def render_attribute(
        self,
        attr: griffe.Attribute,
        heading_level: int = 2,
    ) -> Section:
        """Render a Griffe Attribute object to an ASG Section node."""
        level = heading_level + self.options.heading_level_offset
        set_griffe_context(module_path=getattr(attr, "path", None), object_name=attr.name)
        try:
            return self._attribute_node(attr, depth="full", level=level)
        finally:
            clear_griffe_context()

    def generate_package_docs(
        self,
        package_name: str,
        format: str = "macro",
    ) -> dict[str, str]:
        """Generate full API documentation for a package and all of its submodules.

        Returns a dictionary mapping relative `.adoc` file paths to AsciiDoc
        strings. `format` controls the output:
        - "macro" (default): emits a `golem.apidoc::` macro call per module,
          which the ASG pipeline expands (glyphs, pills, source drawers, etc.).
        - "full": emits hand-rolled AsciiDoc with headings/signatures/docstrings,
          suitable for doctests and other tools that don't expand the macro.
        """
        root_module = self.load_package(package_name)
        docs: dict[str, str] = {}

        if format == "macro":

            def _walk_macro(mod: griffe.Module) -> None:
                rel_name = mod.path.replace(".", "/")
                adoc_path = f"{rel_name}.adoc"
                docs[adoc_path] = f"golem.apidoc::{mod.path}[depth=all]\n"
                for submod in mod.modules.values():
                    if isinstance(submod, griffe.Module):
                        _walk_macro(submod)

            _walk_macro(root_module)
            return docs

        def _walk_full(mod: griffe.Module) -> None:
            rel_name = mod.path.replace(".", "/")
            adoc_path = f"{rel_name}.adoc"
            docs[adoc_path] = _nodes_to_adoc(self.render_module(mod, heading_level=1))
            for submod in mod.modules.values():
                if isinstance(submod, griffe.Module):
                    _walk_full(submod)

        _walk_full(root_module)
        return docs

    def generate_all_docs(
        self,
        packages: list[str],
        output_dir: str | Path,
        search_paths: Sequence[str | Path] | None = None,
        docstring_style: str | griffe.DocstringStyle | griffe.Parser = "auto",
        format: str = "macro",
        intersphinx_mapping: dict[str, tuple[str, str]] | None = None,
    ) -> dict[str, str]:
        """Generate full API documentation for one or more packages, including a member index.

        Extends :meth:`generate_package_docs` by also producing an ``index.adoc``
        member index page that lists every class, function, attribute, and method
        across all packages with glyph badges and links to their documentation.

        [parameters]
        `packages` (list[str]):: List of package names to document.
        `output_dir` (str | Path):: Output directory for generated .adoc files.
        `search_paths` (list[str | Path] | None):: Python import search paths.
        `docstring_style` (str):: Docstring parser style. Defaults to ``"auto"``.
        `format` (str):: Output format (``"macro"``). Defaults to ``"macro"``.
        `intersphinx_mapping` (dict[str, tuple[str, str]] | None):: Intersphinx
            inventory mappings. Defaults to ``None``.

        [returns]
        `dict[str, str]`:: Mapping of generated file paths to their content,
            including an ``index.adoc`` entry.
        """
        from .intersphinx import fetch_objects_inv

        # Load intersphinx inventories
        intersphinx_inventory: dict[str, dict[str, str]] = {}
        if intersphinx_mapping:
            for name, (url, _local_path) in intersphinx_mapping.items():
                inventory, error = fetch_objects_inv(url)
                if inventory:
                    intersphinx_inventory.update(inventory)
        self.intersphinx_inventory.update(intersphinx_inventory)
        # Store module-level so _expand_macro_node can access it
        global _intersphinx_inventory
        _intersphinx_inventory.update(intersphinx_inventory)

        docs: dict[str, str] = {}
        for pkg in packages:
            pkg_docs = self.generate_package_docs(pkg, format=format)
            docs.update(pkg_docs)

        # Generate member index page
        all_members: dict[str, list[dict[str, Any]]] = {
            "classes": [],
            "functions": [],
            "attributes": [],
            "methods": [],
        }
        for pkg in packages:
            pkg_members = self.collect_all_members(pkg)
            for key in all_members:
                all_members[key].extend(pkg_members.get(key, []))

        # Deduplicate by qualname
        for key in all_members:
            seen: set[str] = set()
            deduped: list[dict[str, Any]] = []
            for item in all_members[key]:
                qn = item.get("qualname", "")
                if qn not in seen:
                    seen.add(qn)
                    deduped.append(item)
            all_members[key] = deduped

        index_adoc = self.render_member_index_asciidoc(all_members)
        docs["index.adoc"] = index_adoc

        return docs

    def collect_all_members(
        self,
        package_name: str,
    ) -> dict[str, list[dict[str, Any]]]:
        """Collect all members from a package and its submodules.

        Walks the module tree and groups every class, function, attribute,
        and method by type. Each entry includes the symbol's name, kind,
        defining module path, and a short description.

        [parameters]
        `package_name` (str):: Top-level package name to walk.

        [returns]
        `dict[str, list[dict]]`:: Mapping of member type to list of member info dicts:
            ``classes``, ``functions``, ``attributes``, ``methods``.
        """
        root_module = self.load_package(package_name)

        collected: dict[str, list[dict[str, Any]]] = {
            "classes": [],
            "functions": [],
            "attributes": [],
            "methods": [],
        }

        def _walk_module(mod: griffe.Module) -> None:
            # Module-level members
            for collection in (
                getattr(mod, "classes", {}),
                getattr(mod, "functions", {}),
                getattr(mod, "attributes", {}),
            ):
                if not isinstance(collection, dict):
                    continue
                for name, member in collection.items():
                    member = self._unwrap_member(member)
                    if isinstance(member, griffe.Class):
                        collected["classes"].append(
                            {
                                "name": member.name,
                                "qualname": member.path,
                                "module": mod.path,
                                "kind": _kind_label(member),
                                "description": _short_description(member),
                                "line": getattr(member, "lineno", None),
                            }
                        )
                    elif isinstance(member, griffe.Function):
                        collected["functions"].append(
                            {
                                "name": member.name,
                                "qualname": member.path,
                                "module": mod.path,
                                "kind": _kind_label(member),
                                "description": _short_description(member),
                                "line": getattr(member, "lineno", None),
                            }
                        )
                    elif isinstance(member, griffe.Attribute):
                        collected["attributes"].append(
                            {
                                "name": member.name,
                                "qualname": member.path,
                                "module": mod.path,
                                "kind": _kind_label(member),
                                "description": _short_description(member),
                                "line": getattr(member, "lineno", None),
                            }
                        )

            # Class members (methods, attributes)
            for name, member in getattr(mod, "classes", {}).items():
                member = self._unwrap_member(member)
                if isinstance(member, griffe.Class):
                    for m_name, m_member in getattr(member, "functions", {}).items():
                        m_member = self._unwrap_member(m_member)
                        if isinstance(m_member, griffe.Function):
                            collected["methods"].append(
                                {
                                    "name": m_member.name,
                                    "qualname": m_member.path,
                                    "module": mod.path,
                                    "class": member.name,
                                    "kind": _kind_label(m_member),
                                    "description": _short_description(m_member),
                                    "line": getattr(m_member, "lineno", None),
                                }
                            )
                        elif isinstance(m_member, griffe.Attribute):
                            collected["attributes"].append(
                                {
                                    "name": m_member.name,
                                    "qualname": m_member.path,
                                    "module": mod.path,
                                    "class": member.name,
                                    "kind": _kind_label(m_member),
                                    "description": _short_description(m_member),
                                    "line": getattr(m_member, "lineno", None),
                                }
                            )

            # Recurse into submodules
            for submod in getattr(mod, "modules", {}).values():
                if isinstance(submod, griffe.Module):
                    _walk_module(submod)

        _walk_module(root_module)

        # Sort each list by name
        for key in collected:
            collected[key].sort(key=lambda m: m["name"].lower())

        return collected

    def render_member_index_asciidoc(
        self,
        members: dict[str, list[dict[str, Any]]],
    ) -> str:
        """Render the collected members as an AsciiDoc index page.

        Groups members by type with glyph badges and links to their
        documentation pages.

        [parameters]
        `members` (dict):: Output of ``collect_all_members``.

        [returns]
        `str`:: AsciiDoc markup for the member index page.
        """
        lines: list[str] = []
        lines.append("= API Member Index")
        lines.append("")
        lines.append("All classes, functions, attributes, and methods across the documented packages.")
        lines.append("")

        type_configs = [
            ("classes", "Classes", "C"),
            ("functions", "Functions", "F"),
            ("attributes", "Attributes", "A"),
            ("methods", "Methods", "M"),
        ]

        for key, title, glyph_letter in type_configs:
            items = members.get(key, [])
            if not items:
                continue
            lines.append(f"== {title}")
            lines.append("")
            lines.append("[cols=\"1,2,1,1,1\",frame=topbot,options=header]")
            lines.append("|===")
            lines.append("| Member | Definition | Kind | Module | Line")
            for item in items:
                target = item["qualname"].replace(".", "/")
                name = item["name"]
                kind = item.get("kind", "")
                desc = item.get("description", "")
                module = item.get("module", "")
                line = item.get("line")
                line_str = str(line) if line is not None else ""
                desc_short = (desc[:60] + "...") if desc and len(desc) > 60 else desc
                lines.append(f"|a[{name}]({target}.adoc#{'_'.join(name.split())}) | {desc_short} | {kind} | {module} | {line_str}")
            lines.append("|===")
            lines.append("")

        return "\n".join(lines)

    @staticmethod
    def _unwrap_member(member: griffe.Object | griffe.Alias) -> griffe.Object | griffe.Alias:
        """Unwrap a Griffe Alias if its target can be resolved."""
        if isinstance(member, griffe.Alias):
            try:
                return member.target
            except Exception:
                return member
        return member

    @staticmethod
    def ensure_absolute_levels(nodes: Sequence[Node], base_level: int = 2) -> None:
        """Ensure all Section and DiscreteHeading nodes have absolute_level set.

        Recursively traverses `nodes`. If a `Section` or `DiscreteHeading` node does not
        have `absolute_level` set, assigns `base_level` (clamped to 1..6). Child section/heading
        nodes inside have their level set to `min(6, base_level + 1)` and so forth.
        """
        for node in nodes:
            name = getattr(node, "name", None)
            is_heading_node = name in ("section", "heading") or hasattr(node, "absolute_level")
            if is_heading_node:
                curr_abs = getattr(node, "absolute_level", None)
                if curr_abs is None:
                    if hasattr(node, "set_absolute_level"):
                        node.set_absolute_level(min(6, max(1, base_level)))
                    elif hasattr(node, "absolute_level"):
                        node.absolute_level = min(6, max(1, base_level))

            child_blocks = getattr(node, "blocks", None)
            if isinstance(child_blocks, list) and child_blocks:
                effective_level = getattr(node, "absolute_level", None) or base_level
                next_level = min(6, effective_level + 1) if is_heading_node else base_level
                AsciiDocApi.ensure_absolute_levels(child_blocks, base_level=next_level)

            items = getattr(node, "items", None)
            if isinstance(items, list) and items:
                for item in items:
                    item_blocks = getattr(item, "blocks", None)
                    if isinstance(item_blocks, list) and item_blocks:
                        AsciiDocApi.ensure_absolute_levels(item_blocks, base_level=base_level)

    def get_asg_nodes(
        self,
        symbol: str,
        depth: str | None = None,
        heading_level_offset: int = 0,
    ) -> list[Node]:
        """Resolve a Python symbol and construct typed ASG block nodes directly.

        [parameters]
        `symbol` (str):: Fully qualified Python symbol path to document.
        `depth` (str | None, optional):: Granularity depth ('all', 'classes', 'methods', 'summary').
        `heading_level_offset` (int, optional):: Additional heading level offset to apply to generated headings.

        [returns]
        `list[Node]`:: Structured ASG block nodes suitable for splicing into a document ASG.
        """
        try:
            target_depth = depth if depth is not None else self.options.depth
            obj = self.resolve_symbol(symbol)
            obj = self._unwrap_member(obj)

            level = max(1, min(6, 2 + heading_level_offset + self.options.heading_level_offset))
            set_griffe_context(
                module_path=getattr(obj, "path", None),
                object_name=getattr(obj, "name", symbol),
            )
            try:
                if isinstance(obj, griffe.Module):
                    blocks = self._module_nodes(obj, target_depth, level)
                elif isinstance(obj, griffe.Class):
                    blocks = [self._class_node(obj, target_depth, level)]
                elif isinstance(obj, griffe.Function):
                    blocks = [self._function_node(obj, target_depth, level)]
                elif isinstance(obj, griffe.Attribute):
                    blocks = [self._attribute_node(obj, target_depth, level)]
                else:
                    raise TypeError(f"Unsupported symbol type for ASG construction: {type(obj).__name__}")

                self.ensure_absolute_levels(blocks, base_level=level)
                return blocks
            finally:
                clear_griffe_context()
        except Exception as e:
            return [
                Admonition(
                    variant="warning",
                    blocks=[Paragraph(inlines=[Text(f"Golem ApiDoc: Could not resolve target '{symbol}': {e}")])],
                )
            ]

    @staticmethod
    def _section(title: str, level: int, blocks: Sequence[Node]) -> Section:
        """Build a titled API section at an explicit absolute heading level."""
        return Section(
            level=level,
            title=Title(inlines=[Text(title)]),
            blocks=blocks,
            absolute_level=level,
        )

    @staticmethod
    def _decorator_names(obj: Any) -> set[str]:
        """Best-effort decorator base names.

        ``obj.decorators`` resolves Griffe aliases and raises for decorators
        imported from modules outside the loaded collection (for example
        ``@dataclass`` from ``dataclasses``), so the object's source text is
        used as the fallback.
        """
        names: set[str] = set()
        try:
            for dec in getattr(obj, "decorators", None) or []:
                value = getattr(dec, "value", dec)
                names.add(str(value).rsplit(".", 1)[-1].rstrip("()"))
        except Exception:
            names = set()
        if names:
            return names
        try:
            source = str(getattr(obj, "source", "") or "")
        except Exception:
            return names
        for match in _DECORATOR_RE.finditer(source):
            names.add(match.group(1).rsplit(".", 1)[-1])
        return names

    @staticmethod
    def _base_names(obj: Any) -> set[str]:
        """Best-effort base-class names; never triggers alias resolution."""
        names: set[str] = set()
        try:
            for base in getattr(obj, "bases", None) or []:
                names.add(str(base).rsplit(".", 1)[-1])
        except Exception:
            pass
        return names

    @staticmethod
    def _is_async(obj: Any) -> bool:
        """Report whether a Griffe function is ``async def``.

        Tries labels first and falls back to the source text: ``labels`` resolves
        aliases and can raise for decorated members (see `_decorator_names`), and
        the ``async`` keyword is never aliased.
        """
        try:
            if "async" in set(obj.labels):
                return True
        except Exception:
            pass
        try:
            return bool(re.match(r"\s*async\s+def", str(getattr(obj, "source", "") or "")))
        except Exception:
            return False

    @classmethod
    def _runtime_pills(cls, obj: Any, *, is_member: bool) -> list[dict[str, str | None]]:
        """Runtime qualifier pills from Griffe inspection (#20).

        `@property` is intentionally absent: Griffe models property members as
        Attributes, which render as attribute-list rows without a title row, so
        there is no heading for the pill to attach to.
        """
        decorators = cls._decorator_names(obj)
        name = str(getattr(obj, "name", ""))
        pills: list[dict[str, str | None]] = []
        if is_member and name == "__init__":
            pills.append({"text": "Constructor", "css_class": "pill-runtime", "title": None})
        for label in ("classmethod", "staticmethod"):
            if label in decorators:
                pills.append({"text": label, "css_class": "pill-runtime", "title": None})
        if decorators & {"abstractmethod", "abstractproperty"}:
            pills.append({"text": "abstract", "css_class": "pill-runtime", "title": None})
        if cls._is_async(obj):
            pills.append({"text": "Async", "css_class": "pill-async", "title": None})
        return pills

    @staticmethod
    def _docstring_pills(parsed: asciidocstring.AsciiDocStringDocument | None) -> list[dict[str, str | None]]:
        """Docstring-driven semantic pills from asciidocstring models (#20)."""
        if parsed is None:
            return []
        pills: list[dict[str, str | None]] = []

        version_added = getattr(parsed, "version_added", None)
        version = str(getattr(version_added, "version", "") or "").strip() if version_added else ""
        if version:
            pills.append({"text": f"Stable v{version}+", "css_class": "pill-baseline", "title": None})

        deprecated = getattr(parsed, "deprecated", None)
        if deprecated:
            reason = str(getattr(deprecated, "reason", "") or getattr(deprecated, "description", "") or "").strip()
            pills.append({"text": "Deprecated", "css_class": "pill-deprecated", "title": reason or None})

        if getattr(parsed, "is_experimental", False):
            pills.append({"text": "Experimental", "css_class": "pill-experimental", "title": None})
        return pills

    def _member_pills(
        self,
        obj: Any,
        *,
        is_member: bool,
        parsed: asciidocstring.AsciiDocStringDocument | None = None,
    ) -> list[dict[str, str | None]]:
        """Compute the modifier pills for a function/method member (#20)."""
        return [*self._runtime_pills(obj, is_member=is_member), *self._docstring_pills(parsed)]

    @classmethod
    def _symbol_glyph(cls, obj: Any, *, is_member: bool = False) -> dict[str, str] | None:
        """Map a Griffe object to its dual-coding glyph badge (#19).

        Returns a ``{"letter", "css_class", "label"}`` mapping for the six
        supported kinds, or ``None`` for module-like objects. Classification
        deliberately avoids ``.labels``/``.decorators``: those resolve Griffe
        aliases and raise ``AliasResolutionError`` for decorators imported from
        modules outside the loaded collection (``@dataclass`` being the common
        case).
        """
        kind = getattr(obj, "kind", None)
        kind_value = getattr(kind, "value", str(kind or ""))
        if kind_value == "class":
            bases = cls._base_names(obj)
            special = _class_kind_label(bases)
            if special == "Exception":
                letter, css_class, label = _GLYPH_EXCEPTION
            elif special == "Interface":
                letter, css_class, label = _GLYPH_INTERFACE
            elif special == "Type":
                letter, css_class, label = _GLYPH_TYPE
            else:
                letter, css_class, label = GLYPH_MAP["class"]
            return {"letter": letter, "css_class": css_class, "label": label}
        if kind_value == "function":
            letter, css_class, label = GLYPH_MAP["method" if is_member else "function"]
            return {"letter": letter, "css_class": css_class, "label": label}
        if kind_value == "attribute":
            letter, css_class, label = GLYPH_MAP["attribute"]
            return {"letter": letter, "css_class": css_class, "label": label}
        return None

    def _build_link_map(self, obj: Any) -> dict[str, dict[str, str]]:
        """Build a short-name → symbol info map for symbols in scope.

        Finds the enclosing module (via ``obj.module`` or the owner chain), then
        maps every top-level class, function, and attribute in that module to a
        dictionary with ``target`` (link target), ``kind`` (symbol kind label),
        and ``description`` (short docstring description). Symbols defined
        locally map to a same-page fragment anchor (``#<slug>``); imported
        symbols map to their defining module's page relative to the current
        page (``config.html#golemconfig``).
        Also adds the object's own direct members (for classes and modules) so
        methods/attributes can link to siblings.
        Module-level and builtin types (str, int, list, ...) are deliberately
        not included — they remain plain ``<span class="ast-token">`` without
        links.

        Intersphinx inventory entries (from external ``objects.inv`` files) are
        merged in for any symbol name not already defined locally, with their
        external URL used directly as the link target.
        """
        link_map: dict[str, dict[str, str]] = {}

        # Find the enclosing module (the page being rendered).
        module: Any = getattr(obj, "module", None)
        if module is None:
            current: Any = obj
            while current is not None:
                if isinstance(current, griffe.Module):
                    module = current
                    break
                current = getattr(current, "owner", None)

        current_module_path = getattr(module, "path", None) if module is not None else None

        if module is not None:
            for collection in (
                getattr(module, "classes", None),
                getattr(module, "functions", None),
                getattr(module, "attributes", None),
            ):
                if not isinstance(collection, dict):
                    continue
                for name, member in collection.items():
                    link_map[str(name)] = {
                        "target": AsciiDocApi._link_target(member, current_module_path),
                        "kind": _kind_label(member),
                        "description": _short_description(member),
                    }

        # Add the object's own direct members (classes and functions expose them).
        # Skip when obj IS the enclosing module — the first loop already covered it.
        if obj is not module:
            for attr_name in ("classes", "functions", "attributes"):
                collection = getattr(obj, attr_name, None)
                if isinstance(collection, dict):
                    for name, member in collection.items():
                        link_map[str(name)] = {
                            "target": AsciiDocApi._link_target(member, current_module_path),
                            "kind": _kind_label(member),
                            "description": _short_description(member),
                        }

        # Merge intersphinx inventory entries for symbols not defined locally.
        # External URLs are used directly as link targets (they are full http(s):// URLs).
        # Also add short-name keys (last component after the dot) so that type
        # tokens like "Path" resolve to intersphinx entries like "pathlib.Path".
        for name, info in self.intersphinx_inventory.items():
            if name not in link_map:
                link_map[name] = {
                    "target": info["uri"],
                    "kind": info.get("type", "").capitalize(),
                    "description": info.get("display", name),
                }
            short_name = name.split(".")[-1]
            if short_name != name and short_name not in link_map:
                link_map[short_name] = {
                    "target": info["uri"],
                    "kind": info.get("type", "").capitalize(),
                    "description": info.get("display", name),
                }

        return link_map

    @staticmethod
    def _relative_html_path(current_module_path: str | None, target_module_path: str) -> str:
        """Return the relative HTML path from the current module's page to the target module's page.

        Both paths are dotted Griffe module paths (module only, no symbol name).
        """
        current_parts = str(current_module_path or "").split(".") if current_module_path else []
        target_parts = str(target_module_path).split(".")
        current_dir_parts = current_parts[:-1] if current_parts else []  # drop the current page

        common = 0
        for left, right in zip(current_dir_parts, target_parts):
            if left == right:
                common += 1
            else:
                break
        ups = len(current_dir_parts) - common
        rel = [".."] * ups + target_parts[common:]
        return "/".join(rel) + ".html" if rel else (target_parts[-1] + ".html" if target_parts else "#")

    @staticmethod
    def _link_target(member: Any, current_module_path: str | None = None) -> str:
        """Return the link target for *member*.

        Locally defined symbols map to a fragment anchor on the current page
        (``#<slug>``). Imported symbols map to their defining module's page
        relative to the current page (``<path>.html#<slug>``) so cross-module
        references resolve correctly.
        """
        name = str(getattr(member, "name", "") or "")
        if not name:
            return "#"
        if getattr(member, "is_imported", False):
            target = getattr(member, "target", None)
            target_path = getattr(target, "path", None) if target is not None else None
            if not target_path:
                target_path = getattr(member, "path", None)
            if target_path:
                parts = str(target_path).split(".")
                if len(parts) > 1:
                    html_file = AsciiDocApi._relative_html_path(current_module_path, ".".join(parts[:-1]))
                    return f"{html_file}#{_slugify_name(parts[-1])}"
        return "#" + _slugify_name(name)

    @staticmethod
    def _source_docstring_span(source: str) -> re.Match[str] | None:
        """Return the raw source span of the docstring embedded in *source*, if any."""
        return re.search(r'"""[\s\S]*?"""|\'\'\'[\s\S]*\'\'\'', source)

    @staticmethod
    def _source_docstring_rows(source: str) -> int:
        """Count the non-empty content rows of the docstring embedded in *source*."""
        span = AsciiDocApi._source_docstring_span(source)
        if span is None:
            return 0
        text = span.group(0)
        quote = '"""' if text.startswith('"""') else "'''"
        inner = text[len(quote) : -len(quote)].strip()
        return len([line for line in inner.splitlines() if line.strip()])

    @staticmethod
    def _source_with_collapsed_docstring(source: str, rows: int) -> str:
        """Replace the docstring region of *source* with a one-line collapse marker."""
        span = AsciiDocApi._source_docstring_span(source)
        if span is None:
            return source
        prefix = source[: span.start()]
        suffix = source[span.end() :]
        marker = _COLLAPSED_DOCSTRING_MARKER_TEMPLATE.format(count=rows)
        return f"{prefix}{marker}{suffix}"

    @staticmethod
    def _source_drawer(func: Any) -> Open | None:
        """Represent a member's raw source as a collapsed-by-default drawer (#24).

        Emits a renamed Open node wrapping a syntax-highlighted Python listing; the
        `source-drawer.html` template supplies the ``<details>``/``<summary>``
        chrome. Returns None when there is no source to show.

        Docstrings longer than `_MAX_COLLAPSED_DOCSTRING_ROWS` content rows are
        redundant with the richly rendered member documentation, so the raw source
        handed to the listing swaps the docstring for a one-line collapse marker
        (``[+ N line docstring]``) instead of dumping the full text into the listing.

        When collapsed, the drawer additionally carries a second, hidden listing with
        the full source so the docstring can later be expanded in place by the reader
        (click the collapsed marker line) without leaving the source listing.
        """
        try:
            source = str(getattr(func, "source", "") or "").strip()
        except Exception:
            return None
        if not source:
            return None
        try:
            rows = AsciiDocApi._source_docstring_rows(source)
            content = source
            collapsed = rows > _MAX_COLLAPSED_DOCSTRING_ROWS
            if collapsed:
                content = AsciiDocApi._source_with_collapsed_docstring(source, rows)
            listing_attributes: dict[str, Any] = {"style": "source", "language": "python"}
            if collapsed:
                # Long docstrings are replaced by a one-line `[+ N line docstring]`
                # marker inside the listing; the drawer flags the collapsed state so
                # the listing renders as a single-line box. A second, hidden listing
                # carries the full source so the docstring can later be expanded in
                # place (click the marker line) without re-fetching anything.
                marker_listing = Listing(
                    inlines=[Text(content)],
                    attributes={**listing_attributes, "id": "docstring-marker"},
                )
                full_listing = Listing(
                    inlines=[Text(source)],
                    attributes={**listing_attributes, "id": "docstring-full"},
                )
                drawer = Open(blocks=[marker_listing, full_listing])
                drawer.name = "source-drawer"
                drawer.attributes["docstring-collapsed"] = True
            else:
                listing = Listing(
                    inlines=[Text(content)],
                    attributes={**listing_attributes, "id": "docstring-full"},
                )
                drawer = Open(blocks=[listing])
                drawer.name = "source-drawer"
                if rows > 0:
                    # Docstrings within the threshold render in full; flag the expanded
                    # state so the listing can mark the docstring extent.
                    drawer.attributes["docstring"] = True
            return drawer
        except Exception:
            return None

    @staticmethod
    def _signature_listing(
        signature: str,
        *,
        aria_label: str = "Method signature",
        link_map: dict[str, dict[str, str]] | None = None,
    ) -> Listing:
        """Represent a Python declaration as a typed source listing node.

        Emits an ``apidoc-signature`` node (a renamed Listing) carrying both the
        raw signature text in ``inlines`` and a pre-tokenised HTML rendering in
        ``attributes['signature_html']`` so the Chameleon template can inject
        ``ast-token`` spans without re-parsing. ``aria_label`` is stored on the
        node so the template can emit a symbol-type-specific label (e.g.
        "Class signature" for classes, "Attribute signature" for attributes).

        `link_map` maps type names as they appear in the signature to fragment
        anchors (e.g. ``#symbol-name``). When a type token resolves in the map it
        is wrapped in an ``<a>`` link; otherwise it renders as a plain
        ``<span class="ast-token">`` as before.
        """
        node = Listing(inlines=[Text(signature)], attributes={"style": "source", "language": "python"})
        node.name = "apidoc-signature"
        node.attributes["signature_html"] = AsciiDocApi._tokenize_signature(signature, link_map=link_map)
        node.attributes["aria-label"] = aria_label
        return node

    @classmethod
    def _build_signature_listing(cls, obj: Any) -> str:
        """Build a signature string from a Griffe object (Function, Class, or Attribute).

        Returns a raw text signature suitable for passing to ``_signature_listing``.

        Functions render as source-like declarations — decorators, the ``async`` flag
        and the full parameter list (annotations, defaults, positional-only markers,
        ``*args``/``**kwargs``) plus the return annotation all appear verbatim, e.g.
        ``def add(self, a: float, b: float) -> float:`` or
        ``@staticmethod async def fetch_data(url: str) -> str:``.
        """
        if isinstance(obj, griffe.Function):
            return cls._function_signature(obj)
        if isinstance(obj, griffe.Class):
            return f"class {obj.name}"
        if isinstance(obj, griffe.Attribute):
            if obj.annotation:
                return f"{obj.name} ({obj.annotation})"
            return obj.name
        return str(obj)

    @classmethod
    def _function_signature(cls, func: griffe.Function) -> str:
        """Return the source-like signature line for *func*, decorators included."""
        source = str(getattr(func, "source", "") or "").strip()
        if source:
            lines = source.splitlines()
            def_index = 0
            for index, line in enumerate(lines):
                if re.match(r"\s*(async\s+def|def)\b", line):
                    def_index = index
                    break
            if def_index < len(lines):
                decorators = [line.strip() for line in lines[:def_index] if line.strip()]
                signature = " ".join([*decorators, lines[def_index].strip()]).strip()
                if signature:
                    return signature
        # Fallback: synthesise a source-like signature from the inspected parameters.
        parts: list[str] = []
        for p in func.parameters:
            if p.name is None:
                continue
            if p.kind == griffe.ParameterKind.positional_only:
                parts.append(f"{p.name}: {p.annotation}" if p.annotation else str(p.name))
                parts.append("/")
            elif p.kind == griffe.ParameterKind.var_positional:
                parts.append(f"*{p.name}: {p.annotation}" if p.annotation else f"*{p.name}")
            elif p.kind == griffe.ParameterKind.var_keyword:
                parts.append(f"**{p.name}: {p.annotation}" if p.annotation else f"**{p.name}")
            else:
                token = f"{p.name}: {p.annotation}" if p.annotation else str(p.name)
                default = getattr(p, "default", None)
                if default is not None and p.kind not in (griffe.ParameterKind.var_positional, griffe.ParameterKind.var_keyword):
                    token = f"{token} = {default}"
                parts.append(token)
        args = ", ".join(parts)
        ret = f" -> {func.returns}:" if func.returns else ""
        prefix = "async " if cls._is_async(func) else ""
        for decorator in sorted(cls._decorator_names(func)):
            prefix = f"{prefix}@{decorator} ".rstrip()
        return f"{prefix}def {func.name}({args}){ret}"

    @staticmethod
    def _tokenize_signature(signature: str, link_map: dict[str, dict[str, str]] | None = None) -> str:
        """Wrap Python type annotation tokens with <span class="ast-token"> markup.

        Escapes the raw signature for HTML, then walks the string tracking bracket
        depth so that nested generics (List[Dict[str, int]]), callables
        (Callable[[int], str]), and unions (str | None | int) are captured in full
        rather than truncated at the first closing bracket.

        When `link_map` is provided and a type token resolves in it, the token is
        wrapped in an ``<a href="{anchor}" role="type-popover"
        data-popover-title="...">`` link so readers can navigate to the symbol's
        canonical documentation and see a hover tooltip with the type's kind and
        description (#25). Unresolved tokens render as plain
        ``<span class="ast-token">`` (byte-identical to the previous behaviour).
        """
        import html as _html

        escaped = _html.escape(signature)
        result: list[str] = []
        i = 0
        n = len(escaped)

        def _emit_token(type_name: str) -> str:
            if link_map and type_name in link_map:
                info = link_map[type_name]
                target = info["target"]
                kind = info.get("kind", "")
                desc = info.get("description", "")
                title = f"{kind}: {type_name}" if kind else target
                if desc:
                    title = f"{title}\n{desc}"
                is_external = target.startswith("http://") or target.startswith("https://")
                if is_external:
                    title = f"{title}\nExternal link"
                css_class = "type-popover external" if is_external else "type-popover"
                return (
                    '<a href="' + target + '" class="' + css_class + '" role="type-popover" '
                    'data-popover-title="' + _html.escape(title, quote=True) + '">'
                    '<span class="ast-token ast-token-link">' + type_name + "</span></a>"
                )
            return '<span class="ast-token">' + type_name + "</span>"

        while i < n:
            c = escaped[i]

            # Parameter/return type annotation marker ": " at top level.
            if c == ":" and i + 1 < n and escaped[i + 1] == " ":
                j = i + 2  # skip past ": "
                start = j
                inner_depth = 0
                while j < n:
                    cc = escaped[j]
                    if cc in "([{":
                        inner_depth += 1
                    elif cc in ")]}":
                        if inner_depth == 0:
                            break
                        inner_depth -= 1
                    elif cc in ",)= :" and inner_depth == 0:
                        break
                    j += 1
                type_name = escaped[start:j].strip().rstrip(":")
                if type_name:
                    result.append(": " + _emit_token(type_name))
                else:
                    result.append(": ")
                i = j
                continue

            # Return annotation marker "-> " at top level (HTML-escaped as "-&gt; ").
            if c == "-" and escaped[i : i + 5] == "-&gt;" and i + 5 < n and escaped[i + 5] == " ":
                j = i + 6  # skip past "-&gt; "
                start = j
                inner_depth = 0
                while j < n:
                    cc = escaped[j]
                    if cc in "([{":
                        inner_depth += 1
                    elif cc in ")]}":
                        if inner_depth == 0:
                            break
                        inner_depth -= 1
                    elif cc in ",)= :" and inner_depth == 0:
                        break
                    j += 1
                type_name = escaped[start:j].strip().rstrip(":")
                if type_name:
                    result.append("-&gt; " + _emit_token(type_name))
                else:
                    result.append("-&gt; ")
                i = j
                continue

            # Class inheritance bases: class Name(Base1, Base2, ...) — tokenize each base
            # so user-defined parent classes render as clickable popover links (#25).
            # Only match at the start of a line (position 0 or after \n) to avoid
            # false positives like default values containing "class_factory()".
            if (
                c == "c"
                and escaped[i : i + 5] == "class"
                and i + 5 < n
                and escaped[i + 5] == " "
                and (i == 0 or escaped[i - 1] == "\n")
            ):
                k = i + 6  # skip past "class "
                while k < n and escaped[k] not in "(":
                    k += 1
                if k < n and escaped[k] == "(":
                    result.append(escaped[i : k + 1])  # "class Name("
                    i = k + 1
                    depth = 0
                    bracket_depth = 0
                    start = i
                    while i < n:
                        cc = escaped[i]
                        if cc == "(":
                            depth += 1
                        elif cc == ")":
                            if depth == 0:
                                break
                            depth -= 1
                        elif cc == "[":
                            bracket_depth += 1
                        elif cc == "]":
                            if bracket_depth > 0:
                                bracket_depth -= 1
                        elif cc == "," and depth == 0 and bracket_depth == 0:
                            base_name = escaped[start:i].strip().rstrip(":")
                            if base_name:
                                result.append(_emit_token(base_name))
                            result.append(", ")
                            start = i + 1
                        i += 1
                    base_name = escaped[start:i].strip().rstrip(":")
                    if base_name:
                        result.append(_emit_token(base_name))
                    result.append(escaped[i])  # ")"
                    i += 1
                    continue

            # Regular character — pass through unchanged.
            result.append(c)
            i += 1

        return "".join(result)

    def _docstring_nodes(
        self,
        docstring: griffe.Docstring | None,
        heading_offset: int,
        parsed: asciidocstring.AsciiDocStringDocument | None = None,
        link_map: dict[str, dict[str, str]] | None = None,
    ) -> list[Node]:
        """Convert a Griffe docstring into typed ASG nodes via asciidocstring.

        asciidocstring parses the docstring once and produces both the AsciiDoc ASG
        and the semantic models. Blocks the semantic models recognise (parameters,
        returns, raises, examples, ...) are emitted as typed ASG nodes; every other
        block passes through untouched so authored sub-headings, tables and inline
        markup survive intact.

        `parsed` lets callers that need the semantic models anyway (modifier pills)
        hand in the single parse instead of paying for a second one. `link_map`
        maps short type/exception names to link targets so return/raise type tokens
        can be rendered as clickable popover triggers (#18).
        """
        raw = self._raw_docstring(docstring)
        if not raw:
            return []

        doc = parsed if parsed is not None else self._parse_docstring(raw)
        if doc is None:
            return []

        ast = getattr(doc, "ast", None)
        blocks = list(getattr(ast, "blocks", None) or [])
        if not blocks:
            return []

        nodes: list[Node] = []
        for block in blocks:
            nodes.extend(self._docstring_block_nodes(block, doc, heading_offset, link_map=link_map))
        nodes.extend(self._docstring_attribute_nodes(doc, heading_offset))
        return self._collapse_long_docstring_blocks(nodes, raw)

    @staticmethod
    def _docstring_content_rows(raw: str) -> int:
        """Count the non-empty content rows of a cleaned docstring."""
        if not raw:
            return 0
        cleaned = textwrap.dedent(str(raw)).strip()
        return len([line for line in cleaned.splitlines() if line.strip()])

    @classmethod
    def _collapse_long_docstring_blocks(cls, blocks: Sequence[Node], raw: str) -> list[Node]:
        """Collapse docstrings longer than the row threshold into a details element.

        Docstrings whose cleaned content spans more than ``_MAX_COLLAPSED_DOCSTRING_ROWS``
        rows are wrapped in a ``Collapsible`` node (rendered as a ``<details>`` element with
        a summary) so long-form documentation collapses behind progressive disclosure. Docstrings
        authored with heading structure are returned untouched.

        [parameters]
        `blocks` (list[Node]):: Typed ASG blocks emitted for the docstring.

        `raw` (str):: Cleaned raw docstring text.

        [returns]
        `list[Node]`:: Blocks, optionally wrapped in a collapsible details element.
        """
        if not blocks:
            return list(blocks)
        if cls._docstring_content_rows(raw) <= _MAX_COLLAPSED_DOCSTRING_ROWS:
            return list(blocks)
        if any(getattr(block, "name", "") == "section" for block in blocks):
            # Authored heading structure takes precedence over auto-collapse.
            return list(blocks)
        if any(not isinstance(block, Paragraph) for block in blocks):
            # Structured content (parameters, returns cards, example sidebars, admonitions)
            # keeps its top-level placement so progressive disclosure layouts stay intact.
            return list(blocks)
        title_text = next((line.strip() for line in str(raw).splitlines() if line.strip()), "Description")
        if len(title_text) > 80:
            title_text = title_text[:77].rstrip() + "..."
        collapsible = Collapsible(title=Title(inlines=[Text(title_text)]), blocks=list(blocks))
        collapsible.name = "collapsible"
        return [collapsible]

    def _docstring_rot_warnings(
        self,
        func: Any,
        parsed: asciidocstring.AsciiDocStringDocument | None,
    ) -> list[str]:
        """Detect documentation rot between a docstring and the extracted signature.

        Compares parameter names declared in the docstring's semantic model against the
        parameter names present in the Griffe-extracted signature. A declaration the code
        no longer carries is documentation rot: the docstring documents an API that the
        implementation has since changed or removed.

        [parameters]
        `func` (Any):: Griffe function/attribute object being rendered.

        `parsed` (asciidocstring.AsciiDocStringDocument | None):: Pre-parsed docstring semantic model.

        [returns]
        `list[str]`:: Human-readable drift messages; empty when no rot is detected.
        """
        warnings: list[str] = []
        doc = parsed
        if doc is None:
            return warnings

        actual_names: list[str] = []
        for param in getattr(func, "parameters", None) or []:
            name = getattr(param, "name", None)
            if name:
                actual_names.append(str(name))

        declared_names: list[str] = []
        for entry in list(getattr(doc, "parameters", None) or []):
            name = str(getattr(entry, "name", "") or "").strip()
            if name and name not in declared_names:
                declared_names.append(name)

        for name in declared_names:
            if name not in actual_names:
                warnings.append(f"Docstring declares parameter '{name}' but the signature has no such parameter.")
        return warnings

    # ---- docstring parsing -------------------------------------------------

    @staticmethod
    def _raw_docstring(docstring: griffe.Docstring | None) -> str:
        """Return the cleaned raw text of a docstring, or an empty string."""
        if docstring is None:
            return ""
        value = getattr(docstring, "value", None)
        if value is None:
            return ""
        return textwrap.dedent(str(value)).strip()

    def _parse_docstring(self, raw: str) -> asciidocstring.AsciiDocStringDocument | None:
        """Parse raw docstring text into an AsciiDocStringDocument, or None on failure.

        `asciidoc` and `auto` parse the docstring as native AsciiDoc. The remaining
        styles are delegated to asciidocstring's Griffe bridge, which converts the
        Google/NumPy/Sphinx sections back into the same AsciiDoc semantic models so
        every downstream builder sees one uniform representation.
        """
        style = self._docstring_style()
        try:
            if style in ("google", "numpy", "sphinx"):
                return asciidocstring.from_griffe(raw, style=cast(BridgeStyle, style))
            doc = asciidocstring.parse(raw, safe_mode=True)
            if style == "auto" and not self._has_semantic_sections(doc):
                # Native AsciiDoc parsing found nothing structured; the docstring is
                # probably Google/NumPy/Sphinx, so let the bridge retry it.
                try:
                    alternate = asciidocstring.from_griffe(raw, style="auto")
                    if self._has_semantic_sections(alternate):
                        return alternate
                except Exception:
                    pass
            return doc
        except Exception:
            return None

    def _docstring_style(self) -> DocstringStyle:
        """Normalise the configured docstring style to one of the supported tokens."""
        raw = getattr(self.options.docstring_style, "value", self.options.docstring_style)
        style = str(raw).strip().lower() if raw is not None else "auto"
        if style not in _SUPPORTED_STYLES:
            return "auto"
        return cast(DocstringStyle, style)

    @staticmethod
    def _has_semantic_sections(doc: asciidocstring.AsciiDocStringDocument) -> bool:
        """Report whether the parsed docstring yielded any semantic sections."""
        return bool(
            doc.parameters
            or doc.attributes
            or doc.returns
            or doc.yields
            or doc.receives
            or doc.raises
            or doc.warns
            or doc.examples
            or doc.deprecated
        )

    # ---- per-block dispatch -------------------------------------------------

    @classmethod
    def _docstring_block_nodes(
        cls,
        block: Node,
        doc: asciidocstring.AsciiDocStringDocument,
        heading_offset: int,
        link_map: dict[str, dict[str, str]] | None = None,
    ) -> list[Node]:
        """Emit ASG nodes for one top-level docstring block.

        Returns the typed nodes for blocks the semantic models claim, or the block
        itself (shifted onto the host document's heading scale) when unrecognised.
        `link_map` maps short type/exception names to link targets so return/raise
        type tokens can be rendered as clickable popover triggers (#18).
        """
        kind = _semantic_role(block)
        if not kind and getattr(block, "name", "").lower() in _EXAMPLE_BLOCKS:
            # A bare source listing (or a `====` example block) is an example even
            # without an explicit role: asciidocstring classifies it the same way.
            kind = "examples"
        handler = cls._SEMANTIC_BLOCK_HANDLERS.get(kind)
        if handler is None:
            return cls._passthrough_block_nodes(block, heading_offset)
        nodes: list[Node] = getattr(cls, handler)(block, doc, heading_offset, link_map=link_map)
        return nodes

    @classmethod
    def _passthrough_block_nodes(cls, block: Node, heading_offset: int) -> list[Node]:
        """Emit an unrecognised block verbatim.

        `ensure_absolute_levels` pins any heading it contains onto the host
        document's scale once the docstring has been spliced in, so nothing needs
        to be rewritten here.
        """
        return [block]

    @classmethod
    def _example_blocks_from_section(
        cls, block: Node, doc: Any, heading_offset: int, link_map: dict[str, dict[str, str]] | None = None
    ) -> list[Node]:
        """Emit the listings carried by an examples-role block as sidebar Sidebars."""
        listings = [n for n in _iter_nodes(block) if getattr(n, "name", "").lower() == "listing"]
        sidebars: list[Node] = []
        for listing in listings:
            attributes = getattr(listing, "attributes", None) or {}
            language = str(attributes.get("language") or "python")
            content = "\n".join(_inline_text(i) for i in getattr(listing, "inlines", None) or [])
            if not content:
                content = str(getattr(listing, "value", "") or "")
            example = asciidocstring.DocstringExample(
                content=content,
                language=language,
                is_interactive=content.lstrip().startswith(">>> "),
                attributes=dict(attributes or {}),
            )
            sidebars.extend(cls._build_example_sidebars([example], heading_offset))
        return sidebars

    @classmethod
    def _list_blocks_from_section(
        cls, block: Node, doc: Any, heading_offset: int, link_map: dict[str, dict[str, str]] | None = None
    ) -> list[Node]:
        """Emit every list carried by a typed-role block as a DescriptionList.

        Used for parameter/attribute blocks that asciidocstring has already parsed
        into `DocstringParam`/`DocstringAttribute` models.

        Parameters are emitted with tiered disclosure (#17): required parameters
        (no default) in a first description list, optional parameters (with
        default) in a second description list wrapped in a Collapsible node.
        Attributes keep the existing single-list behavior.
        """
        kind = _semantic_role(block)
        model_name = "attributes" if kind == "attributes" else "parameters"
        entries = list(getattr(doc, model_name, None) or [])
        if not entries:
            return []

        # Parameters: tiered disclosure — required first, then optional (#17)
        if kind == "parameters":
            required = [e for e in entries if getattr(e, "default", None) is None]
            optional = [e for e in entries if getattr(e, "default", None) is not None]
            dlists = cls._description_lists(block)
            if not dlists:
                return []
            dlist = dlists[0]
            items = list(getattr(dlist, "items", None) or [])
            # Split items positionally to match the entry split
            req_items = items[: len(required)]
            opt_items = items[len(required) :]
            param_nodes: list[Node] = []
            if required:
                param_nodes = cls._build_parameter_table(req_items, required, heading_offset, tier=1, link_map=link_map)
            else:
                param_nodes = []
            if optional:
                opt_nodes = cls._build_parameter_table(opt_items, optional, heading_offset, tier=2, link_map=link_map)
                if opt_nodes:
                    opt_dl = opt_nodes[0]
                    # Wrap optional parameters in Collapsible for progressive disclosure
                    collapsible = Collapsible(
                        title=Title(inlines=[Text("Optional parameters")]),
                        blocks=[opt_dl],
                    )
                    param_nodes.append(collapsible)
            return param_nodes

        # Attributes: single description list (existing behavior)
        attr_nodes: list[Node] = []
        for dlist in cls._description_lists(block):
            attr_nodes.extend(cls._description_list(dlist, entries, heading_offset))
        return attr_nodes

    @classmethod
    def _build_parameter_table(
        cls,
        items: Sequence[Node],
        entries: Sequence[Any],
        heading_offset: int,
        tier: int,
        link_map: dict[str, dict[str, str]] | None = None,
    ) -> list[Node]:
        """Build a parameter table (tier 1 = required, tier 2 = optional)."""
        from asciidoctrine.nodes import Table, TableRow, TableCell

        rows: list[TableRow] = []

        # Header row
        header_cells = [
            TableCell(blocks=[Paragraph(inlines=[Text("Parameter")])]),
            TableCell(blocks=[Paragraph(inlines=[Text("Type")])]),
            TableCell(blocks=[Paragraph(inlines=[Text("Description")])]),
        ]
        rows.append(TableRow(cells=header_cells))

        for item, entry in zip(items, entries):
            name = str(getattr(entry, "name", "") or "")
            type_name = getattr(entry, "type_name", "")

            # Parameter name with required/optional tag
            param_name_parts: list = [Text(name)]
            if getattr(entry, "default", None) is None:
                tag = Span(variant="param-required-tag", inlines=[Text("*required")])
                tag.attributes = {"role": "param-required-tag"}
                param_name_parts.append(tag)
            else:
                default_val = getattr(entry, "default", None)
                if default_val is not None:
                    param_name_parts.append(Text(f"default: {default_val}"))

            name_cell = TableCell(blocks=[Paragraph(inlines=param_name_parts)])

            # Type cell — type popover link when resolvable, plain text otherwise (#25)
            if type_name and link_map and type_name in link_map:
                type_cell = TableCell(blocks=cls._type_listings(type_name, link_map=link_map))
            elif type_name:
                type_cell = TableCell(blocks=[Paragraph(inlines=[Text(type_name)])])
            else:
                type_cell = TableCell(blocks=[])

            # Description cell
            description = cls._description_blocks(item, entry, heading_offset)
            desc_cell = TableCell(blocks=description)

            rows.append(TableRow(cells=[name_cell, type_cell, desc_cell]))

        table = Table(rows=rows)
        return [table]

    @classmethod
    def _build_description_item(
        cls,
        item: Node,
        entry: Any | None,
        heading_offset: int,
    ) -> DescriptionListItem:
        """Build a single DescriptionListItem from an item and its matching entry.

        If *entry* is None, preserves the item verbatim via `_plain_description_item`.
        Otherwise builds a term with name + type label and description blocks.
        """
        if entry is None:
            return cls._plain_description_item(item, heading_offset)

        name = str(getattr(entry, "name", "") or "")
        type_name = getattr(entry, "type_name", None)
        label = f"{name} ({type_name})" if type_name and name else name or _node_text(item)
        term = DescriptionListTerm(inlines=[Text(label)])
        blocks = cls._description_blocks(item, entry, heading_offset)
        return DescriptionListItem(terms=[term], blocks=blocks)

    @classmethod
    def _description_list_from_items(
        cls,
        dlist: Node,
        items: Sequence[Node],
        entries: Sequence[Any],
        heading_offset: int,
    ) -> list[Node]:
        """Build a DescriptionList from specific items and entry pairs.

        Same pairing logic as `_description_list`, but operates on explicit
        item/entry subsets rather than the full dlist. Used for tiered
        parameter disclosure (#17).
        """
        dlist_items: list[DescriptionListItem] = [
            cls._build_description_item(item, entry, heading_offset)
            for item, entry in zip(items, entries)
        ]
        if not dlist_items:
            return []
        return [DescriptionList(items=dlist_items)]

    @classmethod
    def _value_blocks_from_section(
        cls,
        block: Node,
        doc: Any,
        heading_offset: int,
        link_map: dict[str, dict[str, str]] | None = None,
    ) -> list[Node]:
        """Emit a returns/yields/receives/raises/warns-role block from its own items.

        The block's description-list items already carry the parsed description, so
        they are reused verbatim; the semantic model only contributes the cleaned-up
        type name. This matters: re-parsing the model's flattened description text
        would cost a full `asciidoctrine.parse_to_ast()` (Earley) pass per entry.

        `link_map` maps short type/exception names to link targets so return/raise
        type tokens can be rendered as clickable popover triggers (#18).
        """
        kind = _semantic_role(block)
        entries = list(getattr(doc, kind, None) or [])
        nodes: list[Node] = []
        index = 0
        for dlist in cls._description_lists(block):
            for item in getattr(dlist, "items", None) or []:
                entry = entries[index] if index < len(entries) else None
                index += 1
                description = list(getattr(item, "blocks", None) or [])
                if not description and entry is not None:
                    description = cls._build_paragraph_nodes(
                        str(getattr(entry, "description", "") or "").strip(), heading_offset
                    )
                nodes.extend(cls._make_value_node(kind, entry, item, description, link_map=link_map))
        return nodes

    @staticmethod
    def _description_lists(block: Node) -> list[Node]:
        """Return every description list inside *block*, including *block* itself."""
        return [n for n in _iter_nodes(block) if getattr(n, "name", "").lower() == "descriptionlist"]

    @classmethod
    def _type_listings(cls, type_name: str, link_map: dict[str, dict[str, str]] | None = None) -> list[Node]:
        """Return a source Listing for a type annotation, if there is one.

        When `link_map` is provided and the type name resolves in it, the type name
        is wrapped in a ``Ref`` node (rendered as an ``<a>``) pointing to the type's
        documentation page, carrying the ``type-popover`` role so the CSS tooltip
        can show the type definition inline (#18). Otherwise a plain Listing is
        returned, byte-identical to the previous behaviour.
        """
        if not type_name:
            return []
        if link_map and type_name in link_map:
            info = link_map[type_name]
            target = info["target"]
            kind = info.get("kind", "")
            desc = info.get("description", "")
            title = f"{kind}: {type_name}" if kind else target
            if desc:
                title = f"{title}\n{desc}"
            is_external = target.startswith("http://") or target.startswith("https://")
            if is_external:
                title = f"{title}\nExternal link"
            ref = Ref(
                variant="link",
                target=target,
                inlines=[Text(type_name)],
            )
            ref.attributes = {
                "role": "type-popover external" if is_external else "type-popover",
                "popover_title": title,
            }
            return [Paragraph(inlines=[ref])]
        return [Listing(inlines=[Text(type_name)], attributes={"style": "source", "language": "python"})]

    @classmethod
    def _type_info_inlines(cls, type_name: str, link_map: dict[str, dict[str, str]] | None = None) -> list[Node]:
        """Return inline nodes for a return type name with kind label and popover.

        Returns a list of inline nodes: a ``Ref`` link to the type's page (with
        ``type-popover`` role), optionally followed by an em-dash kind label.
        When the type name doesn't resolve in *link_map*, returns plain text.
        """
        if not type_name:
            return [Text("")]
        if link_map and type_name in link_map:
            info = link_map[type_name]
            target = info["target"]
            kind = info.get("kind", "")
            desc = info.get("description", "")
            title = f"{kind}: {type_name}" if kind else target
            if desc:
                title = f"{title}\n{desc}"
            is_external = target.startswith("http://") or target.startswith("https://")
            if is_external:
                title = f"{title}\nExternal link"
            ref = Ref(variant="link", target=target, inlines=[Text(type_name)])
            ref.attributes = {
                "role": "type-popover external" if is_external else "type-popover",
                "popover_title": title,
            }
            inlines: list[Node] = [ref]
            if kind:
                inlines.append(Text(f" — {kind}"))
            return inlines
        return [Text(type_name)]

    @classmethod
    def _make_value_node(
        cls,
        kind: str,
        entry: Any,
        item: Node,
        description: list[Node],
        link_map: dict[str, dict[str, str]] | None = None,
    ) -> list[Node]:
        """Build a labelled value node (card or admonition) for a value section.

        Creates either a returns-card (Open) for raises/returns/yields/receives,
        or a caution admonition for warns.
        """
        # Resolve the name used for label and card title
        name = (
            str(getattr(entry, "type_name", None) or getattr(entry, "name", "") or "").strip()
            if entry is not None
            else _node_text(
                getattr(item, "terms", [None])[0]
                if getattr(item, "terms", None)
                else None
            ).strip()
        )

        # Build label inlines using _type_info_inlines logic
        label_inlines = cls._type_info_inlines(name, link_map=link_map)
        # Ensure we always have meaningful content
        if not label_inlines or (len(label_inlines) == 1 and isinstance(label_inlines[0], Text) and not label_inlines[0].value):
            label_inlines = [Text(f"`{name}`" if name else "Exception")]

        blocks: list[Node] = [Paragraph(inlines=label_inlines)]
        blocks.extend(description)

        if kind == "warns":
            admon = Admonition(variant="caution", blocks=blocks)
            admon.name = "admonition"
            return [admon]
        card = Open(blocks=blocks)
        card.name = "returns-card"
        card.attributes = {"label": kind.upper()}
        return [card]

    @classmethod
    def _deprecated_block_nodes(
        cls, block: Node, doc: Any, heading_offset: int, link_map: dict[str, dict[str, str]] | None = None
    ) -> list[Node]:
        """Emit a deprecated-role block as a deprecation admonition.

        The block's own children are reused so inline markup survives; the model
        only supplies the version.
        """
        deprecation = getattr(doc, "deprecated", None)
        version = str(getattr(deprecation, "version", "") or "").strip() if deprecation else ""
        label = f"Deprecated since {version}" if version else "Deprecated"
        blocks: list[Node] = [Paragraph(inlines=[Text(label)])]
        for child in getattr(block, "blocks", None) or []:
            if getattr(child, "name", "").lower() in _DEPRECATED_LABELS:
                continue
            blocks.append(child)
        return [Admonition(variant="note", blocks=blocks)]

    @classmethod
    def _docstring_attribute_nodes(cls, doc: asciidocstring.AsciiDocStringDocument, heading_offset: int) -> list[Node]:
        """Emit attribute-driven notices (`:versionadded:` and friends).

        These are carried by AttributeEntry nodes, which render to nothing, so the
        typed admonitions are appended once the AST blocks have been walked.
        """
        nodes: list[Node] = []
        if doc.version_added:
            nodes.extend(cls._build_version_added_nodes(doc.version_added, heading_offset))
        for change in doc.version_changed:
            nodes.extend(cls._build_version_added_nodes(change, heading_offset))
        if doc.is_experimental:
            nodes.extend(cls._build_experimental_nodes(None, heading_offset))
        return nodes

    # ---- per-section builders ----------------------------------------------

    @classmethod
    def _build_example_sidebars(cls, examples: Sequence[Any], heading_offset: int) -> list[Node]:
        """Build sidebar-track Sidebar nodes, one per parsed example."""
        sidebars: list[Node] = []
        for example in examples:
            blocks = cls._build_source_nodes(getattr(example, "content", ""), example)
            if not blocks:
                continue
            sidebar = Sidebar(blocks=blocks)
            sidebar.attributes["role"] = "sidebar-track"
            sidebars.append(sidebar)
        return sidebars

    @classmethod
    def _description_list(cls, dlist: Node, entries: Sequence[Any], heading_offset: int) -> list[Node]:
        """Pair a description list's own items with the matching semantic entries.

        The entries are matched positionally, which is exact because asciidocstring
        appends them in document order as it walks the same block.
        """
        items: list[DescriptionListItem] = []
        for index, item in enumerate(getattr(dlist, "items", None) or []):
            entry = entries[index] if index < len(entries) else None
            if entry is None:
                items.append(cls._plain_description_item(item, heading_offset))
                continue
            name = str(getattr(entry, "name", "") or "")
            type_name = getattr(entry, "type_name", None)
            label = f"{name} ({type_name})" if type_name and name else name or _node_text(item)
            term = DescriptionListTerm(inlines=[Text(label)])
            blocks = cls._description_blocks(item, entry, heading_offset)
            items.append(DescriptionListItem(terms=[term], blocks=blocks))
        if not items:
            return []
        return [DescriptionList(items=items)]

    @classmethod
    def _description_blocks(cls, item: Node, entry: Any, heading_offset: int) -> list[Node]:
        """Return the description blocks for one entry.

        Prefers the item's own parsed blocks, which keep inline markup; falls back
        to re-parsing the model's flattened text when the item carries none.
        """
        blocks = list(getattr(item, "blocks", None) or [])
        if blocks:
            return blocks
        description = str(getattr(entry, "description", "") or "").strip()
        if description:
            return cls._build_paragraph_nodes(description, heading_offset)
        default = getattr(entry, "default", None)
        if default is not None:
            return [Paragraph(inlines=[Text(f"Default: `{default}`")])]
        return []

    @classmethod
    def _plain_description_item(cls, item: Node, heading_offset: int) -> DescriptionListItem:
        """Keep a description item that no semantic entry claims, verbatim."""
        return DescriptionListItem(
            terms=list(getattr(item, "terms", None) or []),
            blocks=list(getattr(item, "blocks", None) or []),
        )

    @staticmethod
    def _build_source_nodes(code: str, example: Any) -> list[Node]:
        """Build a source Listing for an example, flagging interactive (>>>) prompts."""
        if not code:
            return []
        language = str(getattr(example, "language", None) or "python")
        attributes: dict[str, Any] = {"style": "source", "language": language}
        for key, value in (getattr(example, "attributes", None) or {}).items():
            attributes[str(key)] = value
        listing = Listing(inlines=[Text(code)], attributes=attributes)
        if getattr(example, "is_interactive", False) and not attributes.get("role"):
            listing.attributes["role"] = "interactive"
        return [listing]

    @staticmethod
    def _build_paragraph_nodes(text: str, heading_offset: int) -> list[Node]:
        """Build paragraph nodes from text, parsing any AsciiDoc markup it contains."""
        if not text:
            return []
        if heading_offset > 0 and "==" in text:
            text = _shift_headings(text, heading_offset)
        try:
            ast = asciidoctrine.parse_to_ast(text)
            return list(ast.blocks)
        except Exception:
            return [Paragraph(inlines=[Text(text)])]

    @classmethod
    def _build_deprecated_nodes(cls, deprecation: Any, heading_offset: int) -> list[Node]:
        """Build a deprecated admonition with version and description."""
        blocks: list[Node] = []
        version = str(getattr(deprecation, "version", "") or "").strip()
        description = str(getattr(deprecation, "description", "") or "").strip()
        label = "Deprecated"
        if version:
            label += f" since {version}"
        blocks.append(Paragraph(inlines=[Text(label)]))
        if description:
            blocks.extend(cls._build_paragraph_nodes(description, heading_offset))
        return [Admonition(variant="note", blocks=blocks)]

    @classmethod
    def _build_version_added_nodes(cls, version: Any, heading_offset: int) -> list[Node]:
        """Build an 'Added in version X' admonition."""
        number = str(getattr(version, "version", "") or "").strip()
        description = str(getattr(version, "description", "") or "").strip()
        label = f"Added in version {number}" if number else "Added"
        blocks: list[Node] = [Paragraph(inlines=[Text(label)])]
        if description:
            blocks.extend(cls._build_paragraph_nodes(description, heading_offset))
        return [Admonition(variant="note", blocks=blocks)]

    @classmethod
    def _build_experimental_nodes(cls, _value: Any, heading_offset: int) -> list[Node]:
        """Build an 'experimental' admonition."""
        return [
            Admonition(
                variant="note",
                blocks=[Paragraph(inlines=[Text("This feature is experimental.")])],
            )
        ]

    # Handler names keyed by the semantic role of a top-level block. Resolved on the
    # class; every handler takes (block, doc, heading_offset) and returns ASG nodes.
    _SEMANTIC_BLOCK_HANDLERS: ClassVar[dict[str, str]] = {
        "examples": "_example_blocks_from_section",
        "parameters": "_list_blocks_from_section",
        "attributes": "_list_blocks_from_section",
        "returns": "_value_blocks_from_section",
        "yields": "_value_blocks_from_section",
        "receives": "_value_blocks_from_section",
        "raises": "_value_blocks_from_section",
        "warns": "_value_blocks_from_section",
        "deprecated": "_deprecated_block_nodes",
    }

    def _function_node(self, func: griffe.Function, depth: str, level: int, *, is_member: bool = False) -> Section:
        parsed = self._parse_docstring(self._raw_docstring(func.docstring))
        link_map = self._build_link_map(func)
        blocks: list[Node] = [self._signature_listing(self._build_signature_listing(func), link_map=link_map)]
        blocks.extend(self._docstring_nodes(func.docstring, level, parsed=parsed, link_map=link_map))
        for warning in self._docstring_rot_warnings(func, parsed):
            logger.warning(
                "Documentation drift detected for %s: %s",
                str(getattr(func, "name", None) or "unknown"),
                warning,
            )
        drawer = self._source_drawer(func)
        if drawer is not None:
            blocks.append(drawer)
        section = self._section(func.name, level, blocks)
        if is_member:
            section.attributes["role"] = "member-card"
        glyph = self._symbol_glyph(func, is_member=is_member)
        if glyph is not None:
            section.attributes["glyph"] = glyph
        pills = self._member_pills(func, is_member=is_member, parsed=parsed)
        if pills:
            section.attributes["pills"] = pills
        return section

    def _attribute_node(self, attr: griffe.Attribute, depth: str, level: int) -> Section:
        link_map = self._build_link_map(attr)
        blocks: list[Node] = [
            self._signature_listing(
                self._build_signature_listing(attr),
                aria_label="Attribute signature",
                link_map=link_map,
            )
        ]
        blocks.extend(self._docstring_nodes(attr.docstring, level, link_map=link_map))
        if attr.value is not None:
            blocks.append(Paragraph(inlines=[Text(f"Default value: {str(attr.value)}")]))
        section = self._section(attr.name, level, blocks)
        section.attributes["role"] = "member-card"
        glyph = self._symbol_glyph(attr)
        if glyph is not None:
            section.attributes["glyph"] = glyph
        return section

    def _class_node(self, cls: griffe.Class, depth: str, level: int) -> Section:
        parsed = self._parse_docstring(self._raw_docstring(cls.docstring))
        link_map = self._build_link_map(cls)
        blocks: list[Node] = [
            self._signature_listing(
                self._build_signature_listing(cls),
                aria_label="Class signature",
                link_map=link_map,
            )
        ]
        blocks.extend(self._docstring_nodes(cls.docstring, level, parsed=parsed, link_map=link_map))
        members = get_class_members(
            cls,
            include_private=self.options.include_private,
            include_special=self.options.include_special,
        )
        child_level = min(level + 1, 6)

        raw_attributes = [self._unwrap_member(m) for m in members["attributes"]]
        attributes = [m for m in raw_attributes if isinstance(m, griffe.Attribute)]
        if attributes and depth != "summary":
            items: list[DescriptionListItem] = []
            for attr in attributes:
                annotation = f" ({attr.annotation})" if attr.annotation else ""
                term = DescriptionListTerm(inlines=[Text(f"{attr.name}{annotation}")])
                description = self._docstring_nodes(attr.docstring, child_level, link_map=link_map)
                if attr.value is not None:
                    value = str(attr.value)
                    description.append(Paragraph(inlines=[Text(f"Default value: {value}")]))
                elif not description:
                    description = [Paragraph(inlines=[Text("(no description)")])]
                items.append(DescriptionListItem(terms=[term], blocks=description))
            attributes_section = self._section("Attributes", child_level, [DescriptionList(items=items)])
            attributes_section.attributes["role"] = "member-card"
            blocks.append(attributes_section)

        if depth in ("all", "methods"):
            raw_methods = [self._unwrap_member(m) for m in members["methods"]]
            blocks.extend(
                self._function_node(method, depth, child_level, is_member=True)
                for method in raw_methods
                if isinstance(method, griffe.Function)
            )

        if depth != "summary":
            raw_nested = [self._unwrap_member(m) for m in members["nested_classes"]]
            # Attenuate depth for nested classes to prevent runaway recursion:
            # "all" -> "classes" (show structure, not full recursive detail),
            # anything else -> "summary" (just the signature).
            nested_depth = "classes" if depth == "all" else "summary"
            blocks.extend(
                self._class_node(nested_class, nested_depth, child_level)
                for nested_class in raw_nested
                if isinstance(nested_class, griffe.Class)
            )

        section = self._section(cls.name, level, blocks)
        section.attributes["role"] = "doc-card"
        glyph = self._symbol_glyph(cls)
        if glyph is not None:
            section.attributes["glyph"] = glyph
        docstring_pills = self._docstring_pills(parsed)
        if docstring_pills:
            section.attributes["pills"] = docstring_pills
        return section

    def _module_nodes(self, module: griffe.Module, depth: str, level: int) -> list[Node]:
        link_map = self._build_link_map(module)
        blocks = self._docstring_nodes(module.docstring, max(0, level - 1), link_map=link_map)
        members = get_module_members(
            module,
            include_private=self.options.include_private,
            include_special=self.options.include_special,
        )

        raw_attributes = [self._unwrap_member(m) for m in members["attributes"]]
        if depth != "summary":
            blocks.extend(
                self._attribute_node(attr, depth, level) for attr in raw_attributes if isinstance(attr, griffe.Attribute)
            )
        if depth in ("all", "classes"):
            raw_classes = [self._unwrap_member(m) for m in members["classes"]]
            blocks.extend(self._class_node(cls, depth, level) for cls in raw_classes if isinstance(cls, griffe.Class))
        if depth in ("all", "functions"):
            raw_functions = [self._unwrap_member(m) for m in members["functions"]]
            blocks.extend(
                self._function_node(func, depth, level) for func in raw_functions if isinstance(func, griffe.Function)
            )

        if depth == "all":
            raw_submodules = [self._unwrap_member(m) for m in members["submodules"]]
            submodules = [mod for mod in raw_submodules if isinstance(mod, griffe.Module)]
            if submodules:
                items = []
                for submodule in submodules:
                    description = (
                        submodule.docstring.value.splitlines()[0] if submodule.docstring and submodule.docstring.value else ""
                    )
                    items.append(
                        DescriptionListItem(
                            terms=[DescriptionListTerm(inlines=[Text(submodule.path)])],
                            blocks=[Paragraph(inlines=[Text(description)])] if description else [],
                        )
                    )
                submodules_section = self._section("Submodules", level, [DescriptionList(items=items)])
                submodules_section.attributes["role"] = "member-card"
                blocks.append(submodules_section)

        return blocks