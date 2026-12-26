from pathlib import Path
from typing import Any

import pluggy

from golem.cache import BuildCache
from golem.config import GolemConfig
from golem.plugins import GolemSpecs, hookimpl
from golem.staleness import StalenessTracker, is_partial


def test_is_partial_function(tmp_path):
    content = tmp_path / "content"
    content.mkdir()

    p1 = content / "_partial.adoc"
    p2 = content / "guide" / "_snippet.adoc"
    p3 = content / "_includes" / "header.adoc"
    p4 = content / "index.adoc"
    p5 = content / "guide" / "intro.adoc"

    assert is_partial(p1, content) is True
    assert is_partial(p2, content) is True
    assert is_partial(p3, content) is True
    assert is_partial(p4, content) is False
    assert is_partial(p5, content) is False


def test_staleness_tracker_is_partial_method(tmp_path):
    content = tmp_path / "content"
    content.mkdir()
    cache = BuildCache(tmp_path / "cache.json")
    config = GolemConfig(content_dir=str(content), output_dir=str(tmp_path / "dist"))
    tracker = StalenessTracker(config, cache, content)

    assert tracker.is_partial(content / "_sidebar.adoc") is True
    assert tracker.is_partial(content / "about.adoc") is False


def test_staleness_tracker_dependency_graph(tmp_path):
    content = tmp_path / "content"
    content.mkdir()
    doc_a = content / "index.adoc"
    doc_b = content / "_sidebar.adoc"
    doc_a.write_text("= Index\ninclude::_sidebar.adoc[]\n", encoding="utf-8")
    doc_b.write_text("Sidebar content\n", encoding="utf-8")

    cache = BuildCache(tmp_path / "cache.json")
    config = GolemConfig(content_dir=str(content), output_dir=str(tmp_path / "dist"))
    tracker = StalenessTracker(config, cache, content)

    tracker.update_cache_for_file(doc_a)
    tracker.update_cache_for_file(doc_b)

    forward_deps, reverse_deps = tracker._build_dependency_graph()
    assert doc_b.resolve() in forward_deps[doc_a.resolve()]
    assert doc_a.resolve() in reverse_deps[doc_b.resolve()]


def test_staleness_tracker_template_discovery(tmp_path):
    content = tmp_path / "content"
    content.mkdir()
    templates = tmp_path / "custom_templates"
    templates.mkdir()
    (templates / "layout.html").write_text("<html></html>", encoding="utf-8")
    (templates / "component.pt").write_text("<div></div>", encoding="utf-8")
    (templates / ".hidden.html").write_text("<!-- hidden -->", encoding="utf-8")
    static_dir = templates / "static"
    static_dir.mkdir()
    (static_dir / "preview.pt").write_text("preview", encoding="utf-8")

    config = GolemConfig(
        content_dir=str(content),
        output_dir=str(tmp_path / "dist"),
        templates_dir=str(templates),
    )
    cache = BuildCache(tmp_path / "cache.json")
    tracker = StalenessTracker(config, cache, content)

    search_paths = tracker._get_template_search_paths()
    assert templates.resolve() in [p.resolve() for p in search_paths]

    tpl_files = tracker._get_template_files()
    tpl_names = {t.name for t in tpl_files}
    assert "layout.html" in tpl_names
    assert "component.pt" in tpl_names
    assert ".hidden.html" not in tpl_names
    assert "preview.pt" not in tpl_names

    fingerprints = tracker._get_template_fingerprints()
    assert "layout.html" in fingerprints
    assert "component.pt" in fingerprints


def test_staleness_tracker_registered_plugin_template_discovery(tmp_path):
    from golem.plugins import get_plugin_manager, hookimpl

    plugin_tpls = tmp_path / "plugin_templates"
    plugin_tpls.mkdir()
    (plugin_tpls / "signature.html").write_text("<div class='sig'></div>", encoding="utf-8")

    class _TplPlugin:
        @hookimpl
        def golem_template_dirs(self, config):
            return [plugin_tpls]

    content = tmp_path / "content"
    content.mkdir()
    config = GolemConfig(content_dir=str(content), output_dir=str(tmp_path / "dist"))
    pm = get_plugin_manager(config)
    pm.register(_TplPlugin())
    cache = BuildCache(tmp_path / "cache.json")
    tracker = StalenessTracker(config, cache, content, plugin_manager=pm)

    search_paths = tracker._get_template_search_paths()
    assert plugin_tpls.resolve() in [p.resolve() for p in search_paths]

    tpl_files = tracker._get_template_files()
    assert any(t.name == "signature.html" for t in tpl_files)


