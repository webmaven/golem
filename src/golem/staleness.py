"""Track file staleness, DAG dependency graphs, and template invalidations for Golem.

== Staleness Architecture

Golem maintains an incremental Directed Acyclic Graph (DAG) cache mapping source `.adoc`
files, included partials (`_*.adoc`), and layout templates (`.pt`/`.html`) to SHA-256 digests.
Staleness detection identifies modified documents and traverses reverse dependency links
to determine the minimum recompilation set.

== Dependency Propagation

Reverse Include Traversal:: When an included partial or child document changes, the reverse
dependency graph is traversed to invalidate all parent/ancestor documents.
Master Layout Invalidation:: Changes to master layout templates (`skeleton.pt`, `page.pt`, `layout.pt`)
or global site configuration trigger a full site rebuild.
Granular Component Invalidation:: Changes to component templates only invalidate pages
containing the matching ASG node types.
"""

from __future__ import annotations

import logging
import zlib
from pathlib import Path
from typing import TYPE_CHECKING, Any

import asciidoctrine
from asciidoctrine import FsLoader
from golem.cache import BuildCache
from golem.config import GolemConfig
from golem.metadata import extract_metadata_from_doc

if TYPE_CHECKING:
    pass

__all__ = [
    "StalenessTracker",
    "build_project_loader",
    "is_partial",
]


def build_project_loader(config_path: Path | None, content_dir: Path) -> FsLoader:
    """Return a confined ``FsLoader`` rooted at the project config root when it encloses *content_dir*.

    When *config_path* exists on disk and *content_dir* resides inside
    ``config_path.parent`` (for example, ``docs/`` inside a repository root),
    confinement is rooted at ``config_path.parent.resolve()`` so pages can
    include repository-root files such as ``include::../README.adoc[]`` while
    still blocking escapes above the project root. Otherwise confinement falls
    back to ``content_dir.resolve()``.
    """
    resolved_content = Path(content_dir).resolve()
    if config_path is not None:
        cfg_path = Path(config_path)
        if cfg_path.exists():
            project_root = cfg_path.parent.resolve()
            if resolved_content.is_relative_to(project_root):
                return FsLoader(base_dir=project_root, confined=True)
    return FsLoader(base_dir=resolved_content, confined=True)


def is_partial(path: Path, content_dir: Path) -> bool:
    """Check whether a file or directory is designated as a partial content unit.

    Evaluates whether a path begins with an underscore (`_`) or resides within
    any directory segment starting with `_` relative to `content_dir`. Partials
    are excluded from standalone page generation but tracked as dependencies.

    [parameters]
    `path` (Path):: Filesystem path to evaluate.
    `content_dir` (Path):: Base content directory path.

    [returns]
    `bool`:: `True` if the path or any parent segment starts with `_`, `False` otherwise.

    === Examples

    [source,python,role="test"]
    ----
    >>> from pathlib import Path
    >>> from golem.staleness import is_partial
    >>> is_partial(Path("content/_partials/header.adoc"), Path("content"))
    True
    >>> is_partial(Path("content/guide/intro.adoc"), Path("content"))
    False
    ----
    """
    try:
        rel = path.resolve().relative_to(content_dir.resolve())
        return any(part.startswith("_") for part in rel.parts)
    except ValueError:
        return any(part.startswith("_") for part in path.parts)


