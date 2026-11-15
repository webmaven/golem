from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Sequence

import asciidocstring
from asciidoctrine.nodes import (
    Admonition,
    DescriptionList,
    DescriptionListItem,
    DescriptionListTerm,
    Node,
    Paragraph,
    Section,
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
from .primitives import (  # noqa: F401
    GLYPH_MAP as GLYPH_MAP,
    _COLLAPSED_DOCSTRING_MARKER_TEMPLATE as _COLLAPSED_DOCSTRING_MARKER_TEMPLATE,
    _DECORATOR_RE as _DECORATOR_RE,
    _EXAMPLE_BLOCKS as _EXAMPLE_BLOCKS,
    _GLYPH_EXCEPTION as _GLYPH_EXCEPTION,
    _GLYPH_INTERFACE as _GLYPH_INTERFACE,
    _GLYPH_TYPE as _GLYPH_TYPE,
    _MAX_COLLAPSED_DOCSTRING_ROWS as _MAX_COLLAPSED_DOCSTRING_ROWS,
    _SUPPORTED_STYLES as _SUPPORTED_STYLES,
    _DEPRECATED_LABELS as _DEPRECATED_LABELS,
    _inline_text as _inline_text,
    _iter_nodes as _iter_nodes,
    _nodes_to_adoc as _nodes_to_adoc,
    _short_description as _short_description,
    _shift_headings as _shift_headings,
    _slugify_name as _slugify_name,
    _semantic_role as _semantic_role,
    _node_text as _node_text,
    BridgeStyle as BridgeStyle,
    DocstringStyle as DocstringStyle,
)
from .sources import SourcesMixin

logger = logging.getLogger("golem.plugins.apidoc")

# Module-level intersphinx inventory shared between generate_all_docs and
# _expand_macro_node (called from on_asg_created hook). The inventory is loaded
# by generate_all_docs and read by _expand_macro_node so that type popovers
# render correctly even when the macro transformer creates a new ApiDocApi.
_intersphinx_inventory: dict[str, dict[str, str]] = {}


@dataclass
class ApiGenOptions:
    """Configuration options for AsciiDoc API documentation generation."""

    docstring_style: str = "auto"
    depth: str = "all"
    include_private: bool = False
    include_special: bool = False
    heading_level_offset: int = 0
    extra_options: dict[str, str] = field(default_factory=dict)


class AsciiDocApi(SourcesMixin):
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
                                "kind": self._kind_label(member),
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
                                "kind": self._kind_label(member),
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
                                "kind": self._kind_label(member),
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
                                    "kind": self._kind_label(m_member),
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
                                    "kind": self._kind_label(m_member),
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
    def _base_names(obj: Any) -> set[str]:
        """Best-effort base-class names; never triggers alias resolution."""
        names: set[str] = set()
        try:
            for base in getattr(obj, "bases", None) or []:
                names.add(str(base).rsplit(".", 1)[-1])
        except Exception:
            pass
        return names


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
            special = cls._class_kind_label(bases)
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

    @classmethod
    def _kind_label(cls, member: Any) -> str:
        """Return a human-readable kind label for *member* (e.g. 'Type', 'Exception')."""
        kind = getattr(member, "kind", None)
        if kind is None:
            return ""
        kind_value = getattr(kind, "value", kind)
        if kind_value == "class":
            bases = cls._base_names(member)
            special = cls._class_kind_label(bases)
            if special is not None:
                return special
        return str(kind_value).capitalize()

    @staticmethod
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
                        "kind": self._kind_label(member),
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
                            "kind": self._kind_label(member),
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












    # ---- docstring parsing -------------------------------------------------





    # ---- per-block dispatch -------------------------------------------------















    # ---- per-section builders ----------------------------------------------










    # Handler names keyed by the semantic role of a top-level block. Resolved on the
    # class; every handler takes (block, doc, heading_offset) and returns ASG nodes.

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
