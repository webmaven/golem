from __future__ import annotations

import hashlib
import logging
from pathlib import Path
import sys
from typing import TYPE_CHECKING, Any, Self
from collections.abc import Sequence

from asciidoctrine.nodes import Admonition, Document, Header, Node, NodeTransformer, Paragraph, Text, Title
import click

from golem.plugins import GolemPlugin, hookimpl
from .core.api import ApiGenOptions, AsciiDocApi
from .core.extractor import clear_griffe_cache, ensure_griffe_context_filter, get_shared_griffe_loader, lookup_loaded_object


def _invsphinx_hint(url: str, error: str | None) -> str:
    """Return a helpful suggestion for resolving an intersphinx inventory load failure."""
    if error is None:
        return "Check that the URL serves a valid Sphinx objects.inv file."
    error_lower = error.lower()
    if "http 404" in error_lower:
        return (
            f"The URL '{url}/objects.inv' returned 404. "
            "Check the inventory URL in [api.intersphinx], or try appending '/objects.inv' manually "
            "to confirm the path. You can also use a local path: [api.intersphinx] name = ['https://...', 'local/objects.inv']"
        )
    if "http 403" in error_lower:
        return (
            f"The URL '{url}/objects.inv' returned 403 (forbidden). "
            "The site may block automated fetching. Try downloading objects.inv manually and "
            "referencing it locally: [api.intersphinx] name = ['https://...', '/path/to/objects.inv']"
        )
    if "cannot reach" in error_lower or "connection" in error_lower or "dns" in error_lower:
        return (
            f"Cannot reach '{url}'. Check your network connection or the inventory URL. "
            "Alternatively, download objects.inv and reference it locally: "
            "[api.intersphinx] name = ['https://...', '/path/to/objects.inv']"
        )
    if "parse" in error_lower:
        return (
            f"The inventory at '{url}/objects.inv' could not be parsed. "
            "It may not be a valid Sphinx objects.inv file. "
            "Try a different URL or provide a local file: "
            "[api.intersphinx] name = ['https://...', '/path/to/objects.inv']"
        )
    return (
        f"Failed to load '{url}/objects.inv': {error}. "
        "Check the inventory URL in [api.intersphinx], or use a local path: "
        "[api.intersphinx] name = ['https://...', '/path/to/objects.inv']"
    )


_TEMPLATES_DIR: Path = Path(__file__).parent / "templates" / "html5"

if TYPE_CHECKING:
    from golem.cache import BuildCache
    from golem.config import GolemConfig


def _resolve_api_package_roots(config: GolemConfig) -> list[Path]:
    """Resolve configured ``api_packages`` to their Python package directories or module files."""
    roots: list[Path] = []
    search_bases = [Path("src"), Path.cwd(), *(Path(p) for p in sys.path if p)]
    for pkg in getattr(config, "api_packages", None) or []:
        pkg_str = str(pkg)
        pkg_path = Path(pkg_str)
        if pkg_path.exists() and (pkg_path.is_dir() or pkg_path.is_file()):
            if pkg_path not in roots:
                roots.append(pkg_path)
            continue
        pkg_rel = Path(*pkg_str.split("."))
        for base in search_bases:
            cand = base / pkg_rel
            if cand.is_dir():
                if cand not in roots:
                    roots.append(cand)
                break
            py_cand = cand.with_suffix(".py")
            if py_cand.is_file():
                if py_cand not in roots:
                    roots.append(py_cand)
                break
    return roots


def _collect_external_py_inputs(config: GolemConfig) -> list[Path]:
    """Return Python source files for configured ``api_packages`` for unified staleness tracking."""
    py_files: list[Path] = []
    for pkg_root in _resolve_api_package_roots(config):
        if pkg_root.is_file():
            py_files.append(pkg_root)
        elif pkg_root.is_dir():
            py_files.extend(sorted(pkg_root.rglob("*.py")))
    return py_files


__all__ = [
    "AsciiDocApi",
    "ApiGenOptions",
    "ApidocMacroTransformer",
    "ApidocPlugin",
    "clear_griffe_cache",
]

logger = logging.getLogger("golem.plugins.apidoc")


