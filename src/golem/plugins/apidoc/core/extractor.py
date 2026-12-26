from __future__ import annotations

import contextvars
import logging
from pathlib import Path
from collections.abc import Sequence

import griffe

__all__ = [
    "GriffeContextFilter",
    "clear_griffe_cache",
    "clear_griffe_context",
    "create_griffe_loader",
    "ensure_griffe_context_filter",
    "get_class_members",
    "get_module_members",
    "get_shared_griffe_loader",
    "is_symbol_visible",
    "lookup_loaded_object",
    "resolve_symbol",
    "set_griffe_context",
]


# ---------------------------------------------------------------------------
# Griffe warning context tracking
# ---------------------------------------------------------------------------
# Griffe emits logging warnings (e.g. "No type or annotation for parameter ...")
# with a bare ``<module>`` context because it parses docstrings/source in
# isolation.  Golem tracks the current module/object being processed so these
# warnings can be augmented with useful context.
_griffe_context: contextvars.ContextVar[dict | None] = contextvars.ContextVar("_griffe_context", default=None)


def set_griffe_context(module_path: str | None = None, object_name: str | None = None) -> None:
    """Record the module/object currently being processed by griffe.

    Called before griffe calls so that any warnings griffe emits can be
    annotated with the module/object/line context.
    """
    ensure_griffe_context_filter()
    _griffe_context.set({"module_path": module_path, "object_name": object_name})


def clear_griffe_context() -> None:
    """Clear the griffe context."""
    _griffe_context.set(None)


class GriffeContextFilter(logging.Filter):
    """Augment griffe log records with module/object context from Golem."""

    def filter(self, record: logging.LogRecord) -> bool:
        ctx = _griffe_context.get()
        if ctx is None:
            return True
        module_path = ctx.get("module_path")
        object_name = ctx.get("object_name")
        if module_path or object_name:
            parts = [p for p in (module_path, object_name) if p]
            prefix = ".".join(parts)
            record.msg = f"[{prefix}] " + str(record.msg)
        return True


def ensure_griffe_context_filter() -> None:
    """Attach ``GriffeContextFilter`` lazily and idempotently to the ``griffe`` logger."""
    griffe_logger = logging.getLogger("griffe")
    if not any(isinstance(f, GriffeContextFilter) for f in griffe_logger.filters):
        griffe_logger.addFilter(GriffeContextFilter())


def create_griffe_loader(
    search_paths: Sequence[str | Path] | None = None,
    docstring_parser: griffe.DocstringStyle | griffe.Parser | None = None,
) -> griffe.GriffeLoader:
    """Create and configure a GriffeLoader instance with the given search paths."""
    ensure_griffe_context_filter()
    sp = [str(p) for p in search_paths] if search_paths is not None else None
    return griffe.GriffeLoader(search_paths=sp, docstring_parser=docstring_parser)


_griffe_loader_cache: dict[tuple[tuple[str, ...], str], griffe.GriffeLoader] = {}
_griffe_symbol_cache: dict[tuple[int, str, int | None], griffe.Object | griffe.Alias] = {}


def get_shared_griffe_loader(
    search_paths: Sequence[str | Path] | None = None,
    docstring_parser: griffe.DocstringStyle | griffe.Parser | None = None,
) -> griffe.GriffeLoader:
    """Return a build-scoped shared GriffeLoader for the given search paths."""
    sp_key = tuple(str(p) for p in search_paths) if search_paths is not None else ()
    parser_key = str(docstring_parser) if docstring_parser is not None else ""
    cache_key = (sp_key, parser_key)
    loader = _griffe_loader_cache.get(cache_key)
    if loader is None:
        loader = create_griffe_loader(search_paths=search_paths, docstring_parser=docstring_parser)
        _griffe_loader_cache[cache_key] = loader
    return loader


def clear_griffe_cache() -> None:
    """Clear build-scoped Griffe loader and symbol lookup caches."""
    _griffe_loader_cache.clear()
    _griffe_symbol_cache.clear()


def lookup_loaded_object(loader: griffe.GriffeLoader | object, dotted_path: str) -> griffe.Object | griffe.Alias | None:
    """Return an already-loaded Griffe object from ``loader.modules_collection``, or ``None``."""
    collection = getattr(loader, "modules_collection", None)
    if collection is None:
        return None
    parts = [p for p in dotted_path.split(".") if p]
    if not parts:
        return None
    current: object = collection
    for part in parts:
        members = getattr(current, "members", None)
        if not isinstance(members, dict) or part not in members:
            return None
        current = members[part]
    if isinstance(current, (griffe.Object, griffe.Alias)):
        return current
    return None