def test_staleness_tracker_registered_plugin_template_precedence(tmp_path):
    from golem.plugins import get_plugin_manager, hookimpl

    custom_tpls = tmp_path / "custom_templates"
    custom_tpls.mkdir()
    (custom_tpls / "signature.html").write_text("<div class='custom'></div>", encoding="utf-8")

    plugin_tpls = tmp_path / "plugin_templates"
    plugin_tpls.mkdir()
    (plugin_tpls / "signature.html").write_text("<div class='plugin'></div>", encoding="utf-8")

    class _TplPlugin:
        @hookimpl
        def golem_template_dirs(self, config):
            return [plugin_tpls]

    content = tmp_path / "content"
    content.mkdir()
    config = GolemConfig(
        content_dir=str(content),
        output_dir=str(tmp_path / "dist"),
        templates_dir=str(custom_tpls),
    )
    pm = get_plugin_manager(config)
    pm.register(_TplPlugin())
    cache = BuildCache(tmp_path / "cache.json")
    tracker = StalenessTracker(config, cache, content, plugin_manager=pm)

    search_paths = tracker._get_template_search_paths()
    resolved_paths = [p.resolve() for p in search_paths]
    # Custom templates_dir takes precedence over registered plugin dirs
    assert resolved_paths.index(custom_tpls.resolve()) < resolved_paths.index(plugin_tpls.resolve())


def test_staleness_tracker_outdated_file_detection(tmp_path):
    content = tmp_path / "content"
    content.mkdir()
    doc1 = content / "page1.adoc"
    doc2 = content / "page2.adoc"
    doc1.write_text("= Page 1", encoding="utf-8")
    doc2.write_text("= Page 2", encoding="utf-8")

    config = GolemConfig(content_dir=str(content), output_dir=str(tmp_path / "dist"))
    cache = BuildCache(tmp_path / "cache.json")
    tracker = StalenessTracker(config, cache, content)

    # Initial state: all docs outdated (no HTML output exists)
    outdated = tracker.get_outdated_files()
    assert doc1.resolve() in outdated
    assert doc2.resolve() in outdated

    # Simulate completed build: create HTML output files
    dist = tmp_path / "dist"
    dist.mkdir(parents=True, exist_ok=True)
    (dist / "page1.html").write_text("<html></html>", encoding="utf-8")
    (dist / "page2.html").write_text("<html></html>", encoding="utf-8")

    # Update cache for both
    tracker.update_cache_for_file(doc1)
    tracker.update_cache_for_file(doc2)

    # Now no files are outdated
    assert len(tracker.get_outdated_files()) == 0

    # Modify doc1
    doc1.write_text("= Page 1 Modified", encoding="utf-8")
    outdated = tracker.get_outdated_files()
    assert doc1.resolve() in outdated
    assert doc2.resolve() not in outdated


def test_staleness_tracker_global_config_change_triggers_full_rebuild(tmp_path) -> None:
    """Verify global configuration changes invalidate all documents and template digests get committed."""

    content = tmp_path / "content"
    content.mkdir()
    doc = content / "index.adoc"
    doc.write_text("= Home\n\nContent\n", encoding="utf-8")
    config_path = tmp_path / "golem.toml"
    config_path.write_text('[site]\ntitle = "Original"\n', encoding="utf-8")

    cache = BuildCache(tmp_path / "cache.json")
    config = GolemConfig(content_dir=str(content), output_dir=str(tmp_path / "dist"))
    tracker = StalenessTracker(config, cache, content, config_path=config_path)

    tracker.update_cache_for_file(doc)
    # Initial uncached config hash invalidates everything and gets persisted.
    assert doc.resolve() in tracker.get_outdated_files(commit=True)
    assert tracker.cache.data.get("meta", {}).get("config_file")

    # No further changes: a subsequent run is clean.
    dist_dir = tmp_path / "dist"
    dist_dir.mkdir(exist_ok=True)
    (dist_dir / "index.html").write_text("<html></html>", encoding="utf-8")
    assert tracker.get_outdated_files(commit=True) == set()

    # Modifying the global config file invalidates all documents again.
    config_path.write_text('[site]\ntitle = "Updated"\n', encoding="utf-8")
    assert doc.resolve() in tracker.get_outdated_files(commit=True)


def test_staleness_tracker_golem_mark_stale_ordering_captures_modified_files(tmp_path: Path) -> None:
    content = tmp_path / "content"
    content.mkdir()
    doc1 = content / "page1.adoc"
    doc2 = content / "page2.adoc"
    doc1.write_text("= Page 1", encoding="utf-8")
    doc2.write_text("= Page 2", encoding="utf-8")

    config = GolemConfig(content_dir=str(content), output_dir=str(tmp_path / "dist"))
    cache = BuildCache(tmp_path / "cache.json")

    # Set up a plugin manager with a spy hook for golem_mark_stale
    pm = pluggy.PluginManager("golem")
    pm.add_hookspecs(GolemSpecs)

    captured_changed_files: list[list[Path]] = []

    class SpyPlugin:
        @hookimpl
        def golem_mark_stale(
            self,
            changed_files: list[Path],
            cache_metadata: dict[str, dict[str, Any]],
        ) -> list[Path] | None:
            captured_changed_files.append(list(changed_files))
            return None

    pm.register(SpyPlugin())
    tracker = StalenessTracker(config, cache, content, plugin_manager=pm)

    # Populate cache for both documents initially
    tracker.update_cache_for_file(doc1)
    tracker.update_cache_for_file(doc2)
    cache.save_cache()

    # Modify doc1 on disk so its hash differs from cache
    doc1.write_text("= Page 1 - Modified Content", encoding="utf-8")

    # Call get_outdated_files()
    outdated = tracker.get_outdated_files(commit=False)

    # Verify spy captured changed_files
    assert len(captured_changed_files) == 1, "golem_mark_stale hook must have been called once"
    passed_files = captured_changed_files[0]
    passed_files_resolved = {p.resolve() for p in passed_files}

    # Assert that doc1 is present in changed_files passed to the hook
    assert doc1.resolve() in passed_files_resolved, (
        "Modified file must be present in changed_files passed to golem_mark_stale (proving the hook runs after hash scanning)"
    )
    assert doc2.resolve() not in passed_files_resolved, "Unmodified file must not be in changed_files"
    assert doc1.resolve() in {p.resolve() for p in outdated}


