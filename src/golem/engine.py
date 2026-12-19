"""Orchestrate incremental Directed Acyclic Graph (DAG) compilation, caching, and static site generation for Golem.

== DAG Compilation Architecture

Golem models documentation projects as a Directed Acyclic Graph (DAG) where nodes represent
source documents (`.adoc`), partials (`_*.adoc`), and layout templates, while directed edges
represent file inclusions (`include::...[]`) and structural dependencies.

== Cache Invalidation Strategies

Incremental rebuilds track content digests and filesystem timestamps to avoid redundant compilations:

Direct Invalidation:: If a file's SHA-256 digest on disk differs from its cached hash, the document
is flagged as directly modified.
Reverse Dependency Propagation:: When an included partial or child document changes, the engine
traverses the reverse dependency graph to mark all ancestor documents as outdated.
Template & Configuration Invalidation:: Modifications to global configuration (`golem.toml`) or
master layout templates (`skeleton.pt`, `page.pt`, `layout.pt`) trigger full-site rebuilds.
Modifications to granular component templates only invalidate documents containing matching ASG node types.
Atomic Persistence & Locking:: Cache records are written atomically using a temporary file replacement
strategy and cross-process advisory locks (`filelock.FileLock`) on a dedicated lockfile to prevent corruption
during concurrent builds.

== Build Pipeline Lifecycle

The compilation pipeline proceeds through sequential phases:

0. Build Pre-flight Hook Execution: Triggers registered `on_build_start` plugin hooks before stale detection.
1. Stale Detection: Scans `content_dir` for `.adoc` files, purges deleted cache entries, and identifies outdated documents.
2. Static Asset Synchronization: Copies package theme, user theme, and custom static directory assets into `output_dir / "static"`.
3. AST Parsing & Hook Execution: Parses source documents into ASTs via `asciidoctrine` and executes `on_ast_created` hooks.
4. ASG Resolution & Hook Execution: Resolves ASTs into Abstract Semantic Graphs (ASG) and executes `on_asg_created` hooks.
5. Body & Table of Contents Rendering: Evaluates ASG nodes into HTML body content and generates structural table-of-contents HTML.
6. Navigation & Pagination Assembly: Discovers site navigation trees and calculates page-specific sequential pagination links.
7. Template Context Framing & Post-Render Hooks: Executes `on_template_context` hooks, compiles the complete HTML page via Chameleon templates (`PageCompiler`), and executes `on_post_render` hooks.
8. Disk Output & Cache Update: Writes compiled HTML files to `output_dir` and updates content hashes and include dependencies in the cache.
9. Build Finish Hook Execution: Triggers registered `on_build_finish` plugin hooks with a `BuildResult`.
"""

from __future__ import annotations

import hashlib
import inspect
import logging
import time
import warnings
from pathlib import Path
from typing import Any
from collections.abc import Sequence

import asciidoctrine
import asciidoctype
from asciidoctrine import FsLoader, SemanticResolver
from asciidoctrine.nodes import Document, Node
from asciidoctrine.workspace import WorkspaceCatalog
import click
from golem.assets import sync_static_assets
from golem.cache import BuildCache
from golem.config import GolemConfig
from golem.diagnostics import Diagnostic
from golem.metadata import (
    clean_index_url,
    extract_metadata_from_doc,
)
from golem.navigation import NavigationBuilder
from golem.plugins import (
    BuildResult,
    GolemBuildAbortError,
    get_plugin_manager,
)
from golem.renderer import (
    GolemRenderer,
    collect_node_types,
    generate_toc_html,
    render_body,
)
from golem.staleness import StalenessTracker, is_partial
from golem.templates import PageCompiler

__all__ = ["BuildEngine"]


def _invoke_build_start_hook(impl: Any, config: GolemConfig) -> None:
    """Invoke an on_build_start hook implementation with argument filtering."""
    fn = getattr(impl, "function", None)
    accepts_config = True
    if fn is not None:
        try:
            sig = inspect.signature(fn)
            params = sig.parameters
            accepts_config = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()) or "config" in params
        except (ValueError, TypeError):
            pass
    if accepts_config:
        impl.function(config=config)
    else:
        impl.function()


def _invoke_doc_hook(
    impl: Any,
    arg_name: str,
    arg_val: Any,
    doc_path: Path,
    cache: BuildCache | None = None,
    strict: bool = False,
) -> Any:
    """Invoke document hook implementation with Pluggy argument filtering."""

    def _accepts(name: str) -> bool:
        if name in (getattr(impl, "argnames", None) or ()) or name in (getattr(impl, "kwargnames", None) or ()):
            return True
        fn: Any = getattr(impl, "function", None)
        code = getattr(fn, "__code__", None)
        if code is not None and (code.co_flags & inspect.CO_VARKEYWORDS):
            return True
        if fn is None or code is None:
            try:
                sig = inspect.signature(fn)
                if name in sig.parameters:
                    return True
                return any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values())
            except (ValueError, TypeError):
                return False
        return False

    hook_kwargs: dict[str, Any] = {arg_name: arg_val}
    if _accepts("doc_path"):
        hook_kwargs["doc_path"] = doc_path
    if _accepts("cache"):
        hook_kwargs["cache"] = cache
    if _accepts("strict"):
        hook_kwargs["strict"] = strict
    return impl.function(**hook_kwargs)