class ApidocMacroTransformer(NodeTransformer):
    """AST transformer that splices `golem.apidoc::target[...]` block macros into document ASG."""

    # Class-level memoization cache for module-file walks, keyed by (module path, max_depth).
    # Shared across all ApidocMacroTransformer instances so that the stdlib import
    # closure (e.g. typing, io, abc, sqlite3) is walked only once per build, no matter
    # how many API doc targets reference the same module.
    _module_file_cache: dict[tuple[str, int | None], set[Path]] = {}

    # Shared AsciiDocApi / GriffeLoader cache keyed by (search_paths, options_key)
    # so macro expansions across a build do not re-create GriffeLoader per macro.
    _api_cache: dict[tuple[tuple[str, ...], tuple[Any, ...]], AsciiDocApi] = {}

    def __init__(
        self,
        search_paths: Sequence[str | Path] | None = None,
        cache: BuildCache | None = None,
        strict: bool = False,
        max_resolve_depth: int | None = None,
        config: GolemConfig | None = None,
        api_cache: dict[tuple[tuple[str, ...], tuple[Any, ...]], AsciiDocApi] | None = None,
        module_file_cache: dict[tuple[str, int | None], set[Path]] | None = None,
        intersphinx_cache: dict[_IntersphinxCacheKey, dict[str, dict[str, str]]] | None = None,
    ) -> None:
        super().__init__()
        self.search_paths: list[str | Path] = list(search_paths) if search_paths is not None else list(sys.path)
        self.cache = cache
        self.strict: bool = strict
        self.config: GolemConfig | None = config
        self.max_resolve_depth: int | None = max_resolve_depth
        self._intersphinx_cache = intersphinx_cache
        if api_cache is not None:
            self._api_cache = api_cache
        if module_file_cache is not None:
            self._module_file_cache = module_file_cache
        self._current_doc_path: Path | None = None
        self._module_walk_error: Exception | None = None
        self._module_walk_error_module: str | None = None
        self._node_cache: dict[tuple[str, str, str, str, int, bool, bool, bool], list[Node]] = {}

    def _get_api(self, options: ApiGenOptions) -> AsciiDocApi:
        """Return a shared AsciiDocApi instance for the current search paths and options."""
        search_paths_key = tuple(str(p) for p in self.search_paths)
        options_key = (
            str(options.docstring_style),
            str(options.depth),
            options.include_private,
            options.include_special,
            options.heading_level_offset,
            options.source_drawers_in_sidebars,
            options.max_resolve_depth,
        )
        cache_key = (search_paths_key, options_key)
        api = self._api_cache.get(cache_key)
        if api is None or type(api) is not AsciiDocApi:
            shared_loader = get_shared_griffe_loader(search_paths=self.search_paths)
            api = AsciiDocApi(search_paths=self.search_paths, options=options, loader=shared_loader)
            if type(api) is AsciiDocApi:
                self._api_cache[cache_key] = api
        return api

    def transform(self, asg: Node, doc_path: Path | None = None) -> Node:
        """Visit the ASG tree, expanding any ``golem.apidoc`` macro nodes.

        Returns the transformed node, or the original if the result is not a Node.
        """
        self._current_doc_path = doc_path
        result = self.visit(asg)
        self._current_doc_path = None
        return result if isinstance(result, Node) else asg

    def _record_module_deps(self, api: AsciiDocApi, target: str) -> list[Path]:
        """Record the backing Python module file (and transitive import closure) as doc dependencies."""
        if self.cache is None or self._current_doc_path is None:
            return []
        module_list: list[Path] = []
        error: Exception | None = None
        module_context: str | None = None
        try:
            obj = api.resolve_symbol(target)
            obj = getattr(obj, "target", obj)
            module_files = self._python_module_files(obj, loader=api._loader, max_depth=api.options.max_resolve_depth)
            if module_files:
                module_list = sorted(module_files, key=str)
                key = str(self._current_doc_path.resolve())
                deps = self.cache.data.setdefault("dependencies", {}).setdefault(key, [])
                module_strs = {str(module_file) for module_file in module_files}
                deps[:] = [d for d in deps if Path(d).suffix != ".py"]
                for module_str in sorted(module_strs, key=str):
                    if module_str not in deps:
                        deps.append(module_str)
            error = self._module_walk_error
            module_context = self._module_walk_error_module
            self._module_walk_error = None
            self._module_walk_error_module = None
        except Exception as e:
            error = self._module_walk_error if self._module_walk_error is not None else e
            module_context = self._module_walk_error_module if self._module_walk_error_module is not None else None

        if error is not None:
            logger.warning(
                "Golem ApiDoc: module dependency walk failed for target '%s' (doc: %s, module: %s): %s: %s. Source-change staleness tracking for this target may be incomplete.",
                target,
                self._current_doc_path,
                module_context or "<unknown>",
                type(error).__name__,
                error,
            )
            if self.strict:
                raise error
            # Module resolution must never break API doc rendering; fall back to no module deps.
            return []
        return module_list

    def _python_module_files(self, obj: Any, loader: Any = None, max_depth: int | None = None) -> set[Path]:
        """Walk a Griffe object and its transitive Python import closure, collecting module file paths.

        The walk is bounded and cycle-safe: module identities are tracked by both
        object id and module path so that import cycles (e.g. a module importing its
        own submodules or transitive dependencies) cannot drive the traversal into an
        endless loop, and it stops after a fixed number of visited objects.

        `max_depth` bounds how many import edges to follow beyond the starting
        object; ``None`` walks the full closure.  Limiting the depth avoids the
        deep stdlib walks (and ``AliasResolutionError`` side effects) that Griffe
        can trigger while resolving imports such as ``sqlite3.dbapi2._deprecated_version``.

        Memoization: results are cached by (module path, max_depth) so that the same
        stdlib module (e.g. typing, io, abc) is walked only once per build,
        regardless of how many API doc targets import it.
        """
        # Memoization lookup — return cached import closure if we have already
        # walked this module.  Prevents re-walking stdlib modules across targets.
        _memo_key = ""
        obj_module = getattr(obj, "module", None)
        if obj_module is not None:
            _memo_key = str(getattr(obj_module, "path", None) or getattr(obj_module, "name", None) or "")
            memo_cache_key = (_memo_key, max_depth)
            if memo_cache_key in self._module_file_cache:
                return set(self._module_file_cache[memo_cache_key])
        files: set[Path] = set()
        stack: list[tuple[Any, int]] = [(obj, 0)]
        visited: set[int] = set()
        module_paths: set[str] = set()
        iterations = 0
        max_objects = 10_000
        self._module_walk_error = None
        self._module_walk_error_module = None
        while stack:
            if iterations >= max_objects:
                break
            current, depth = stack.pop()
            if current is None:
                continue
            current_id = id(current)
            if current_id in visited:
                continue
            visited.add(current_id)
            iterations += 1
            try:
                filepath = getattr(current, "filepath", None) or getattr(current, "file", None)
            except Exception:
                filepath = None
            if filepath is not None:
                files.add(Path(filepath).resolve())
            module: Any = None
            module_key: str | None = None
            module_seen = False
            module_imports: Any = None
            bases: Any = None
            try:
                module = getattr(current, "module", None)
                if module is not None:
                    try:
                        mod_filepath = getattr(module, "filepath", None) or getattr(module, "file", None)
                    except Exception:
                        mod_filepath = None
                    if mod_filepath is not None:
                        files.add(Path(mod_filepath).resolve())
                if max_depth is not None and depth >= max_depth:
                    continue
                if module is not None:
                    module_key = str(getattr(module, "path", None) or getattr(module, "name", None) or "")
                    module_seen = bool(module_key) and module_key in module_paths
                    if module_key and not module_seen:
                        module_paths.add(module_key)
                if module is not None and not module_seen:
                    stack.append((module, depth + 1))
                module_imports = getattr(module, "imports", None) if module is not None else None
                if module_imports:
                    for alias in module_imports.values():
                        alias_obj = getattr(alias, "target", alias)
                        if isinstance(alias_obj, str):
                            alias_key: str = alias_obj
                            loaded: Any = alias_obj
                        else:
                            alias_key = str(getattr(alias_obj, "path", None) or getattr(alias_obj, "name", None) or "")
                            loaded = alias_obj
                        if alias_key and alias_key in module_paths:
                            continue
                        module_paths.add(alias_key)
                        if isinstance(loaded, str):
                            try:
                                if loader is not None:
                                    cached_mod = lookup_loaded_object(loader, loaded)
                                    loaded = cached_mod if cached_mod is not None else loader.load(loaded)
                                else:
                                    loaded = None
                            except Exception:
                                loaded = None
                        if loaded is None:
                            continue
                        stack.append((loaded, depth + 1))
                bases = getattr(current, "bases", None)
            except Exception as e:
                # Griffe can raise cyclic-alias errors while resolving typing-generic
                # imports (e.g. ``collections.abc.Sequence``); skip the remaining traversal
                # for this object instead of aborting the module-file walk. The failure is
                # captured on the transformer so `_record_module_deps` can report it with
                # the module context instead of failing silently.
                self._module_walk_error = e
                self._module_walk_error_module = module_key
                module = None
                module_imports = None
                bases = None
            if bases:
                for base in bases:
                    stack.append((getattr(base, "target", base), depth + 1))
        # Memoize the result so the same module closure is not re-walked for
        # another API doc target that imports the same modules.
        memo_cache_key = (_memo_key, max_depth)
        if _memo_key:
            self._module_file_cache[memo_cache_key] = files
        return files

    def generic_visit(self, node: Node, **kwargs: Any) -> Any:
        """Dispatch to macro expansion for ``golem.apidoc`` nodes, else default traversal.

        Escaped macro nodes (``\\golem.apidoc``) are unescaped back to literal text.
        """
        if getattr(node, "name", None) == "golem.apidoc":
            return self._expand_macro_node(node, doc_path=self._current_doc_path)
        if getattr(node, "name", None) in (r"\golem.apidoc", "\\golem.apidoc"):
            return self._unescape_macro_node(node)
        return super().generic_visit(node, **kwargs)

    def visit_text(self, node: Node, **kwargs: Any) -> Any:
        """Unescape escaped ``\\golem.apidoc::`` sequences inside text nodes."""
        if isinstance(node, Text) and r"\golem.apidoc::" in node.value:
            node.value = node.value.replace(r"\golem.apidoc::", "golem.apidoc::")
        return node

    def _unescape_macro_node(self, node: Node) -> list[Node]:
        attrs = getattr(node, "attributes", {}) or {}
        target = attrs.get("target", "")
        other_attrs = [f"{k}={v}" for k, v in attrs.items() if k != "target"]
        attr_str = f"[{','.join(other_attrs)}]" if other_attrs else "[]"
        return [Paragraph(inlines=[Text(f"golem.apidoc::{target}{attr_str}")])]

    def _expand_macro_node(self, node: Node, doc_path: Path | None = None) -> list[Node]:
        attrs = getattr(node, "attributes", {}) or {}
        target = attrs.get("target")
        if not target:
            return []
        target = str(target).strip("'\"")

        depth = attrs.get("depth", "all")
        style = attrs.get("style", "auto")
        offset_str = attrs.get("heading_level_offset") or attrs.get("heading_offset") or attrs.get("offset") or "0"
        try:
            heading_offset = int(offset_str)
        except (ValueError, TypeError):
            heading_offset = 0

        inventory = _ensure_intersphinx_loaded(self.config, cache=self._intersphinx_cache) if self.config is not None else {}
        options = ApiGenOptions(
            docstring_style=style,
            depth=depth,
            max_resolve_depth=self.max_resolve_depth,
            intersphinx_inventory=inventory,
        )
        api = self._get_api(options)
        api.intersphinx_inventory.clear()
        if inventory:
            api.intersphinx_inventory.update(inventory)
        try:
            nodes = api.get_asg_nodes(target, depth=depth, heading_level_offset=heading_offset)
            AsciiDocApi.ensure_absolute_levels(nodes, base_level=2 + heading_offset)
            module_files = self._record_module_deps(api=api, target=target)
            module_hash = ""
            if module_files and self.cache is not None:
                hasher = hashlib.sha256()
                for module_file in sorted(module_files, key=str):
                    hasher.update(self.cache.get_sha256(module_file).encode("utf-8"))
                    hasher.update(b"\x00")
                module_hash = hasher.hexdigest()
            cache_key = (
                target,
                module_hash,
                str(depth),
                str(style),
                heading_offset,
                options.source_drawers_in_sidebars,
                options.include_private,
                options.include_special,
            )
            cached_nodes = self._node_cache.get(cache_key)
            if cached_nodes is not None:
                return cached_nodes
            self._node_cache[cache_key] = nodes
            return nodes
        except Exception as e:
            if self.strict:
                raise
            logger.warning("Golem ApiDoc macro error for target '%s': %s", target, e)
            return [
                Admonition(
                    variant="warning",
                    blocks=[Paragraph(inlines=[Text(f"Golem ApiDoc: Could not resolve target '{target}': {e}")])],
                )
            ]