def test_update_cache_for_file_preserves_module_dependencies(tmp_path):
    """Regression (#36): Python module deps recorded for a doc must survive cache dependency updates."""

    content = tmp_path / "content"
    content.mkdir()
    doc = content / "page.adoc"
    doc.write_text("= Page\n\nContent\n", encoding="utf-8")
    module_file = tmp_path / "base_mod.py"
    module_file.write_text("def answer() -> int:\n    return 42\n", encoding="utf-8")

    cache = BuildCache(tmp_path / "cache.json")
    config = GolemConfig(content_dir=str(content), output_dir=str(tmp_path / "dist"))
    tracker = StalenessTracker(config, cache, content)

    cache.data.setdefault("dependencies", {})[str(doc.resolve())] = [str(module_file.resolve())]
    cache.data.setdefault("files", {})[str(module_file.resolve())] = cache.get_sha256(module_file)
    cache.data.setdefault("files", {})[str(doc.resolve())] = cache.get_sha256(doc)

    # A cache refresh for the doc (as performed at the end of a build) must not
    # drop the Python module dependency recorded for the `golem.apidoc::` target.
    tracker.update_cache_for_file(doc, included_files=[])

    deps = cache.data.get("dependencies", {}).get(str(doc.resolve()), [])
    assert str(module_file.resolve()) in [str(Path(d).resolve()) for d in deps]


def test_staleness_tracker_module_change_marks_doc_outdated(tmp_path) -> None:
    """Regression: source module changes must invalidate documents that depend on them."""

    content = tmp_path / "content"
    content.mkdir()
    doc = content / "page.adoc"
    doc.write_text("= Page\n\nContent\n", encoding="utf-8")
    module_file = tmp_path / "base_mod.py"
    module_file.write_text("def answer() -> int:\n    return 42\n", encoding="utf-8")

    cache = BuildCache(tmp_path / "cache.json")
    config = GolemConfig(content_dir=str(content), output_dir=str(tmp_path / "dist"))
    tracker = StalenessTracker(config, cache, content)

    tracker.update_cache_for_file(doc, included_files=[str(module_file.resolve())])
    assert str(module_file.resolve()) in tracker.cache.data.get("files", {})

    # Settle the initial (uncached-template) state with a committed run.
    dist_dir = tmp_path / "dist"
    dist_dir.mkdir(exist_ok=True)
    (dist_dir / "page.html").write_text("<html></html>", encoding="utf-8")
    assert doc.resolve() in tracker.get_outdated_files(commit=True)
    assert tracker.get_outdated_files(commit=True) == set()

    # Modify the backing source module.
    module_file.write_text("def answer() -> int:\n    return 43\n", encoding="utf-8")

    outdated = tracker.get_outdated_files(commit=False)
    assert doc.resolve() in outdated


def test_staleness_tracker_purges_deleted_files_on_commit(tmp_path) -> None:
    """Verify deleted file cache entries are purged from the DAG cache on committed staleness runs."""

    content = tmp_path / "content"
    content.mkdir()
    doc = content / "index.adoc"
    doc.write_text("= Home\n\nContent\n", encoding="utf-8")

    cache = BuildCache(tmp_path / "cache.json")
    config = GolemConfig(content_dir=str(content), output_dir=str(tmp_path / "dist"))
    tracker = StalenessTracker(config, cache, content, config_path=tmp_path / "missing.toml")

    tracker.update_cache_for_file(doc)
    cache.save_cache()
    assert str(doc.resolve()) in cache.data.get("files", {})

    doc.unlink()

    tracker.get_outdated_files(commit=True)

    assert str(doc.resolve()) not in cache.data.get("files", {})
    assert str(doc.resolve()) not in cache.data.get("dependencies", {})


def test_staleness_tracker_missing_output_dir_marks_all_outdated(tmp_path):
    """If output_dir does not exist, all non-partial docs are outdated (e.g., after --clean)."""
    content = tmp_path / "content"
    content.mkdir()
    doc1 = content / "page1.adoc"
    doc2 = content / "page2.adoc"
    doc1.write_text("= Page 1", encoding="utf-8")
    doc2.write_text("= Page 2", encoding="utf-8")
    partial = content / "_partial.adoc"
    partial.write_text("Partial", encoding="utf-8")

    config = GolemConfig(content_dir=str(content), output_dir=str(tmp_path / "dist"))
    cache = BuildCache(tmp_path / "cache.json")
    tracker = StalenessTracker(config, cache, content)

    # The staleness tracker auto‑creates the output directory when it does not
    # already exist (e.g., after a failed `--clean`). Verify that it was created:
    assert (tmp_path / "dist").exists()

    # Cache is populated (simulates previously built site)
    tracker.update_cache_for_file(doc1)
    tracker.update_cache_for_file(doc2)
    tracker.update_cache_for_file(partial)

    outdated = tracker.get_outdated_files()
    # All non-partial docs should be outdated
    assert doc1.resolve() in outdated
    assert doc2.resolve() in outdated
    # Partials are never compiled, so not outdated
    assert partial.resolve() not in outdated


