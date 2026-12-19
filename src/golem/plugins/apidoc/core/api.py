from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional
from collections.abc import Sequence

from asciidoctrine.nodes import Node, Section
import griffe

from .extractor import create_griffe_loader, set_griffe_context, clear_griffe_context
from .members import MembersMixin
from .primitives import _nodes_to_adoc


def _module_display_title(name: str) -> str:
    """Derive a human-readable title from a Python module or package name."""
    cleaned = name.replace("-", " ").replace("_", " ")
    return " ".join(word.capitalize() for word in cleaned.split()) or name


logger = logging.getLogger("golem.plugins.apidoc")

# Module-level intersphinx inventory shared between generate_all_docs and
# _expand_macro_node (called from on_asg_created hook). The inventory is loaded
# by generate_all_docs and read by _expand_macro_node so that type popovers
# render correctly even when the macro transformer creates a new AsciiDocApi.
_intersphinx_inventory: dict[str, dict[str, str]] = {}


@dataclass
class ApiGenOptions:
    """Configuration options for AsciiDoc API documentation generation."""

    docstring_style: str = "auto"
    depth: str = "all"
    include_private: bool = False
    include_special: bool = False
    heading_level_offset: int = 0
    source_drawers_in_sidebars: bool = False
    extra_options: dict[str, str] = field(default_factory=dict)

    # Maximum number of symbol-resolution levels Griffe may traverse when resolving
    # imported symbols. ``None`` (default) means no limit: it walks the full import
    # closure and can descend deep into the standard library, which can be slow and
    # emit ``AliasResolutionError`` warnings for stdlib aliases such as
    # ``sqlite3.dbapi2._deprecated_version``.  Set to ``0`` to stop after the top
    # level module, or to a small positive integer to bound the walk.
    max_resolve_depth: Optional[int] = None


class AsciiDocApi(MembersMixin):
    """Standalone engine for extracting Python package structure and formatting it into AsciiDoc."""

    def __init__(
        self,
        search_paths: Sequence[str | Path] | None = None,
        options: ApiGenOptions | None = None,
        intersphinx_inventory: dict[str, dict[str, str]] | None = None,
        loader: griffe.GriffeLoader | None = None,
    ) -> None:
        self.search_paths: list[str | Path] = list(search_paths) if search_paths is not None else []
        self.options: ApiGenOptions = options or ApiGenOptions()
        self._loader: griffe.GriffeLoader = (
            loader if loader is not None else create_griffe_loader(search_paths=self.search_paths)
        )
        self.intersphinx_inventory: dict[str, dict[str, str]] = intersphinx_inventory or {}

    def render_symbol(self, symbol_path: str, depth: str | None = None) -> Node | list[Node]:
        """Resolve and render any symbol (module, class, function, attribute) to AsciiDoc."""
        target_depth = depth if depth is not None else self.options.depth
        obj = self.resolve_symbol(symbol_path, max_depth=self.options.max_resolve_depth)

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
    ) -> list[Node]:
        """Render a Griffe Module object to a list of ASG nodes."""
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
                has_submodules = any(isinstance(s, griffe.Module) for s in mod.modules.values())
                rel_name = mod.path.replace(".", "/")
                if has_submodules:
                    adoc_path = f"{rel_name}/index.adoc"
                    title = _module_display_title(mod.name)
                    docs[adoc_path] = f"= {title}\n:nav_title: {title}\n\ngolem.apidoc::{mod.path}[depth=all]\n"
                else:
                    adoc_path = f"{rel_name}.adoc"
                    docs[adoc_path] = f"golem.apidoc::{mod.path}[depth=all]\n"
                for submod in mod.modules.values():
                    if isinstance(submod, griffe.Module):
                        _walk_macro(submod)

            _walk_macro(root_module)
            return docs

        def _walk_full(mod: griffe.Module) -> None:
            has_submodules = any(isinstance(s, griffe.Module) for s in mod.modules.values())
            rel_name = mod.path.replace(".", "/")
            if has_submodules:
                adoc_path = f"{rel_name}/index.adoc"
            else:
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

        # Load intersphinx inventories
        intersphinx_inventory: dict[str, dict[str, str]] = {}
        if intersphinx_mapping:
            from .intersphinx import load_objects_inv

            for name, (url, local_path) in intersphinx_mapping.items():
                inventory, error = load_objects_inv(url, local_path, cache_dir=Path.cwd() / ".golem" / "cache" / "intersphinx")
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