def _api_module_name_from_doc_path(doc_path: Path, config: GolemConfig | None) -> str:
    """Return the Python module name for API-generated pages, else an empty string."""
    if config is None:
        return ""
    content_dir = Path(config.content_dir).resolve()
    api_output_dir = Path(str(getattr(config, "api_output_dir", None) or "api"))
    api_root = (content_dir / api_output_dir).resolve()
    try:
        rel = doc_path.resolve().relative_to(api_root)
    except (ValueError, OSError):
        return ""
    parts = rel.parts
    if not parts:
        return ""
    if parts[-1].lower() == "index.adoc":
        return parts[-2] if len(parts) >= 2 else ""
    return Path(*parts).stem


def _prune_stale_apidoc_stubs(dest_dir: Path, packages: list[str], generated: dict[str, str]) -> None:
    """Remove stale generated ``golem.apidoc::`` stubs for deleted modules."""
    for pkg in packages:
        pkg_root = dest_dir / pkg.replace(".", "/")
        if not pkg_root.is_dir():
            continue
        for existing in pkg_root.rglob("*.adoc"):
            rel_str = existing.relative_to(dest_dir).as_posix()
            if rel_str in generated:
                continue
            try:
                if "golem.apidoc::" in existing.read_text(encoding="utf-8", errors="replace"):
                    existing.unlink()
            except Exception as e:
                logger.warning("Failed to prune stale apidoc stub %s: %s", existing, e)