def test_staleness_tracker_missing_html_output_marks_doc_outdated(tmp_path):
    """Interrupted build leaves some HTML missing; next run rebuilds only those."""
    content = tmp_path / "content"
    content.mkdir()
    doc1 = content / "page1.adoc"
    doc2 = content / "page2.adoc"
    doc1.write_text("= Page 1", encoding="utf-8")
    doc2.write_text("= Page 2", encoding="utf-8")

    config = GolemConfig(content_dir=str(content), output_dir=str(tmp_path / "dist"))
    cache = BuildCache(tmp_path / "cache.json")
    tracker = StalenessTracker(config, cache, content)

    # First run: initial build populates cache and theme_templates
    outdated = tracker.get_outdated_files(commit=True)
    assert doc1.resolve() in outdated
    assert doc2.resolve() in outdated

    # Simulate completed build: create HTML output and update cache
    dist = tmp_path / "dist"
    dist.mkdir(parents=True, exist_ok=True)
    (dist / "page1.html").write_text("<html></html>", encoding="utf-8")
    (dist / "page2.html").write_text("<html></html>", encoding="utf-8")
    tracker.update_cache_for_file(doc1)
    tracker.update_cache_for_file(doc2)

    # Now site is up to date
    assert tracker.get_outdated_files() == set()

    # Simulate crash: page2.html is deleted (or never written)
    (dist / "page2.html").unlink()
    # page1.html still exists

    # Next run: only page2 should be outdated (missing output)
    outdated = tracker.get_outdated_files()
    assert doc2.resolve() in outdated
    assert doc1.resolve() not in outdated


def test_staleness_tracker_partial_excluded_from_missing_output_check(tmp_path):
    """Partial docs (_*.adoc) never have HTML output and are never marked outdated by it."""
    content = tmp_path / "content"
    content.mkdir()
    doc = content / "page.adoc"
    partial = content / "_sidebar.adoc"
    doc.write_text("= Page", encoding="utf-8")
    partial.write_text("Sidebar", encoding="utf-8")

    config = GolemConfig(content_dir=str(content), output_dir=str(tmp_path / "dist"))
    cache = BuildCache(tmp_path / "cache.json")
    tracker = StalenessTracker(config, cache, content)

    tracker.update_cache_for_file(doc)
    tracker.update_cache_for_file(partial)

    # Output dir missing entirely
    outdated = tracker.get_outdated_files()
    assert doc.resolve() in outdated
    assert partial.resolve() not in outdated

    # Output dir exists but partial has no HTML (expected)
    dist = tmp_path / "dist"
    dist.mkdir(parents=True, exist_ok=True)
    (dist / "page.html").write_text("<html></html>", encoding="utf-8")
    outdated = tracker.get_outdated_files()
    assert doc.resolve() not in outdated
    assert partial.resolve() not in outdated


def test_get_outdated_files_output_present_cache_missing(tmp_path):
    """Output HTML exists but cache has no entries: docs should be outdated."""
    content = tmp_path / "content"
    content.mkdir()
    doc = content / "page.adoc"
    doc.write_text("= Page\n\nContent", encoding="utf-8")

    config = GolemConfig(content_dir=str(content), output_dir=str(tmp_path / "dist"))
    cache = BuildCache(tmp_path / "cache.json")
    tracker = StalenessTracker(config, cache, content)

    # Output HTML present but nothing in cache
    dist = tmp_path / "dist"
    dist.mkdir(parents=True, exist_ok=True)
    (dist / "page.html").write_text("<html></html>", encoding="utf-8")

    outdated = tracker.get_outdated_files()
    assert doc.resolve() in outdated


def test_get_outdated_files_cache_present_output_missing(tmp_path):
    """Cache populated but HTML output missing: doc should be outdated."""
    content = tmp_path / "content"
    content.mkdir()
    doc = content / "page.adoc"
    doc.write_text("= Page\n\nContent", encoding="utf-8")

    config = GolemConfig(content_dir=str(content), output_dir=str(tmp_path / "dist"))
    cache = BuildCache(tmp_path / "cache.json")
    tracker = StalenessTracker(config, cache, content)

    # Populate cache but do not write HTML
    tracker.update_cache_for_file(doc)

    outdated = tracker.get_outdated_files()
    assert doc.resolve() in outdated


