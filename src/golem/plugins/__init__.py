"""Provide the Pluggy-based plugin architecture and lifecycle hook specifications for Golem.

== Architecture Overview

Golem leverages `pluggy` to provide a modular extension ecosystem:
1. `HOOK_NAMESPACE`: Hook specifications and implementations are scoped to the `"golem"` namespace.
2. `hookspec`: Decorator marking hook specification contracts in `GolemSpecs`.
3. `hookimpl`: Decorator marking plugin hook implementations in user-defined modules or classes.
4. `PluginManager`: Central registry managing hook discovery, registration, and dispatch.

== Hook Execution Order & Lifecycle

During site compilation and CLI initialization, hooks execute across discrete pipeline stages:

0. Build Pre-flight (`on_build_start`)::
   Executed once before stale detection. All implementations run; any GolemBuildAbortError raised causes the build to halt after all checks complete.
1. CLI Initialization (`golem_add_subcommands`)::
   Executed during Click CLI bootstrap. Registered plugins attach custom subcommands to the root CLI group before command parsing.
2. Incremental Cache Resolution (`golem_mark_stale`)::
   Executed during dependency graph resolution before page processing. Plugins inspect modified files and cache metadata to mark additional dependent pages as stale.
3. AST Transformation (`on_ast_created`)::
   Executed after Lark parses AsciiDoc source into an Abstract Syntax Tree (AST). Plugins mutate or wrap syntax nodes prior to semantic resolution.
4. ASG Transformation (`on_asg_created`)::
   Executed after the semantic resolver transforms the AST into a resolved Document (Node)
   tree. Plugins mutate semantic nodes, table metadata, or document attributes.
5. Template Context Enrichment (`on_template_context`)::
   Executed sequentially per document prior to Chameleon layout compilation. Plugins inject or mutate variables in the template context dictionary.
6. Layout Compilation & Post-Render (`on_post_render`)::
   Executed after Chameleon template layout rendering. Plugins receive the compiled HTML page string and return modified HTML before it is written to disk.
7. Build Finish (`on_build_finish`)::
   Executed once after all documents have been written to disk. Receives a BuildResult with compiled_files and output_dir.

== Plugin Discovery Order

When initializing via `get_plugin_manager()`, plugins are discovered and registered in the following order:

1. Setuptools Entrypoints::
   Discovers installed distributions advertising the `"golem.plugins"` or `"golem"` entry point groups.
2. Configured Modules::
   Loads and registers Python modules or package paths specified in the `plugins` list of `GolemConfig`.
3. Local Plugins Directory::
   Scans the designated plugins directory (e.g. `plugins/`), dynamically imports standalone `*.py` files (excluding `__init__.py`), and adds the directory to `sys.path`.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import importlib
import importlib.metadata
import importlib.util
import logging
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any, Self

from asciidoctrine.nodes import Document, Node
import click
import pluggy

from golem.model import TemplateContext

if TYPE_CHECKING:
    from asciidoctrine import WorkspaceCatalog

    from golem.cache import BuildCache
    from golem.config import GolemConfig

__all__ = [
    "BuildResult",
    "GolemBuildAbortError",
    "GolemPlugin",
    "GolemSpecs",
    "HOOK_NAMESPACE",
    "VirtualPage",
    "get_plugin_manager",
    "hookimpl",
    "hookspec",
    "list_plugins_status",
]


@dataclass
class VirtualPage:
    """In-memory virtual page synthesized by ``golem_discover_virtual_pages``."""

    rel_path: str
    source_or_ast: str | Document
    metadata: dict[str, Any] = field(default_factory=dict)
    dependencies: list[Path] = field(default_factory=list)


HOOK_NAMESPACE = "golem"

hookspec = pluggy.HookspecMarker(HOOK_NAMESPACE)
hookimpl = pluggy.HookimplMarker(HOOK_NAMESPACE)


class GolemBuildAbortError(Exception):
    """Raised by on_build_start implementations to abort the build.

    Raise this from an on_build_start hookimpl to signal a pre-flight check
    failure. The engine collects ALL GolemBuildAbortError instances raised by
    all on_build_start implementations before halting, so every check runs
    before the build is aborted.

    [source,python]
    ----
    from golem.plugins import hookimpl, GolemBuildAbortError

    @hookimpl
    def on_build_start(config) -> None:
        if not config.content_dir:
            raise GolemBuildAbortError("content_dir must be set")
    ----
    """


@dataclass
class BuildResult:
    """Carries build output metadata delivered to on_build_finish implementations.

    [attributes]
    `compiled_files` (list[Path]):: Files written to disk this run (changed/new only).
        Use for incremental indexers that only need to re-process pages that changed.
    `output_dir` (Path):: Root output directory for this build.
        Use for full-rebuild indexers that need to scan all site outputs.
    """

    compiled_files: list[Path]
    output_dir: Path


class GolemPlugin:
    """Base class for stateful Golem plugins."""

    name: str = ""

    def __init__(self, **config: Any) -> None:
        self.config = config

    @classmethod
    def from_config(cls, config: GolemConfig | dict[str, Any] | None = None) -> Self:
        """Construct plugin instance from GolemConfig or dictionary options."""
        if config is None:
            return cls()
        if isinstance(config, dict):
            plugin_configs = config.get("plugin_configs", config)
        else:
            plugin_configs = getattr(config, "plugin_configs", {}) or {}
        cfg = plugin_configs.get(cls.name, {}) if isinstance(plugin_configs, dict) else {}
        if not cfg and isinstance(plugin_configs, dict):
            short_name = cls.name.split(".")[-1]
            cfg = plugin_configs.get(short_name, {})
        if not isinstance(cfg, dict):
            cfg = {}
        return cls(**cfg)


class GolemSpecs:
    """Define Pluggy hook specifications for Golem extension points and build pipeline hooks.

    Plugins implement these hook specifications by decorating functions or methods with
    `@hookimpl` from `golem.plugins`. Hook implementations can be packaged as standalone
    classes or module-level functions.

    [source,python]
    ----
    from pathlib import Path
    from golem.cache import BuildCache
    from golem.plugins import hookimpl

    class CustomPlugin:
        @hookimpl
        def on_asg_created(
            self,
            asg,
            doc_path: Path | None = None,
            strict: bool = False,
            cache: BuildCache | None = None,
        ):
            return asg
    ----

    Plugin Activation::
        Plugins are activated exclusively by listing them in `config.plugins`, regardless of
        how they are discovered (installed entry points, local `plugins/` directory files, or
        importlib module paths). Presence alone — being installed or placed in `plugins/` — does
        not activate a plugin. This ensures reproducible builds and explicit opt-in.

    Hook Execution Order::
        Transform hooks (`on_ast_created`, `on_asg_created`, `on_template_context`, `on_post_render`)
        execute in the order plugins appear in `config.plugins`. The first listed plugin runs
        first; its output becomes the input to the second, and so on. A `logging.WARNING` is
        emitted at build time when multiple plugins modify the same value in a single hook,
        since the final result is then dependent on list order.

    Plugin Authoring Best Practice — Additive Transforms::
        To minimize order-sensitivity, implement transform hooks as additive and commutative
        operations where possible:

        * Good (additive): Replacing a specific macro token that no other plugin touches,
          appending a metadata key that doesn't already exist, injecting a script tag before
          `</body>`.
        * Risky (order-sensitive): Reordering document sections, overwriting a shared metadata
          key, making assumptions about what a prior plugin has or has not already done.

        Plugins that are inherently order-sensitive should document that dependency explicitly.
    """

    @hookspec
    def on_ast_created(
        self,
        ast: Document,
        doc_path: Path,
        config: GolemConfig,
        strict: bool = False,
    ) -> Document:
        """Intercept and transform the parsed Abstract Syntax Tree (AST) before semantic resolution."""
        return ast

    @hookspec
    def on_asg_created(
        self,
        asg: Node,
        doc_path: Path | None,
        config: GolemConfig | None = None,
        strict: bool = False,
        cache: BuildCache | None = None,
    ) -> Node:
        """Intercept and transform the Abstract Semantic Graph (ASG) Node after resolution.

        Executed after the semantic resolver converts the AST into a structured Document node.
        Plugins can enrich document metadata, modify section and block hierarchies, inject
        synthetic blocks, or alter resolved attributes before HTML rendering.

        [parameters]
        `asg` (Node):: Semantic graph Node representing the document containing resolved blocks, metadata, and attributes.
        `doc_path` (Path | None, optional):: Optional Path to the document being compiled.
        `cache` (BuildCache | None, optional):: Optional BuildCache instance for recording indirect dependencies.
        `strict` (bool, optional):: When True, raise on transformation failures instead of
            degrading with a warning. Defaults to False.

        [returns]
        `Node`:: Enriched or modified ASG Node passed to the body renderer.

        [source,python]
        ----
        from asciidoctrine.nodes import Document, Node
        from golem.cache import BuildCache
        from golem.plugins import hookimpl

        @hookimpl
        def on_asg_created(
            asg: Node,
            strict: bool = False,
            cache: BuildCache | None = None,
        ) -> Node:
            # Modify ASG node in-place or return transformed Node
            return asg
        ----
        """
        return asg

    @hookspec
    def on_template_context(self, context: TemplateContext, doc_path: Path) -> TemplateContext:
        """Intercept and modify or enrich the template context dictionary before Chameleon page rendering.

        Executed sequentially per document before Chameleon layout template compilation.
        Plugins can inject new context variables (e.g. GitHub repository links, custom
        navigation structures, timestamps, or author details) or modify existing context values.

        [parameters]
        `context` (TemplateContext):: Dictionary of context variables prepared for the template.
        `doc_path` (Path):: Path to the AsciiDoc document being compiled.

        [returns]
        `TemplateContext`:: Updated context dictionary or new keys to merge into the template context.

        [source,python]
        ----
        from pathlib import Path
        from golem.model import TemplateContext
        from golem.plugins import hookimpl

        @hookimpl
        def on_template_context(context: TemplateContext, doc_path: Path) -> TemplateContext:
            context["github_url"] = f"https://github.com/myorg/myrepo/edit/main/{doc_path.name}"
            return context
        ----
        """
        return context

    @hookspec
    def on_post_render(
        self,
        html_content: str,
        doc_path: Path,
        out_path: Path,
        config: GolemConfig,
    ) -> str:
        """Intercept and transform compiled HTML content prior to writing to disk."""
        return html_content

    @hookspec
    def golem_template_dirs(self, config: GolemConfig) -> list[Path]:
        """Return plugin template directories to register in the template search path."""
        return []

    @hookspec
    def golem_static_dirs(self, config: GolemConfig) -> list[Path]:
        """Return plugin static asset directories (above default theme, below user themes)."""
        return []

    @hookspec
    def golem_watch_dirs(self, config: GolemConfig) -> list[Path]:
        """Return additional directories for ``golem serve`` to watch for changes."""
        return []

    @hookspec
    def golem_external_inputs(self, config: GolemConfig) -> list[Path]:
        """Return external non-``.adoc`` input files to hash for incremental builds."""
        return []

    @hookspec
    def on_workspace_indexed(
        self,
        catalog: WorkspaceCatalog,
        config: GolemConfig,
    ) -> None:
        """Inspect or seed cross-document anchor targets in the build-scoped ``WorkspaceCatalog``."""
        pass

    @hookspec
    def golem_macro_handlers(
        self,
        config: GolemConfig,
    ) -> dict[str, Any]:
        """Return portable ``asciidoctrine.MacroHandler`` callables mapped by macro name."""
        return {}

    @hookspec
    def golem_discover_virtual_pages(
        self,
        config: GolemConfig,
        cache: BuildCache,
    ) -> list[VirtualPage]:
        """Synthesize in-memory ``VirtualPage`` targets without stub ``.adoc`` files on disk."""
        return []

    @hookspec
    def on_navigation_built(
        self,
        nav_tree: list[dict[str, Any]],
        config: GolemConfig,
    ) -> list[dict[str, Any]]:
        """Mutate or enrich the cached site navigation tree once per build."""
        return nav_tree

    @hookspec
    def on_check_document(
        self,
        asg: Node,
        doc_path: Path,
        config: GolemConfig,
    ) -> list[Any]:
        """Emit custom diagnostics for a document during ``golem check``."""
        return []

    @hookspec
    def golem_add_subcommands(self, cli: click.Group) -> None:
        """Register custom Click CLI subcommands during Golem command line initialization.

        Executed during CLI startup when Click initializes command groups. Plugins
        can attach custom subcommands, tools, generators, or deployment tasks to the
        main `golem` command group.

        [parameters]
        `cli` (click.Group):: Root or parent Click command group to which new subcommands are attached.

        [returns]
        `None`:: Hook returns no value.

        [source,python]
        ----
        import click
        from golem.plugins import hookimpl

        @hookimpl
        def golem_add_subcommands(cli: click.Group) -> None:
            @cli.command("greet")
            @click.option("--name", default="World")
            def greet_command(name: str) -> None:
                click.echo(f"Hello, {name}!")
        ----
        """
        pass

    @hookspec
    def golem_mark_stale(
        self,
        changed_files: list[Path],
        cache_metadata: dict[str, dict[str, Any]],
    ) -> list[Path] | None:
        """Register additional stale source files for recompilation during incremental builds.

        Executed during dependency graph resolution. Plugins analyze directly modified or
        deleted files alongside cached dependency metadata to identify indirect dependencies
        (such as shared data files, API stubs, taxonomy pages, or global indexes) that must
        be marked stale and recompiled.

        [parameters]
        `changed_files` (list[Path]):: List of file paths directly modified or deleted in the current build cycle.
        `cache_metadata` (dict[str, dict[str, Any]]):: Cached build metadata mapping file paths to node types, included files, and content hashes.

        [returns]
        `list[Path] | None`:: List of additional file paths to mark as stale for recompilation, or `None` if no additional files require rebuilding.

        [source,python]
        ----
        from pathlib import Path
        from typing import Any
        from golem.plugins import hookimpl

        @hookimpl
        def golem_mark_stale(
            changed_files: list[Path],
            cache_metadata: dict[str, dict[str, Any]],
        ) -> list[Path] | None:
            # Mark index page stale if any data file changed
            if any(f.suffix == ".json" for f in changed_files):
                return [Path("content/index.adoc")]
            return None
        ----
        """
        return []

    @hookspec
    def on_build_start(self, config: GolemConfig, cache: BuildCache | None = None) -> None:
        """Called once before any documents are compiled.

        Plugins can raise GolemBuildAbortError to halt the build.
        The engine runs ALL on_build_start implementations before halting,
        collecting every raised GolemBuildAbortError into a single summary error.
        Executed after plugin registration but before stale detection.

        [parameters]
        `config` (GolemConfig):: The active site configuration for this build.
        `cache` (BuildCache | None, optional):: Active build cache instance for this engine run, if available.

        [source,python]
        ----
        from golem.plugins import hookimpl, GolemBuildAbortError

        @hookimpl
        def on_build_start(config, cache=None) -> None:
            if not some_precondition(config):
                raise GolemBuildAbortError("Pre-flight check failed: reason")
        ----
        """
        pass

    @hookspec
    def on_build_finish(self, config: GolemConfig, result: BuildResult) -> None:
        """Called once after all documents have been written to output_dir.

        result.compiled_files — only files written this run (use for incremental indexers).
        result.output_dir     — scan this for all site outputs (use for full-rebuild indexers).

        [parameters]
        `config` (GolemConfig):: The active site configuration for this build.
        `result` (BuildResult):: Build output metadata.

        [source,python]
        ----
        from golem.plugins import hookimpl

        @hookimpl
        def on_build_finish(config, result) -> None:
            all_pages = list(result.output_dir.rglob("*.html"))
            print(f"Build complete: {len(result.compiled_files)} compiled, {len(all_pages)} total")
        ----
        """
        pass


_CACHED_ENTRY_POINTS: dict[str, tuple[str, Any]] | None = None


def _get_entry_point_plugins(clear_cache: bool = False) -> dict[str, tuple[str, Any]]:
    """Discover and cache entry points from installed distributions."""
    global _CACHED_ENTRY_POINTS
    if _CACHED_ENTRY_POINTS is None or clear_cache:
        eps: dict[str, tuple[str, Any]] = {}
        for group in ("golem.plugins", HOOK_NAMESPACE):
            for ep in importlib.metadata.entry_points(group=group):
                ep_name = getattr(ep, "name", str(ep))
                ep_value = getattr(ep, "value", "")
                if ep_name not in eps:
                    eps[ep_name] = ("entrypoint", ep)
                if ep_value and ep_value not in eps:
                    eps[ep_value] = ("entrypoint", ep)
                if ep_value and ":" in ep_value:
                    ep_mod = ep_value.split(":", 1)[0]
                    if ep_mod not in eps:
                        eps[ep_mod] = ("entrypoint", ep)
        _CACHED_ENTRY_POINTS = eps
    return _CACHED_ENTRY_POINTS


def get_plugin_manager(
    config: GolemConfig | None = None,
    plugins_dir: Path | None = None,
) -> pluggy.PluginManager:
    """Initialize and configure a Pluggy PluginManager with plugins from config.plugins.

    Uses a two-pass discovery → registration architecture.

    1. Discovery pass: Scans entry points, the local plugins directory, and importlib-importable
       module paths, building a lookup map of available plugins. Nothing is registered here.
    2. Registration pass: Iterates ``config.plugins`` in list order, looks up each entry, and
       registers it. ``config.plugins`` is the sole authority on enablement and execution order.

    [parameters]
    `config` (GolemConfig | None, optional):: Site configuration providing ``plugins``
        list and directory settings.
    `plugins_dir` (Path | None, optional):: Explicit plugins directory override.

    [returns]
    `pluggy.PluginManager`:: Configured plugin manager with only listed plugins registered.
    """
    pm = pluggy.PluginManager(HOOK_NAMESPACE)
    pm.hookimpl = hookimpl  # type: ignore[attr-defined]
    pm.add_hookspecs(GolemSpecs)

    # Resolve local plugins directory
    target_plugins_dir: Path | None = None
    if plugins_dir is not None:
        target_plugins_dir = plugins_dir
    elif config is not None and getattr(config, "plugins_dir", None):
        target_plugins_dir = Path(config.plugins_dir)
    else:
        default_dir = Path("plugins")
        if default_dir.exists() and default_dir.is_dir():
            target_plugins_dir = default_dir

    inserted_plugins_path: str | None = None
    if target_plugins_dir and target_plugins_dir.exists() and target_plugins_dir.is_dir():
        resolved_path = str(target_plugins_dir.resolve())
        if resolved_path not in sys.path:
            sys.path.insert(0, resolved_path)
            inserted_plugins_path = resolved_path

    try:
        # --- PASS 1: DISCOVERY ---
        # Build a name → (kind, source) lookup. Nothing is registered here.
        available: dict[str, tuple[str, Any]] = dict(_get_entry_point_plugins())

        if target_plugins_dir and target_plugins_dir.exists() and target_plugins_dir.is_dir():
            for file in target_plugins_dir.glob("*.py"):
                if file.name == "__init__.py":
                    continue
                stem = file.stem
                rel_path = f"{target_plugins_dir.as_posix()}/{file.name}"
                for key in (stem, file.name, f"{target_plugins_dir.name}.{stem}", rel_path):
                    if key not in available:
                        available[key] = ("local_file", file)

        # --- PASS 2: REGISTRATION ---
        # config.plugins is the sole authority: list order = execution order.
        configured = list(config.plugins) if (config is not None and config.plugins) else []

        for plugin_name in configured:
            try:
                plugin: Any = None
                if plugin_name in available:
                    kind, source = available[plugin_name]
                    if kind == "entrypoint":
                        plugin = source.load()
                    elif kind == "local_file":
                        mod_key = f"_golem_plugin_{source.stem}"
                        spec = importlib.util.spec_from_file_location(mod_key, source)
                        if spec and spec.loader:
                            module = importlib.util.module_from_spec(spec)
                            sys.modules[mod_key] = module
                            spec.loader.exec_module(module)
                            plugin = module
                else:
                    # Fall back to importlib for fully-qualified module or class paths
                    if ":" in plugin_name:
                        mod_name, attr = plugin_name.split(":", 1)
                        mod = importlib.import_module(mod_name)
                        plugin = getattr(mod, attr)
                    else:
                        try:
                            plugin = importlib.import_module(plugin_name)
                        except ModuleNotFoundError:
                            if "." in plugin_name:
                                mod_name, attr = plugin_name.rsplit(".", 1)
                                mod = importlib.import_module(mod_name)
                                plugin = getattr(mod, attr)
                            else:
                                raise

                if plugin is None:
                    continue

                if isinstance(plugin, type):
                    if hasattr(plugin, "from_config") and callable(plugin.from_config) and config is not None:
                        instance = plugin.from_config(config)
                    else:
                        instance = plugin()
                    if not pm.is_registered(instance):
                        pm.register(instance, name=plugin_name)
                else:
                    if not pm.is_registered(plugin):
                        pm.register(plugin, name=plugin_name)
            except Exception as e:
                logging.warning("Failed to load plugin %s: %s", plugin_name, e)
    finally:
        if inserted_plugins_path is not None and inserted_plugins_path in sys.path:
            sys.path.remove(inserted_plugins_path)

    return pm


def list_plugins_status(config: GolemConfig) -> list[dict[str, Any]]:
    """Discover built-in, entry-point, local, and custom plugins with enabled status.

    [parameters]
    `config` (GolemConfig):: Site configuration carrying ``plugins`` and ``plugins_dir``.

    [returns]
    `list[dict[str, Any]]`:: Plugin status records with ``name``, ``enabled``, ``source``,
        and ``description`` keys.
    """
    configured_plugins = list(config.plugins) if config.plugins else []

    plugins_list: list[dict[str, Any]] = []
    seen_names: set[str] = set()

    # 1. Entry points for golem.plugins (both built-in and third-party)
    eps: list[Any]
    try:
        eps = list(importlib.metadata.entry_points(group="golem.plugins"))
    except Exception:
        eps = []

    for ep in eps:
        ep_name = getattr(ep, "name", str(ep))
        if ep_name in seen_names:
            continue

        dist = getattr(ep, "dist", None)
        dist_name = getattr(dist, "name", "") if dist else ""
        if dist_name in ("golem", "golem-docs"):
            source = "built-in"
            description = "(built-in)"
        else:
            dist_version = getattr(dist, "version", "") if dist else ""
            dist_desc = f"{dist_name} {dist_version}".strip() if dist_version else f"{dist_name or ep_name}"
            source = "entry_point"
            description = f"(entry_point: {dist_desc})"

        ep_value = getattr(ep, "value", "")
        ep_module = ep_value.split(":")[0] if ep_value else ""
        is_enabled = (
            ep_name in configured_plugins
            or (bool(ep_value) and ep_value in configured_plugins)
            or (bool(ep_module) and ep_module in configured_plugins)
        )

        plugins_list.append(
            {
                "name": ep_name,
                "enabled": is_enabled,
                "source": source,
                "description": description,
            }
        )
        seen_names.add(ep_name)
        if ep_value:
            seen_names.add(ep_value)
        if ep_module:
            seen_names.add(ep_module)

    # 2. Local plugins in plugins_dir
    plugins_dir_path = Path(config.plugins_dir) if getattr(config, "plugins_dir", None) else Path("plugins")
    if plugins_dir_path.exists() and plugins_dir_path.is_dir():
        for py_file in sorted(plugins_dir_path.glob("*.py")):
            if py_file.name == "__init__.py":
                continue
            stem = py_file.stem
            rel_path = f"{plugins_dir_path.as_posix()}/{py_file.name}"
            if stem in seen_names:
                continue
            is_enabled = (
                stem in configured_plugins
                or py_file.name in configured_plugins
                or f"{plugins_dir_path.name}.{stem}" in configured_plugins
                or rel_path in configured_plugins
            )
            plugins_list.append(
                {
                    "name": stem,
                    "enabled": is_enabled,
                    "source": "local",
                    "description": f"(local: {rel_path})",
                }
            )
            seen_names.add(stem)

    # 3. Any other custom configured plugins
    for cfg_plugin in configured_plugins:
        if cfg_plugin not in seen_names:
            plugins_list.append(
                {
                    "name": cfg_plugin,
                    "enabled": True,
                    "source": "custom",
                    "description": f"(custom: {cfg_plugin})",
                }
            )
            seen_names.add(cfg_plugin)

    return plugins_list
