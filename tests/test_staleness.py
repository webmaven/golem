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
    import asciidoctype

    plugin_tpls = tmp_path / "plugin_templates"
    plugin_tpls.mkdir()
    (plugin_tpls / "signature.html").write_text("<div class='sig'></div>", encoding="utf-8")

    asciidoctype.AsciiDoctypeRenderer.register_template_directory(plugin_tpls)
    try:
        content = tmp_path / "content"
        content.mkdir()
        config = GolemConfig(content_dir=str(content), output_dir=str(tmp_path / "dist"))
        cache = BuildCache(tmp_path / "cache.json")
        tracker = StalenessTracker(config, cache, content)

        search_paths = tracker._get_template_search_paths()
        assert plugin_tpls.resolve() in [p.resolve() for p in search_paths]

        tpl_files = tracker._get_template_files()
        assert any(t.name == "signature.html" for t in tpl_files)
    finally:
        if hasattr(asciidoctype.AsciiDoctypeRenderer, "clear_registered_template_directories"):
            asciidoctype.AsciiDoctypeRenderer.clear_registered_template_directories()
        elif hasattr(asciidoctype.AsciiDoctypeRenderer, "_PLUGIN_TEMPLATE_DIRS"):
            asciidoctype.AsciiDoctypeRenderer._PLUGIN_TEMPLATE_DIRS.clear()


def test_staleness_tracker_registered_plugin_template_precedence(tmp_path):
    import asciidoctype

    custom_tpls = tmp_path / "custom_templates"
    custom_tpls.mkdir()
    (custom_tpls / "signature.html").write_text("<div class='custom'></div>", encoding="utf-8")

    plugin_tpls = tmp_path / "plugin_templates"
    plugin_tpls.mkdir()
    (plugin_tpls / "signature.html").write_text("<div class='plugin'></div>", encoding="utf-8")

    asciidoctype.AsciiDoctypeRenderer.register_template_directory(plugin_tpls)
    try:
        content = tmp_path / "content"
        content.mkdir()
        config = GolemConfig(
            content_dir=str(content),
            output_dir=str(tmp_path / "dist"),
            templates_dir=str(custom_tpls),
        )
        cache = BuildCache(tmp_path / "cache.json")
        tracker = StalenessTracker(config, cache, content)

        search_paths = tracker._get_template_search_paths()
        resolved_paths = [p.resolve() for p in search_paths]
        # Upstream AsciiDoctypeRenderer puts registered plugin dirs FIRST
        assert resolved_paths.index(plugin_tpls.resolve()) < resolved_paths.index(custom_tpls.resolve())
    finally:
        if hasattr(asciidoctype.AsciiDoctypeRenderer, "clear_registered_template_directories"):
            asciidoctype.AsciiDoctypeRenderer.clear_registered_template_directories()
        elif hasattr(asciidoctype.AsciiDoctypeRenderer, "_PLUGIN_TEMPLATE_DIRS"):
            asciidoctype.AsciiDoctypeRenderer._PLUGIN_TEMPLATE_DIRS.clear()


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

    # Initial state: all docs outdated
    outdated = tracker.get_outdated_files()
    assert doc1.resolve() in outdated
    assert doc2.resolve() in outdated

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


def test_staleness_tracker_global_config_change_triggers_full_rebuild(tmp_path) -> None:
    """Verify global configuration changes invalidate all documents and template digests get committed."""

    content = tmp_path / "content"
    content.mkdir()
    doc = content / "index.adoc"
    doc.write_text("= Home\n\nContent\n", encoding="utf-8")
    config_path = tmp_path / "golem.toml"
    config_path.write_text("[site]\ntitle = \"Original\"\n", encoding="utf-8")

    cache = BuildCache(tmp_path / "cache.json")
    config = GolemConfig(content_dir=str(content), output_dir=str(tmp_path / "dist"))
    tracker = StalenessTracker(config, cache, content, config_path=config_path)

    tracker.update_cache_for_file(doc)

    # Initial uncached config hash invalidates everything and gets persisted.
    assert doc.resolve() in tracker.get_outdated_files(commit=True)
    assert tracker.cache.data.get("meta", {}).get("config_file")

    # No further changes: a subsequent run is clean.
    assert tracker.get_outdated_files(commit=True) == set()

    # Modifying the global config file invalidates all documents again.
    config_path.write_text("[site]\ntitle = \"Updated\"\n", encoding="utf-8")
    assert doc.resolve() in tracker.get_outdated_files(commit=True)
