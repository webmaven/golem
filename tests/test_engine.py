"""
= Build Engine Unit Tests for Golem

This module contains unit tests for verifying the Golem incremental build orchestration engine.
"""

from pathlib import Path
from typing import cast

import pytest
from asciidoctrine.nodes import Node
from golem.engine import BuildEngine
from golem.config import GolemConfig


def test_incremental_rebuild_logic(tmp_path):
    content_dir = tmp_path / "content"
    content_dir.mkdir()

    file_a = content_dir / "index.adoc"
    file_a.write_text("= Welcome\n\ninclude::sidebar.adoc[]\n")

    file_b = content_dir / "sidebar.adoc"
    file_b.write_text("Sidebar content\n")

    config = GolemConfig(content_dir=str(content_dir), output_dir=str(tmp_path / "dist"))
    engine = BuildEngine(config)

    # First compilation
    rebuild_set = engine.staleness_tracker.get_outdated_files()
    assert Path(file_a).resolve() in rebuild_set
    assert Path(file_b).resolve() in rebuild_set

    # Simulate a completed build: create the HTML outputs so the next
    # staleness check is clean (matches what `build_site` would write).
    dist = tmp_path / "dist"
    dist.mkdir(parents=True, exist_ok=True)
    (dist / "index.html").write_text("<html></html>", encoding="utf-8")
    (dist / "sidebar.html").write_text("<html></html>", encoding="utf-8")

    # Update cache mock state
    engine.staleness_tracker.update_cache_for_file(file_a)
    engine.staleness_tracker.update_cache_for_file(file_b)

    # Second check (unmodified)
    assert len(engine.staleness_tracker.get_outdated_files()) == 0

    # Edit file_b (the included sidebar)
    file_b.write_text("Modified Sidebar content\n")

    # Verify that file_a is flagged for recompilation because file_b is in its include-chain
    new_rebuild_set = engine.staleness_tracker.get_outdated_files()
    assert Path(file_a).resolve() in new_rebuild_set


def test_engine_build_site_unit(tmp_path):
    content_dir = tmp_path / "content"
    content_dir.mkdir()

    doc = content_dir / "test.adoc"
    doc.write_text("= Test Document\nSimple content.", encoding="utf-8")

    config = GolemConfig(content_dir=str(content_dir), output_dir=str(tmp_path / "dist"))
    engine = BuildEngine(config, cache_file=tmp_path / "cache.json")

    compiled = engine.build_site()
    assert len(compiled) == 1
    assert compiled[0] == tmp_path / "dist" / "test.html"


def test_cache_file_deletion_propagation(tmp_path):
    content_dir = tmp_path / "content"
    content_dir.mkdir()

    file_a = content_dir / "index.adoc"
    file_a.write_text("= Welcome\n\ninclude::sidebar.adoc[]\n", encoding="utf-8")

    file_b = content_dir / "sidebar.adoc"
    file_b.write_text("Sidebar content\n", encoding="utf-8")

    config = GolemConfig(content_dir=str(content_dir), output_dir=str(tmp_path / "dist"))
    engine = BuildEngine(config, cache_file=tmp_path / "cache.json")

    # Initial build and cache update
    engine.build_site()

    # Verify that the cache maps file_b as a dependency of file_a
    assert str(file_b.resolve()) in engine.cache.data["dependencies"].get(str(file_a.resolve()), [])

    # Second check (unmodified) should be empty
    assert len(engine.staleness_tracker.get_outdated_files()) == 0

    # Delete the included sidebar.adoc on disk
    file_b.unlink()

    # The engine must detect the deletion, propagate it to parent index.adoc, and clean up the cache
    outdated = engine.staleness_tracker.get_outdated_files()
    assert file_a.resolve() in outdated
    assert str(file_b.resolve()) not in engine.cache.data["files"]


def test_cache_global_config_edit_propagation(tmp_path):
    content_dir = tmp_path / "content"
    content_dir.mkdir()

    file_a = content_dir / "index.adoc"
    file_a.write_text("= Welcome\n\nContent here\n", encoding="utf-8")

    config_path = tmp_path / "golem.toml"
    config_path.write_text("[site]\ntitle = 'Old Title'\n", encoding="utf-8")

    config = GolemConfig(
        content_dir=str(content_dir),
        output_dir=str(tmp_path / "dist"),
        config_path=str(config_path.resolve()),
    )
    engine = BuildEngine(config, cache_file=tmp_path / "cache.json")

    # Initial build and cache update
    engine.build_site()

    # Second check (unmodified) should be empty
    assert len(engine.staleness_tracker.get_outdated_files()) == 0

    # Modify the config file
    config_path.write_text("[site]\ntitle = 'New Title'\n", encoding="utf-8")

    # The engine must detect the global config edit and invalidate index.adoc
    outdated = engine.staleness_tracker.get_outdated_files()
    assert file_a.resolve() in outdated


def test_cache_global_template_edit_propagation(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)

    content_dir = tmp_path / "content"
    content_dir.mkdir()

    file_a = content_dir / "index.adoc"
    file_a.write_text("= Welcome\n\nContent here\n", encoding="utf-8")

    theme_dir = tmp_path / "themes" / "default"
    theme_dir.mkdir(parents=True)
    skeleton_pt = theme_dir / "skeleton.pt"
    skeleton_pt.write_text("<html><body>${body_html}</body></html>", encoding="utf-8")

    config = GolemConfig(
        content_dir="content",
        output_dir="dist",
        theme="default",
    )
    engine = BuildEngine(config, cache_file=tmp_path / "cache.json")

    # Initial build and cache update
    engine.build_site()

    # Second check (unmodified) should be empty
    assert len(engine.staleness_tracker.get_outdated_files()) == 0

    # Modify the template skeleton
    skeleton_pt.write_text("<html><body>NEW ${body_html}</body></html>", encoding="utf-8")

    # The engine must detect the global template edit and invalidate index.adoc
    outdated = engine.staleness_tracker.get_outdated_files()
    assert file_a.resolve() in outdated


def test_cache_non_adoc_edit_propagation(tmp_path):
    content_dir = tmp_path / "content"
    content_dir.mkdir()

    file_a = content_dir / "index.adoc"
    file_a.write_text("= Welcome\n\ninclude::code.py[]\n", encoding="utf-8")

    file_b = content_dir / "code.py"
    file_b.write_text("print('hello')\n", encoding="utf-8")

    config = GolemConfig(content_dir=str(content_dir), output_dir=str(tmp_path / "dist"))
    engine = BuildEngine(config, cache_file=tmp_path / "cache.json")

    # Initial build and cache update
    engine.build_site()

    # Verify that the cache maps file_b as a dependency of file_a
    assert str(file_b.resolve()) in engine.cache.data["dependencies"].get(str(file_a.resolve()), [])

    # Second check (unmodified) should be empty
    assert len(engine.staleness_tracker.get_outdated_files()) == 0

    # Edit the non-adoc file_b on disk
    file_b.write_text("print('hello modified')\n", encoding="utf-8")

    # The engine must detect the edit of code.py and invalidate parent index.adoc
    outdated = engine.staleness_tracker.get_outdated_files()
    assert file_a.resolve() in outdated


def test_cache_file_addition(tmp_path):
    content_dir = tmp_path / "content"
    content_dir.mkdir()

    file_a = content_dir / "index.adoc"
    file_a.write_text("= Welcome\n\nContent here\n", encoding="utf-8")

    config = GolemConfig(content_dir=str(content_dir), output_dir=str(tmp_path / "dist"))
    engine = BuildEngine(config, cache_file=tmp_path / "cache.json")

    # Initial build
    engine.build_site()
    assert len(engine.staleness_tracker.get_outdated_files()) == 0

    # Add a brand new file
    file_b = content_dir / "about.adoc"
    file_b.write_text("= About\n\nAbout content\n", encoding="utf-8")

    # The engine must detect the addition of about.adoc and mark it as outdated
    outdated = engine.staleness_tracker.get_outdated_files()
    assert file_b.resolve() in outdated

    # Compile site again
    compiled = engine.build_site()
    assert len(compiled) == 1
    assert compiled[0] == tmp_path / "dist" / "about.html"

    # Subsequent check should be empty
    assert len(engine.staleness_tracker.get_outdated_files()) == 0


def test_get_outdated_files_with_commit_false_does_not_mutate_cache(tmp_path):
    from golem.config import GolemConfig
    from golem.engine import BuildEngine

    content = tmp_path / "content"
    content.mkdir()
    (content / "index.adoc").write_text("= Home\ninclude::sub.adoc[]\n", encoding="utf-8")
    (content / "sub.adoc").write_text("Subcontent\n", encoding="utf-8")

    config = GolemConfig(content_dir=str(content), output_dir=str(tmp_path / "dist"))
    engine = BuildEngine(config, cache_file=tmp_path / "cache.json")

    # Initial build to populate cache
    engine.build_site()
    assert (tmp_path / "cache.json").exists()

    # Delete sub.adoc to simulate file deletion
    (content / "sub.adoc").unlink()

    # Query outdated files with commit=False
    outdated = engine.staleness_tracker.get_outdated_files(commit=False)
    assert len(outdated) > 0
    assert (content / "index.adoc").resolve() in outdated

    # Verify cache on disk STILL contains sub.adoc because commit was False!
    import json

    with open(tmp_path / "cache.json", "r") as f:
        disk_cache = json.load(f)
    assert str((content / "sub.adoc").resolve()) in disk_cache["files"]

    # Query with commit=True should now mutate and purge sub.adoc
    outdated_commit = engine.staleness_tracker.get_outdated_files(commit=True)
    assert len(outdated_commit) > 0
    with open(tmp_path / "cache.json", "r") as f:
        disk_cache_after = json.load(f)
    assert str((content / "sub.adoc").resolve()) not in disk_cache_after["files"]


def test_engine_corrupt_cache_handling(tmp_path):
    from golem.config import GolemConfig
    from golem.engine import BuildEngine

    content = tmp_path / "content"
    content.mkdir()
    (content / "index.adoc").write_text("= Home\n", encoding="utf-8")

    config = GolemConfig(content_dir=str(content), output_dir=str(tmp_path / "dist"))

    # 1. Non-JSON malformed cache file
    cache_file = tmp_path / "corrupt_cache.json"
    cache_file.write_text("Not valid JSON at all!!!", encoding="utf-8")

    engine = BuildEngine(config, cache_file=cache_file)
    assert engine.cache.data == {"files": {}, "dependencies": {}, "metadata": {}}
    # The corrupted file should have been deleted/cleared
    assert not cache_file.exists() or cache_file.read_text().strip() == ""

    # 2. Re-building should work perfectly and write a valid JSON cache
    engine.build_site()
    assert cache_file.exists()
    assert "files" in cache_file.read_text()


def test_engine_watcher_cpu_optimization(tmp_path):
    from unittest.mock import patch
    from golem.config import GolemConfig
    from golem.engine import BuildEngine

    content = tmp_path / "content"
    content.mkdir()
    file_a = content / "index.adoc"
    file_a.write_text("= Home\n", encoding="utf-8")

    config = GolemConfig(content_dir=str(content), output_dir=str(tmp_path / "dist"))
    engine = BuildEngine(config, cache_file=tmp_path / "cache.json")

    # First call: populates the SHA-256 and caches it
    h1 = engine.cache.get_sha256(file_a)
    assert len(h1) == 64

    # Second call: should retrieve from cache without reading file again
    with patch("builtins.open") as mock_open:
        h2 = engine.cache.get_sha256(file_a)
        assert h2 == h1
        mock_open.assert_not_called()


