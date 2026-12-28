"""Symbol classification mixins for the AsciiDoc API doc generator."""

from __future__ import annotations

from typing import Any

import asciidocstring
import griffe

from .sources import SourcesMixin
from .primitives import (
    GLYPH_MAP,
    _GLYPH_EXCEPTION,
    _GLYPH_INTERFACE,
    _GLYPH_TYPE,
    _short_description,
    _slugify_name,
)

__all__ = ["SymbolsMixin"]


class SymbolsMixin(SourcesMixin):
    """Classify documented members into glyph kinds and build link maps."""

    intersphinx_inventory: Any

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
    def _docstring_pills(parsed: asciidocstring.AsciiDocstringDocument | None) -> list[dict[str, str | None]]:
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
            reason = str(getattr(deprecated, "reason", "") or "").strip()
            pills.append({"text": "Deprecated", "css_class": "pill-deprecated", "title": reason or None})

        if getattr(parsed, "is_experimental", False):
            pills.append({"text": "Experimental", "css_class": "pill-experimental", "title": None})
        return pills

    def _member_pills(
        self,
        obj: Any,
        *,
        is_member: bool,
        parsed: asciidocstring.AsciiDocstringDocument | None = None,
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

    def _get_intersphinx_maps(
        self,
    ) -> tuple[dict[str, dict[str, str]], dict[tuple[str, str], dict[str, str]]]:
        """Build and cache intersphinx link maps: (fqn+short map, (top_pkg, short) map)."""
        inv = self.intersphinx_inventory
        inv_key = (id(inv), len(inv))
        cached = getattr(self, "_intersphinx_link_map_cache", None)
        if cached is not None and cached[0] == inv_key:
            return cached[1], cached[2]

        base: dict[str, dict[str, str]] = {}
        pkg_short: dict[tuple[str, str], dict[str, str]] = {}
        py_entries: list[tuple[str, dict[str, str]]] = []
        for name, info in inv.items():
            # Restrict Python signature linking to Python domain symbols (skip C-API params, std:doc, etc.).
            if info.get("domain", "py") != "py":
                continue
            entry = {
                "target": info["uri"],
                "kind": info.get("type", "").capitalize(),
                "description": info.get("display", name),
            }
            py_entries.append((name, entry))
            if name not in base:
                base[name] = entry

        # Pass 2: populate short-name fallbacks only when no exact top-level symbol (e.g. `str`, `dict`) exists.
        for name, entry in py_entries:
            parts = name.split(".")
            short_name = parts[-1]
            if short_name != name:
                if short_name not in base:
                    base[short_name] = entry
                pkg_key = (parts[0], short_name)
                if pkg_key not in pkg_short:
                    pkg_short[pkg_key] = entry

        self._intersphinx_link_map_cache = (inv_key, base, pkg_short)
        return base, pkg_short

    def _get_intersphinx_base_map(self) -> dict[str, dict[str, str]]:
        """Build and cache the intersphinx portion of the symbol link map."""
        base, _ = self._get_intersphinx_maps()
        return base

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

        # Start from cached (intersphinx + enclosing module) base map.
        inv = self.intersphinx_inventory
        mod_cache: dict[tuple[int, int, int], dict[str, dict[str, str]]] = getattr(self, "_module_link_map_cache", None) or {}
        self._module_link_map_cache = mod_cache
        cache_key = (id(module), id(inv), len(inv))
        module_base = mod_cache.get(cache_key)
        if module_base is None:
            intersphinx_base, pkg_short = self._get_intersphinx_maps()
            module_base = dict(intersphinx_base)
            current_top_pkg = current_module_path.split(".")[0] if current_module_path else ""
            if module is not None:
                for collection in (
                    getattr(module, "classes", None),
                    getattr(module, "functions", None),
                    getattr(module, "attributes", None),
                    getattr(module, "members", None),
                ):
                    if not isinstance(collection, dict):
                        continue
                    for name, member in collection.items():
                        key = str(name)
                        is_imported = bool(getattr(member, "is_imported", False) or getattr(member, "is_alias", False))
                        if collection is getattr(module, "members", None) and not is_imported:
                            continue
                        if is_imported:
                            target_path = SymbolsMixin._resolve_alias_target_path(member)
                            if not target_path:
                                try:
                                    target = getattr(member, "target", None)
                                    target_path = getattr(target, "path", None) if target is not None else None
                                except Exception:
                                    target_path = None
                            if target_path:
                                target_parts = str(target_path).split(".")
                                target_top_pkg = target_parts[0]
                                # External package import: resolve via intersphinx rather than a broken relative HTML path.
                                if current_top_pkg and target_top_pkg != current_top_pkg:
                                    ext_entry = intersphinx_base.get(str(target_path)) or pkg_short.get(
                                        (target_top_pkg, target_parts[-1])
                                    )
                                    if ext_entry is not None:
                                        module_base[key] = ext_entry
                                    continue
                        module_base[key] = {
                            "target": SymbolsMixin._link_target(member, current_module_path),
                            "kind": self._kind_label(member),
                            "description": _short_description(member),
                        }
            mod_cache[cache_key] = module_base

        link_map = dict(module_base)

        # Add the object's own direct members (classes and functions expose them).
        # Skip when obj IS the enclosing module — the cached module_base already covered it.
        if obj is not module:
            for attr_name in ("classes", "functions", "attributes"):
                collection = getattr(obj, attr_name, None)
                if isinstance(collection, dict):
                    for name, member in collection.items():
                        link_map[str(name)] = {
                            "target": SymbolsMixin._link_target(member, current_module_path),
                            "kind": self._kind_label(member),
                            "description": _short_description(member),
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
    def _resolve_alias_target_path(member: Any) -> str | None:
        """Follow ``Alias.target_path`` hops within ``modules_collection`` without raising.

        Returns the terminal dotted target path (which may reside in an external
        package outside the loaded collection), or ``None`` if absent. Tracks
        visited dotted target paths to terminate cycles even when Griffe
        synthesizes fresh ``Alias`` wrapper instances during member lookup.
        """
        seen_paths: set[str] = set()
        current: Any = member
        last_target_path: str | None = None
        while current is not None:
            target_path = getattr(current, "target_path", None)
            if not target_path:
                break
            target_str = str(target_path)
            if target_str in seen_paths:
                break
            seen_paths.add(target_str)
            last_target_path = target_str
            collection = getattr(current, "modules_collection", None)
            if collection is None:
                break
            try:
                nxt = collection.get_member(last_target_path)
            except (
                KeyError,
                AttributeError,
                griffe.AliasResolutionError,
                griffe.CyclicAliasError,
            ):
                # Terminal or intermediate hop lives outside the loaded collection or cycles.
                break
            current = nxt
        return last_target_path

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
            try:
                target = getattr(member, "target", None)
            except (griffe.AliasResolutionError, griffe.CyclicAliasError):
                target = None
            target_path = getattr(target, "path", None) if target is not None else None
            if not target_path:
                target_path = SymbolsMixin._resolve_alias_target_path(member) or getattr(member, "path", None)
            if target_path:
                parts = str(target_path).split(".")
                if len(parts) > 1:
                    html_file = SymbolsMixin._relative_html_path(current_module_path, ".".join(parts[:-1]))
                    return f"{html_file}#{_slugify_name(parts[-1])}"
        return "#" + _slugify_name(name)