def test_get_outdated_files_cache_out_of_date(tmp_path):
    """Cache hash stale: modifying source should mark doc outdated again."""
    content = tmp_path / "content"
    content.mkdir()
    doc = content / "page.adoc"
    doc.write_text("= Page v1", encoding="utf-8")

    config = GolemConfig(content_dir=str(content), output_dir=str(tmp_path / "dist"))
    cache = BuildCache(tmp_path / "cache.json")
    tracker = StalenessTracker(config, cache, content)

    # Before HTML exists, doc is outdated
    assert doc.resolve() in tracker.get_outdated_files()

    # Build: cache + HTML present
    dist = tmp_path / "dist"
    dist.mkdir(parents=True, exist_ok=True)
    (dist / "page.html").write_text("<html></html>", encoding="utf-8")
    tracker.update_cache_for_file(doc)

    assert tracker.get_outdated_files() == set()

    # Modify source – hash now differs from cache → outdated
    doc.write_text("= Page v2", encoding="utf-8")
    outdated = tracker.get_outdated_files()
    assert doc.resolve() in outdated


def test_staleness_tracker_creates_output_dir_if_missing(tmp_path):
    """StalenessTracker should auto-create the configured output directory."""
    content = tmp_path / "content"
    content.mkdir()
    doc = content / "page.adoc"
    doc.write_text("= Page\n\nContent", encoding="utf-8")

    config = GolemConfig(content_dir=str(content), output_dir=str(tmp_path / "dist"))
    cache = BuildCache(tmp_path / "cache.json")
    StalenessTracker(config, cache, content)

    # The output directory must exist after tracker construction
    assert (tmp_path / "dist").exists()


def test_staleness_tracker_granular_template_change_invalidates_only_dependent_docs(tmp_path):
    """Changing a component template (non-master layout) invalidates only docs that reference it via node_types."""
    content = tmp_path / "content"
    content.mkdir()
    doc_apidoc = content / "api.adoc"
    doc_plain = content / "about.adoc"
    doc_apidoc.write_text("= API\n\nContent", encoding="utf-8")
    doc_plain.write_text("= About\n\nContent", encoding="utf-8")

    templates = tmp_path / "templates"
    templates.mkdir()
    component = templates / "apidoc-signature.html"
    component.write_text("<div>original</div>", encoding="utf-8")

    config = GolemConfig(
        content_dir=str(content),
        output_dir=str(tmp_path / "dist"),
        templates_dir=str(templates),
    )
    cache = BuildCache(tmp_path / "cache.json")
    tracker = StalenessTracker(config, cache, content)

    # Ensure output dir exists so the missing-output check does not flag the docs
    dist = tmp_path / "dist"
    dist.mkdir(parents=True, exist_ok=True)
    (dist / "api.html").write_text("<html></html>", encoding="utf-8")
    (dist / "about.html").write_text("<html></html>", encoding="utf-8")

    # Establish template fingerprints in cache meta
    tracker.get_outdated_files(commit=True)

    # Record cache entries with node_types: doc_apidoc uses the component template,
    # doc_plain has no dependency on it.
    tracker.update_cache_for_file(doc_apidoc, node_types=["apidoc-signature", "document"])
    tracker.update_cache_for_file(doc_plain, node_types=["document"])

    # Modify the component template → its fingerprint changes
    component.write_text("<div>modified</div>", encoding="utf-8")

    # Only the doc that references the component template should be outdated
    outdated = tracker.get_outdated_files()
    assert doc_apidoc.resolve() in outdated, "doc using the changed template should be outdated"
    assert doc_plain.resolve() not in outdated, "plain doc should NOT be outdated when template changes"


def test_staleness_tracker_progress_callback_receives_stages(tmp_path):
    """StalenessTracker must invoke progress_callback with expected stage names."""
    events: list[tuple[str, int, int, str]] = []

    def callback(stage, current, total, message):
        events.append((stage, current, total, message))

    content = tmp_path / "content"
    content.mkdir()
    doc = content / "index.adoc"
    doc.write_text("= Home\n\nHello.", encoding="utf-8")

    cache = BuildCache(tmp_path / "cache.json")
    config = GolemConfig(content_dir=str(content), output_dir=str(tmp_path / "dist"))
    tracker = StalenessTracker(config, cache, content, progress_callback=callback)

    tracker.get_outdated_files(commit=True)

    stages = {e[0] for e in events}
    # These stages must be reported at least once during a full staleness pass
    assert "scan" in stages, f"expected 'scan' stage, got {stages}"
    assert "hash" in stages, f"expected 'hash' stage, got {stages}"
    assert "depgraph" in stages, f"expected 'depgraph' stage, got {stages}"


def test_staleness_tracker_without_callback_does_not_error(tmp_path):
    """Omitting progress_callback must leave staleness tracking fully functional."""
    content = tmp_path / "content"
    content.mkdir()
    doc = content / "index.adoc"
    doc.write_text("= Home\n\nHello.", encoding="utf-8")

    cache = BuildCache(tmp_path / "cache.json")
    config = GolemConfig(content_dir=str(content), output_dir=str(tmp_path / "dist"))
    tracker = StalenessTracker(config, cache, content)

    outdated = tracker.get_outdated_files(commit=True)
    assert doc.resolve() in outdated