def test_engine_cache_concurrency_lock(tmp_path):
    from golem.config import GolemConfig
    from golem.engine import BuildEngine
    import threading
    import time

    content = tmp_path / "content"
    content.mkdir()
    (content / "index.adoc").write_text("= Home\n", encoding="utf-8")

    config = GolemConfig(content_dir=str(content), output_dir=str(tmp_path / "dist"))
    engine = BuildEngine(config, cache_file=tmp_path / "cache.json")

    acquired = []

    def worker():
        with engine.cache._cache_lock():
            acquired.append("A")
            time.sleep(0.5)
            acquired.append("A_done")

    t = threading.Thread(target=worker)
    t.start()

    time.sleep(0.1)

    start_time = time.time()
    with engine.cache._cache_lock():
        acquired.append("B")
    duration = time.time() - start_time

    t.join()

    assert acquired == ["A", "A_done", "B"]
    assert duration >= 0.3


def test_engine_watcher_deleted_file_handling(tmp_path):
    from golem.config import GolemConfig
    from golem.engine import BuildEngine

    content = tmp_path / "content"
    content.mkdir()
    file_a = content / "deleted.adoc"

    config = GolemConfig(content_dir=str(content), output_dir=str(tmp_path / "dist"))
    engine = BuildEngine(config, cache_file=tmp_path / "cache.json")

    # Accessing SHA-256 for a nonexistent/deleted file should return "" without raising OSError
    h = engine.cache.get_sha256(file_a)
    assert h == ""


def test_engine_cache_lock_file_creation(tmp_path):
    from golem.config import GolemConfig
    from golem.engine import BuildEngine

    content = tmp_path / "content"
    content.mkdir()

    config = GolemConfig(content_dir=str(content), output_dir=str(tmp_path / "dist"))
    engine = BuildEngine(config, cache_file=tmp_path / "cache.json")

    # Assert that accessing lock_file creates cache.lock under the correct directory
    lock_path = tmp_path / "cache.lock"
    with engine.cache._cache_lock():
        assert lock_path.exists()


def test_engine_cache_lock_release_on_error(tmp_path):
    from golem.config import GolemConfig
    from golem.engine import BuildEngine

    content = tmp_path / "content"
    content.mkdir()

    config = GolemConfig(content_dir=str(content), output_dir=str(tmp_path / "dist"))
    engine = BuildEngine(config, cache_file=tmp_path / "cache.json")

    # Assert that if an exception is raised inside the lock block, lock is still released
    try:
        with engine.cache._cache_lock():
            raise ValueError("Intentional crash")
    except ValueError:
        pass

    # A second acquisition should succeed immediately (if lock was not released, it would block/crash)
    with engine.cache._cache_lock():
        pass


def test_navigation_auto_discovery_basic(tmp_path):
    content = tmp_path / "content"
    content.mkdir()
    (content / "index.adoc").write_text("= Golem Docs\n\nWelcome page", encoding="utf-8")
    (content / "01-getting-started.adoc").write_text("= Getting Started\n\nGetting started guide", encoding="utf-8")
    (content / "02-architecture.adoc").write_text("Architecture content", encoding="utf-8")
    (content / "03_advanced_features.adoc").write_text("Advanced features", encoding="utf-8")

    config = GolemConfig(content_dir=str(content), output_dir=str(tmp_path / "dist"))
    engine = BuildEngine(config, cache_file=tmp_path / "cache.json")

    nav = engine.nav_builder.discover_navigation()
    assert len(nav) == 4
    # Index pinned at top
    assert nav[0]["title"] == "Golem Docs"
    assert nav[0]["url"] == "./"

    # Numeric sorting prefixes stripped for display titles
    assert nav[1]["title"] == "Getting Started"
    assert nav[1]["url"] == "01-getting-started.html"

    assert nav[2]["title"] == "Architecture"
    assert nav[2]["url"] == "02-architecture.html"

    assert nav[3]["title"] == "Advanced Features"
    assert nav[3]["url"] == "03_advanced_features.html"


def test_navigation_auto_discovery_nested_hierarchy(tmp_path):
    content = tmp_path / "content"
    content.mkdir()
    (content / "README.adoc").write_text("= Overview\n\nReadme", encoding="utf-8")
    (content / "01-intro.adoc").write_text("= Introduction\n\nIntro", encoding="utf-8")

    guides_dir = content / "02-guides"
    guides_dir.mkdir()
    (guides_dir / "index.adoc").write_text("= Guides Overview\n\nGuides index", encoding="utf-8")
    (guides_dir / "01-config.adoc").write_text("Configuration", encoding="utf-8")
    (guides_dir / "02-deploy.adoc").write_text("Deployment", encoding="utf-8")

    config = GolemConfig(content_dir=str(content), output_dir=str(tmp_path / "dist"))
    engine = BuildEngine(config, cache_file=tmp_path / "cache.json")

    nav = engine.nav_builder.discover_navigation()
    assert len(nav) == 3
    # Root README pinned at top
    assert nav[0]["title"] == "Overview"
    assert nav[0]["url"] == "README.html"

    assert nav[1]["title"] == "Introduction"
    assert nav[1]["url"] == "01-intro.html"

    # Nested section
    assert nav[2]["title"] == "Guides Overview"
    assert nav[2]["url"] == "02-guides/"
    children = nav[2]["children"]
    assert len(children) == 2
    assert children[0]["title"] == "Config"
    assert children[0]["url"] == "02-guides/01-config.html"
    assert children[1]["title"] == "Deploy"
    assert children[1]["url"] == "02-guides/02-deploy.html"


def test_navigation_explicit_override_with_navigation_nav(tmp_path):
    content = tmp_path / "content"
    content.mkdir()
    (content / "01-intro.adoc").write_text("Intro", encoding="utf-8")
    (content / "02-architecture.adoc").write_text("Architecture", encoding="utf-8")
    (content / "index.adoc").write_text("= Welcome\n\nWelcome", encoding="utf-8")

    config = GolemConfig(
        content_dir=str(content),
        output_dir=str(tmp_path / "dist"),
        navigation_nav=["02-architecture.adoc", "01-intro.adoc"],
    )
    engine = BuildEngine(config, cache_file=tmp_path / "cache.json")

    nav = engine.nav_builder.discover_navigation()
    assert len(nav) == 2
    assert nav[0]["title"] == "Architecture"
    assert nav[0]["url"] == "02-architecture.html"
    assert nav[1]["title"] == "Intro"
    assert nav[1]["url"] == "01-intro.html"


def test_navigation_html_generation_and_relative_urls(tmp_path):
    content = tmp_path / "content"
    content.mkdir()
    (content / "index.adoc").write_text("= Welcome\n\nRoot welcome", encoding="utf-8")

    guides = content / "guides"
    guides.mkdir()
    (guides / "intro.adoc").write_text("= Guides Intro\n\nGuide intro", encoding="utf-8")

    config = GolemConfig(content_dir=str(content), output_dir=str(tmp_path / "dist"))
    engine = BuildEngine(config, cache_file=tmp_path / "cache.json")

    compiled = engine.build_site()
    assert len(compiled) == 2

    root_html = (tmp_path / "dist" / "index.html").read_text(encoding="utf-8")
    assert 'href="./"' in root_html
    assert 'href="guides/intro.html"' in root_html

    nested_html = (tmp_path / "dist" / "guides" / "intro.html").read_text(encoding="utf-8")
    assert 'href="../"' in nested_html
    assert 'href="../guides/intro.html"' in nested_html or 'href="intro.html"' in nested_html


def test_engine_error_interception_permissive_mode(tmp_path, monkeypatch):
    content = tmp_path / "content"
    content.mkdir()
    (content / "valid.adoc").write_text("= Valid\n\nValid text", encoding="utf-8")
    (content / "broken.adoc").write_text("= Broken\n\nBroken text", encoding="utf-8")

    config = GolemConfig(
        content_dir=str(content),
        output_dir=str(tmp_path / "dist"),
        strict=False,
    )
    engine = BuildEngine(config, cache_file=tmp_path / "cache.json")

    import asciidoctrine

    orig_parse = asciidoctrine.parse_ast

    def mock_parse(text, base_dir=None, **kwargs):
        if "Broken text" in text:
            raise ValueError("AsciiDoc syntax parse error simulated")
        return orig_parse(text, base_dir=base_dir, **kwargs)

    monkeypatch.setattr(asciidoctrine, "parse_ast", mock_parse)

    compiled = engine.build_site()
    # In permissive mode, valid page is built and broken page error is intercepted
    assert len(compiled) == 1
    assert compiled[0] == tmp_path / "dist" / "valid.html"
    assert len(engine.diagnostics) == 1
    assert "broken.adoc" in engine.diagnostics[0].file
    assert "AsciiDoc syntax parse error simulated" in engine.diagnostics[0].message
    assert engine.diagnostics[0].error_type == "ValueError"


def test_engine_error_interception_strict_mode(tmp_path, monkeypatch):
    import pytest

    content = tmp_path / "content"
    content.mkdir()
    (content / "broken.adoc").write_text("= Broken\n\nBroken text", encoding="utf-8")

    config = GolemConfig(
        content_dir=str(content),
        output_dir=str(tmp_path / "dist"),
        strict=True,
    )
    engine = BuildEngine(config, cache_file=tmp_path / "cache.json")

    import asciidoctrine

    def mock_parse(text, base_dir=None, **kwargs):
        raise ValueError("Fatal syntax error in strict mode")

    monkeypatch.setattr(asciidoctrine, "parse_ast", mock_parse)

    with pytest.raises(ValueError, match="Fatal syntax error in strict mode"):
        engine.build_site()

    assert len(engine.diagnostics) >= 1
    assert "broken.adoc" in engine.diagnostics[0].file


def test_engine_passes_template_search_paths_to_render_body(tmp_path, monkeypatch):
    content = tmp_path / "content"
    content.mkdir()
    (content / "index.adoc").write_text("= Test\n\nContent", encoding="utf-8")

    custom_tpl = tmp_path / "my_templates"
    custom_tpl.mkdir()

    config = GolemConfig(
        content_dir=str(content),
        output_dir=str(tmp_path / "dist"),
        templates_dir=str(custom_tpl),
        theme="custom_theme",
    )
    engine = BuildEngine(config, cache_file=tmp_path / "cache.json")

    captured_search_paths = []
    import golem.engine

    orig_render_body = golem.engine.render_body

    captured_validate_templates: list[bool] = []
    captured_preresolved: list[bool] = []

    def mock_render_body(
        asg,
        search_paths=None,
        plugin_search_paths=None,
        *,
        validate_templates=True,
        preresolved=False,
    ):
        captured_search_paths.append(search_paths)
        captured_validate_templates.append(validate_templates)
        captured_preresolved.append(preresolved)
        return orig_render_body(
            asg,
            search_paths=search_paths,
            plugin_search_paths=plugin_search_paths,
            validate_templates=validate_templates,
            preresolved=preresolved,
        )

    monkeypatch.setattr(golem.engine, "render_body", mock_render_body)

    engine.build_site()

    assert len(captured_search_paths) == 1
    assert captured_validate_templates == [False]
    assert captured_preresolved == [True]
    assert captured_search_paths[0] is not None
    # Check that custom_tpl is in the search paths
    search_path_strs = [str(p) for p in captured_search_paths[0]]
    assert str(custom_tpl.resolve()) in search_path_strs or str(custom_tpl) in search_path_strs