class StalenessTracker:
    """Track document staleness, template digests, and DAG reverse dependency propagation.

    Analyzes source file SHA-256 digests against cached records, detects template
    modifications, identifies deleted files, and propagates change notifications
    through the DAG include hierarchy to determine the minimum set of documents
    requiring recompilation.

    [attributes]
    `config` (GolemConfig):: Site configuration specifying directories and build settings.
    `cache` (BuildCache):: DAG compilation cache database.
    `content_dir` (Path):: Resolved absolute path to the source content directory.
    `pm` (Any):: Plugin manager instance for stale detection hooks.
    `plugin_manager` (Any):: Alias to `pm`.
    `config_path` (Path):: Path to site configuration file (`golem.toml`).

    === Examples

    [source,python]
    ----
    >>> from pathlib import Path
    >>> import tempfile
    >>> from golem.cache import BuildCache
    >>> from golem.config import GolemConfig
    >>> from golem.staleness import StalenessTracker
    >>> with tempfile.TemporaryDirectory() as tmp_dir:
    ...     p = Path(tmp_dir)
    ...     content = p / "content"
    ...     content.mkdir()
    ...     doc = content / "index.adoc"
    ...     _ = doc.write_text("= Title\\nContent")
    ...     config = GolemConfig(content_dir=str(content), output_dir=str(p / "dist"))
    ...     cache = BuildCache(p / "cache.json")
    ...     tracker = StalenessTracker(config, cache, content)
    ...     outdated = tracker.get_outdated_files()
    ...     doc.resolve() in outdated
    True
    ----
    """

    def __init__(
        self,
        config: GolemConfig,
        cache: BuildCache,
        content_dir: Path,
        plugin_manager: Any = None,
        config_path: Path | None = None,
        progress_callback: Any = None,
    ) -> None:
        """Initialize the staleness tracker with configuration, cache database, and content path.

        [parameters]
        `config` (GolemConfig):: Site configuration specifying themes, directories, and build options.
        `cache` (BuildCache):: DAG cache database instance.
        `content_dir` (Path):: Base path to the documentation content directory.
        `plugin_manager` (Any, optional):: Pluggy plugin manager instance. Defaults to `None`.
        `config_path` (Path | None, optional):: Path to the site configuration file. Defaults to `golem.toml`.
        `progress_callback` (callable, optional):: Function called with (stage: str, current: int, total: int, message: str) for progress reporting. Defaults to `None`.
        """
        self.config = config
        self.cache = cache
        self.content_dir = Path(content_dir).resolve()
        self.pm = plugin_manager
        self.plugin_manager = plugin_manager
        if config_path is not None:
            self.config_path = Path(config_path)
        elif hasattr(config, "config_path") and config.config_path:
            self.config_path = Path(config.config_path)
        else:
            self.config_path = Path("golem.toml")

        # Resolved output directory — used to detect missing compiled HTML
        # files so that interrupted builds (e.g. a crash during --clean)
        # automatically resume on the next invocation.
        self.output_dir = Path(getattr(config, "output_dir", "dist")).resolve()
        self.output_dir.mkdir(parents=True, exist_ok=True)

        # Progress reporting callback
        self._progress_callback = progress_callback

    def _report_progress(self, stage: str, current: int, total: int, message: str) -> None:
        """Call the user-provided progress callback if given.

        Parameters
        ----------
        stage: str
            The phase being reported on (e.g. "scan", "hash", ...).
        current: int
            Number of items processed so far for this stage.
        total: int
            Total number of items expected for this stage.
        message: str
            Human-readable description of what is being done.
        """
        if self._progress_callback is not None:
            self._progress_callback(stage, current, total, message)

    def is_partial(self, path: Path) -> bool:
        """Check whether a path is designated as a partial within this tracker's content directory.

        [parameters]
        `path` (Path):: Filesystem path to evaluate.

        [returns]
        `bool`:: `True` if the path or any parent segment starts with `_`, `False` otherwise.
        """
        return is_partial(path, self.content_dir)

    def _build_dependency_graph(self, files: list[Path] | None = None) -> tuple[dict[Path, set[Path]], dict[Path, set[Path]]]:
        """Build forward and reverse include dependency mappings from the cache and filesystem.

        Constructs two graphs:
        - Forward dependencies: maps each document `Path` to a set of included `Path` dependencies.
        - Reverse dependencies: maps each dependency `Path` to a set of parent document `Path` objects.

        [parameters]
        `files` (list[Path] | None, optional):: Explicit list of source files to index. If `None`, uses all cached and on-disk `.adoc` files. Defaults to `None`.

        [returns]
        `tuple[dict[Path, set[Path]], dict[Path, set[Path]]]`:: A 2-tuple `(forward_deps, reverse_deps)` mapping documents to their dependencies and dependencies to their parent documents.
        """
        forward_deps: dict[Path, set[Path]] = {}
        reverse_deps: dict[Path, set[Path]] = {}

        if files is not None:
            file_keys = {str(f.resolve()) for f in files}
        else:
            cached_files = set(self.cache.data.get("files", {}).keys())
            disk_files = {str(f.resolve()) for f in self.content_dir.glob("**/*.adoc")} if self.content_dir.exists() else set()
            file_keys = cached_files | disk_files

        # Progress: building dependency graph
        self._report_progress("depgraph", 0, len(file_keys), "Building dependency graph...")

        for i, f_str in enumerate(file_keys):
            f_path = Path(f_str).resolve()
            cached_deps = self.cache.data.get("dependencies", {}).get(f_str, [])
            dep_paths = {Path(dep).resolve() for dep in cached_deps}
            forward_deps[f_path] = dep_paths
            for dep_path in dep_paths:
                reverse_deps.setdefault(dep_path, set()).add(f_path)
            # Report progress every 25 files
            if (i + 1) % 25 == 0 or (i + 1) == len(file_keys):
                self._report_progress(
                    "depgraph", i + 1, len(file_keys), f"Building dependency graph... {i + 1}/{len(file_keys)}"
                )

        return forward_deps, reverse_deps

    def get_reverse_deps(self, path: Path | str, recursive: bool = True) -> set[Path]:
        """Retrieve parent documents that include the specified file in the DAG.

        Traverses the reverse include dependency graph to identify all parent
        documents (and ancestor documents if recursive) that depend on `path`.

        [parameters]
        `path` (Path | str):: Path to the target document or partial dependency.
        `recursive` (bool, optional):: Whether to recursively traverse ancestor parent documents. Defaults to `True`.

        [returns]
        `set[Path]`:: Set of parent document `Path` objects that depend on `path`.
        """
        target = Path(path).resolve()
        _, reverse_deps = self._build_dependency_graph()
        if not recursive:
            return reverse_deps.get(target, set())

        ancestors: set[Path] = set()
        queue = [target]
        visited = {target}
        while queue:
            curr = queue.pop(0)
            for parent in reverse_deps.get(curr, set()):
                if parent not in visited:
                    visited.add(parent)
                    if parent.exists() and not self.is_partial(parent):
                        ancestors.add(parent)
                    queue.append(parent)
        return ancestors

    def _get_template_search_paths(self, include_plugins: bool = True, include_builtins: bool = True) -> list[Path]:
        """Collect filesystem search paths for custom, workspace theme, and built-in templates.

        The returned list is ordered for lookup: for a template with a given
        relative path, the first search directory that contains it wins.
        Later directories only supply templates not already found in an
        earlier (higher-precedence) directory.

        Precedence order (highest first):
        1. Custom template directory (`config.templates_dir`) if configured.
        2. Workspace theme directory (`themes/<theme>`) if configured.
        3. Plugin-registered template directories (`golem_template_dirs` hook).
        4. Built-in package theme templates (`templates/<theme>`).
        5. Built-in package default templates (`templates/default`).

        [returns]
        `list[Path]`:: Ordered list of existing `Path` objects to search for templates.

        === Examples

        [source,python]
        ----
        >>> from pathlib import Path
        >>> from golem.config import GolemConfig
        >>> from golem.cache import BuildCache
        >>> from golem.staleness import StalenessTracker
        >>> tracker = StalenessTracker(GolemConfig(), BuildCache(Path("cache.json")), Path("content"))
        >>> paths = tracker._get_template_search_paths()
        >>> isinstance(paths, list)
        True
        ----
        """
        paths: list[Path] = []
        if hasattr(self.config, "templates_dir") and self.config.templates_dir:
            tpl_path = Path(self.config.templates_dir)
            p_res = tpl_path.resolve() if tpl_path.exists() else tpl_path
            if p_res not in paths:
                paths.append(p_res)

        if hasattr(self.config, "theme") and self.config.theme:
            theme_path = Path("themes") / self.config.theme
            p_res = theme_path.resolve() if theme_path.exists() else theme_path
            if p_res not in paths:
                paths.append(p_res)

        if include_plugins and self.pm and hasattr(self.pm, "hook"):
            for dirs in self.pm.hook.golem_template_dirs(config=self.config) or []:
                for reg_path in dirs or []:
                    p = Path(reg_path)
                    p_res = p.resolve() if p.exists() else p
                    if p_res not in paths:
                        paths.append(p_res)

        if include_builtins:
            pkg_theme = Path(__file__).parent / "templates" / getattr(self.config, "theme", "default")
            if pkg_theme.exists() and pkg_theme.is_dir():
                p_res = pkg_theme.resolve()
                if p_res not in paths:
                    paths.append(p_res)
            pkg_default = Path(__file__).parent / "templates" / "default"
            if pkg_default != pkg_theme and pkg_default.exists() and pkg_default.is_dir():
                p_res = pkg_default.resolve()
                if p_res not in paths:
                    paths.append(p_res)

        return paths

    def _get_template_files(self) -> list[Path]:
        """Discover all template files across configured template search paths.

        Scans directories returned by `_get_template_search_paths()` for template
        files ending in `.html` or `.pt`. Excludes hidden files (starting with `.`)
        and assets located in `static/` subdirectories.

        [returns]
        `list[Path]`:: List of paths to discovered template files.

        === Examples

        [source,python]
        ----
        >>> from pathlib import Path
        >>> from golem.config import GolemConfig
        >>> from golem.cache import BuildCache
        >>> from golem.staleness import StalenessTracker
        >>> tracker = StalenessTracker(GolemConfig(), BuildCache(Path("cache.json")), Path("content"))
        >>> templates = tracker._get_template_files()
        >>> isinstance(templates, list)
        True
        ----
        """
        templates: list[Path] = []
        for search_dir in self._get_template_search_paths():
            if search_dir.exists() and search_dir.is_dir():
                for tpl_file in search_dir.rglob("*"):
                    if tpl_file.is_file() and tpl_file.suffix in (".html", ".pt"):
                        try:
                            rel = tpl_file.relative_to(search_dir)
                        except ValueError:
                            rel = Path(tpl_file.name)
                        if any(part.startswith(".") or part == "static" for part in rel.parts):
                            continue
                        templates.append(tpl_file)
        return templates

    def _get_template_fingerprints(self) -> dict[str, str]:
        """Compute SHA-256 content digests for all discoverable template files.

        Iterates through template files across template search paths, mapping each
        template's relative POSIX path to its computed SHA-256 hexadecimal hash.

        When the same relative template path is discovered in more than one
        search directory, the digest is taken from the first (highest
        precedence) directory that contains it.

        [returns]
        `dict[str, str]`:: Dictionary mapping relative template paths to SHA-256 digests.

        === Examples

        [source,python]
        ----
        >>> from pathlib import Path
        >>> from golem.config import GolemConfig
        >>> from golem.cache import BuildCache
        >>> from golem.staleness import StalenessTracker
        >>> tracker = StalenessTracker(GolemConfig(), BuildCache(Path("cache.json")), Path("content"))
        >>> fingerprints = tracker._get_template_fingerprints()
        >>> isinstance(fingerprints, dict)
        True
        ----
        """
        current_templates: dict[str, str] = {}

        # Collect all template files first for accurate progress reporting
        all_tpl_files: list[Path] = []
        for search_dir in self._get_template_search_paths():
            if search_dir.exists() and search_dir.is_dir():
                all_tpl_files.extend(f for f in search_dir.rglob("*") if f.is_file() and f.suffix in (".html", ".pt"))

        total_tpls = len(all_tpl_files)

        # Progress: scanning template directories
        self._report_progress("templatescan", 0, total_tpls, "Collecting template directories...")

        i = 0
        for search_dir in self._get_template_search_paths():
            if search_dir.exists() and search_dir.is_dir():
                for tpl_file in search_dir.rglob("*"):
                    if tpl_file.is_file() and tpl_file.suffix in (".html", ".pt"):
                        i += 1
                        try:
                            rel = tpl_file.relative_to(search_dir)
                        except ValueError:
                            rel = Path(tpl_file.name)
                        if any(part.startswith(".") or part == "static" for part in rel.parts):
                            continue
                        key = rel.as_posix()
                        if key not in current_templates:
                            current_templates[key] = self.cache.get_sha256(tpl_file)
                        # Report progress every 10 templates
                        if i % 10 == 0 or i == total_tpls:
                            self._report_progress(
                                "templatescan",
                                i,
                                total_tpls,
                                f"Fingerprinting templates... {i}/{total_tpls}",
                            )
        return current_templates

    def _find_deleted_files(self) -> set[str]:
        """Identify cached file entries whose backing files no longer exist on disk.

        [returns]
        `set[str]`:: Cached absolute path strings for files deleted since the last build.
        """
        cached_files = set(self.cache.data.get("files", {}).keys())
        deleted_files: set[str] = set()
        for f_abs_str in cached_files:
            if not Path(f_abs_str).exists():
                deleted_files.add(f_abs_str)
        return deleted_files

    def _detect_changed_files(
        self,
        all_files: list[Path],
        deleted_files: set[str],
        commit: bool = True,
    ) -> tuple[set[Path], set[Path]]:
        """Compare on-disk SHA-256 digests against cached hashes and collect change sets.

        [parameters]
        `all_files` (list[Path]):: Source files evaluated for staleness changes.
        `deleted_files` (set[str]):: Cached keys whose backing files are missing on disk.

        [returns]
        `tuple[set[Path], set[Path]]`:: Tuple of `(changed_directly, changed_docs)`. `changed_directly`
            holds deleted paths and changed files (including partials); `changed_docs` holds only the
            non-partial changed documents that require recompilation.

        """
        changed_directly: set[Path] = set()
        for d in deleted_files:
            changed_directly.add(Path(d).resolve())

        changed_docs: set[Path] = set()
        cached_files = set(self.cache.data.get("files", {}).keys())

        for i, f in enumerate(all_files):
            if not f.exists():
                continue
            f_abs = f.resolve()
            try:
                h = self.cache.get_sha256(f)
                cached_hash = self.cache.data.get("files", {}).get(str(f_abs))
                if cached_hash != h:
                    changed_directly.add(f_abs)
                    if not self.is_partial(f):
                        changed_docs.add(f_abs)
            except Exception:
                changed_directly.add(f_abs)
                if not self.is_partial(f):
                    changed_docs.add(f_abs)
            # Progress for the hash check loop
            if (i + 1) % 25 == 0 or (i + 1) == len(all_files):
                self._report_progress("hash", i + 1, len(all_files), f"Checking file hashes... {i + 1}/{len(all_files)}")

        # Check all remaining cached files (non-.adoc files AND external .adoc includes
        # outside content_dir, such as ../README.adoc) that are still on disk.
        checked_files = {str(f.resolve()) for f in all_files}
        cached_extra = [f for f in cached_files if f not in checked_files]
        for i, f_abs_str in enumerate(cached_extra):
            if f_abs_str in deleted_files:
                continue
            f_path = Path(f_abs_str).resolve()
            try:
                h = self.cache.get_sha256(f_path)
                cached_hash = self.cache.data.get("files", {}).get(f_abs_str)
                if cached_hash != h:
                    changed_directly.add(f_path)
            except Exception:
                changed_directly.add(f_path)
            if (i + 1) % 25 == 0 or (i + 1) == len(cached_extra):
                self._report_progress(
                    "hash", i + 1, len(cached_extra), f"Checking dependency hashes... {i + 1}/{len(cached_extra)}"
                )

        # Check plugin external inputs and static dirs from the very first build
        if self.pm and hasattr(self.pm, "hook"):
            external_files: list[Path] = []
            for entries in self.pm.hook.golem_external_inputs(config=self.config) or []:
                for entry in entries or []:
                    p = Path(entry)
                    if p.is_file():
                        external_files.append(p)
            for dirs in self.pm.hook.golem_static_dirs(config=self.config) or []:
                for d in dirs or []:
                    d_path = Path(d)
                    if d_path.is_dir():
                        external_files.extend(p for p in sorted(d_path.rglob("*")) if p.is_file())

            files_cache = self.cache.data.setdefault("files", {})
            for ext_file in external_files:
                ext_abs = ext_file.resolve()
                try:
                    h = self.cache.get_sha256(ext_abs)
                    if files_cache.get(str(ext_abs)) != h:
                        changed_directly.add(ext_abs)
                        if commit:
                            files_cache[str(ext_abs)] = h
                except Exception:
                    changed_directly.add(ext_abs)

        return changed_directly, changed_docs

    def _apply_mark_stale_hook(self, changed_directly: set[Path]) -> set[Path]:
        """Invoke the plugin `golem_mark_stale` hook with the current change set.

        [parameters]
        `changed_directly` (set[Path]):: Files identified as changed or deleted this build cycle.

        [returns]
        `set[Path]`:: Resolved stale document paths reported by plugins that were accepted.

        """
        marked: set[Path] = set()
        if self.pm:
            for plugin in self.pm.get_plugins():
                if hasattr(plugin, "cache") and getattr(plugin, "cache", None) is None:
                    plugin.cache = self.cache
            results = self.pm.hook.golem_mark_stale(
                changed_files=list(changed_directly),
                cache_metadata=self.cache.data.get("metadata", {}),
            )
            for res in results:
                if res and isinstance(res, list):
                    for path in res:
                        path_p = Path(path).resolve()
                        if path_p.exists() and not self.is_partial(path_p):
                            marked.add(path_p)
        return marked

    def _detect_global_changes(self, commit: bool) -> tuple[bool, bool, set[str]]:
        """Detect global configuration and template changes since the previous build.

        [parameters]
        `commit` (bool, optional):: Whether to persist updated template digests into the cache. Defaults to `True`.

        [returns]
        `tuple[bool, bool, set[str]]`:: Tuple of `(global_changed, templates_changed, changed_granular_nodes)`.
            `global_changed` reports whether the site configuration or a master layout template changed;
            `templates_changed` reports whether any template digest differed; `changed_granular_nodes` holds
            stems of changed component templates requiring granular invalidation.

        """
        global_changed = False
        if self.config_path.exists():
            h_config = self.cache.get_sha256(self.config_path)
            cached_config = self.cache.data.get("meta", {}).get("config_file")
            if cached_config != h_config:
                global_changed = True
                if commit:
                    self.cache.data.setdefault("meta", {})["config_file"] = h_config

        current_templates = self._get_template_fingerprints()

        cached_templates = self.cache.data.get("meta", {}).get("theme_templates")
        if cached_templates is None and "skeleton_pt" in self.cache.data.get("meta", {}):
            cached_templates = {"skeleton.pt": self.cache.data["meta"]["skeleton_pt"]}

        templates_changed = False
        master_layout_keys = {"skeleton.pt", "page.pt", "layout.pt", "skeleton.html", "page.html", "layout.html"}
        master_layout_stems = {"skeleton", "page", "layout"}
        changed_granular_nodes: set[str] = set()

        if cached_templates is not None:
            all_tpl_keys = set(cached_templates.keys()) | set(current_templates.keys())
            for tpl_key in all_tpl_keys:
                old_h = cached_templates.get(tpl_key)
                new_h = current_templates.get(tpl_key)
                if old_h != new_h:
                    templates_changed = True
                    stem = Path(tpl_key).stem.lower()
                    if tpl_key in master_layout_keys or stem in master_layout_stems:
                        global_changed = True
                    else:
                        changed_granular_nodes.add(stem)
        elif self.cache.data.get("files"):
            templates_changed = True
            if current_templates:
                global_changed = True

        if commit:
            self.cache.data.setdefault("meta", {})["theme_templates"] = current_templates

        current_engine_fp = self._get_engine_fingerprint()
        cached_engine_fp = self.cache.data.get("meta", {}).get("engine_fingerprint")
        if cached_engine_fp is not None and cached_engine_fp != current_engine_fp:
            global_changed = True
        if commit:
            self.cache.data.setdefault("meta", {})["engine_fingerprint"] = current_engine_fp

        return global_changed, templates_changed, changed_granular_nodes

    def _get_engine_fingerprint(self) -> str:
        """Compute a lightweight fingerprint for the active `asciidoctrine` engine.

        Hashes `asciidoctrine.__version__` together with sorted `(rel_posix, mtime_ns, size)`
        tuples for `.py` and `.lark` files under `asciidoctrine`'s package directory so
        upgrades or editable parser/grammar changes invalidate cached builds.

        [returns]
        `str`:: Hexadecimal SHA-256 digest representing the active engine state.
        """
        version = getattr(asciidoctrine, "__version__", "unknown")
        parts: list[str] = [str(version)]

        engine_file = getattr(asciidoctrine, "__file__", None)
        if engine_file:
            engine_root = Path(engine_file).resolve().parent
            if engine_root.is_dir():
                entries: list[str] = []
                for path in engine_root.rglob("*"):
                    if "__pycache__" in path.parts or path.suffix not in {".py", ".lark"}:
                        continue
                    try:
                        st = path.stat()
                    except OSError:
                        continue
                    rel = path.relative_to(engine_root).as_posix()
                    entries.append(f"{rel}:{st.st_mtime_ns}:{st.st_size}")
                entries.sort()
                parts.extend(entries)

        digest = zlib.crc32("\n".join(parts).encode("utf-8"))
        return f"{version}:{len(parts) - 1}:{digest:08x}"

    def _purge_deleted_files(self, deleted_files: set[str]) -> None:
        """Remove deleted file entries from the DAG cache database.

        [parameters]
        `deleted_files` (set[str]):: Cached keys of files that no longer exist on disk.

        [returns]
        `None`:: Cache entries for deleted files are dropped and the cache is persisted.

        """
        clean_html = self.output_dir.exists()
        content_root = self.content_dir.resolve()
        for d in deleted_files:
            self.cache.data.get("files", {}).pop(d, None)
            self.cache.data.get("file_stats", {}).pop(d, None)
            self.cache.data.get("dependencies", {}).pop(d, None)
            self.cache.data.get("metadata", {}).pop(d, None)
            self.cache.data.get("diagnostics", {}).pop(d, None)
            if hasattr(self.cache, "_sha_cache"):
                self.cache._sha_cache.pop(d, None)
            d_path = Path(d)
            if not clean_html or d_path.suffix != ".adoc" or self.is_partial(d_path):
                continue
            try:
                rel = d_path.resolve().relative_to(content_root)
            except ValueError:
                continue
            out_html = self.output_dir / rel.with_suffix(".html")
            if out_html.exists():
                try:
                    out_html.unlink()
                except OSError:
                    pass
        self.cache.save_cache()

    def get_outdated_files(
        self,
        commit: bool = True,
        adoc_files: list[Path] | None = None,
    ) -> set[Path]:
        """Identify outdated files requiring recompilation through DAG dependency analysis.

        Resolves stale documents by:
        1. Scanning `.adoc` source files and comparing current SHA-256 digests against cached hashes.
        2. Detecting deleted files and removing orphaned cache keys.
        3. Invoking plugin `golem_mark_stale` hooks for custom invalidation rules.
        4. Propagating direct modifications through reverse include dependencies to mark parent documents as outdated.
        5. Checking global configuration (`golem.toml`) and template modifications to trigger full or granular invalidations.

        [parameters]
        `commit` (bool, optional):: Whether to persist cache modifications (such as deleted file removals and updated template digests) to disk. Defaults to `True`.
        `adoc_files` (list[Path] | None, optional):: Optional explicit list of `.adoc` source files to evaluate. If `None`, scans `content_dir`. Defaults to `None`.

        [returns]
        `set[Path]`:: Set of absolute `Path` objects for outdated documents that must be recompiled.

        === Examples

        [source,python]
        ----
        >>> from pathlib import Path
        >>> import tempfile
        >>> from golem.cache import BuildCache
        >>> from golem.config import GolemConfig
        >>> from golem.staleness import StalenessTracker
        >>> with tempfile.TemporaryDirectory() as tmp_dir:
        ...     p = Path(tmp_dir)
        ...     content = p / "content"
        ...     content.mkdir()
        ...     doc = content / "index.adoc"
        ...     _ = doc.write_text("= Title\\nContent")
        ...     tracker = StalenessTracker(GolemConfig(), BuildCache(p / "cache.json"), content)
        ...     outdated = tracker.get_outdated_files()
        ...     doc.resolve() in outdated
        True
        ----
        """
        outdated: set[Path] = set()
        if not self.content_dir.exists():
            return outdated

        if adoc_files is not None:
            all_files = [f for f in adoc_files if f.exists()]
        else:
            all_files = [f for f in self.content_dir.glob("**/*.adoc") if f.exists()]

        # Progress: scanning source files
        self._report_progress("scan", 0, len(all_files), "Scanning source files...")

        deleted_files = self._find_deleted_files()

        # Progress: detecting changed files (hash comparison)
        self._report_progress("hash", 0, len(all_files), "Checking file hashes against cache...")
        changed_directly, changed_docs = self._detect_changed_files(all_files, deleted_files, commit=commit)
        outdated |= changed_docs

        # If a published .adoc page was deleted or a section index's nav_title/nav_order
        # changed, all pages embed nav/breadcrumbs and must be rebuilt. Pure read of
        # metadata cache so commit=False never mutates state.
        metadata_cache = self.cache.data.get("metadata", {})
        nav_metadata_changed = any(Path(d).suffix == ".adoc" and not self.is_partial(Path(d)) for d in deleted_files)
        if not nav_metadata_changed:
            for f in changed_docs:
                f_abs = f.resolve()
                if f_abs.stem.lower() in ("index", "readme") and f_abs.parent != self.content_dir:
                    cached_meta = metadata_cache.get(str(f_abs))
                    if isinstance(cached_meta, dict) and ("nav_title" in cached_meta or "nav_order" in cached_meta):
                        new_meta = extract_metadata_from_doc(f_abs)
                        if cached_meta.get("nav_title") != new_meta.get("nav_title") or cached_meta.get(
                            "nav_order"
                        ) != new_meta.get("nav_order"):
                            nav_metadata_changed = True
                            break
        if nav_metadata_changed:
            outdated.update(f.resolve() for f in all_files if f.exists() and not self.is_partial(f))

        # Progress: checking for missing output files
        self._report_progress("output", 0, len(all_files), "Verifying output files...")
        # Detect documents whose compiled HTML output is missing from
        # output_dir.  This enables automatic recovery after interrupted
        # builds: if `golem build --clean` crashes part-way through, the
        # cache contains entries only for pages that finished writing, and
        # the remaining pages have no .html file on disk.  Without this
        # check the next `golem build` would report "up to date" and
        # leave the site half-built.
        if self.output_dir.exists():
            for i, f in enumerate(all_files):
                if self.is_partial(f):
                    continue
                try:
                    rel_path = f.resolve().relative_to(self.content_dir)
                except ValueError:
                    continue
                expected_out = self.output_dir / rel_path.with_suffix(".html")
                if not expected_out.exists():
                    outdated.add(f.resolve())
                # Report progress every 25 files or so
                if i % 25 == 0:
                    self._report_progress(
                        "output", i + 1, len(all_files), f"Verifying output files... ({i + 1}/{len(all_files)})"
                    )
        else:
            # Output directory does not exist at all — every non-partial
            # document needs to be compiled.
            for f in all_files:
                if not self.is_partial(f):
                    outdated.add(f.resolve())

        # Progress: applying plugin stale hooks
        self._report_progress("hooks", 0, 1, "Applying plugin invalidation hooks...")
        if self.pm:
            marked = self._apply_mark_stale_hook(changed_directly)
            if marked:
                outdated |= marked
                changed_directly |= marked
                all_file_set = {f.resolve() for f in all_files}
                if any(p.suffix == ".adoc" and not self.is_partial(p) and p not in all_file_set for p in marked):
                    outdated.update(
                        f.resolve()
                        for f in all_files
                        if str(f.resolve()) not in deleted_files and f.exists() and not self.is_partial(f)
                    )
            newly_deleted = self._find_deleted_files() - deleted_files
            if newly_deleted:
                deleted_files |= newly_deleted
                if any(Path(d).suffix == ".adoc" and not self.is_partial(Path(d)) for d in newly_deleted):
                    outdated.update(
                        f.resolve()
                        for f in all_files
                        if str(f.resolve()) not in deleted_files and f.exists() and not self.is_partial(f)
                    )

        # Progress: detecting global/template changes
        self._report_progress("templates", 0, 1, "Checking templates and configuration...")
        global_changed, templates_changed, changed_granular_nodes = self._detect_global_changes(commit=commit)

        if changed_granular_nodes:
            for f_abs_str, meta in self.cache.data.get("metadata", {}).items():
                if not isinstance(meta, dict):
                    continue
                f_path = Path(f_abs_str).resolve()
                if not f_path.exists() or self.is_partial(f_path):
                    continue
                node_types = meta.get("node_types")
                if node_types is None or any(node in node_types for node in changed_granular_nodes):
                    outdated.add(f_path)

        # If a global layout or config changed, we must mark all existing non-partial .adoc documents as outdated!
        if global_changed:
            logging.info("[StalenessTracker] Global configuration or template change detected. Invalidating all pages...")
            outdated.update(f.resolve() for f in all_files if f.exists() and not self.is_partial(f))
            # Short-circuit and return full re-build
            if commit and (deleted_files or global_changed or templates_changed):
                self._purge_deleted_files(deleted_files)
            return {p for p in outdated if p.exists()}

        # 4. Re-verify the DAG: resolve reverse dependencies (parent links)
        _, reverse_deps = self._build_dependency_graph(files=all_files)

        # Recursively propagate changed/deleted files back up to their parents (ancestors)
        queue = list(changed_directly)
        visited = set(queue)
        while queue:
            curr = queue.pop(0)
            parents = reverse_deps.get(curr, set())
            for p_path in parents:
                if p_path not in visited:
                    if p_path.exists() and not self.is_partial(p_path):
                        outdated.add(p_path)
                    visited.add(p_path)
                    queue.append(p_path)

        # 5. Purge deleted files from the cache database
        if commit and (deleted_files or global_changed or templates_changed):
            self._purge_deleted_files(deleted_files)

        return {p for p in outdated if p.exists()}

    def update_cache_for_file(
        self,
        path: Path,
        included_files: list[str] | None = None,
        node_types: list[str] | None = None,
    ) -> None:
        """Update DAG cache entries, SHA-256 hashes, node types, and dependency relations for a document.

        Computes the SHA-256 digest of the specified document and updates `cache.data["files"]`
        and `cache.data["metadata"]`. Associates ASG structural node types (such as `["admonition", "listing"]`)
        for granular template invalidation. Resolves included partials and child files (`include::...[]`)
        from the supplied `included_files` list or parses the document AST via `asciidoctrine`, caching digests
        for all resolved dependencies, and persists the cache to disk.

        [parameters]
        `path` (Path):: Path to the target AsciiDoc document or partial.
        `included_files` (list[str] | None, optional):: Explicit list of resolved dependency file paths. If `None`, dependencies are parsed from file content. Defaults to `None`.
        `node_types` (list[str] | None, optional):: List of ASG node type identifiers present in the document. Defaults to `None`.

        [returns]
        `None`:: Cache dictionary is updated in memory and persisted atomically to disk.

        === Examples

        [source,python]
        ----
        >>> from pathlib import Path
        >>> import tempfile
        >>> from golem.cache import BuildCache
        >>> from golem.config import GolemConfig
        >>> from golem.staleness import StalenessTracker
        >>> with tempfile.TemporaryDirectory() as tmp_dir:
        ...     p = Path(tmp_dir)
        ...     content = p / "content"
        ...     content.mkdir()
        ...     doc = content / "index.adoc"
        ...     _ = doc.write_text("= Title\\nContent")
        ...     tracker = StalenessTracker(GolemConfig(), BuildCache(p / "cache.json"), content)
        ...     tracker.update_cache_for_file(doc)
        ...     str(doc.resolve()) in tracker.cache.data["files"]
        True
        ----
        """
        p_abs = str(path.resolve())
        self.cache.data.setdefault("files", {})[p_abs] = self.cache.get_sha256(path)
        meta = extract_metadata_from_doc(path)
        existing_meta = self.cache.data.get("metadata", {}).get(p_abs, {})
        if isinstance(existing_meta, dict):
            for k, v in existing_meta.items():
                if k not in meta:
                    meta[k] = v
        if node_types is not None:
            meta["node_types"] = node_types
        elif isinstance(existing_meta, dict) and "node_types" in existing_meta:
            meta["node_types"] = existing_meta["node_types"]
        self.cache.data.setdefault("metadata", {})[p_abs] = meta
        if included_files is not None:
            unique_deps = list(dict.fromkeys(str(Path(f).resolve()) for f in included_files))
        else:
            deps: list[str] = []
            try:
                with open(path, "r", encoding="utf-8", errors="replace") as f:
                    content = f.read()
                if content and not content.endswith("\n"):
                    content += "\n"
                ast = asciidoctrine.parse_ast(
                    content,
                    base_dir=path.parent,
                    loader=build_project_loader(self.config_path, self.content_dir),
                )
                deps = getattr(ast, "included_files", []) or []
            except Exception as e:
                logging.warning("Failed to parse %s for dependencies: %s", path, e)

            # De-duplicate and make sure all are absolute paths as strings
            unique_deps = list(dict.fromkeys(str(Path(d).resolve()) for d in deps))

        # Re-derive the include dependencies and merge in any Python module
        # dependencies previously recorded for this document (e.g. by the apidoc
        # plugin's `golem.apidoc::` macro transformer) so module edits keep
        # invalidating the document (#36).
        existing_deps = self.cache.data.get("dependencies", {}).get(p_abs, [])
        module_deps = [d for d in existing_deps if Path(d).suffix != ".adoc"]
        unique_deps = list(dict.fromkeys([*unique_deps, *module_deps]))
        self.cache.data.setdefault("dependencies", {})[p_abs] = unique_deps

        # Compute and record the SHA-256 hashes for all of the dependency files as well!
        for dep in unique_deps:
            dep_path = Path(dep)
            if dep_path.exists():
                try:
                    self.cache.data.setdefault("files", {})[dep] = self.cache.get_sha256(dep_path)
                except Exception:
                    pass

        self.cache.save_cache()