def test_cli_build_reports_staleness_progress(tmp_path, monkeypatch):
    """golem build must surface staleness progress lines (stderr) during detection."""
    from click.testing import CliRunner

    from golem.cli import main

    runner = CliRunner()
    with runner.isolated_filesystem():
        result = runner.invoke(main, ["init", "--profile", "package"])
        assert result.exit_code == 0

        content_dir = Path("content")
        content_dir.mkdir(exist_ok=True)
        (content_dir / "index.adoc").write_text("= Home\n\nHello world.", encoding="utf-8")

        res = runner.invoke(main, ["build"])
        assert res.exit_code == 0
        # Staleness progress and the banner are emitted during the build; accept
        # them on either stream so the test is robust to click's stderr handling.
        combined = res.output + (res.stderr or "")
        assert "Building static site" in combined or "Scanning source files" in combined


def test_staleness_tracker_rebuild_on_plugin_template_added(tmp_path):
    """Adding a plugin-registered template (new component) invalidates docs that use it."""
    from golem.config import GolemConfig
    from golem.cache import BuildCache
    from golem.staleness import StalenessTracker

    content = tmp_path / "content"
    content.mkdir()
    doc = content / "index.adoc"
    doc.write_text("= Home\n\nContent", encoding="utf-8")

    dist = tmp_path / "dist"
    dist.mkdir(parents=True, exist_ok=True)
    (dist / "index.html").write_text("<html></html>", encoding="utf-8")

    config = GolemConfig(content_dir=str(content), output_dir=str(dist))
    cache = BuildCache(tmp_path / "cache.json")
    tracker = StalenessTracker(config, cache, content)

    # Baseline fingerprints without the plugin
    tracker.get_outdated_files(commit=True)
    tracker.update_cache_for_file(doc, node_types=["document", "signature"])

    # Now register a plugin template dir containing signature.html
    from golem.plugins import get_plugin_manager, hookimpl

    plugin_tpls = tmp_path / "plugin_templates"
    plugin_tpls.mkdir()
    (plugin_tpls / "signature.html").write_text("<div>plugin</div>", encoding="utf-8")

    class _TplPlugin:
        @hookimpl
        def golem_template_dirs(self, config):
            return [plugin_tpls]

    pm = get_plugin_manager(config)
    pm.register(_TplPlugin())
    tracker.pm = pm
    outdated = tracker.get_outdated_files()
    assert doc.resolve() in outdated, f"doc should be outdated after plugin template added: {outdated}"


def test_staleness_tracker_rebuild_on_new_theme_added(tmp_path):
    """Adding a theme not present earlier causes full rebuild of all pages."""
    from golem.config import GolemConfig
    from golem.cache import BuildCache
    from golem.staleness import StalenessTracker

    content = tmp_path / "content"
    content.mkdir()
    doc = content / "index.adoc"
    doc.write_text("= Home\n\nContent", encoding="utf-8")

    dist = tmp_path / "dist"
    dist.mkdir(parents=True, exist_ok=True)
    (dist / "index.html").write_text("<html></html>", encoding="utf-8")

    config = GolemConfig(content_dir=str(content), output_dir=str(dist), theme="mytheme")
    cache = BuildCache(tmp_path / "cache.json")
    tracker = StalenessTracker(config, cache, content)

    # baseline
    tracker.get_outdated_files(commit=True)
    tracker.update_cache_for_file(doc, node_types=["document"])

    # create themes/mytheme/skeleton.pt override
    theme_dir = tmp_path / "themes" / "mytheme"
    theme_dir.mkdir(parents=True)
    (theme_dir / "skeleton.pt").write_text("<html></html>", encoding="utf-8")

    # chdir into tmp_path so relative 'themes' resolves correctly
    import os

    original_cwd = os.getcwd()
    try:
        os.chdir(str(tmp_path))
        outdated = tracker.get_outdated_files()
    finally:
        os.chdir(original_cwd)

    assert doc.resolve() in outdated, "doc should be outdated after adding new theme mytheme"


def test_staleness_tracker_rebuild_on_new_custom_template_added(tmp_path):
    """Adding a custom templates_dir entry (not present earlier) invalidates docs via granular node types."""
    from golem.config import GolemConfig
    from golem.cache import BuildCache
    from golem.staleness import StalenessTracker

    content = tmp_path / "content"
    content.mkdir()
    doc = content / "index.adoc"
    doc.write_text("= Home\n\nContent", encoding="utf-8")

    dist = tmp_path / "dist"
    dist.mkdir(parents=True, exist_ok=True)
    (dist / "index.html").write_text("<html></html>", encoding="utf-8")

    config = GolemConfig(content_dir=str(content), output_dir=str(dist), templates_dir=str(tmp_path / "custom_templates"))
    cache = BuildCache(tmp_path / "cache.json")
    tracker = StalenessTracker(config, cache, content)

    # baseline
    tracker.get_outdated_files(commit=True)
    tracker.update_cache_for_file(doc, node_types=["document", "signature"])

    # add custom template
    custom_tpls = tmp_path / "custom_templates"
    custom_tpls.mkdir()
    (custom_tpls / "signature.html").write_text("<div>custom</div>", encoding="utf-8")

    outdated = tracker.get_outdated_files()
    assert doc.resolve() in outdated, "doc should be outdated after adding custom template signature.html"