def test_partials_exclusion_and_dependency_propagation(tmp_path):
    content_dir = tmp_path / "content"
    content_dir.mkdir()

    file_main = content_dir / "index.adoc"
    file_main.write_text(
        "= Home\ninclude::_sidebar.adoc[]\ninclude::_snippets/note.adoc[]\n",
        encoding="utf-8",
    )

    file_partial = content_dir / "_sidebar.adoc"
    file_partial.write_text("Sidebar partial content\n", encoding="utf-8")

    snippets_dir = content_dir / "_snippets"
    snippets_dir.mkdir()
    file_snippet = snippets_dir / "note.adoc"
    file_snippet.write_text("Snippet partial content\n", encoding="utf-8")

    file_regular = content_dir / "regular.adoc"
    file_regular.write_text("= Regular\nRegular page\n", encoding="utf-8")

    config = GolemConfig(content_dir=str(content_dir), output_dir=str(tmp_path / "dist"))
    engine = BuildEngine(config, cache_file=tmp_path / "cache.json")

    # Initial site build
    compiled = engine.build_site()

    # Partials must NOT generate standalone .html output files
    assert tmp_path / "dist" / "index.html" in compiled
    assert tmp_path / "dist" / "regular.html" in compiled
    assert (tmp_path / "dist" / "index.html").exists()
    assert (tmp_path / "dist" / "regular.html").exists()
    assert not (tmp_path / "dist" / "_sidebar.html").exists()
    assert not (tmp_path / "dist" / "_snippets" / "note.html").exists()

    # Partials MUST be tracked in cache dependencies and files
    assert str(file_partial.resolve()) in engine.cache.data["dependencies"].get(str(file_main.resolve()), [])
    assert str(file_snippet.resolve()) in engine.cache.data["dependencies"].get(str(file_main.resolve()), [])
    assert str(file_partial.resolve()) in engine.cache.data["files"]
    assert str(file_snippet.resolve()) in engine.cache.data["files"]

    # Initial check (unmodified) should have no outdated files
    assert len(engine.staleness_tracker.get_outdated_files()) == 0

    # Modify the partial file _sidebar.adoc
    file_partial.write_text("Modified sidebar partial content\n", encoding="utf-8")

    # Modifying partial must flag parent index.adoc as outdated, but not partial itself as output
    outdated = engine.staleness_tracker.get_outdated_files()
    assert file_main.resolve() in outdated
    assert file_partial.resolve() not in outdated

    # Rebuild site
    recompiled = engine.build_site()
    assert tmp_path / "dist" / "index.html" in recompiled
    assert not (tmp_path / "dist" / "_sidebar.html").exists()
    assert len(engine.staleness_tracker.get_outdated_files()) == 0


def test_partials_excluded_from_navigation(tmp_path):
    content_dir = tmp_path / "content"
    content_dir.mkdir()

    (content_dir / "index.adoc").write_text("= Home\n", encoding="utf-8")
    (content_dir / "01-guide.adoc").write_text("= Guide\n", encoding="utf-8")
    (content_dir / "_sidebar.adoc").write_text("= Sidebar\n", encoding="utf-8")

    snippets_dir = content_dir / "_snippets"
    snippets_dir.mkdir()
    (snippets_dir / "note.adoc").write_text("= Note\n", encoding="utf-8")

    guides_dir = content_dir / "guides"
    guides_dir.mkdir()
    (guides_dir / "index.adoc").write_text("= Guides\n", encoding="utf-8")
    (guides_dir / "_internal.adoc").write_text("= Internal\n", encoding="utf-8")
    (guides_dir / "tutorial.adoc").write_text("= Tutorial\n", encoding="utf-8")

    config = GolemConfig(content_dir=str(content_dir), output_dir=str(tmp_path / "dist"))
    engine = BuildEngine(config, cache_file=tmp_path / "cache.json")

    nav = engine.nav_builder.discover_navigation()

    # Collect all titles and paths in nav recursively
    def collect_nav(items):
        res = []
        for item in items:
            res.append((item.get("title"), item.get("path")))
            res.extend(collect_nav(item.get("children", [])))
        return res

    all_nav = collect_nav(nav)
    titles = [t[0] for t in all_nav]
    paths = [t[1] for t in all_nav]

    assert "Home" in titles
    assert "Guide" in titles
    assert "Guides" in titles
    assert "Tutorial" in titles

    # Underscore partials and partial dirs must NOT appear
    assert "Sidebar" not in titles
    assert "Note" not in titles
    assert "Internal" not in titles

    for p in paths:
        if p:
            parts = Path(p).parts
            assert not any(part.startswith("_") for part in parts)


def test_sync_static_assets_user_and_theme(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)

    content_dir = tmp_path / "content"
    content_dir.mkdir()
    (content_dir / "index.adoc").write_text("= Home\n", encoding="utf-8")

    # Create user static dir
    user_static = tmp_path / "static"
    (user_static / "css").mkdir(parents=True)
    (user_static / "css" / "style.css").write_text("body { color: red; }", encoding="utf-8")
    (user_static / "app.js").write_text("console.log('app');", encoding="utf-8")

    # Create theme static dir
    theme_static = tmp_path / "themes" / "custom" / "static"
    (theme_static / "css").mkdir(parents=True)
    (theme_static / "css" / "style.css").write_text("body { color: blue; }", encoding="utf-8")
    (theme_static / "theme.css").write_text("/* theme */", encoding="utf-8")

    output_dir = tmp_path / "dist"

    config = GolemConfig(
        content_dir="content",
        output_dir="dist",
        static_dir=str(user_static),
        theme="custom",
    )
    engine = BuildEngine(config, cache_file=tmp_path / "cache.json")

    # Test sync_static_assets directly
    from golem.assets import sync_static_assets

    sync_static_assets(config, content_dir, output_dir)

    dist_static = output_dir / "static"
    assert (dist_static / "theme.css").exists()
    assert (dist_static / "theme.css").read_text(encoding="utf-8") == "/* theme */"
    assert (dist_static / "app.js").exists()
    assert (dist_static / "app.js").read_text(encoding="utf-8") == "console.log('app');"
    # User static asset overrides theme static asset
    assert (dist_static / "css" / "style.css").read_text(encoding="utf-8") == "body { color: red; }"

    # Test that build_site() automatically triggers sync_static_assets()
    import shutil

    shutil.rmtree(output_dir)
    assert not output_dir.exists()

    engine.build_site()
    assert (dist_static / "css" / "style.css").exists()
    assert (dist_static / "theme.css").exists()


def test_metadata_caching_and_recovery(tmp_path):
    from unittest.mock import patch

    content_dir = tmp_path / "content"
    content_dir.mkdir()

    doc1 = content_dir / "doc1.adoc"
    doc1.write_text("= Custom Title\n:nav_title: Short Nav\n:toc:\n\nContent\n", encoding="utf-8")

    doc2 = content_dir / "doc2.adoc"
    doc2.write_text("= Other Doc\n:!toc:\n\nOther content\n", encoding="utf-8")

    cache_file = tmp_path / "cache.json"

    config = GolemConfig(content_dir=str(content_dir), output_dir=str(tmp_path / "dist"))
    engine = BuildEngine(config, cache_file=cache_file)

    # Calling discover_navigation populates cache.data["metadata"]
    nav = engine.nav_builder.discover_navigation()
    assert len(nav) == 2

    assert "metadata" in engine.cache.data
    meta1 = engine.cache.data["metadata"].get(str(doc1.resolve()))
    assert meta1 is not None
    assert meta1["title"] == "Custom Title"
    assert meta1["nav_title"] == "Short Nav"
    assert meta1["has_toc"] is True

    meta2 = engine.cache.data["metadata"].get(str(doc2.resolve()))
    assert meta2 is not None
    assert meta2["title"] == "Other Doc"
    assert meta2["has_toc"] is False

    engine.cache.save_cache()

    # Re-instantiate engine with existing cache file
    engine2 = BuildEngine(config, cache_file=cache_file)
    assert "metadata" in engine2.cache.data
    assert str(doc1.resolve()) in engine2.cache.data["metadata"]

    # When files are unmodified, discover_navigation uses cached metadata without re-reading from disk
    orig_open = open
    open_calls = []

    def tracking_open(file, *args, **kwargs):
        open_calls.append(str(file))
        return orig_open(file, *args, **kwargs)

    with patch("builtins.open", side_effect=tracking_open):
        nav2 = engine2.nav_builder.discover_navigation()
        assert len(nav2) == 2
        # Neither doc1.adoc nor doc2.adoc should have been opened for reading
        assert not any(str(doc1.resolve()) in call or "doc1.adoc" in call for call in open_calls)
        assert not any(str(doc2.resolve()) in call or "doc2.adoc" in call for call in open_calls)

    # When a file is modified, discover_navigation refreshes the cached metadata
    doc1.write_text("= Updated Title\n:nav_title: Updated Nav\n", encoding="utf-8")
    nav3 = engine2.nav_builder.discover_navigation()
    assert len(nav3) == 2
    updated_meta1 = engine2.cache.data["metadata"].get(str(doc1.resolve()))
    assert updated_meta1["title"] == "Updated Title"
    assert updated_meta1["nav_title"] == "Updated Nav"


