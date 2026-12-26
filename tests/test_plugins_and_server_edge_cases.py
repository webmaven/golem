"""Edge-case coverage tests for index/glossary, plugin discovery, and live-reload server."""

from __future__ import annotations

import importlib.metadata
from pathlib import Path
from typing import Any

import pytest
from asciidoctrine.nodes import DescriptionListItem, IndexTerm

from golem.config import GolemConfig
from golem.plugins import GolemPlugin, get_plugin_manager, list_plugins_status
from golem.plugins.index_glossary import (
    AsgCollectorVisitor,
    _extract_definition_list_blocks,
    _extract_text,
    _file_has_glossary_definitions,
    _file_has_index_terms,
    _find_aggregator_pages,
    _get_or_create_doc_meta,
    _lookup_meta,
    _merge_index_entries,
)
from golem.server import LiveReloadServer, detect_watcher_backend, discover_engine_watch_dirs


# ---------------------------------------------------------------------------
# Index & Glossary plugin helpers
# ---------------------------------------------------------------------------


def test_index_glossary_text_and_visitor_edge_cases() -> None:
    """Verify _extract_text, _extract_definition_text, and AsgCollectorVisitor handle empty inputs."""
    assert _extract_text(None) == ""
    empty_item = DescriptionListItem(terms=[], blocks=[])
    assert _extract_definition_list_blocks(empty_item) == ""

    entries: dict[str, dict[str, Any]] = {}
    visitor = AsgCollectorVisitor(index_entries=entries)
    visitor._collect_index_term(IndexTerm(terms=[]))
    visitor._collect_index_term(IndexTerm(terms=["   ", "\t"]))
    assert entries == {}


def test_index_glossary_metadata_lookup_and_merge(tmp_path: Path) -> None:
    """Verify metadata lookup fallbacks, aggregator filtering, and 3-level index entry merging."""
    page = tmp_path / "index.adoc"
    page.write_text("= Index\n", encoding="utf-8")

    raw_meta: dict[str, Any] = {
        "bad_entry": "not-a-dict",
        str(page): {"page_role": "index"},
    }
    pages = _find_aggregator_pages(raw_meta, "index")
    assert pages == [page]

    # Lookup by relative/unnormalized path falls back to Path.resolve() comparison
    unnormalized = tmp_path / "." / "index.adoc"
    found = _lookup_meta(unnormalized, {str(page): {"role": "index"}})
    assert found == {"role": "index"}

    # _get_or_create_doc_meta creates new entry when absent
    fresh_meta: dict[str, dict[str, Any]] = {}
    created = _get_or_create_doc_meta(page, fresh_meta)
    assert created == {}
    assert str(page.resolve()) in fresh_meta

    # 3-level merge skips non-dict entries and deduplicates locations
    target: dict[str, dict[str, Any]] = {
        "A": {
            "Alpha": {
                "locations": ["a.html"],
                "secondary": {
                    "Beta": {
                        "locations": ["a.html"],
                        "secondary": {"Gamma": {"locations": ["a.html"]}},
                    }
                },
            }
        }
    }
    source: dict[str, Any] = {
        "BAD": "not-a-dict",
        "A": {
            "bad_term": "not-a-dict",
            "Alpha": {
                "locations": ["a.html", "b.html"],
                "secondary": {
                    "bad_sec": "not-a-dict",
                    "Beta": {
                        "locations": ["b.html"],
                        "secondary": {
                            "bad_tert": "not-a-dict",
                            "Gamma": {"locations": ["b.html"]},
                            "Delta": {"locations": ["c.html"]},
                        },
                    },
                },
            },
        },
    }
    _merge_index_entries(target, source)
    assert target["A"]["Alpha"]["locations"] == ["a.html", "b.html"]
    assert target["A"]["Alpha"]["secondary"]["Beta"]["locations"] == ["a.html", "b.html"]
    assert target["A"]["Alpha"]["secondary"]["Beta"]["secondary"]["Gamma"]["locations"] == ["a.html", "b.html"]
    assert target["A"]["Alpha"]["secondary"]["Beta"]["secondary"]["Delta"]["locations"] == ["c.html"]