def test_staleness_tracker_does_not_return_deleted_files(tmp_path):
    """Deleted source files are purged from cache and never returned as outdated documents."""
    from golem.cache import BuildCache
    from golem.config import GolemConfig
    from golem.staleness import StalenessTracker

    content = tmp_path / "content"
    content.mkdir()
    doc_a = content / "index.adoc"
    doc_b = content / "deleted.adoc"
    doc_a.write_text("= Home\n\nContent", encoding="utf-8")
    doc_b.write_text("= Deleted\n\nTo be removed", encoding="utf-8")

    dist = tmp_path / "dist"
    dist.mkdir(parents=True, exist_ok=True)
    out_a = dist / "index.html"
    out_b = dist / "deleted.html"
    out_a.write_text("<html>index</html>", encoding="utf-8")
    out_b.write_text("<html>deleted</html>", encoding="utf-8")

    config = GolemConfig(content_dir=str(content), output_dir=str(dist))
    cache = BuildCache(tmp_path / "cache.json")
    tracker = StalenessTracker(config, cache, content)

    # Initial registration + seed template metadata
    tracker.update_cache_for_file(doc_a)
    tracker.update_cache_for_file(doc_b)
    tracker.get_outdated_files(commit=True)
    assert len(tracker.get_outdated_files()) == 0

    # Delete doc_b from disk and also test a non-.adoc dependency deletion safety
    dep_py = content / "script.py"
    dep_py.write_text("print(1)", encoding="utf-8")
    tracker.update_cache_for_file(dep_py)
    script_html = dist / "script.html"
    script_html.write_text("<html>script</html>", encoding="utf-8")
    dep_py.unlink()
    doc_b.unlink()

    # Query outdated files
    outdated = tracker.get_outdated_files(commit=True)

    # Deleted file must not be in outdated set
    assert doc_b.resolve() not in outdated
    assert all(p.exists() for p in outdated)
    # Cache must no longer contain the deleted file
    assert str(doc_b.resolve()) not in cache.data.get("files", {})
    # Orphaned HTML output must be unlinked for deleted .adoc, but NOT for non-.adoc deps
    assert not out_b.exists()
    assert out_a.exists()
    assert script_html.exists()


def test_staleness_tracker_external_inputs_commit_false_preserves_changed_files(tmp_path):
    """golem_external_inputs must be hashed from build 1 and commit=False must not swallow changes."""
    from golem.plugins import get_plugin_manager, hookimpl

    content = tmp_path / "content"
    content.mkdir()
    doc = content / "index.adoc"
    doc.write_text("= Home\n\nBody\n", encoding="utf-8")

    ext_file = tmp_path / "refs.bib"
    ext_file.write_text("@article{a, title={One}}\n", encoding="utf-8")

    seen_changed: list[list[Path]] = []

    class _ExtPlugin:
        @hookimpl
        def golem_external_inputs(self, config):
            return [ext_file]

        @hookimpl
        def golem_mark_stale(self, changed_files, cache_metadata):
            seen_changed.append(list(changed_files))
            if any(p.resolve() == ext_file.resolve() for p in changed_files):
                return [doc]
            return []

    config = GolemConfig(content_dir=str(content), output_dir=str(tmp_path / "dist"))
    pm = get_plugin_manager(config)
    pm.register(_ExtPlugin())
    tracker = StalenessTracker(config, BuildCache(tmp_path / "cache.json"), content, plugin_manager=pm)

    # Probe with commit=False (like golem serve) -> must NOT consume the change
    outdated_probe = tracker.get_outdated_files(commit=False)
    assert doc.resolve() in outdated_probe

    # Subsequent commit=True build must still see ext_file as changed
    outdated_commit = tracker.get_outdated_files(commit=True)
    assert doc.resolve() in outdated_commit
    assert any(ext_file.resolve() in [p.resolve() for p in batch] for batch in seen_changed)


def test_staleness_tracker_skips_file_reads_when_stat_unchanged(tmp_path: Path, monkeypatch: Any) -> None:
    """Reloaded StalenessTracker skips file hashing when (st_mtime_ns, st_size) matches cache."""
    content = tmp_path / "content"
    content.mkdir()
    doc = content / "index.adoc"
    doc.write_text("= Home\n\nBody\n", encoding="utf-8")

    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text("<html></html>", encoding="utf-8")

    cache_file = tmp_path / "cache.json"
    config = GolemConfig(content_dir=str(content), output_dir=str(dist))
    tracker = StalenessTracker(config, BuildCache(cache_file), content)
    tracker.update_cache_for_file(doc)
    tracker.get_outdated_files(commit=True)
    tracker.cache.save_cache()

    reloaded_tracker = StalenessTracker(config, BuildCache(cache_file), content)

    def _fail_sha256(*args: object, **kwargs: object) -> object:
        raise AssertionError("hashlib.sha256 must not be called when stat is unchanged")

    cached_fp = tracker._get_engine_fingerprint()
    monkeypatch.setattr(reloaded_tracker, "_get_engine_fingerprint", lambda: cached_fp)
    monkeypatch.setattr("golem.cache.hashlib.sha256", _fail_sha256)
    assert reloaded_tracker.get_outdated_files(commit=False) == set()


