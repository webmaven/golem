"""Member assembly mixins for the AsciiDoc API doc generator."""

from __future__ import annotations

from typing import Any
from collections.abc import Sequence

import griffe
from asciidoctrine.nodes import Admonition, Node, Paragraph, Text

from .extractor import clear_griffe_context, lookup_loaded_object, resolve_symbol, set_griffe_context
from .nodes import NodesMixin
from .primitives import _short_description

__all__ = ["MembersMixin"]


class MembersMixin(NodesMixin):
    """Collect package members, render the member index, and assemble ASG nodes."""

    _loader: Any

    def load_package(self, package_name: str) -> griffe.Module:
        """Load a Python package or module using Griffe."""
        cached = lookup_loaded_object(self._loader, package_name)
        if isinstance(cached, griffe.Module):
            return cached
        set_griffe_context(module_path=package_name, object_name=package_name)
        try:
            obj = self._loader.load(package_name)
            if not isinstance(obj, griffe.Module):
                raise TypeError(f"Loaded object for '{package_name}' is not a Module: {type(obj).__name__}")
            return obj
        finally:
            clear_griffe_context()

    def resolve_symbol(self, symbol_path: str, max_depth: int | None = None) -> griffe.Object | griffe.Alias:
        """Resolve a fully qualified symbol path to a Griffe object or alias."""
        return resolve_symbol(self._loader, symbol_path, max_depth=max_depth)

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
            lines.append('[cols="1,2,1,1,1",frame=topbot,options=header]')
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
                lines.append(
                    f"|a[{name}]({target}.adoc#{'_'.join(name.split())}) | {desc_short} | {kind} | {module} | {line_str}"
                )
            lines.append("|===")
            lines.append("")

        return "\n".join(lines)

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
                MembersMixin.ensure_absolute_levels(child_blocks, base_level=next_level)

            items = getattr(node, "items", None)
            if isinstance(items, list) and items:
                for item in items:
                    item_blocks = getattr(item, "blocks", None)
                    if isinstance(item_blocks, list) and item_blocks:
                        MembersMixin.ensure_absolute_levels(item_blocks, base_level=base_level)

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
            obj = self.resolve_symbol(symbol, max_depth=self.options.max_resolve_depth)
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