_IntersphinxCacheKey = tuple[str, tuple[tuple[str, tuple[str, str]], ...]]
_INTERSPHINX_CACHE: dict[_IntersphinxCacheKey, dict[str, dict[str, str]]] = {}


def _ensure_intersphinx_loaded(
    config: GolemConfig,
    cache: dict[_IntersphinxCacheKey, dict[str, dict[str, str]]] | None = None,
) -> dict[str, dict[str, str]]:
    """Lazily load and cache configured intersphinx inventories per project root and mapping."""
    intersphinx_mapping: dict[str, tuple[str, str]] | None = getattr(config, "intersphinx_mapping", None)
    if not intersphinx_mapping:
        return {}

    project_root = Path(config.content_dir).parent
    resolved_root = str(project_root.resolve())
    mapping_key = tuple(
        sorted((str(name), (str(url), str(local_path))) for name, (url, local_path) in intersphinx_mapping.items())
    )
    key: _IntersphinxCacheKey = (resolved_root, mapping_key)
    target_cache = _INTERSPHINX_CACHE if cache is None else cache
    cached = target_cache.get(key)
    if cached is not None:
        return dict(cached)

    intersphinx_cache_dir = project_root / ".golem" / "cache" / "intersphinx"
    from .core.intersphinx import load_objects_inv

    loaded: dict[str, dict[str, str]] = {}
    for _name, (url, local_path) in intersphinx_mapping.items():
        inventory, _error = load_objects_inv(url, local_path, cache_dir=intersphinx_cache_dir, base_dir=project_root)
        if inventory:
            loaded.update(inventory)

    target_cache[key] = loaded
    return dict(loaded)