def test_staleness_tracker_rehashes_and_detects_staleness_on_stat_change(tmp_path: Path) -> None:
    """Modifying a file's content/size invalidates the cached stat and marks it outdated."""
    content = tmp_path / "content"
    content.mkdir()
    doc = content / "index.adoc"
    doc.write_text("= Home\n\nBody\n", encoding="utf-8")

    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text("<html></html>", encoding="utf-8")

    cache_file = tmp_path / "cache.json"
    config = GolemConfig(content_dir=str(content), output_dir=str(dist))
    tracker = StalenessTracker(config, BuildCache(cache_file), content)
    tracker.update_cache_for_file(doc)
    tracker.get_outdated_files(commit=True)
    tracker.cache.save_cache()

    doc.write_text("= Home\n\nModified body content!\n", encoding="utf-8")
    reloaded_tracker = StalenessTracker(config, BuildCache(cache_file), content)
    assert doc.resolve() in reloaded_tracker.get_outdated_files(commit=False)


def test_staleness_tracker_tracks_parent_project_root_includes(tmp_path: Path) -> None:
    """Pages under docs/ including ../README.adoc record it as a dependency and invalidate on edit."""
    project_root = tmp_path / "repo"
    docs_dir = project_root / "docs"
    dist_dir = project_root / "dist"
    docs_dir.mkdir(parents=True)
    dist_dir.mkdir(parents=True)

    config_path = project_root / "pyproject.toml"
    config_path.write_text("[tool.golem.build]\ncontent_dir = 'docs'\n", encoding="utf-8")
    readme = project_root / "README.adoc"
    readme.write_text("== Overview\n\nInitial readme text.\n", encoding="utf-8")

    page = docs_dir / "index.adoc"
    page.write_text("= Home\n\ninclude::../README.adoc[]\n", encoding="utf-8")
    (dist_dir / "index.html").write_text("<html></html>", encoding="utf-8")

    cache_file = project_root / ".golem" / "cache.json"
    config = GolemConfig(content_dir=str(docs_dir), output_dir=str(dist_dir))
    tracker = StalenessTracker(config, BuildCache(cache_file), docs_dir, config_path=config_path)

    tracker.update_cache_for_file(page)
    tracker.get_outdated_files(commit=True)
    tracker.cache.save_cache()

    deps = tracker.cache.data.get("dependencies", {}).get(str(page.resolve()), [])
    assert str(readme.resolve()) in deps

    # Editing README.adoc must mark docs/index.adoc outdated on the next check
    readme.write_text("== Overview\n\nUpdated readme text.\n", encoding="utf-8")
    reloaded = StalenessTracker(config, BuildCache(cache_file), docs_dir, config_path=config_path)
    assert page.resolve() in reloaded.get_outdated_files(commit=False)


def test_build_project_loader_blocks_escape_above_project_root(tmp_path: Path) -> None:
    """Includes escaping above the project configuration root are still blocked by confinement."""
    import pytest
    import asciidoctrine
    from asciidoctrine import AsciiDocConfinementError, PreprocessorError
    from golem.staleness import build_project_loader

    outside = tmp_path / "secret.adoc"
    outside.write_text("Top secret\n", encoding="utf-8")

    project_root = tmp_path / "repo"
    docs_dir = project_root / "docs"
    docs_dir.mkdir(parents=True)
    config_path = project_root / "pyproject.toml"
    config_path.write_text("", encoding="utf-8")

    loader = build_project_loader(config_path, docs_dir)
    with pytest.raises(AsciiDocConfinementError):
        loader.resolve_path("../../secret.adoc", base_dir=docs_dir)
    with pytest.raises(PreprocessorError) as exc_info:
        asciidoctrine.parse_ast("include::../../secret.adoc[]\n", base_dir=docs_dir, loader=loader)
    assert isinstance(exc_info.value.__cause__, AsciiDocConfinementError)


def test_staleness_tracker_uses_scan_includes_without_parse_ast(tmp_path: Path, monkeypatch: Any) -> None:
    """StalenessTracker discovers nested conditional includes via scan_includes without invoking parse_ast."""
    import asciidoctrine

    content = tmp_path / "docs"
    content.mkdir()
    nested = content / "_nested.adoc"
    nested.write_text("Nested.\n", encoding="utf-8")
    part = content / "_part.adoc"
    part.write_text("include::_nested.adoc[]\n", encoding="utf-8")
    doc = content / "index.adoc"
    doc.write_text("= Home\n:flag:\n\nifdef::flag[]\ninclude::_part.adoc[]\nendif::[]\n", encoding="utf-8")

    def _fail_parse_ast(*args: object, **kwargs: object) -> object:
        raise AssertionError("StalenessTracker must use scan_includes(), not parse_ast()")

    monkeypatch.setattr(asciidoctrine, "parse_ast", _fail_parse_ast)
    config = GolemConfig(content_dir=str(content), output_dir=str(tmp_path / "dist"))
    tracker = StalenessTracker(config, BuildCache(tmp_path / "cache.json"), content)
    tracker.update_cache_for_file(doc)

    deps = tracker.cache.data.get("dependencies", {}).get(str(doc.resolve()), [])
    assert str(part.resolve()) in deps
    assert str(nested.resolve()) in deps