def resolve_symbol(
    loader: griffe.GriffeLoader,
    symbol_path: str,
    max_depth: int | None = None,
) -> griffe.Object | griffe.Alias:
    """Resolve a fully qualified symbol path (module, class, function, or attribute)

    using the provided GriffeLoader.

    `max_depth` bounds how many remaining path components may be resolved after
    the top-level module is loaded.  ``None`` (default) walks the full path;
    ``0`` returns the loaded module without descending into its members; a
    positive integer stops after that many levels.  Bounding the walk avoids
    deep transitive stdlib imports (and their ``AliasResolutionError`` warnings)
    when callers only need a shallow target.
    """
    normalized_path = symbol_path.strip()
    is_shared_loader = any(cached is loader for cached in _griffe_loader_cache.values())
    cache_key = (id(loader), normalized_path, max_depth)
    if is_shared_loader:
        cached_symbol = _griffe_symbol_cache.get(cache_key)
        if cached_symbol is not None:
            return cached_symbol

    parts = normalized_path.split(".")
    if not parts or not parts[0]:
        raise ValueError(f"Invalid empty symbol path: '{symbol_path}'")

    # Try loading from the longest module prefix to the shortest
    loaded_mod: griffe.Module | None = None
    remaining_parts: list[str] = []

    for i in range(len(parts), 0, -1):
        mod_name = ".".join(parts[:i])
        already_loaded = lookup_loaded_object(loader, mod_name)
        if already_loaded is not None:
            if isinstance(already_loaded, griffe.Module):
                loaded_mod = already_loaded
                remaining_parts = parts[i:]
                break
            # Already loaded as a non-module member (e.g. Class/Function/Attribute);
            # skip loader.load(mod_name) and continue to its enclosing module prefix.
            continue
        try:
            set_griffe_context(module_path=mod_name, object_name=mod_name)
            mod = loader.load(mod_name)
            if isinstance(mod, griffe.Module):
                loaded_mod = mod
                remaining_parts = parts[i:]
                break
        except Exception:
            continue
        finally:
            clear_griffe_context()

    if loaded_mod is None:
        raise ValueError(f"Could not load or resolve module for symbol path: '{symbol_path}'")

    # Enforce the caller's resolution-depth bound before descending into members.
    if max_depth is not None:
        if max_depth <= 0:
            remaining_parts = []
        elif len(remaining_parts) > max_depth:
            remaining_parts = remaining_parts[:max_depth]

    current: griffe.Object | griffe.Alias = loaded_mod
    try:
        for part in remaining_parts:
            if isinstance(current, (griffe.Module, griffe.Class)):
                if part in current.members:
                    set_griffe_context(
                        module_path=getattr(current, "path", None),
                        object_name=f"{current.path}.{part}" if hasattr(current, "path") else part,
                    )
                    current = current.members[part]
                else:
                    raise ValueError(f"Symbol '{part}' not found in '{current.path}'")
            else:
                raise ValueError(f"Cannot resolve child member '{part}' from '{current.path}' ({type(current).__name__})")
    finally:
        clear_griffe_context()

    if is_shared_loader:
        _griffe_symbol_cache[cache_key] = current
    return current


def is_symbol_visible(
    name: str,
    include_private: bool = False,
    include_special: bool = False,
    is_init_allowed: bool = True,
) -> bool:
    """Determine if a symbol name should be included in documentation based on visibility rules."""
    if name == "__init__" and is_init_allowed:
        return True
    if name.startswith("__") and name.endswith("__"):
        return include_special
    if name.startswith("_"):
        return include_private
    return True


def _is_defined_locally(member: griffe.Object | griffe.Alias) -> bool:
    """Return True if *member* is defined in the current module, not imported."""
    return not getattr(member, "is_imported", False)


def get_module_members(
    module: griffe.Module,
    include_private: bool = False,
    include_special: bool = False,
) -> dict[str, list[griffe.Object | griffe.Alias]]:
    """Extract grouped members (classes, functions, attributes, modules) for a module.

    Imported symbols are excluded so that pages only render symbols defined in
    the module itself.
    """
    classes: list[griffe.Object | griffe.Alias] = [
        cls
        for name, cls in module.classes.items()
        if is_symbol_visible(name, include_private=include_private, include_special=include_special)
        and _is_defined_locally(cls)
    ]
    functions: list[griffe.Object | griffe.Alias] = [
        func
        for name, func in module.functions.items()
        if is_symbol_visible(name, include_private=include_private, include_special=include_special)
        and _is_defined_locally(func)
    ]
    attributes: list[griffe.Object | griffe.Alias] = [
        attr
        for name, attr in module.attributes.items()
        if is_symbol_visible(name, include_private=include_private, include_special=include_special)
        and _is_defined_locally(attr)
    ]
    submodules: list[griffe.Object | griffe.Alias] = [
        submod
        for name, submod in module.modules.items()
        if is_symbol_visible(name, include_private=include_private, include_special=include_special)
    ]

    return {
        "classes": classes,
        "functions": functions,
        "attributes": attributes,
        "submodules": submodules,
    }


def get_class_members(
    cls: griffe.Class,
    include_private: bool = False,
    include_special: bool = False,
) -> dict[str, list[griffe.Object | griffe.Alias]]:
    """Extract grouped members (methods, attributes, nested classes) for a class.

    Imported symbols are excluded so that pages only render symbols defined in
    the class itself.
    """
    methods: list[griffe.Object | griffe.Alias] = [
        func
        for name, func in cls.functions.items()
        if is_symbol_visible(name, include_private=include_private, include_special=include_special)
        and _is_defined_locally(func)
    ]
    attributes: list[griffe.Object | griffe.Alias] = [
        attr
        for name, attr in cls.attributes.items()
        if is_symbol_visible(name, include_private=include_private, include_special=include_special)
        and _is_defined_locally(attr)
    ]
    nested_classes: list[griffe.Object | griffe.Alias] = [
        nested
        for name, nested in cls.classes.items()
        if is_symbol_visible(name, include_private=include_private, include_special=include_special)
        and _is_defined_locally(nested)
    ]

    return {
        "methods": methods,
        "attributes": attributes,
        "nested_classes": nested_classes,
    }