def test_navigation_empty_and_non_adoc_directory_pruning(tmp_path):
    """Verify that empty dirs or dirs without valid .adoc files are omitted from navigation."""
    content_dir = tmp_path / "content"
    content_dir.mkdir()

    # Valid root doc
    (content_dir / "index.adoc").write_text("= Home\n\nHome content", encoding="utf-8")

    # Valid section with adoc
    valid_sec = content_dir / "01-guide"
    valid_sec.mkdir()
    (valid_sec / "index.adoc").write_text("= Guide\n\nGuide content", encoding="utf-8")
    (valid_sec / "page.adoc").write_text("= Page\n\nPage content", encoding="utf-8")

    # Empty directory
    empty_dir = content_dir / "dist"
    empty_dir.mkdir()

    # Another empty directory
    scratch_dir = content_dir / "scratch_dist"
    scratch_dir.mkdir()

    # Directory with only non-adoc files (e.g. assets, markdown, images, text)
    assets_dir = content_dir / "assets"
    assets_dir.mkdir()
    (assets_dir / "logo.svg").write_text("<svg></svg>", encoding="utf-8")
    (assets_dir / "style.css").write_text("body {}", encoding="utf-8")

    # Directory with only markdown plans
    plans_dir = content_dir / "plans"
    plans_dir.mkdir()
    (plans_dir / "roadmap.md").write_text("# Roadmap", encoding="utf-8")

    # Directory containing only partial adoc files
    partials_dir = content_dir / "partials_only"
    partials_dir.mkdir()
    (partials_dir / "_snippet.adoc").write_text("Snippet", encoding="utf-8")
    (partials_dir / "_sidebar.adoc").write_text("Sidebar", encoding="utf-8")

    # Nested directory where branch has no adoc files
    nested_empty = content_dir / "nested" / "empty_sub"
    nested_empty.mkdir(parents=True)
    (nested_empty / "notes.txt").write_text("notes", encoding="utf-8")

    # Nested directory where one branch has adoc files and another does not
    mixed_dir = content_dir / "mixed"
    mixed_dir.mkdir()
    mixed_valid = mixed_dir / "sub_valid"
    mixed_valid.mkdir()
    (mixed_valid / "doc.adoc").write_text("= Mixed Doc", encoding="utf-8")
    mixed_empty = mixed_dir / "sub_empty"
    mixed_empty.mkdir()
    (mixed_empty / "data.json").write_text("{}", encoding="utf-8")

    config = GolemConfig(content_dir=str(content_dir), output_dir=str(tmp_path / "dist"))
    engine = BuildEngine(config, cache_file=tmp_path / "cache.json")

    nav = engine.nav_builder.discover_navigation()

    def get_all_paths_and_titles(items):
        res = []
        for item in items:
            res.append((item.get("title"), item.get("path")))
            res.extend(get_all_paths_and_titles(item.get("children", [])))
        return res

    all_items = get_all_paths_and_titles(nav)
    titles = [t[0] for t in all_items]
    paths = [t[1] for t in all_items]

    # Valid sections and files must be present
    assert "Home" in titles
    assert "Guide" in titles
    assert "Page" in titles
    assert "Mixed Doc" in titles

    # Empty dirs and non-adoc dirs MUST be completely excluded
    assert "Dist" not in titles
    assert "dist" not in paths
    assert "Scratch Dist" not in titles
    assert "scratch_dist" not in paths
    assert "Assets" not in titles
    assert "assets" not in paths
    assert "Plans" not in titles
    assert "plans" not in paths
    assert "Partials Only" not in titles
    assert "partials_only" not in paths
    assert "Nested" not in titles
    assert "nested" not in paths
    assert "sub_empty" not in paths
    assert "Sub Empty" not in titles


def test_dir_has_adoc_content_helper(tmp_path):
    from golem.metadata import dir_has_adoc_content

    # Nonexistent path
    assert dir_has_adoc_content(tmp_path / "does_not_exist") is False

    # Empty dir
    empty = tmp_path / "empty"
    empty.mkdir()
    assert dir_has_adoc_content(empty) is False

    # Dir with non-adoc files only
    non_adoc = tmp_path / "non_adoc"
    non_adoc.mkdir()
    (non_adoc / "readme.txt").write_text("hi")
    (non_adoc / "image.png").write_bytes(b"123")
    assert dir_has_adoc_content(non_adoc) is False

    # Dir with partial adoc files only
    partial_dir = tmp_path / "partial"
    partial_dir.mkdir()
    (partial_dir / "_partial.adoc").write_text("partial")
    assert dir_has_adoc_content(partial_dir) is False

    # Dir with adoc file inside hidden/partial subdir
    hidden_sub = tmp_path / "hidden_sub"
    (hidden_sub / "_sub").mkdir(parents=True)
    (hidden_sub / "_sub" / "valid.adoc").write_text("valid")
    assert dir_has_adoc_content(hidden_sub) is False

    # Dir with valid adoc file directly inside
    valid_dir = tmp_path / "valid"
    valid_dir.mkdir()
    (valid_dir / "index.adoc").write_text("= Index")
    assert dir_has_adoc_content(valid_dir) is True

    # Dir with valid adoc file nested inside
    nested_valid = tmp_path / "nested_valid"
    (nested_valid / "sub1" / "sub2").mkdir(parents=True)
    (nested_valid / "sub1" / "sub2" / "doc.adoc").write_text("= Doc")
    assert dir_has_adoc_content(nested_valid) is True


def test_discover_navigation_respects_nav_order(tmp_path):
    from golem.config import GolemConfig
    from golem.engine import BuildEngine

    content = tmp_path / "content"
    content.mkdir()
    (content / "index.adoc").write_text("= Home\n:nav_order: 1\n", encoding="utf-8")

    sec_b = content / "beta"
    sec_b.mkdir()
    (sec_b / "index.adoc").write_text("= Beta Section\n:nav_order: 10\n", encoding="utf-8")

    sec_a = content / "alpha"
    sec_a.mkdir()
    (sec_a / "index.adoc").write_text("= Alpha Section\n:nav_order: 20\n", encoding="utf-8")

    config = GolemConfig(content_dir=str(content), output_dir=str(tmp_path / "dist"))
    engine = BuildEngine(config, cache_file=tmp_path / "cache.json")

    nav = engine.nav_builder.discover_navigation()
    # Home first, then Beta (nav_order: 10), then Alpha (nav_order: 20) despite alphabetical 'alpha' < 'beta'
    titles = [item["title"] for item in nav]
    assert titles == ["Home", "Beta Section", "Alpha Section"]


def test_generate_nav_html_active_states(tmp_path):
    from golem.config import GolemConfig
    from golem.engine import BuildEngine

    content = tmp_path / "content"
    content.mkdir()
    (content / "index.adoc").write_text("= Home\n", encoding="utf-8")
    (content / "guide.adoc").write_text("= Guide\n", encoding="utf-8")

    config = GolemConfig(content_dir=str(content), output_dir=str(tmp_path / "dist"))
    engine = BuildEngine(config, cache_file=tmp_path / "cache.json")

    html = engine.nav_builder.generate_nav_html(current_rel_path=Path("guide.adoc"))
    assert 'class="golem-nav-item active"' in html
    assert '<a href="guide.html" aria-current="page" class="active">Guide</a>' in html


def test_cache_records_node_types(tmp_path):
    content_dir = tmp_path / "content"
    content_dir.mkdir()
    doc = content_dir / "index.adoc"
    doc.write_text("= Title\n\n[NOTE]\n====\nImportant\n====\n\n[source,python]\n----\nx = 1\n----\n", encoding="utf-8")

    config = GolemConfig(content_dir=str(content_dir), output_dir=str(tmp_path / "dist"))
    engine = BuildEngine(config, cache_file=tmp_path / "cache.json")
    engine.build_site()

    p_abs = str(doc.resolve())
    metadata = engine.cache.data.get("metadata", {}).get(p_abs, {})
    assert "node_types" in metadata
    assert "admonition" in metadata["node_types"]
    assert "listing" in metadata["node_types"]


def test_theme_template_fine_grained_invalidation(tmp_path, monkeypatch):
    content_dir = tmp_path / "content"
    content_dir.mkdir()
    theme_dir = tmp_path / "themes" / "custom"
    theme_dir.mkdir(parents=True)

    # Page 1 has code listing
    doc1 = content_dir / "has_code.adoc"
    doc1.write_text("= Doc 1\n\n[source,python]\n----\nx = 1\n----\n", encoding="utf-8")

    # Page 2 has only prose
    doc2 = content_dir / "only_prose.adoc"
    doc2.write_text("= Doc 2\n\nJust simple text paragraphs.\n", encoding="utf-8")

    listing_tpl = theme_dir / "listing.html"
    listing_tpl.write_text('<pre tal:content="node.plain_text"></pre>', encoding="utf-8")

    config = GolemConfig(
        content_dir=str(content_dir),
        output_dir=str(tmp_path / "dist"),
        theme="custom",
    )
    # Ensure current working directory or search paths find the custom theme
    monkeypatch.chdir(tmp_path)

    engine = BuildEngine(config, cache_file=tmp_path / "cache.json")
    engine.build_site()

    # Initial state should be clean (0 outdated)
    assert len(engine.staleness_tracker.get_outdated_files(commit=False)) == 0

    # Modify listing.html
    listing_tpl.write_text("<div class='code'><pre tal:content=\"node.plain_text\"></pre></div>", encoding="utf-8")

    # Recheck outdated files
    engine_recheck = BuildEngine(config, cache_file=tmp_path / "cache.json")
    outdated = engine_recheck.staleness_tracker.get_outdated_files(commit=False)
    assert doc1.resolve() in outdated
    assert doc2.resolve() not in outdated


def test_extract_metadata_layout_classes(tmp_path):
    """Test extract_metadata_from_doc extracts body_class, page_class, and content_class."""
    from golem.metadata import extract_metadata_from_doc

    doc1 = tmp_path / "doc1.adoc"
    doc1.write_text(
        """= Page 1
:body_class: custom-body-layout
:content_class: wide-content

Page text.
""",
        encoding="utf-8",
    )

    doc2 = tmp_path / "doc2.adoc"
    doc2.write_text(
        """= Page 2
:page-class: doc-article
:content-class: prose-narrow

Page text.
""",
        encoding="utf-8",
    )

    meta1 = extract_metadata_from_doc(doc1)
    assert meta1["body_class"] == "custom-body-layout"
    assert meta1["page_class"] == "custom-body-layout"
    assert meta1["content_class"] == "wide-content"

    meta2 = extract_metadata_from_doc(doc2)
    assert meta2["body_class"] == "doc-article"
    assert meta2["page_class"] == "doc-article"
    assert meta2["content_class"] == "prose-narrow"


def test_build_engine_layout_classes_integration(tmp_path):
    """Test BuildEngine compiles layout classes from AsciiDoc attributes into HTML."""
    content_dir = tmp_path / "content"
    content_dir.mkdir()

    p1 = content_dir / "landing.adoc"
    p1.write_text(
        """= Landing Page
:body_class: landing-hero
:content_class: full-width-layout

Welcome to our project.
""",
        encoding="utf-8",
    )

    p2 = content_dir / "guide.adoc"
    p2.write_text(
        """= Guide
:page-class: guide-docs
:content-class: narrow-column

Guide content.
""",
        encoding="utf-8",
    )

    p3 = content_dir / "plain.adoc"
    p3.write_text(
        """= Plain Document

Just plain text.
""",
        encoding="utf-8",
    )

    output_dir = tmp_path / "dist"
    config = GolemConfig(content_dir=str(content_dir), output_dir=str(output_dir))
    engine = BuildEngine(config, cache_file=tmp_path / "cache.json")
    compiled = engine.build_site()

    assert len(compiled) == 3

    html1 = (output_dir / "landing.html").read_text(encoding="utf-8")
    assert '<body class="landing-hero">' in html1
    assert '<main id="golem-content" class="golem-content full-width-layout">' in html1

    html2 = (output_dir / "guide.html").read_text(encoding="utf-8")
    assert '<body class="guide-docs">' in html2
    assert '<main id="golem-content" class="golem-content narrow-column">' in html2

    html3 = (output_dir / "plain.html").read_text(encoding="utf-8")
    assert "<body>" in html3
    assert '<body class=""' not in html3
    assert '<body class="None"' not in html3
    assert '<main id="golem-content" class="golem-content">' in html3