def _generate_apidoc_stubs(
    config: GolemConfig,
    *,
    intersphinx_cache: dict[_IntersphinxCacheKey, dict[str, dict[str, str]]] | None = None,
) -> list[Path]:
    """Generate/update ``golem.apidoc::`` stub ``.adoc`` files and return created/modified paths."""
    dest_dir = Path(config.content_dir) / getattr(config, "api_output_dir", "api")
    build_search_paths = [Path.cwd(), Path("src")] + [Path(p) for p in sys.path if p]
    api = AsciiDocApi(
        search_paths=build_search_paths,
        options=ApiGenOptions(
            docstring_style=getattr(config, "api_docstring_style", "auto"),
            source_drawers_in_sidebars=getattr(config, "api_source_drawers_in_sidebars", False),
            max_resolve_depth=getattr(config, "max_resolve_depth", None),
        ),
        loader=get_shared_griffe_loader(search_paths=build_search_paths),
    )
    api.intersphinx_inventory.update(_ensure_intersphinx_loaded(config, cache=intersphinx_cache))

    docs: dict[str, str] = {}
    for pkg in getattr(config, "api_packages", None) or []:
        docs.update(api.generate_package_docs(pkg, format="macro"))

    if docs and "index.adoc" not in docs:
        index_content = "= API Reference\n:nav_title: API\n\nAPI reference documentation:\n\n"
        for pkg in sorted(config.api_packages):
            pkg_rel = pkg.replace(".", "/")
            if f"{pkg_rel}/index.adoc" in docs:
                index_content += f"* link:{pkg_rel}/[{pkg}]\n"
            else:
                index_content += f"* link:{pkg_rel}.html[{pkg}]\n"
        docs["index.adoc"] = index_content

    written: list[Path] = []
    for rel_file, content in docs.items():
        dest = dest_dir / rel_file
        if rel_file.endswith("/index.adoc"):
            stale_sibling = dest_dir / f"{rel_file[:-11]}.adoc"
            if stale_sibling.exists():
                try:
                    stale_sibling.unlink()
                except Exception as e:
                    logger.warning("Failed to remove stale sibling %s: %s", stale_sibling, e)
            if getattr(config, "output_dir", None):
                out_dir = Path(config.output_dir).resolve()
                api_out_dir = getattr(config, "api_output_dir", "api")
                stale_html = out_dir / api_out_dir / f"{rel_file[:-11]}.html"
                if stale_html.exists():
                    try:
                        stale_html.unlink()
                    except Exception as e:
                        logger.warning("Failed to remove stale HTML %s: %s", stale_html, e)
        dest.parent.mkdir(parents=True, exist_ok=True)
        if not dest.exists() or dest.read_text(encoding="utf-8") != content:
            dest.write_text(content, encoding="utf-8")
            written.append(dest.resolve())
    _prune_stale_apidoc_stubs(dest_dir, list(config.api_packages), docs)
    return written