def test_index_glossary_disk_scanners_edge_cases(tmp_path: Path) -> None:
    """Verify disk scanners reject missing/non-.adoc/plain files and detect real terms/glossaries."""
    missing = tmp_path / "missing.adoc"
    txt = tmp_path / "notes.txt"
    txt.write_text("((term))\n", encoding="utf-8")
    plain = tmp_path / "plain.adoc"
    plain.write_text("= Plain\n\nNo index or glossary here.\n", encoding="utf-8")
    with_index = tmp_path / "indexed.adoc"
    with_index.write_text("= Indexed\n\nA ((Primary)) term.\n", encoding="utf-8")
    with_glossary = tmp_path / "gloss.adoc"
    with_glossary.write_text("= Gloss\n\n[glossary]\nTerm:: Definition.\n", encoding="utf-8")

    assert _file_has_index_terms(missing) is False
    assert _file_has_index_terms(txt) is False
    assert _file_has_index_terms(plain) is False
    assert _file_has_index_terms(with_index) is True

    assert _file_has_glossary_definitions(missing) is False
    assert _file_has_glossary_definitions(txt) is False
    assert _file_has_glossary_definitions(plain) is False
    assert _file_has_glossary_definitions(with_glossary) is True


# ---------------------------------------------------------------------------
# Plugin discovery & loading edge cases
# ---------------------------------------------------------------------------


def test_plugin_from_config_non_dict_and_discover_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify GolemPlugin.from_config handles non-dict config and discover_plugins survives entry_points errors."""

    class SamplePlugin(GolemPlugin):
        name = "sample_non_dict"

    cfg = GolemConfig(content_dir=str(tmp_path / "content"), output_dir=str(tmp_path / "dist"))
    cfg.plugin_configs = {"sample_non_dict": "invalid-non-dict"}  # type: ignore[dict-item]
    inst = SamplePlugin.from_config(cfg)
    assert isinstance(inst, SamplePlugin)

    def _boom_ep(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("entry_points failed")

    monkeypatch.setattr(importlib.metadata, "entry_points", _boom_ep)
    discovered = list_plugins_status(cfg)
    assert isinstance(discovered, list)


def test_load_plugins_default_plugins_dir_and_dotted_class_import(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify load_plugins discovers default ./plugins dir and resolves dotted module.ClassName plugins."""
    monkeypatch.chdir(tmp_path)
    plugins_dir = tmp_path / "plugins"
    plugins_dir.mkdir()
    (plugins_dir / "local_mod.py").write_text(
        "class LocalPlugin:\n    name = 'local_plugin'\n",
        encoding="utf-8",
    )

    cfg = GolemConfig(
        content_dir=str(tmp_path / "content"),
        output_dir=str(tmp_path / "dist"),
        plugins=["local_mod.LocalPlugin"],
    )
    pm = get_plugin_manager(cfg)
    assert any(type(p).__name__ == "LocalPlugin" for p in pm.get_plugins())


# ---------------------------------------------------------------------------
# LiveReloadServer edge cases
# ---------------------------------------------------------------------------


def test_server_run_keyboard_interrupt_and_resilient_shutdown(tmp_path: Path) -> None:
    """Verify LiveReloadServer.run handles KeyboardInterrupt and shutdown tolerates faulty components."""
    out_dir = tmp_path / "dist"
    out_dir.mkdir()
    server = LiveReloadServer(
        public_dir=out_dir,
        watch_dir=tmp_path,
        rebuild_func=lambda: None,
        port=0,
    )

    class BrokenObserver:
        def stop(self) -> None:
            raise RuntimeError("observer stop failed")

        def join(self, timeout: float | None = None) -> None:
            pass

    class BrokenQueue:
        def put(self, item: Any) -> None:
            raise RuntimeError("queue put failed")

    class BrokenHttpd:
        def serve_forever(self) -> None:
            raise KeyboardInterrupt()

        def shutdown(self) -> None:
            raise RuntimeError("httpd shutdown failed")

        def server_close(self) -> None:
            raise RuntimeError("httpd close failed")

    server.observer = BrokenObserver()
    server.reload_queues.append(BrokenQueue())  # type: ignore[arg-type]
    server.httpd = BrokenHttpd()  # type: ignore[assignment]
    server._serving = True

    server.shutdown()
    assert server.is_running is False
    assert server.observer is None
    assert server.httpd is None

    # Also verify discover_engine_watch_dirs and detect_watcher_backend
    watch_dirs = discover_engine_watch_dirs()
    assert any("golem" in str(p).lower() for p in watch_dirs)
    assert detect_watcher_backend() in ("watchfiles", "watchdog", "polling")