def test_build_engine_syntax_highlighting_integration(tmp_path):
    """Test BuildEngine compiles source listings with Pygments syntax highlighting and embedded CSS."""
    content_dir = tmp_path / "content"
    content_dir.mkdir()

    doc = content_dir / "tutorial.adoc"
    doc.write_text(
        """= Python Tutorial

[source,python]
----
def calculate_area(radius: float) -> float:
    import math
    return math.pi * (radius ** 2)
----
""",
        encoding="utf-8",
    )

    output_dir = tmp_path / "dist"
    config = GolemConfig(content_dir=str(content_dir), output_dir=str(output_dir))
    engine = BuildEngine(config, cache_file=tmp_path / "cache.json")
    compiled = engine.build_site()

    assert len(compiled) == 1
    html = (output_dir / "tutorial.html").read_text(encoding="utf-8")

    # Verify Pygments CSS is injected in <head>
    assert ".highlight" in html
    assert "@media (prefers-color-scheme: dark)" in html

    # Verify code listing markup and highlighted token spans
    assert '<pre class="highlight python"><code class="language-python">' in html
    assert '<span class="kn">import</span>' in html
    assert '<span class="nn">math</span>' in html
    assert '<span class="k">def</span>' in html or '<span class="nf">calculate_area</span>' in html


def test_engine_clean(tmp_path):
    """Verify engine.cache.clean() purges cache file, lockfile, and resets in-memory cache."""
    content_dir = tmp_path / "content"
    content_dir.mkdir()
    (content_dir / "index.adoc").write_text("= Index\nContent here.", encoding="utf-8")

    output_dir = tmp_path / "dist"
    cache_file = tmp_path / ".golem_cache.json"
    lock_file = tmp_path / "cache.lock"

    config = GolemConfig(content_dir=str(content_dir), output_dir=str(output_dir))
    engine = BuildEngine(config, cache_file=cache_file)

    # Run build so files and cache are populated
    engine.build_site()
    assert output_dir.exists()
    assert (output_dir / "index.html").exists()
    assert cache_file.exists()
    assert len(engine.cache.data["files"]) > 0

    # Create dummy lockfile to verify its removal
    lock_file.write_text("lock", encoding="utf-8")
    assert lock_file.exists()

    # Call clean()
    engine.cache.clean()

    # Verify everything purged and reset
    assert not cache_file.exists()
    assert not lock_file.exists()
    assert engine.cache.data == {"files": {}, "dependencies": {}, "metadata": {}}
    assert engine.cache._sha_cache == {}

    # Calling clean() again on non-existent directories/files should execute without error
    engine.cache.clean()


def test_engine_get_template_files_skipping(tmp_path):
    """Verify _get_template_files() skips hidden files/dirs and static subdirectories."""
    templates_dir = tmp_path / "my_templates"
    templates_dir.mkdir()

    # Valid template files
    valid_base = templates_dir / "base.html"
    valid_base.write_text("<html>base</html>", encoding="utf-8")
    valid_sub = templates_dir / "partials" / "nav.pt"
    valid_sub.parent.mkdir(parents=True, exist_ok=True)
    valid_sub.write_text("<nav>nav</nav>", encoding="utf-8")

    # Hidden files and hidden directory files (must be skipped)
    hidden_file = templates_dir / ".hidden_layout.html"
    hidden_file.write_text("<!-- hidden -->", encoding="utf-8")
    hidden_dir = templates_dir / ".theme_cache"
    hidden_dir.mkdir()
    (hidden_dir / "cached.html").write_text("<!-- cached -->", encoding="utf-8")

    # Files inside static/ subdirectory (must be skipped)
    static_dir = templates_dir / "static"
    static_dir.mkdir()
    (static_dir / "preview.html").write_text("<!-- static preview -->", encoding="utf-8")
    (static_dir / "sub" / "style.pt").parent.mkdir(parents=True, exist_ok=True)
    (static_dir / "sub" / "style.pt").write_text("<!-- static pt -->", encoding="utf-8")

    # Non-template file extensions (must be skipped)
    (templates_dir / "readme.txt").write_text("Template readme", encoding="utf-8")

    config = GolemConfig(
        content_dir=str(tmp_path / "content"),
        output_dir=str(tmp_path / "dist"),
        templates_dir=str(templates_dir),
    )
    engine = BuildEngine(config)
    found_templates = engine.staleness_tracker._get_template_files()

    found_names = {t.name for t in found_templates}
    assert "base.html" in found_names
    assert "nav.pt" in found_names
    assert ".hidden_layout.html" not in found_names
    assert "cached.html" not in found_names
    assert "preview.html" not in found_names
    assert "style.pt" not in found_names
    assert "readme.txt" not in found_names


def test_build_site_caches_discover_navigation_single_call(tmp_path):
    """Verify discover_navigation is called exactly once during build_site with multiple pages."""
    from unittest.mock import patch

    content_dir = tmp_path / "content"
    content_dir.mkdir()
    (content_dir / "index.adoc").write_text("= Home\n\nWelcome home.", encoding="utf-8")
    (content_dir / "page1.adoc").write_text("= Page 1\n\nPage 1 body.", encoding="utf-8")
    (content_dir / "page2.adoc").write_text("= Page 2\n\nPage 2 body.", encoding="utf-8")
    (content_dir / "page3.adoc").write_text("= Page 3\n\nPage 3 body.", encoding="utf-8")

    config = GolemConfig(
        content_dir=str(content_dir),
        output_dir=str(tmp_path / "dist"),
    )
    engine = BuildEngine(config, cache_file=tmp_path / "cache.json")

    original_discover = engine.nav_builder.discover_navigation
    call_count = 0

    def spied_discover():
        nonlocal call_count
        call_count += 1
        return original_discover()

    with patch.object(engine.nav_builder, "discover_navigation", side_effect=spied_discover):
        engine.build_site()

    # With 4 pages, undiscovered navigation would call discover_navigation at least 3*4=12 times.
    # With build cycle caching, it must be called exactly once.
    assert call_count == 1


def test_nav_methods_accept_and_use_explicit_nav_tree(tmp_path):
    """Verify generate_nav_html, get_ordered_nav_pages, and get_page_pagination use supplied nav_tree."""
    from unittest.mock import patch

    content_dir = tmp_path / "content"
    content_dir.mkdir()
    config = GolemConfig(content_dir=str(content_dir), output_dir=str(tmp_path / "dist"))
    engine = BuildEngine(config, cache_file=tmp_path / "cache.json")

    custom_tree = [
        {"title": "Custom Home", "path": "index.adoc", "url": "index.html", "children": []},
        {"title": "Custom Page", "path": "page.adoc", "url": "page.html", "children": []},
    ]

    with patch.object(
        engine.nav_builder, "discover_navigation", side_effect=AssertionError("discover_navigation should not be called")
    ):
        # 1. generate_nav_html
        html = engine.nav_builder.generate_nav_html(current_rel_path=Path("page.adoc"), nav_tree=custom_tree)
        assert "Custom Home" in html
        assert "Custom Page" in html
        assert 'class="golem-nav-item active"' in html

        # 2. get_ordered_nav_pages
        ordered = engine.nav_builder.get_ordered_nav_pages(nav_tree=custom_tree)
        assert len(ordered) == 2
        assert ordered[0]["title"] == "Custom Home"
        assert ordered[1]["title"] == "Custom Page"

        # 3. get_page_pagination
        prev_p, next_p = engine.nav_builder.get_page_pagination(current_rel_path=Path("page.adoc"), nav_tree=custom_tree)
        assert prev_p is not None
        assert prev_p["title"] == "Custom Home"
        assert next_p is None


def test_navigation_builder_direct_unit_tests(tmp_path):
    """Directly verify NavigationBuilder methods with mock callbacks."""
    from golem.navigation import NavigationBuilder

    content_dir = tmp_path / "content"
    content_dir.mkdir()
    (content_dir / "index.adoc").write_text("= Home\n", encoding="utf-8")
    (content_dir / "guide.adoc").write_text("= Guide\n", encoding="utf-8")
    (content_dir / "_partial.adoc").write_text("= Partial\n", encoding="utf-8")

    config = GolemConfig(content_dir=str(content_dir), output_dir=str(tmp_path / "dist"))
    builder = NavigationBuilder(
        config=config,
        content_dir=content_dir,
        is_partial_fn=lambda p: p.name.startswith("_"),
        get_metadata_fn=lambda p: {
            "title": p.stem.capitalize(),
            "nav_title": p.stem.capitalize(),
            "nav_order": 1 if p.stem == "index" else 2,
        },
    )

    # discover_navigation
    nav_tree = builder.discover_navigation()
    assert len(nav_tree) == 2
    assert nav_tree[0]["title"] == "Index"
    assert nav_tree[1]["title"] == "Guide"

    # generate_nav_html
    html = builder.generate_nav_html(current_rel_path=Path("guide.adoc"))
    assert '<nav class="golem-nav">' in html
    assert 'class="golem-nav-item active"' in html

    # get_ordered_nav_pages
    pages = builder.get_ordered_nav_pages()
    assert len(pages) == 2
    assert pages[0]["title"] == "Index"
    assert pages[1]["title"] == "Guide"

    # get_page_pagination
    prev_p, next_p = builder.get_page_pagination(current_rel_path=Path("guide.adoc"))
    assert prev_p is not None
    assert prev_p["title"] == "Index"
    assert next_p is None

    # Empty path handling
    assert builder.get_page_pagination(None) == (None, None)
    assert builder.generate_nav_html(nav_tree=[]) == ""


def test_get_cached_nav_tree_resets_per_build(tmp_path):
    """Verify _get_cached_nav_tree populates cache and build_site resets it."""
    content_dir = tmp_path / "content"
    content_dir.mkdir()
    (content_dir / "index.adoc").write_text("= Home\n\nContent.", encoding="utf-8")

    config = GolemConfig(content_dir=str(content_dir), output_dir=str(tmp_path / "dist"))
    engine = BuildEngine(config, cache_file=tmp_path / "cache.json")

    tree1 = engine._get_cached_nav_tree()
    assert tree1 is not None
    assert engine._nav_tree_cache is tree1

    # Adding a new file without build_site won't change cached tree
    (content_dir / "about.adoc").write_text("= About\n\nAbout us.", encoding="utf-8")
    assert len(engine._get_cached_nav_tree()) == 1

    # build_site resets cache and refreshes
    engine.build_site()
    assert len(engine._get_cached_nav_tree()) == 2


def test_build_site_passes_cached_nav_tree_to_compiler(tmp_path):
    """Verify compile_page receives the exact cached nav_tree instance."""
    from unittest.mock import patch

    content_dir = tmp_path / "content"
    content_dir.mkdir()
    (content_dir / "index.adoc").write_text("= Home\n\nWelcome.", encoding="utf-8")

    config = GolemConfig(
        content_dir=str(content_dir),
        output_dir=str(tmp_path / "dist"),
    )
    engine = BuildEngine(config, cache_file=tmp_path / "cache.json")

    with patch.object(engine.compiler, "compile_page", wraps=engine.compiler.compile_page) as mock_compile:
        engine.build_site()
        assert mock_compile.called
        call_kwargs = mock_compile.call_args.kwargs
        assert "nav_tree" in call_kwargs
        assert call_kwargs["nav_tree"] is engine._nav_tree_cache