def _collect_inventory_entries(config: GolemConfig) -> list[tuple[str, str, str, str]]:
    """Collect Sphinx ``objects.inv`` entries for all configured ``api_packages``."""
    from .core.intersphinx import KIND_TO_SPHINX_ROLE

    api_out = getattr(config, "api_output_dir", "api").strip("/")
    search_paths: list[Path] = []
    project_root = Path(config.content_dir).parent
    for candidate in (project_root / "src", project_root):
        if candidate.is_dir():
            search_paths.append(candidate)

    entries: list[tuple[str, str, str, str]] = []
    loader = get_shared_griffe_loader(search_paths=search_paths)

    def _walk(obj: Any, page_uri: str) -> None:
        if getattr(obj, "is_alias", False):
            return
        try:
            kind_val = getattr(getattr(obj, "kind", None), "value", str(getattr(obj, "kind", "")))
        except Exception:
            return
        role = KIND_TO_SPHINX_ROLE.get(kind_val, "py:obj")
        fqn = getattr(obj, "path", None) or getattr(obj, "name", "")
        if fqn:
            uri = page_uri if kind_val == "module" else f"{page_uri}#{fqn}"
            entries.append((fqn, role, uri, "-"))
        for member in (getattr(obj, "members", None) or {}).values():
            if getattr(member, "is_alias", False):
                continue
            name = getattr(member, "name", "")
            if name.startswith("_") and not (name.startswith("__") and name.endswith("__")):
                continue
            try:
                member_kind = getattr(getattr(member, "kind", None), "value", "")
            except Exception:
                continue
            if member_kind == "module":
                sub_uri = f"{api_out}/{member.path.replace('.', '/')}.html"
                _walk(member, sub_uri)
            else:
                _walk(member, page_uri)

    for pkg_name in getattr(config, "api_packages", None) or []:
        try:
            pkg = loader.load(pkg_name)
        except Exception:
            continue
        pkg_uri = f"{api_out}/{pkg_name.replace('.', '/')}/index.html"
        _walk(pkg, pkg_uri)

    return entries