class BuildEngine:
    """Incremental DAG compilation engine for Golem static site builds.

    Manages the end-to-end documentation compilation lifecycle, including dependency
    graph tracking, SHA-256 caching, reverse invalidation propagation, static asset
    synchronization, navigation discovery, and Chameleon template page compilation.

    [attributes]
    `config` (GolemConfig):: Resolved site configuration and build options.
    `content_dir` (Path):: Resolved absolute path to the source content directory.
    `config_path` (Path):: Path to the active `golem.toml` or `pyproject.toml` file.
    `cache_file` (Path):: Path to the JSON cache storage file.
    `cache` (BuildCache):: DAG cache database and file digest tracker instance.
    `staleness_tracker` (StalenessTracker):: Staleness tracker and DAG dependency analyzer.
    `compiler` (PageCompiler):: Page template compiler instance.
    `nav_builder` (NavigationBuilder):: Hierarchical navigation builder and pagination generator.
    `diagnostics` (list[Diagnostic]):: Diagnostic entries captured during compilation.
    `pm` (pluggy.PluginManager):: Plugin manager instance for build lifecycle hooks.

    === Examples

    [source,python]
    ----
    >>> from golem.config import GolemConfig
    >>> from golem.engine import BuildEngine
    >>> from pathlib import Path
    >>> config = GolemConfig(content_dir="content", output_dir="dist")
    >>> engine = BuildEngine(config, cache_file=Path("cache.json"))
    >>> isinstance(engine.cache.data, dict)
    True
    ----
    """

    config: GolemConfig
    content_dir: Path
    config_path: Path
    cache_file: Path
    cache: BuildCache
    pm: Any
    staleness_tracker: StalenessTracker
    compiler: PageCompiler
    nav_builder: NavigationBuilder
    diagnostics: list[Diagnostic]
    _nav_tree_cache: list[dict[str, Any]] | None
    _asg_cache: dict[str, tuple[str, Node, list[str], list[Diagnostic]]]

    def __init__(self, config: GolemConfig, cache_file: Path | None = None, progress_callback: Any = None) -> None:
        """Initialize the build engine with configuration and cache storage.

        Resolves content and configuration paths, loads existing cache records,
        initializes the page template compiler, and activates registered plugins.

        [parameters]
        `config` (GolemConfig):: Site configuration specifying directories, theme, and build parameters.
        `cache_file` (Path | None, optional):: Explicit path to the DAG cache file. Defaults to `<content_dir>/../.golem/cache.json`.
        `progress_callback` (callable, optional):: Function called with (stage: str, current: int, total: int, message: str) for progress reporting. Defaults to `None`.
        """
        self.config = config
        self.content_dir = Path(config.content_dir).resolve()
        self.config_path = Path(config.config_path) if config.config_path else Path("golem.toml")
        self.cache_file = cache_file or Path(config.content_dir).parent / ".golem" / "cache.json"
        self.cache = BuildCache(self.cache_file)

        # Load Pluggy Plugin Manager
        plugins_dir = Path(getattr(config, "plugins_dir", "plugins"))
        self.pm = get_plugin_manager(config=config, plugins_dir=plugins_dir)
        self._inject_plugin_cache()
        self._workspace_catalog: WorkspaceCatalog | None = None
        self._macro_handlers: dict[str, Any] = {}

        self.staleness_tracker = StalenessTracker(
            config=self.config,
            cache=self.cache,
            content_dir=self.content_dir,
            plugin_manager=self.pm,
            config_path=self.config_path,
            progress_callback=progress_callback,
        )
        self.compiler = PageCompiler(config)
        self.nav_builder = NavigationBuilder(
            self.config,
            self.content_dir,
            lambda p: is_partial(p, self.content_dir),
            self.get_file_metadata,
        )
        self.diagnostics: list[Diagnostic] = []
        self._nav_tree_cache: list[dict[str, Any]] | None = None
        self._asg_cache: dict[str, tuple[str, Node, list[str], list[Diagnostic]]] = {}

    def _inject_plugin_cache(self) -> None:
        """Inject the BuildCache instance into registered plugins that accept it."""
        if hasattr(self, "pm") and self.pm:
            for plugin in self.pm.get_plugins():
                if hasattr(plugin, "cache") and getattr(plugin, "cache", None) is None:
                    plugin.cache = self.cache

    def get_file_metadata(self, path: Path) -> dict[str, Any]:
        """Retrieve cached or parsed document metadata for an AsciiDoc file.

        Returns cached metadata if the file's SHA-256 digest is unchanged. If the
        file is modified or uncached, extracts fresh metadata from disk and updates
        the cache record.

        [parameters]
        `path` (Path):: Path to the target AsciiDoc document.

        [returns]
        `dict[str, Any]`:: Dictionary containing `"title"`, `"nav_title"`, `"nav_order"`, `"has_toc"`, `"page_class"`, `"body_class"`, `"content_class"`, and `"page_role"` keys.
        """
        p_abs = str(path.resolve())
        current_hash = self.cache.get_sha256(path)
        cached_hash = self.cache.data.get("files", {}).get(p_abs)
        cached_meta = self.cache.data.get("metadata", {}).get(p_abs)

        if cached_meta is not None and cached_hash == current_hash and current_hash != "":
            return cached_meta

        meta = extract_metadata_from_doc(path)
        existing_meta = self.cache.data.get("metadata", {}).get(p_abs)
        if isinstance(existing_meta, dict):
            for k, v in existing_meta.items():
                if k not in meta:
                    meta[k] = v
        self.cache.data.setdefault("metadata", {})[p_abs] = meta
        if current_hash:
            self.cache.data.setdefault("files", {})[p_abs] = current_hash
        return meta

    def _generate_canonical_link(self, rel_path: Path | str) -> str:
        """Generate a canonical relative HTML URL path for a document.

        Converts a content relative path to its corresponding `.html` target URL
        and normalizes `index.html` suffixes to directory-style clean URLs via
        `clean_index_url()`.

        [parameters]
        `rel_path` (Path | str):: Document path relative to `content_dir`.

        [returns]
        `str`:: Normalized canonical URL string.

        === Examples

        [source,python]
        ----
        from golem.config import GolemConfig
        from golem.engine import BuildEngine

        config = GolemConfig(content_dir="content", output_dir="dist")
        engine = BuildEngine(config)
        assert engine._generate_canonical_link("guides/index.adoc") == "guides/"
        assert engine._generate_canonical_link("about.adoc") == "about.html"
        ----
        """
        p = Path(rel_path)
        return clean_index_url(p.with_suffix(".html").as_posix())

    def _init_build_resolution_context(self) -> tuple[WorkspaceCatalog, dict[str, Any]]:
        """Initialize build-scoped WorkspaceCatalog and plugin MacroHandlers."""
        catalog = WorkspaceCatalog()
        self.pm.hook.on_workspace_indexed(catalog=catalog, config=self.config)
        handlers: dict[str, Any] = {}
        for result in self.pm.hook.golem_macro_handlers(config=self.config):
            if isinstance(result, dict):
                handlers.update(result)
        self._workspace_catalog = catalog
        self._macro_handlers = handlers
        return catalog, handlers

    def _discover_virtual_pages(self) -> list[Any]:
        """Collect VirtualPage targets from ``golem_discover_virtual_pages`` plugins."""
        pages: list[Any] = []
        for result in self.pm.hook.golem_discover_virtual_pages(config=self.config, cache=self.cache):
            if isinstance(result, list):
                pages.extend(result)
        return pages

    def _get_cached_nav_tree(self) -> list[dict[str, Any]]:
        """Return nav tree, computing once per build cycle.

        The cache is set to `None` at the start of `build_site()` and populated
        on the first call, preventing redundant filesystem scans per compiled page.

        [returns]
        `list[dict[str, Any]]`:: Hierarchical list of navigation item dictionaries.
        """
        if not hasattr(self, "_nav_tree_cache") or self._nav_tree_cache is None:
            nav_tree = self.nav_builder.discover_navigation()
            for impl in self.pm.hook.on_navigation_built.get_hookimpls():
                res = impl.function(nav_tree=nav_tree, config=self.config)
                if isinstance(res, list):
                    nav_tree = res
            self._nav_tree_cache = nav_tree
        return self._nav_tree_cache

    def _extract_page_title(self, asg: Node, doc_path: Path) -> str:
        """Extract the page title used for layout framing (``<title>`` and ``<h1>``).

        Resolution order:

        1. The typed Document ``header`` title (explicit ``= Title`` in AsciiDoc).
        2. The module name for API-generated pages (documents emitted under the
           configured API output directory by the ``apidoc`` plugin).
        3. The first section heading found in the ASG body (hand-authored docs).
        4. The Document-level ``title`` attribute.
        5. A generic fallback string.

        API-generated module pages intentionally prefer the module name over the first
        content heading: the module name is the page title and its docstring/member
        headings render as the page title's children (H2+), so falling back to the first
        section would duplicate or mis-frame the page.
        """
        title_str = (asg.document_title or "") if isinstance(asg, Document) else (getattr(asg, "title_text", None) or "")
        if not title_str:
            module_name = self._api_module_name_from_doc_path(doc_path)
            if module_name:
                title_str = module_name
        if not title_str and hasattr(asg, "blocks"):
            # Fall back to first section title
            for block in getattr(asg, "blocks", None) or []:
                if getattr(block, "name", None) in ("section", "title") and getattr(block, "title", None) is not None:
                    title_str = block.title.plain_text
                    if title_str:
                        break
        if not title_str:
            title_str = "Golem Doc"
        return title_str

    def _api_module_name_from_doc_path(self, doc_path: Path) -> str:
        """Return the Python module name for API-generated pages, else an empty string.

        API reference pages are emitted by the ``apidoc`` plugin under the configured API
        output directory (``<content_dir>/<api_output_dir>/<module path>.adoc``). The final
        path component is the module name (e.g. ``engine`` for ``golem/engine.adoc``).
        """
        api_output_dir = Path(str(getattr(self.config, "api_output_dir", None) or "api"))
        api_root = (self.content_dir / api_output_dir).resolve()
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

    def _should_emit_diagnostic(self, diag: Diagnostic) -> bool:
        """Return False when a warning diagnostic is suppressed by `config.ignore_warnings`."""
        if diag.severity != "warning":
            return True
        ignored = set(getattr(self.config, "ignore_warnings", ()) or ())
        if not ignored:
            return True
        return not ({diag.code, diag.error_type} & ignored)

    def _parse_ast_capturing_warnings(self, content: str, doc_path: Path) -> tuple[Document, list[Diagnostic]]:
        """Parse AsciiDoc content into an AST while capturing upstream parser warnings."""
        captured_diags: list[Diagnostic] = []
        confinement_root = (
            self.config_path.parent.resolve()
            if self.config_path.exists() and self.content_dir.is_relative_to(self.config_path.parent.resolve())
            else self.content_dir
        )
        loader = FsLoader(base_dir=confinement_root, confined=True)
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            ast: Document = asciidoctrine.parse_ast(content, base_dir=doc_path.parent, loader=loader)
        for w in caught:
            filename = (w.filename or "").lower()
            cat_name = w.category.__name__
            msg_str = str(w.message)
            if "asciidoctrine" in filename or "AsciiDoc" in cat_name or "open block delimiter" in msg_str:
                line_no = w.lineno if getattr(w, "lineno", 0) and "asciidoctrine" not in filename else None
                captured_diags.append(
                    Diagnostic(
                        file=str(doc_path),
                        line=line_no,
                        severity="warning",
                        code="deprecated-syntax",
                        error_type=cat_name,
                        message=msg_str,
                    )
                )
            else:
                warnings.warn_explicit(w.message, w.category, w.filename, w.lineno)
        return ast, captured_diags

    def _get_or_resolve_asg(
        self,
        doc_path: Path,
        content: str,
        *,
        collect_all: bool = False,
        use_cache: bool = True,
    ) -> tuple[Node, list[str]]:
        """Resolve the ASG for a document, reusing a cached ASG when the source is unchanged.

        Returns the resolved ASG node and its included-file dependency list. When the SHA-256
        digest of the source content matches a previously resolved ASG cached for
        this document, the parse/AST/resolve/ASG-hook chain is skipped and the cached ASG is reused.
        This allows template-only rebuilds to reuse the resolved semantic graph instead of reparsing
        unchanged AsciiDoc sources.

        [parameters]
        `doc_path` (Path):: Absolute source document path being compiled.

        `content` (str):: Raw AsciiDoc source content for the document.

        [returns]
        `tuple[Node, list[str]]`:: Resolved ASG node and included-file dependency list.

        [raises]
        `Exception`:: Propagates parse/resolution failures to the caller for diagnostics handling.
        """
        source_sha = hashlib.sha256(content.encode("utf-8")).hexdigest()
        cached_key = str(doc_path.resolve())
        cached_entry = self._asg_cache.get(cached_key) if use_cache else None
        if cached_entry is not None:
            cached_sha, cached_asg, cached_includes, cached_diags = cached_entry
            if cached_sha == source_sha:
                # Verify no included partial changed since this parent ASG was cached
                includes_fresh = True
                for inc in cached_includes:
                    inc_path = Path(inc)
                    if not inc_path.is_absolute():
                        inc_path = (doc_path.parent / inc_path).resolve()
                    try:
                        inc_bytes = inc_path.read_bytes()
                        inc_sha = hashlib.sha256(inc_bytes).hexdigest()
                    except OSError:
                        includes_fresh = False
                        break
                    prev_inc_sha = getattr(self, "_asg_include_shas", {}).get((cached_key, str(inc_path)))
                    if prev_inc_sha != inc_sha:
                        includes_fresh = False
                        break
                if includes_fresh:
                    for d in cached_diags:
                        if self._should_emit_diagnostic(d):
                            self.diagnostics.append(d)
                    return cached_asg, list(cached_includes)

        ast, doc_diags = self._parse_ast_capturing_warnings(content, doc_path)
        _ast_modifiers: list[str] = []
        strict_mode = getattr(self.config, "strict", False)
        for impl in self.pm.hook.on_ast_created.get_hookimpls():
            try:
                result = impl.function(
                    ast=ast,
                    doc_path=doc_path,
                    config=self.config,
                    strict=strict_mode,
                )
            except Exception as e:
                logging.warning(
                    "[Plugin] %s raised an exception in on_ast_created for %s: %s",
                    impl.plugin_name,
                    doc_path.name,
                    e,
                )
                doc_diags.append(Diagnostic.from_exception(e, file=str(doc_path), code="plugin-hook-error"))
                if strict_mode and not collect_all:
                    self.diagnostics.extend(d for d in doc_diags if self._should_emit_diagnostic(d))
                    raise
                continue
            if isinstance(result, Document) and result is not ast:
                _ast_modifiers.append(impl.plugin_name or str(impl.function))
                ast = result
        if len(_ast_modifiers) > 1:
            logging.warning(
                "[Plugin] Multiple plugins modified ast in on_ast_created for %s: %s. "
                "The final result depends on their order in config.plugins. "
                "Consider whether your transforms are additive.",
                doc_path.name,
                _ast_modifiers,
            )

        if self._workspace_catalog is None:
            self._init_build_resolution_context()

        search_paths, plugin_search_paths = self._collect_template_search_paths()
        self._audit_template_paths([*search_paths, *plugin_search_paths])
        try:
            current_file_id = doc_path.resolve().relative_to(self.content_dir).as_posix()
        except ValueError:
            current_file_id = doc_path.name
        confinement_root = (
            self.config_path.parent.resolve()
            if self.config_path.exists() and self.content_dir.is_relative_to(self.config_path.parent.resolve())
            else self.content_dir
        )
        loader = FsLoader(base_dir=confinement_root, confined=True)
        resolver = SemanticResolver(
            catalog=self._workspace_catalog,
            current_file_id=current_file_id,
            macro_handlers=self._macro_handlers or None,
            loader=loader,
            base_dir=doc_path.parent,
        )
        asg: Node = resolver.resolve(ast, in_place=True)

        raw_diags = asg.diagnostics if isinstance(asg, Document) else resolver.diagnostics
        for diag in raw_diags:
            warn_diag = Diagnostic.from_resolver_warning(diag, file=str(doc_path), content=content)
            doc_diags.append(warn_diag)

        _asg_modifiers = []
        for impl in self.pm.hook.on_asg_created.get_hookimpls():
            try:
                result = _invoke_doc_hook(impl, "asg", asg, doc_path, cache=self.cache, strict=strict_mode)
            except Exception as e:
                logging.warning(
                    "[Plugin] %s raised an exception in on_asg_created for %s: %s",
                    impl.plugin_name,
                    doc_path.name,
                    e,
                )
                doc_diags.append(Diagnostic.from_exception(e, file=str(doc_path), code="plugin-hook-error"))
                if strict_mode and not collect_all:
                    self.diagnostics.extend(d for d in doc_diags if self._should_emit_diagnostic(d))
                    raise
                continue
            if isinstance(result, Node) and result is not asg:
                _asg_modifiers.append(impl.plugin_name or str(impl.function))
                asg = result
        if len(_asg_modifiers) > 1:
            logging.warning(
                "[Plugin] Multiple plugins modified asg in on_asg_created for %s: %s. "
                "The final result depends on their order in config.plugins. "
                "Consider whether your transforms are additive.",
                doc_path.name,
                _asg_modifiers,
            )

        from golem.views import check_listing_views

        doc_diags.extend(check_listing_views(asg, doc_path))

        for impl in self.pm.hook.on_check_document.get_hookimpls():
            try:
                check_results = impl.function(asg=asg, doc_path=doc_path, config=self.config)
                for item in check_results or []:
                    if isinstance(item, Diagnostic):
                        doc_diags.append(item)
                    elif isinstance(item, dict):
                        doc_diags.append(Diagnostic(**item))
            except Exception as e:
                logging.warning(
                    "[Plugin] %s raised an exception in on_check_document for %s: %s",
                    impl.plugin_name,
                    doc_path.name,
                    e,
                )
                doc_diags.append(Diagnostic.from_exception(e, file=str(doc_path), code="plugin-hook-error"))
                if strict_mode and not collect_all:
                    self.diagnostics.extend(d for d in doc_diags if self._should_emit_diagnostic(d))
                    raise

        included_files = list(getattr(ast, "included_files", []) or [])
        if not hasattr(self, "_asg_include_shas"):
            self._asg_include_shas: dict[tuple[str, str], str] = {}
        for inc in included_files:
            inc_path = Path(inc)
            if not inc_path.is_absolute():
                inc_path = (doc_path.parent / inc_path).resolve()
            try:
                self._asg_include_shas[(cached_key, str(inc_path))] = hashlib.sha256(inc_path.read_bytes()).hexdigest()
            except OSError:
                pass
        self._asg_cache[cached_key] = (source_sha, asg, included_files, list(doc_diags))
        self.diagnostics.extend(d for d in doc_diags if self._should_emit_diagnostic(d))
        return asg, included_files

    def _collect_template_search_paths(self) -> tuple[list[Path], list[Path]]:
        """Collect user theme/template search paths and plugin/built-in template search paths."""
        search_paths = self.staleness_tracker._get_template_search_paths(include_plugins=False, include_builtins=False)
        plugin_search_paths: list[Path] = []
        if self.pm and hasattr(self.pm, "hook"):
            for dirs in self.pm.hook.golem_template_dirs(config=self.config) or []:
                for d in dirs or []:
                    p = Path(d)
                    if p not in plugin_search_paths:
                        plugin_search_paths.append(p)
        pkg_templates_root = Path(__file__).parent / "templates"
        pkg_theme = pkg_templates_root / getattr(self.config, "theme", "default")
        for builtin_dir in (pkg_theme, pkg_templates_root / "default"):
            if builtin_dir.exists() and builtin_dir.is_dir():
                b_res = builtin_dir.resolve()
                if b_res not in search_paths and b_res not in plugin_search_paths:
                    plugin_search_paths.append(b_res)
        return search_paths, plugin_search_paths

    def _audit_template_paths(self, paths: Sequence[Path]) -> None:
        """Audit Chameleon template search paths and record Diagnostic findings."""
        existing_paths = [p for p in paths if p.exists() and p.is_dir()]
        if not existing_paths:
            return
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", asciidoctype.AsciiDoctypeSecurityWarning)
            findings = asciidoctype.audit_search_paths(
                existing_paths,
                strict=False,
                renderer_cls=GolemRenderer,
            )
        for finding in findings:
            diag_code = "template-syntax" if finding.code == "syntax-error" else "template-security"
            diag_file = finding.template_name
            for base in existing_paths:
                candidate = base / finding.template_name
                if candidate.is_file():
                    diag_file = str(candidate)
                    break
                matches = list(base.rglob(finding.template_name))
                if matches:
                    diag_file = str(matches[0])
                    break
            diag = Diagnostic(
                file=diag_file,
                line=finding.line_number,
                message=finding.message,
                severity=finding.severity,
                error_type=type(finding).__name__,
                context=finding.expression or None,
                code=diag_code,
            )
            if self._should_emit_diagnostic(diag):
                self.diagnostics.append(diag)

    def build_site(self, partial_targets: Sequence[Path | str] | None = None, *, collect_all: bool = False) -> list[Path]:
        """Orchestrate the incremental compilation pipeline for outdated AsciiDoc documents.

        Executes the complete documentation compilation lifecycle:
        1. Executes `on_build_start` plugin hooks before stale detection.
        2. Identifies stale or modified documents via `staleness_tracker.get_outdated_files()`,
           or resolves the forced compilation targets if `partial_targets` is provided.
        3. Synchronizes static assets into the output directory via `sync_static_assets()`.
        4. Compiles each outdated document through sequential AST parsing (`asciidoctrine`), ASG semantic resolution (`SemanticResolver`), body rendering (`render_body`), navigation and TOC generation, and Chameleon template layout compilation (`PageCompiler`).
        5. Executes plugin hooks (`on_ast_created`, `on_asg_created`, `on_template_context`, `on_post_render`) across each lifecycle phase.
        6. Writes compiled HTML files to disk and updates the DAG cache via `staleness_tracker.update_cache_for_file()`.
        7. Executes `on_build_finish` after all documents have been compiled and written to disk.

        [parameters]
        `partial_targets` (Sequence[Path | str] | None, optional):: Optional sequence of file or
            directory paths to rebuild without wiping or rebuilding unchanged documents.
            Defaults to `None`.
        `collect_all` (bool, optional):: When `True`, continue compiling remaining documents after
            per-document errors and aggregate all diagnostics. Defaults to `False`.

        [returns]
        `list[Path]`:: List of output `Path` objects for all compiled HTML documents.

        [raises]
        `GolemBuildAbortError`:: If any `on_build_start` hookimpl raises `GolemBuildAbortError`.
        +
        All pre-flight hooks run before the build halts; individual messages are aggregated.
        `FileNotFoundError`:: If any `partial_targets` is provided but does not exist or is outside `content_dir`.
        `Exception`:: Any document compilation error when `config.strict` is `True`.

        === Examples

        [source,python]
        ----
        from golem.config import GolemConfig
        from golem.engine import BuildEngine

        config = GolemConfig(content_dir="content", output_dir="dist")
        engine = BuildEngine(config)
        compiled_pages = engine.build_site()
        ----
        """
        self.diagnostics = []
        self._nav_tree_cache = None
        self._inject_plugin_cache()
        compiled_files = []
        start_time = time.perf_counter()

        # Execute on_build_start lifecycle hooks with collect-all-errors pattern
        abort_errors: list[GolemBuildAbortError] = []
        if hasattr(self, "pm") and self.pm:
            for impl in self.pm.hook.on_build_start.get_hookimpls():
                try:
                    _invoke_build_start_hook(impl, self.config)
                except GolemBuildAbortError as exc:
                    abort_errors.append(exc)
                except Exception as exc:
                    logging.warning(
                        "[Plugin] %s raised an unexpected exception in on_build_start: %s",
                        getattr(impl, "plugin_name", None) or str(impl.function),
                        exc,
                    )
                    if getattr(self.config, "strict", False):
                        raise

        if abort_errors:
            for err in abort_errors:
                logging.error("Build pre-flight check failed: %s", err)
            summary = "; ".join(str(e) for e in abort_errors)
            raise GolemBuildAbortError(f"Build aborted: {len(abort_errors)} pre-flight check(s) failed: {summary}")

        if partial_targets:
            to_build: set[Path] = set()
            for raw_target_str in partial_targets:
                raw_target = Path(raw_target_str)
                if raw_target.is_absolute():
                    resolved_target = raw_target.resolve()
                elif (self.content_dir / raw_target).exists():
                    resolved_target = (self.content_dir / raw_target).resolve()
                elif (Path.cwd() / raw_target).exists():
                    resolved_target = (Path.cwd() / raw_target).resolve()
                else:
                    resolved_target = (self.content_dir / raw_target).resolve()

                if not resolved_target.exists():
                    raise FileNotFoundError(f"Partial build target not found: {raw_target_str}")

                try:
                    resolved_target.relative_to(self.content_dir)
                except ValueError:
                    raise FileNotFoundError(
                        f"Partial build target '{raw_target_str}' is outside content directory '{self.content_dir}'."
                    )

                if resolved_target.is_file():
                    if resolved_target.suffix != ".adoc":
                        raise FileNotFoundError(f"Partial build target is not an AsciiDoc document: {raw_target_str}")
                    to_build.add(resolved_target)
                elif resolved_target.is_dir():
                    to_build.update(
                        f.resolve() for f in resolved_target.glob("**/*.adoc") if not is_partial(f, self.content_dir)
                    )
                else:
                    raise FileNotFoundError(f"Partial build target not found: {raw_target_str}")

            # Cascade reverse dependencies: if any targeted file is included in another document,
            # that parent document must also be rebuilt.
            dependent_parents: set[Path] = set()
            for doc in list(to_build):
                parents = self.staleness_tracker.get_reverse_deps(doc)
                dependent_parents.update(p for p in parents if not is_partial(p, self.content_dir))
            for parent_doc in dependent_parents:
                self._asg_cache.pop(str(parent_doc.resolve()), None)
            to_build.update(dependent_parents)
        else:
            outdated = self.staleness_tracker.get_outdated_files()

            all_docs = (
                [f for f in self.content_dir.glob("**/*.adoc") if not is_partial(f, self.content_dir)]
                if self.content_dir.exists()
                else []
            )
            if outdated:
                to_build = {f for f in outdated if f.exists() and not is_partial(f, self.content_dir)}
            elif all_docs and not self.cache.data.get("files"):
                # First build ever (or cache was cleared without --clean):
                # no cached file records exist, so build every non‑partial
                # document from scratch.
                to_build = {f for f in all_docs if f.exists() and not is_partial(f, self.content_dir)}
            else:
                # Cache is populated and nothing is outdated — site is up to date.
                to_build = set()

        to_build = {f for f in to_build if f.exists()}

        def _get_build_priority(doc_p: Path) -> tuple[int, str]:
            meta = self.get_file_metadata(doc_p)
            role = (meta.get("page_role") or "").strip().lower()
            # Compile aggregator pages (index, glossary) after content pages
            is_aggregator = 1 if role in ("index", "glossary") else 0
            return (is_aggregator, str(doc_p))

        sorted_to_build = sorted(to_build, key=_get_build_priority)

        output_dir = Path(self.config.output_dir)
        output_dir.mkdir(parents=True, exist_ok=True)

        sync_static_assets(
            self.config,
            self.content_dir,
            Path(self.config.output_dir),
            plugin_manager=self.pm,
        )

        search_paths, plugin_search_paths = self._collect_template_search_paths()
        self._audit_template_paths([*search_paths, *plugin_search_paths])

        if not partial_targets:
            cached_diags_map = self.cache.data.get("diagnostics", {})
            for doc_p in all_docs:
                if doc_p in to_build or not doc_p.exists() or is_partial(doc_p, self.content_dir):
                    continue
                for raw_diag in cached_diags_map.get(str(doc_p.resolve()), []) or []:
                    diag = Diagnostic.from_cache_dict(raw_diag)
                    if self._should_emit_diagnostic(diag):
                        self.diagnostics.append(diag)

        for idx, doc_path in enumerate(sorted_to_build, start=1):
            if not doc_path.exists() or is_partial(doc_path, self.content_dir):
                continue
            diag_start_idx = len(self.diagnostics)
            try:
                with open(doc_path, "r", encoding="utf-8", errors="replace") as f:
                    content = f.read()

                # 1. Parse using asciidoctrine, or reuse the cached resolved ASG when source is unchanged.
                asg, included_files = self._get_or_resolve_asg(doc_path, content, collect_all=collect_all)

                page_node_types = collect_node_types(asg)

                # 3. Render body using Golem's ASG visitor
                body_content = render_body(
                    asg,
                    search_paths=search_paths,
                    plugin_search_paths=plugin_search_paths,
                )

                # Extract title for layout framing from typed Document node
                title_str = self._extract_page_title(asg, doc_path)

                # 4. Compile layout via Chameleon templates
                toc_html = generate_toc_html(asg)

                # Generate dynamic navigation HTML and chapter pagination for this page
                rel_path = doc_path.relative_to(self.content_dir)
                _nav_tree = self._get_cached_nav_tree()
                nav_html = self.nav_builder.generate_nav_html(current_rel_path=rel_path, nav_tree=_nav_tree)
                prev_page, next_page = self.nav_builder.get_page_pagination(current_rel_path=rel_path, nav_tree=_nav_tree)

                doc_meta = self.get_file_metadata(doc_path)
                page_class = doc_meta.get("page_class", "")
                body_class = doc_meta.get("body_class", "")
                content_class = doc_meta.get("content_class", "")

                asg_attrs: dict[str, Any] = {}
                attributes = getattr(asg, "attributes", None)
                if attributes and isinstance(attributes, dict):
                    asg_attrs = attributes
                else:
                    header = getattr(asg, "header", None)
                    header_attrs = getattr(header, "attributes", None) if header else None
                    if header_attrs and isinstance(header_attrs, dict):
                        asg_attrs = header_attrs

                if not body_class:
                    body_class = asg_attrs.get("body_class") or asg_attrs.get("body-class") or asg_attrs.get("bodyclass") or ""
                if not page_class:
                    page_class = asg_attrs.get("page_class") or asg_attrs.get("page-class") or asg_attrs.get("pageclass") or ""
                if not content_class:
                    content_class = (
                        asg_attrs.get("content_class") or asg_attrs.get("content-class") or asg_attrs.get("contentclass") or ""
                    )

                resolved_body_class = (body_class or page_class or "").strip()
                resolved_content_class = (content_class or "").strip()

                page_role = (
                    asg_attrs.get("page-role")
                    or asg_attrs.get("page_role")
                    or asg_attrs.get("role")
                    or (doc_meta.get("page_role") if doc_meta else None)
                )

                context_dict: dict[str, Any] = {
                    "title": title_str,
                    "body_html": body_content,
                    "toc_html": toc_html,
                    "nav_html": nav_html,
                    "nav_tree": _nav_tree,
                    "current_path": rel_path.as_posix(),
                    "prev_page": prev_page,
                    "next_page": next_page,
                    "body_class": resolved_body_class,
                    "content_class": resolved_content_class,
                    "doc_attributes": asg_attrs,
                }
                if page_role:
                    context_dict["page_role"] = page_role

                # Trigger on_template_context hooks sequentially (chain modifications)
                for impl in self.pm.hook.on_template_context.get_hookimpls():
                    try:
                        result = _invoke_doc_hook(impl, "context", context_dict, doc_path)
                    except Exception as e:
                        logging.warning(
                            "[Plugin] %s raised an exception in on_template_context for %s: %s",
                            impl.plugin_name,
                            doc_path.name,
                            e,
                        )
                        self.diagnostics.append(Diagnostic.from_exception(e, file=str(doc_path), code="plugin-hook-error"))
                        if getattr(self.config, "strict", False) and not collect_all:
                            raise
                        continue
                    if isinstance(result, dict):
                        context_dict.update(result)

                final_html = self.compiler.compile_page(**context_dict)

                # 5. Resolve correct output file path
                out_path = output_dir / rel_path.with_suffix(".html")
                out_path.parent.mkdir(parents=True, exist_ok=True)

                # Trigger post-render hooks sequentially (chain modifications)
                _post_render_modifiers: list[str] = []
                for impl in self.pm.hook.on_post_render.get_hookimpls():
                    try:
                        result = impl.function(
                            html_content=final_html,
                            doc_path=doc_path,
                            out_path=out_path,
                            config=self.config,
                        )
                    except Exception as e:
                        logging.warning(
                            "[Plugin] %s raised an exception in on_post_render for %s: %s",
                            impl.plugin_name,
                            doc_path.name,
                            e,
                        )
                        self.diagnostics.append(Diagnostic.from_exception(e, file=str(doc_path), code="plugin-hook-error"))
                        if getattr(self.config, "strict", False) and not collect_all:
                            raise
                        continue
                    if isinstance(result, str) and result != final_html:
                        _post_render_modifiers.append(impl.plugin_name or str(impl.function))
                        final_html = result
                if len(_post_render_modifiers) > 1:
                    logging.warning(
                        "[Plugin] Multiple plugins modified html_content in on_post_render for %s: %s. "
                        "The final result depends on their order in config.plugins. "
                        "Consider whether your transforms are additive.",
                        doc_path.name,
                        _post_render_modifiers,
                    )

                # 6. Write final page to disk
                with open(out_path, "w", encoding="utf-8") as f_out:
                    f_out.write(final_html)

                # 7. Persist warning diagnostics and update file dependency hash in DAG cache
                self.cache.data.setdefault("diagnostics", {})[str(doc_path.resolve())] = [
                    d.to_cache_dict() for d in self.diagnostics[diag_start_idx:] if d.severity == "warning"
                ]
                self.staleness_tracker.update_cache_for_file(doc_path, included_files, node_types=page_node_types)
                compiled_files.append(out_path)

                # Progress logging
                if not getattr(self.config, "quiet", False):
                    try:
                        rel_doc = doc_path.relative_to(Path.cwd())
                    except ValueError:
                        rel_doc = doc_path.relative_to(self.content_dir) if self.content_dir in doc_path.parents else doc_path
                    try:
                        rel_out = out_path.relative_to(Path.cwd())
                    except ValueError:
                        rel_out = out_path.relative_to(output_dir) if output_dir in out_path.parents else out_path

                    elapsed_so_far = time.perf_counter() - start_time
                    pct = (idx / len(sorted_to_build)) * 100 if sorted_to_build else 0
                    click.echo(f"\r  [{rel_doc}] -> {rel_out} ({pct:.1f}% complete, {elapsed_so_far:.1f}s)")
            except Exception as e:
                if not any(d.exception is e for d in self.diagnostics[diag_start_idx:]):
                    self.diagnostics.append(Diagnostic.from_exception(e, file=str(doc_path)))
                logging.error(f"Failed to build file {doc_path}: {e}")
                if getattr(self.config, "strict", False) and not collect_all:
                    raise e

        if not getattr(self.config, "quiet", False) and sorted_to_build:
            click.echo()
        result = BuildResult(
            compiled_files=compiled_files,
            output_dir=output_dir,
        )
        if hasattr(self, "pm") and self.pm:
            self.pm.hook.on_build_finish(config=self.config, result=result)

        return compiled_files

    def check(self, files: list[Path] | None = None, *, collect_all: bool = True) -> list[Diagnostic]:
        """Perform syntax parsing and semantic graph resolution diagnostics.

        Parses document ASTs and resolves ASGs to capture AsciiDoc syntax errors,
        malformed block structures, and semantic resolver warnings (such as unresolved
        cross-references) without compiling HTML or writing output files.

        [parameters]
        `files` (list[Path] | None, optional):: Optional explicit list of document files to check.
            If None, checks all non-partial `.adoc` documents in `content_dir`.

        [returns]
        `list[Diagnostic]`:: Collected diagnostic entries (errors and warnings).

        === Examples

        [source,python]
        ----
        >>> from golem.config import GolemConfig
        >>> from golem.engine import BuildEngine
        >>> from pathlib import Path
        >>> config = GolemConfig(content_dir="content", output_dir="dist")
        >>> engine = BuildEngine(config)
        >>> diagnostics = engine.check()
        >>> isinstance(diagnostics, list)
        True
        ----
        """
        self.diagnostics = []
        self._inject_plugin_cache()

        # Invoke on_build_start hooks so plugins initialize config and run pre-flight checks
        if hasattr(self, "pm") and self.pm:
            for impl in self.pm.hook.on_build_start.get_hookimpls():
                try:
                    impl.function(config=self.config)
                except Exception as e:
                    self.diagnostics.append(Diagnostic.from_exception(e, file=str(self.content_dir), code="plugin-hook-error"))

        if files is None:
            all_docs = (
                [f for f in sorted(self.content_dir.glob("**/*.adoc")) if not is_partial(f, self.content_dir)]
                if self.content_dir.exists()
                else []
            )
        else:
            all_docs = files

        if self._workspace_catalog is None:
            self._init_build_resolution_context()

        search_paths, plugin_search_paths = self._collect_template_search_paths()
        self._audit_template_paths([*search_paths, *plugin_search_paths])

        for doc_path in all_docs:
            if not doc_path.exists():
                continue
            diag_start_idx = len(self.diagnostics)
            try:
                with open(doc_path, "r", encoding="utf-8", errors="replace") as f:
                    content = f.read()
                self._get_or_resolve_asg(doc_path, content, collect_all=collect_all, use_cache=False)
            except Exception as e:
                if not any(d.exception is e for d in self.diagnostics[diag_start_idx:]):
                    self.diagnostics.append(Diagnostic.from_exception(e, file=str(doc_path)))
                if getattr(self.config, "strict", False) and not collect_all:
                    raise

        return list(self.diagnostics)