def test_sync_static_assets_copies_content_dir_media(tmp_path):
    """Verify that images and media inside content_dir are synchronized to output_dir."""
    content_dir = tmp_path / "docs"
    content_dir.mkdir()
    (content_dir / "index.adoc").write_text("= Home\n", encoding="utf-8")

    images_dir = content_dir / "images"
    images_dir.mkdir()
    (images_dir / "diagram.png").write_bytes(b"\x89PNG\r\n\x1a\nfake")
    (images_dir / "schema.svg").write_text("<svg></svg>", encoding="utf-8")

    sub_dir = content_dir / "nested" / "assets"
    sub_dir.mkdir(parents=True)
    (sub_dir / "sample.pdf").write_bytes(b"%PDF-1.4")

    output_dir = tmp_path / "dist"
    config = GolemConfig(
        content_dir=str(content_dir),
        output_dir=str(output_dir),
    )
    from golem.assets import sync_static_assets

    sync_static_assets(config, content_dir, output_dir)

    assert (output_dir / "images" / "diagram.png").exists()
    assert (output_dir / "images" / "diagram.png").read_bytes() == b"\x89PNG\r\n\x1a\nfake"
    assert (output_dir / "images" / "schema.svg").exists()
    assert (output_dir / "images" / "schema.svg").read_text(encoding="utf-8") == "<svg></svg>"
    assert (output_dir / "nested" / "assets" / "sample.pdf").exists()
    assert (output_dir / "nested" / "assets" / "sample.pdf").read_bytes() == b"%PDF-1.4"


def test_package_template_modification_invalidates_cache(tmp_path):
    """Verify modifying a built-in package template invalidates all pages."""
    content_dir = tmp_path / "docs"
    content_dir.mkdir()
    doc_path = content_dir / "index.adoc"
    doc_path.write_text("= Home\n\nPage text", encoding="utf-8")

    config = GolemConfig(
        content_dir=str(content_dir),
        output_dir=str(tmp_path / "dist"),
    )
    cache_file = tmp_path / "cache.json"
    engine = BuildEngine(config, cache_file=cache_file)
    engine.build_site()

    # When no files changed, outdated should be empty
    assert len(engine.staleness_tracker.get_outdated_files()) == 0

    # Simulate modifying a package template hash in cache
    engine.cache.data["meta"]["theme_templates"]["skeleton.pt"] = "old_stale_hash"
    outdated = engine.staleness_tracker.get_outdated_files(commit=False)
    assert doc_path.resolve() in outdated


def test_metadata_title_from_filename():
    from golem.metadata import title_from_filename

    assert title_from_filename("01-getting-started.adoc") == "Getting Started"
    assert title_from_filename("10_api_reference.adoc") == "Api Reference"
    assert title_from_filename("02.deep-dive.adoc") == "Deep Dive"
    assert title_from_filename("simple.adoc") == "Simple"
    assert title_from_filename("my-cool-feature") == "My Cool Feature"
    assert title_from_filename("99") == "99"


def test_metadata_clean_index_url():
    from golem.metadata import clean_index_url

    assert clean_index_url("index.html") == "./"
    assert clean_index_url("docs/guide/index.html") == "docs/guide/"
    assert clean_index_url("docs/guide/about.html") == "docs/guide/about.html"
    assert clean_index_url("index.adoc") == "index.adoc"


def test_metadata_extract_metadata_and_title(tmp_path):
    from golem.metadata import extract_metadata_from_doc, extract_title_from_doc

    # Normal doc with full header
    doc = tmp_path / "01-sample.adoc"
    doc.write_text(
        """= Sample Title
:nav_title: Navigation Title
:nav_order: 5
:toc:
:page_class: page-style
:body_class: body-style
:content_class: content-style

== First Section
Some content.
""",
        encoding="utf-8",
    )

    meta = extract_metadata_from_doc(doc)
    assert meta["title"] == "Sample Title"
    assert meta["nav_title"] == "Navigation Title"
    assert meta["nav_order"] == 5
    assert meta["has_toc"] is True
    assert meta["page_class"] == "page-style"
    assert meta["body_class"] == "body-style"
    assert meta["content_class"] == "content-style"
    assert extract_title_from_doc(doc) == "Sample Title"

    # Doc with disabled TOC and title fallback
    doc_no_header = tmp_path / "02-no-header.adoc"
    doc_no_header.write_text(
        """:!toc:
:nav-order: not-an-int

== Section One
Body text.
""",
        encoding="utf-8",
    )
    meta2 = extract_metadata_from_doc(doc_no_header)
    assert meta2["title"] == "No Header"
    assert meta2["nav_title"] == "No Header"
    assert meta2["nav_order"] is None
    assert meta2["has_toc"] is False
    assert extract_title_from_doc(doc_no_header) == "No Header"

    # Doc that does not exist
    nonexistent = tmp_path / "does_not_exist.adoc"
    meta_none = extract_metadata_from_doc(nonexistent)
    assert meta_none["title"] == "Does Not Exist"
    assert meta_none["has_toc"] is False


def test_metadata_extract_header_before_apidoc_macro(tmp_path):
    """Header attributes before a golem.apidoc:: macro must extract title and nav_title cleanly."""
    from golem.metadata import extract_metadata_from_doc, extract_title_from_doc

    doc = tmp_path / "index.adoc"
    doc.write_text(
        ":title: Plugins\n:nav_title: Plugins\n\ngolem.apidoc::golem.plugins[depth=all]\n",
        encoding="utf-8",
    )
    meta = extract_metadata_from_doc(doc)
    assert meta["title"] == "Plugins"
    assert meta["nav_title"] == "Plugins"
    assert extract_title_from_doc(doc) == "Plugins"


def test_incremental_build_invalidates_on_section_nav_title_change(tmp_path):
    """Updating a section index.adoc :nav_title: must rebuild sibling/child pages' nav & breadcrumbs."""
    content = tmp_path / "content"
    section = content / "pkg"
    section.mkdir(parents=True)
    (content / "index.adoc").write_text("= Home\n\nWelcome.\n", encoding="utf-8")
    sec_index = section / "index.adoc"
    sec_index.write_text(":title: Index\n:nav_title: Index\n\nSection overview.\n", encoding="utf-8")
    child = section / "child.adoc"
    child.write_text("= Child\n\nChild page.\n", encoding="utf-8")

    output = tmp_path / "dist"
    config = GolemConfig(content_dir=str(content), output_dir=str(output))
    engine = BuildEngine(config, cache_file=tmp_path / "cache.json")

    compiled1 = engine.build_site()
    assert len(compiled1) == 3
    child_html_1 = (output / "pkg" / "child.html").read_text(encoding="utf-8")
    assert ">Index<" in child_html_1

    # Update section index :nav_title: and run incremental build (no --clean)
    sec_index.write_text(":title: Pkg\n:nav_title: Pkg\n\nSection overview.\n", encoding="utf-8")
    compiled2 = engine.build_site()
    compiled2_resolved = {p.resolve() for p in compiled2}
    assert (output / "pkg" / "child.html").resolve() in compiled2_resolved
    assert (output / "index.html").resolve() in compiled2_resolved

    child_html_2 = (output / "pkg" / "child.html").read_text(encoding="utf-8")
    assert ">Pkg<" in child_html_2
    assert ">Index<" not in child_html_2
    pkg_index_html = (output / "pkg" / "index.html").read_text(encoding="utf-8")
    assert "adoc-fallback" not in pkg_index_html


def test_build_cache_direct_operations(tmp_path):
    """Verify BuildCache class direct initialization, saving, loading, hashing, and clean operations."""
    from golem.cache import BuildCache

    cache_file = tmp_path / ".golem" / "cache.json"
    cache = BuildCache(cache_file)

    assert cache.data == {"files": {}, "dependencies": {}, "metadata": {}}
    assert cache._sha_cache == {}

    # File hashing
    sample_file = tmp_path / "test.adoc"
    sample_file.write_text("= Test Document\n", encoding="utf-8")
    h1 = cache.get_sha256(sample_file)
    assert len(h1) == 64
    assert str(sample_file.resolve()) in cache._sha_cache

    # Save cache
    cache.data["files"][str(sample_file.resolve())] = h1
    cache.data["dependencies"][str(sample_file.resolve())] = []
    cache.data["metadata"][str(sample_file.resolve())] = {"title": "Test Document"}
    cache.save_cache()

    assert cache_file.exists()

    # Load into new cache instance
    cache2 = BuildCache(cache_file)
    assert cache2.data["files"][str(sample_file.resolve())] == h1
    assert str(sample_file.resolve()) in cache2._sha_cache

    # Clean cache
    cache2.clean()
    assert not cache_file.exists()
    assert cache2.data == {"files": {}, "dependencies": {}, "metadata": {}}
    assert cache2._sha_cache == {}


def test_sync_static_assets_all_layers(tmp_path, monkeypatch):
    """Verify sync_static_assets layered precedence and templates_dir static copying."""
    monkeypatch.chdir(tmp_path)
    from golem.assets import sync_static_assets

    # Layer 1: Workspace theme static
    theme_dir = tmp_path / "themes" / "modern" / "static"
    (theme_dir / "css").mkdir(parents=True)
    (theme_dir / "css" / "base.css").write_text("/* theme base */", encoding="utf-8")
    (theme_dir / "css" / "theme.css").write_text("/* theme custom */", encoding="utf-8")

    # Layer 2: Custom templates_dir static
    custom_tpl = tmp_path / "custom_tpl"
    tpl_static = custom_tpl / "static"
    (tpl_static / "css").mkdir(parents=True)
    (tpl_static / "css" / "theme.css").write_text("/* tpl custom overrides theme */", encoding="utf-8")
    (tpl_static / "tpl_asset.js").write_text("// tpl js", encoding="utf-8")

    # Layer 3: User static_dir
    user_static = tmp_path / "my_static"
    (user_static / "css").mkdir(parents=True)
    (user_static / "css" / "theme.css").write_text("/* user static overrides tpl */", encoding="utf-8")
    (user_static / "user.txt").write_text("user content", encoding="utf-8")

    # Content dir with media and non-adoc files
    content_dir = tmp_path / "content"
    content_dir.mkdir()
    (content_dir / "index.adoc").write_text("= Index", encoding="utf-8")
    (content_dir / ".hidden.png").write_bytes(b"hidden")
    (content_dir / "img" / "photo.jpg").parent.mkdir(parents=True)
    (content_dir / "img" / "photo.jpg").write_bytes(b"jpeg-data")

    output_dir = tmp_path / "dist"

    config = GolemConfig(
        content_dir=str(content_dir),
        output_dir=str(output_dir),
        theme="modern",
        templates_dir=str(custom_tpl),
        static_dir=str(user_static),
    )

    sync_static_assets(config, content_dir, output_dir)

    out_static = output_dir / "static"
    assert (out_static / "css" / "base.css").read_text(encoding="utf-8") == "/* theme base */"
    assert (out_static / "css" / "theme.css").read_text(encoding="utf-8") == "/* user static overrides tpl */"
    assert (out_static / "tpl_asset.js").read_text(encoding="utf-8") == "// tpl js"
    assert (out_static / "user.txt").read_text(encoding="utf-8") == "user content"

    # Content media assets preserved
    assert (output_dir / "img" / "photo.jpg").read_bytes() == b"jpeg-data"
    assert not (output_dir / ".hidden.png").exists()
    assert not (output_dir / "index.adoc").exists()