class ApidocPlugin(GolemPlugin):
    """Stateful per-engine Golem plugin for Python API documentation generation."""

    name = "apidoc"

    def __init__(self, site_config: GolemConfig | None = None, **plugin_config: Any) -> None:
        super().__init__(**plugin_config)
        self.cache: BuildCache | None = None
        self._active_config: GolemConfig | None = site_config
        self._max_resolve_depth: int | None = (
            getattr(site_config, "max_resolve_depth", None) if site_config is not None else None
        )
        self._api_cache: dict[tuple[tuple[str, ...], tuple[Any, ...]], AsciiDocApi] = {}
        self._module_file_cache: dict[tuple[str, int | None], set[Path]] = {}
        self._intersphinx_cache: dict[_IntersphinxCacheKey, dict[str, dict[str, str]]] = {}

    @classmethod
    def from_config(cls, config: GolemConfig | dict[str, Any] | None = None) -> Self:
        """Construct an isolated ``ApidocPlugin`` bound to *config*."""
        if config is None:
            return cls()
        if isinstance(config, dict):
            plugin_configs = config.get("plugin_configs", config)
            site_config: GolemConfig | None = None
        else:
            plugin_configs = getattr(config, "plugin_configs", {}) or {}
            site_config = config
        cfg = plugin_configs.get(cls.name, {}) if isinstance(plugin_configs, dict) else {}
        if not cfg and isinstance(plugin_configs, dict):
            short_name = cls.name.split(".")[-1]
            cfg = plugin_configs.get(short_name, {})
        if not isinstance(cfg, dict):
            cfg = {}
        return cls(site_config=site_config, **cfg)

    @hookimpl
    def golem_template_dirs(self, config: GolemConfig) -> list[Path]:
        """Return the apidoc plugin template directory."""
        _ = config
        return [_TEMPLATES_DIR] if _TEMPLATES_DIR.exists() else []

    @hookimpl
    def golem_watch_dirs(self, config: GolemConfig) -> list[Path]:
        """Return configured ``api_packages`` source roots for ``golem serve`` watching."""
        return [p for p in _resolve_api_package_roots(config) if p.is_dir()]

    @hookimpl
    def golem_external_inputs(self, config: GolemConfig) -> list[Path]:
        """Return Python source files for configured ``api_packages`` for unified staleness tracking."""
        return _collect_external_py_inputs(config)

    @hookimpl
    def on_asg_created(
        self,
        asg: Node,
        doc_path: Path | None = None,
        cache: BuildCache | None = None,
        strict: bool = False,
    ) -> Node:
        """ASG transform hook: splices golem.apidoc block macros and sets fallback API titles."""
        if not isinstance(asg, Node):
            return asg
        build_search_paths = [Path.cwd(), Path("src")] + [Path(p) for p in sys.path if p]
        transformed = ApidocMacroTransformer(
            search_paths=build_search_paths,
            cache=cache,
            strict=strict,
            max_resolve_depth=self._max_resolve_depth,
            config=self._active_config,
            api_cache=self._api_cache,
            module_file_cache=self._module_file_cache,
            intersphinx_cache=self._intersphinx_cache,
        ).transform(asg, doc_path=doc_path)
        if isinstance(transformed, Document) and not transformed.document_title and doc_path is not None:
            module_name = _api_module_name_from_doc_path(doc_path, self._active_config)
            if module_name:
                title_node = Title(inlines=[Text(module_name)])
                if transformed.header is None:
                    transformed.header = Header(title=title_node)
                else:
                    transformed.header.title = title_node
        return transformed

    @hookimpl
    def golem_mark_stale(
        self,
        changed_files: list[Path],
        cache_metadata: dict[str, dict[str, Any]],
    ) -> list[Path]:
        """Regenerate API stub ``.adoc`` files when ``StalenessTracker`` detects changed ``.py`` inputs."""
        _ = cache_metadata
        if self._active_config is None or not getattr(self._active_config, "api_packages", None):
            return []
        if not any(Path(p).suffix == ".py" for p in changed_files):
            return []
        try:
            return _generate_apidoc_stubs(self._active_config, intersphinx_cache=self._intersphinx_cache)
        except Exception as e:
            logger.warning("Failed to refresh API documentation during staleness check: %s", e)
            if getattr(self._active_config, "strict", False):
                raise
            return []

    @hookimpl
    def on_build_start(self, config: GolemConfig, cache: BuildCache | None = None) -> None:
        """Generate API documentation before compilation begins when stubs or cache are missing.

        Runs when `config.api_packages` is set.
        Writes AsciiDoc source files into `config.content_dir / config.api_output_dir`
        (defaults to `content_dir/api`) using the :class:`AsciiDocApi` generation pipeline.
        When `config.api_packages` is empty or `None`, this hook is a no-op.
        On warm builds where stubs and the active build cache already exist, stub freshness is
        delegated to `StalenessTracker` via `golem_external_inputs` and `golem_mark_stale`.

        On failure, logs a warning and continues unless `config.strict` is `True`,
        in which case the original exception propagates and the build is halted.

        [parameters]
        `config` (GolemConfig):: The active site configuration for this build.
        `cache` (BuildCache | None, optional):: Active `BuildCache` whose `cache_file` determines
            whether a warm cache exists. Falls back to `<content_dir>/../.golem/cache.json`
            only when called without an engine cache.

        [raises]
        `Exception`:: Re-raised verbatim when `config.strict` is `True` and API
            doc generation fails. Swallowed with a warning when `config.strict` is `False`.
        """
        self._active_config = config
        self._max_resolve_depth = getattr(config, "max_resolve_depth", None)
        self._api_cache.clear()
        self._module_file_cache.clear()
        self._intersphinx_cache.clear()
        clear_griffe_cache()
        ensure_griffe_context_filter()
        if getattr(config, "api_packages", None):
            try:
                dest_dir = Path(config.content_dir) / getattr(config, "api_output_dir", "api")
                active_cache = cache if cache is not None else self.cache
                cache_file = (
                    active_cache.cache_file
                    if active_cache is not None
                    else Path(config.content_dir).parent / ".golem" / "cache.json"
                )
                if (dest_dir / "index.adoc").exists() and cache_file.exists():
                    return
                _generate_apidoc_stubs(config, intersphinx_cache=self._intersphinx_cache)
            except Exception as e:
                logger.warning("Failed to generate API documentation during build: %s", e)
                if getattr(config, "strict", False):
                    raise

    @hookimpl
    def on_build_finish(self, config: GolemConfig, result: Any) -> None:
        """Emit ``<output_dir>/objects.inv`` for downstream intersphinx consumers."""
        _ = result
        api_packages = getattr(config, "api_packages", None)
        if not api_packages:
            return
        output_path = Path(config.output_dir) / "objects.inv"
        if output_path.exists():
            inv_mtime = output_path.stat().st_mtime_ns
            py_files = _collect_external_py_inputs(config)
            if py_files and all(p.stat().st_mtime_ns <= inv_mtime for p in py_files if p.exists()):
                return
        from .core.intersphinx import write_objects_inv

        entries = _collect_inventory_entries(config)
        if not entries:
            return
        project = getattr(config, "site_title", "") or api_packages[0]
        version = getattr(config, "version", "") or "0.0.0"
        write_objects_inv(
            entries,
            project=project,
            version=version,
            output_path=output_path,
        )

    @hookimpl
    def golem_add_subcommands(self, cli: click.Group) -> None:
        """Register the 'apidoc' subcommand with the Golem CLI."""

        @cli.command("apidoc")
        @click.argument("package", required=False)
        @click.option("--output", "-o", default=None, help="Output directory for generated .adoc files")
        @click.option("--docstring-style", "-s", default="auto", help="Docstring style (google, numpy, sphinx, auto)")
        def apidoc_command(
            package: str | None = None,
            output: str | None = None,
            docstring_style: str = "auto",
        ) -> None:
            """Generate AsciiDoc API reference documentation for Python packages."""
            from golem.config import find_default_config_path, load_config

            config = load_config(find_default_config_path())
            packages_to_build: list[str] = []
            if package:
                packages_to_build.append(package)
            elif config.api_packages:
                packages_to_build.extend(config.api_packages)

            if not packages_to_build:
                click.echo("No package specified and no api_packages configured in golem.toml/pyproject.toml.")
                return

            dest_dir = Path(output) if output else Path(config.content_dir) / config.api_output_dir

            build_search_paths = [Path.cwd(), Path("src")] + [Path(p) for p in sys.path if p]
            api = AsciiDocApi(
                search_paths=build_search_paths,
                options=ApiGenOptions(
                    docstring_style=docstring_style or config.api_docstring_style,
                    source_drawers_in_sidebars=getattr(config, "api_source_drawers_in_sidebars", False),
                    max_resolve_depth=getattr(config, "max_resolve_depth", None),
                ),
                loader=get_shared_griffe_loader(search_paths=build_search_paths),
            )
            api.intersphinx_inventory.update(_ensure_intersphinx_loaded(config))

            generated: dict[str, str] = {}
            for pkg in packages_to_build:
                generated.update(api.generate_package_docs(pkg, format="macro"))

            if generated and "index.adoc" not in generated:
                index_content = "= API Reference\n:nav_title: API\n\nAPI reference documentation:\n\n"
                for pkg in sorted(packages_to_build):
                    pkg_rel = pkg.replace(".", "/")
                    if f"{pkg_rel}/index.adoc" in generated:
                        index_content += f"* link:{pkg_rel}/[{pkg}]\n"
                    else:
                        index_content += f"* link:{pkg_rel}.html[{pkg}]\n"
                generated["index.adoc"] = index_content

            click.echo(f"Generating API documentation for: {', '.join(packages_to_build)} -> {dest_dir}")
            for rel_file, content in generated.items():
                dest = dest_dir / rel_file
                if rel_file.endswith("/index.adoc"):
                    stale_sibling = dest_dir / f"{rel_file[:-11]}.adoc"
                    if stale_sibling.exists():
                        try:
                            stale_sibling.unlink()
                        except Exception as e:
                            click.echo(f"Warning: Failed to remove stale sibling {stale_sibling}: {e}")
                dest.parent.mkdir(parents=True, exist_ok=True)
                if not dest.exists() or dest.read_text(encoding="utf-8") != content:
                    dest.write_text(content, encoding="utf-8")
            _prune_stale_apidoc_stubs(dest_dir, packages_to_build, generated)
            click.echo(f"Successfully generated {len(generated)} API documentation file(s).")
