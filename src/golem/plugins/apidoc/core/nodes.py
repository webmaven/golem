"""Node assembly mixins for the AsciiDoc API doc generator."""

from __future__ import annotations

import logging
from collections.abc import Sequence

from asciidoctrine.nodes import (
    DescriptionList,
    DescriptionListItem,
    DescriptionListTerm,
    Node,
    Paragraph,
    Section,
    Sidebar,
    Text,
    Title,
)

import griffe

from .extractor import get_class_members, get_module_members
from .symbols import SymbolsMixin


logger = logging.getLogger("golem.plugins.apidoc")


class NodesMixin(SymbolsMixin):
    """Assemble ASG nodes (sections, member cards, drawers) for documented members."""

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
    def _section(title: str, level: int, blocks: Sequence[Node]) -> Section:
        """Build a titled API section at an explicit absolute heading level."""
        return Section(
            level=level,
            title=Title(inlines=[Text(title)]),
            blocks=blocks,
            absolute_level=level,
        )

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
            # Wave 7 (#26): place the source drawer in the split-screen sidebar track
            # so API pages render prose beside the source sidebar instead of below it.
            # The behaviour is configurable via the plugin's source_drawers_in_sidebars
            # option (default True).
            if self.options.source_drawers_in_sidebars:
                source_sidebar = Sidebar(blocks=[drawer])
                source_sidebar.attributes["role"] = "sidebar-track"
                blocks.append(source_sidebar)
            else:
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