def test_build_engine_check_valid_and_broken_docs(tmp_path: Path):
    content_dir = tmp_path / "content"
    content_dir.mkdir()
    (content_dir / "valid.adoc").write_text("= Valid\n\nValid body text.", encoding="utf-8")
    (content_dir / "broken.adoc").write_text("= Broken\n\n[source\nUnclosed block", encoding="utf-8")

    config = GolemConfig(content_dir=str(content_dir), output_dir=str(tmp_path / "dist"))
    engine = BuildEngine(config)
    diagnostics = engine.check()

    assert len(diagnostics) == 1
    assert "broken.adoc" in diagnostics[0].file
    assert diagnostics[0].line == 3
    assert diagnostics[0].severity == "error"


def test_build_engine_build_site_captures_resolver_warnings(tmp_path: Path):
    content_dir = tmp_path / "content"
    content_dir.mkdir()
    (content_dir / "page.adoc").write_text(
        "= Page Title\n\nRefer to <<unknown_section_anchor,the docs>>.\n",
        encoding="utf-8",
    )

    config = GolemConfig(content_dir=str(content_dir), output_dir=str(tmp_path / "dist"))
    engine = BuildEngine(config)
    compiled = engine.build_site()

    assert len(compiled) == 1
    assert any(d.severity == "warning" and "unknown_section_anchor" in d.message for d in engine.diagnostics)


# ---------------------------------------------------------------------------
# Build Lifecycle Hooks (on_build_start, on_build_finish) and Decoupling Tests
# ---------------------------------------------------------------------------


def test_on_build_start_collect_all_errors(tmp_path: Path, caplog: "pytest.LogCaptureFixture") -> None:
    """Verify on_build_start runs all hooks and collects all GolemBuildAbortErrors before aborting."""
    import logging
    import pytest
    from golem.plugins import GolemBuildAbortError, hookimpl

    content_dir = tmp_path / "content"
    content_dir.mkdir()
    (content_dir / "index.adoc").write_text("= Home\n\nContent", encoding="utf-8")

    config = GolemConfig(content_dir=str(content_dir), output_dir=str(tmp_path / "dist"))
    engine = BuildEngine(config, cache_file=tmp_path / "cache.json")

    class PluginA:
        @hookimpl
        def on_build_start(self, config):
            raise GolemBuildAbortError("Check A failed: missing requirement A")

    class PluginB:
        @hookimpl
        def on_build_start(self, config):
            raise GolemBuildAbortError("Check B failed: missing requirement B")

    engine.pm.register(PluginA(), name="plugin_a")
    engine.pm.register(PluginB(), name="plugin_b")

    with caplog.at_level(logging.ERROR):
        with pytest.raises(GolemBuildAbortError) as excinfo:
            engine.build_site()

    err_msg = str(excinfo.value)
    assert "2 pre-flight check(s) failed" in err_msg
    assert "Check A failed: missing requirement A" in err_msg
    assert "Check B failed: missing requirement B" in err_msg

    # Verify both errors were logged
    assert any("Build pre-flight check failed: Check A failed" in r.message for r in caplog.records)
    assert any("Build pre-flight check failed: Check B failed" in r.message for r in caplog.records)

    # Verify build was halted before any compilation
    assert not (tmp_path / "dist").exists() or not list((tmp_path / "dist").glob("*.html"))


def test_on_build_start_single_abort(tmp_path: Path) -> None:
    """Verify a single on_build_start GolemBuildAbortError halts build before staleness/compilation."""
    import pytest
    from golem.plugins import GolemBuildAbortError, hookimpl

    content_dir = tmp_path / "content"
    content_dir.mkdir()
    (content_dir / "index.adoc").write_text("= Home\n\nContent", encoding="utf-8")

    config = GolemConfig(content_dir=str(content_dir), output_dir=str(tmp_path / "dist"))
    engine = BuildEngine(config, cache_file=tmp_path / "cache.json")

    class AbortingPlugin:
        @hookimpl
        def on_build_start(self, config):
            raise GolemBuildAbortError("Pre-flight requirement unmet")

    engine.pm.register(AbortingPlugin(), name="aborting_plugin")

    with pytest.raises(GolemBuildAbortError) as excinfo:
        engine.build_site()

    assert "1 pre-flight check(s) failed: Pre-flight requirement unmet" in str(excinfo.value)
    assert not (tmp_path / "dist" / "index.html").exists()


def test_on_build_start_unexpected_exception_strict_mode(tmp_path: Path) -> None:
    """Verify unexpected exceptions in on_build_start are re-raised when strict=True."""
    import pytest
    from golem.plugins import hookimpl

    content_dir = tmp_path / "content"
    content_dir.mkdir()
    (content_dir / "index.adoc").write_text("= Home\n\nContent", encoding="utf-8")

    config = GolemConfig(content_dir=str(content_dir), output_dir=str(tmp_path / "dist"), strict=True)
    engine = BuildEngine(config, cache_file=tmp_path / "cache.json")

    class CrashingPlugin:
        @hookimpl
        def on_build_start(self, config):
            raise RuntimeError("Unexpected failure in plugin")

    engine.pm.register(CrashingPlugin(), name="crashing_plugin")

    with pytest.raises(RuntimeError, match="Unexpected failure in plugin"):
        engine.build_site()


def test_on_build_start_unexpected_exception_lenient_mode(tmp_path: Path, caplog: "pytest.LogCaptureFixture") -> None:
    """Verify unexpected exceptions in on_build_start are logged as warnings and build proceeds when strict=False."""
    import logging
    from golem.plugins import hookimpl

    content_dir = tmp_path / "content"
    content_dir.mkdir()
    (content_dir / "index.adoc").write_text("= Home\n\nContent", encoding="utf-8")

    config = GolemConfig(content_dir=str(content_dir), output_dir=str(tmp_path / "dist"), strict=False)
    engine = BuildEngine(config, cache_file=tmp_path / "cache.json")

    class CrashingPlugin:
        @hookimpl
        def on_build_start(self, config):
            raise RuntimeError("Non-fatal failure in plugin")

    engine.pm.register(CrashingPlugin(), name="crashing_plugin")

    with caplog.at_level(logging.WARNING):
        engine.build_site()

    assert any(
        "raised an unexpected exception in on_build_start: Non-fatal failure in plugin" in r.message for r in caplog.records
    )
    assert (tmp_path / "dist" / "index.html").exists()


def test_invoke_build_start_hook_no_duplicate_execution_on_error() -> None:
    """Verify _call_hookimpl executes hook exactly once even if hook raises ValueError or TypeError."""
    import pytest
    from golem.engine import BuildEngine

    call_hookimpl = BuildEngine._call_hookimpl

    call_count = 0

    class MockImpl:
        argnames = ("config",)
        kwargnames = ()

        def function(self, config=None):
            nonlocal call_count
            call_count += 1
            raise ValueError("Invalid argument value within hook")

    config = GolemConfig()
    impl = MockImpl()

    with pytest.raises(ValueError, match="Invalid argument value within hook"):
        call_hookimpl(impl, config=config)

    assert call_count == 1


def test_on_build_finish_called_with_build_result(tmp_path: Path) -> None:
    """Verify on_build_finish hook is called with config and BuildResult containing compiled files."""
    from typing import Any
    from golem.plugins import BuildResult, hookimpl

    content_dir = tmp_path / "content"
    content_dir.mkdir()
    (content_dir / "page1.adoc").write_text("= Page 1\n\nBody 1", encoding="utf-8")
    (content_dir / "page2.adoc").write_text("= Page 2\n\nBody 2", encoding="utf-8")

    output_dir = tmp_path / "dist"
    config = GolemConfig(content_dir=str(content_dir), output_dir=str(output_dir))
    engine = BuildEngine(config, cache_file=tmp_path / "cache.json")

    captured: dict[str, Any] = {}

    class FinishPlugin:
        @hookimpl
        def on_build_finish(self, config, result):
            captured["config"] = config
            captured["result"] = result

    engine.pm.register(FinishPlugin(), name="finish_plugin")

    compiled = engine.build_site()

    assert "result" in captured, "on_build_finish was not called"
    assert captured["config"] is engine.config
    result: BuildResult = captured["result"]
    assert isinstance(result, BuildResult)
    assert result.output_dir == output_dir
    assert set(result.compiled_files) == set(compiled)
    assert len(result.compiled_files) == 2

    # Second build with no changes: on_build_finish receives empty compiled_files
    captured.clear()
    compiled_incremental = engine.build_site()
    assert compiled_incremental == []
    assert "result" in captured, "on_build_finish was not called on incremental build"
    result_incremental: BuildResult = captured["result"]
    assert result_incremental.compiled_files == []
    assert result_incremental.output_dir == output_dir


def test_engine_does_not_import_apidoc():
    """Verify golem.engine does not import golem.plugins.apidoc."""
    import inspect
    import golem.engine

    src = inspect.getsource(golem.engine)
    assert "from golem.plugins.apidoc" not in src
    assert "import golem.plugins.apidoc" not in src


def test_api_module_name_from_doc_path_uses_module_name(tmp_path: Path) -> None:
    """Regression: API-generated pages derive their page title from the module name in apidoc."""
    from golem.plugins.apidoc import _api_module_name_from_doc_path

    content_dir = tmp_path / "content"
    content_dir.mkdir()
    config = GolemConfig(content_dir=str(content_dir), output_dir=str(tmp_path / "dist"))

    assert _api_module_name_from_doc_path(content_dir / "api" / "golem" / "engine.adoc", config) == "engine"
    nested = content_dir / "api" / "golem" / "plugins" / "apidoc" / "core" / "api.adoc"
    assert _api_module_name_from_doc_path(nested, config) == "api"
    assert _api_module_name_from_doc_path(content_dir / "guides" / "custom-page.adoc", config) == ""


def test_extract_page_title_prefers_module_name_for_api_pages(tmp_path: Path) -> None:
    """Regression: apidoc on_asg_created assigns module name title before BuildEngine extracts it."""
    from asciidoctrine.nodes import Document
    from golem.plugins.apidoc import ApidocPlugin

    content_dir = tmp_path / "content"
    content_dir.mkdir()
    config = GolemConfig(content_dir=str(content_dir), output_dir=str(tmp_path / "dist"))
    engine = BuildEngine(config)
    plugin = ApidocPlugin.from_config(config)

    doc_path = content_dir / "api" / "golem" / "engine.adoc"
    asg = plugin.on_asg_created(Document(blocks=[]), doc_path=doc_path)
    title = engine._extract_page_title(asg, doc_path)
    assert title == "engine"


def test_list_plugins_and_themes_status_without_cli_runner(tmp_path: Path) -> None:
    """Plugin and theme discovery helpers are unit-testable without CliRunner."""
    from golem.plugins import list_plugins_status
    from golem.themes import list_themes_status

    plugins_dir = tmp_path / "plugins"
    plugins_dir.mkdir()
    (plugins_dir / "my_local.py").write_text("# local plugin\n", encoding="utf-8")

    themes_dir = tmp_path / "themes"
    (themes_dir / "midnight").mkdir(parents=True)

    cfg = GolemConfig(
        content_dir=str(tmp_path / "docs"),
        output_dir=str(tmp_path / "dist"),
        plugins=["my_local", "custom.mod"],
        plugins_dir=str(plugins_dir),
        theme="midnight",
    )

    plugin_records = list_plugins_status(cfg)
    by_name = {p["name"]: p for p in plugin_records}
    assert by_name["my_local"]["enabled"] is True
    assert by_name["my_local"]["source"] == "local"
    assert by_name["custom.mod"]["enabled"] is True
    assert by_name["custom.mod"]["source"] == "custom"

    theme_info = list_themes_status(cfg, themes_dir=themes_dir)
    assert theme_info["active"] == "midnight"
    assert any(t["name"] == "midnight" and t["active"] for t in theme_info["themes"])


def test_extract_page_title_falls_back_to_first_heading_for_handauthored_docs(tmp_path: Path) -> None:
    """Hand-authored pages fall back to the first section heading when no header/module title exists."""

    from asciidoctrine.nodes import Text, Title

    class _HeadingBlock:
        name = "section"
        title = Title(inlines=[Text("Hand Authored Heading")])

    class _Asg:
        header = None
        blocks = [_HeadingBlock()]

    content_dir = tmp_path / "content"
    content_dir.mkdir()
    config = GolemConfig(content_dir=str(content_dir), output_dir=str(tmp_path / "dist"))
    engine = BuildEngine(config)

    title = engine._extract_page_title(cast(Node, _Asg()), content_dir / "guides" / "custom-page.adoc")
    assert title == "Hand Authored Heading"


def test_asg_cache_miss_then_hit_reuses_resolved_asg(tmp_path, monkeypatch) -> None:
    """Resolved ASG cache must miss on first resolve and hit (skipping reparse/resolve) afterwards."""
    content_dir = tmp_path / "content"
    content_dir.mkdir()
    doc = content_dir / "index.adoc"
    content = "= Home\n\nHome content\n"
    doc.write_text(content, encoding="utf-8")

    config = GolemConfig(content_dir=str(content_dir), output_dir=str(tmp_path / "dist"))
    engine = BuildEngine(config, cache_file=tmp_path / "cache.json")

    asg1, included1 = engine._get_or_resolve_asg(doc, content)
    cache_key = str(doc.resolve())
    assert cache_key in engine._asg_cache
    assert len(engine._asg_cache[cache_key][0]) == 64
    assert asg1 is not None
    assert isinstance(included1, list)

    def _fail_parse(text, base_dir=None, **kwargs):
        raise AssertionError("parse_ast must not run on an ASG cache hit")

    def _fail_resolve(*args, **kwargs):
        raise AssertionError("SemanticResolver must not run on an ASG cache hit")

    import asciidoctrine

    monkeypatch.setattr(asciidoctrine, "parse_ast", _fail_parse)
    monkeypatch.setattr("golem.engine.SemanticResolver", _fail_resolve)

    asg2, included2 = engine._get_or_resolve_asg(doc, content)

    assert asg2 is asg1
    assert included2 == included1


def test_asg_cache_miss_on_changed_content_reparses(tmp_path, monkeypatch) -> None:
    """A changed source digest must miss the ASG cache and trigger a fresh parse/resolve."""
    content_dir = tmp_path / "content"
    content_dir.mkdir()
    doc = content_dir / "index.adoc"
    content_v1 = "= Home\n\nHome content\n"
    content_v2 = "= Home\n\nHome content, updated.\n"
    doc.write_text(content_v1, encoding="utf-8")

    import asciidoctrine

    orig_parse = asciidoctrine.parse_ast
    parse_calls: list[str] = []

    def _counting_parse(text, base_dir=None, **kwargs):
        parse_calls.append(text)
        return orig_parse(text, base_dir=base_dir, **kwargs)

    monkeypatch.setattr(asciidoctrine, "parse_ast", _counting_parse)

    config = GolemConfig(content_dir=str(content_dir), output_dir=str(tmp_path / "dist"))
    engine = BuildEngine(config, cache_file=tmp_path / "cache.json")

    asg1, _ = engine._get_or_resolve_asg(doc, content_v1)
    assert len(parse_calls) == 1

    asg2, _ = engine._get_or_resolve_asg(doc, content_v2)
    assert len(parse_calls) == 2
    assert asg2 is not asg1


def test_asg_cache_reused_for_template_only_rebuild(tmp_path, monkeypatch) -> None:
    """Template-only rebuilds must reuse the cached resolved ASG without reparsing unchanged sources."""
    monkeypatch.chdir(tmp_path)

    content_dir = tmp_path / "content"
    content_dir.mkdir()
    doc = content_dir / "index.adoc"
    doc.write_text("= Welcome\n\nContent here\n", encoding="utf-8")

    theme_dir = tmp_path / "themes" / "default"
    theme_dir.mkdir(parents=True)
    skeleton_pt = theme_dir / "skeleton.pt"
    skeleton_pt.write_text("<html><body>${body_html}</body></html>", encoding="utf-8")

    config = GolemConfig(content_dir="content", output_dir="dist", theme="default")
    engine = BuildEngine(config, cache_file=tmp_path / "cache.json")

    compiled = engine.build_site()
    assert len(compiled) == 1
    assert len(engine.staleness_tracker.get_outdated_files()) == 0

    skeleton_pt.write_text("<html><body>NEW ${body_html}</body></html>", encoding="utf-8")
    assert doc.resolve() in engine.staleness_tracker.get_outdated_files(commit=False)

    import asciidoctrine

    orig_parse = asciidoctrine.parse_ast
    parse_calls: list[str] = []

    def _counting_parse(text, base_dir=None, **kwargs):
        parse_calls.append(text)
        return orig_parse(text, base_dir=base_dir, **kwargs)

    monkeypatch.setattr(asciidoctrine, "parse_ast", _counting_parse)

    compiled = engine.build_site()
    assert len(compiled) == 1
    assert len([t for t in parse_calls if "Content here" in t]) == 0
    assert (tmp_path / "dist" / "index.html").read_text(encoding="utf-8").find("NEW") >= 0


def test_engine_build_site_after_file_deletion_no_diagnostics(tmp_path):
    """Deleting a document leaves engine.diagnostics clean with zero FileNotFoundError occurrences."""
    content_dir = tmp_path / "content"
    content_dir.mkdir()
    doc_a = content_dir / "index.adoc"
    doc_b = content_dir / "about.adoc"
    doc_a.write_text("= Index\nWelcome", encoding="utf-8")
    doc_b.write_text("= About\nInformation", encoding="utf-8")

    config = GolemConfig(content_dir=str(content_dir), output_dir=str(tmp_path / "dist"))
    engine = BuildEngine(config, cache_file=tmp_path / "cache.json")

    # First build
    compiled = engine.build_site()
    assert len(compiled) == 2
    assert len(engine.diagnostics) == 0
    assert (tmp_path / "dist" / "about.html").exists()

    # Delete about.adoc
    doc_b.unlink()

    # Rebuild
    engine.build_site()
    assert len(engine.diagnostics) == 0
    assert not (tmp_path / "dist" / "about.html").exists()
    assert (tmp_path / "dist" / "index.html").exists()
    assert "about.html" not in (tmp_path / "dist" / "index.html").read_text(encoding="utf-8")


def test_engine_check_ignores_missing_files(tmp_path):
    """Engine check does not throw or log diagnostic errors when files list contains deleted paths."""
    content_dir = tmp_path / "content"
    content_dir.mkdir()
    doc = content_dir / "index.adoc"
    doc.write_text("= Index\nContent", encoding="utf-8")
    missing_doc = content_dir / "missing.adoc"

    config = GolemConfig(content_dir=str(content_dir), output_dir=str(tmp_path / "dist"))
    engine = BuildEngine(config, cache_file=tmp_path / "cache.json")

    diagnostics = engine.check(files=[doc, missing_doc])
    assert len(diagnostics) == 0
    assert len(engine.diagnostics) == 0


def test_on_check_document_observes_resolved_section_ids_and_html_xrefs(tmp_path: Path) -> None:
    """Section IDs and .html xrefs are resolved in BuildEngine before on_check_document runs."""
    from asciidoctrine.nodes import Ref, Section
    from golem.plugins import hookimpl

    content_dir = tmp_path / "content"
    content_dir.mkdir()
    (content_dir / "index.adoc").write_text(
        "= Home\n\n== Intro Section\n\nSee xref:guide.adoc#details[Guide].\n",
        encoding="utf-8",
    )
    (content_dir / "guide.adoc").write_text("= Guide\n\n== Details\n\nInfo.\n", encoding="utf-8")

    observed: list[tuple[str, list[str | None], list[str]]] = []

    class InspectorPlugin:
        @hookimpl
        def on_check_document(self, asg, doc_path: Path, config: GolemConfig):
            sec_ids = [sec.id for sec in asg.find_all(Section)]
            xref_targets = [r.target for r in asg.find_all(Ref) if r.variant == "xref"]
            observed.append((doc_path.name, sec_ids, xref_targets))
            return []

    config = GolemConfig(content_dir=str(content_dir), output_dir=str(tmp_path / "dist"))
    engine = BuildEngine(config, cache_file=tmp_path / "cache.json")
    engine.pm.register(InspectorPlugin(), name="inspector")

    engine.check()
    index_check = [item for item in observed if item[0] == "index.adoc"]
    assert index_check == [("index.adoc", ["_intro_section"], ["guide.html#details"])]

    observed.clear()
    build_engine = BuildEngine(config, cache_file=tmp_path / "build_cache.json")
    build_engine.pm.register(InspectorPlugin(), name="inspector")
    build_engine.build_site()
    index_build = [item for item in observed if item[0] == "index.adoc"]
    assert index_build == [("index.adoc", ["_intro_section"], ["guide.html#details"])]


def test_build_site_and_check_audit_template_paths_once_per_run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """build_site(), partial builds, and check() audit template search paths exactly once per run."""
    import asciidoctype

    content_dir = tmp_path / "content"
    content_dir.mkdir()
    for i in range(3):
        (content_dir / f"page{i}.adoc").write_text(f"= Page {i}\n\nHello {i}.\n", encoding="utf-8")

    tpl_dir = tmp_path / "tpls"
    tpl_dir.mkdir()
    (tpl_dir / "paragraph.html").write_text("<p>${node.plain_text}</p>", encoding="utf-8")

    audit_calls: list[object] = []
    orig_audit = asciidoctype.audit_search_paths

    def _spy_audit(*args: object, **kwargs: object):
        audit_calls.append((args, kwargs))
        return orig_audit(*args, **kwargs)

    monkeypatch.setattr(asciidoctype, "audit_search_paths", _spy_audit)
    monkeypatch.setattr(asciidoctype.renderer, "audit_search_paths", _spy_audit)

    config = GolemConfig(
        content_dir=str(content_dir),
        output_dir=str(tmp_path / "dist"),
        templates_dir=str(tpl_dir),
    )
    engine = BuildEngine(config, cache_file=tmp_path / "cache.json")

    engine.build_site()
    assert len(audit_calls) == 1

    engine.build_site(partial_targets=[content_dir / "page0.adoc"])
    assert len(audit_calls) == 2

    engine.check()
    assert len(audit_calls) == 3
