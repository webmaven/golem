"""Tests for engine fingerprinting in StalenessTracker and `--reload-engine` supervisor."""

from __future__ import annotations

import subprocess
from pathlib import Path
from unittest.mock import MagicMock, patch

from click.testing import CliRunner

from golem.cache import BuildCache
from golem.cli import main
from golem.config import GolemConfig
from golem.server import (
    ENGINE_RELOAD_ENV,
    _snapshot_engine_files,
    _terminate_process,
    discover_engine_watch_dirs,
    run_with_engine_reload,
)
from golem.staleness import StalenessTracker


def test_engine_fingerprint_detects_py_and_lark_changes(tmp_path: Path, monkeypatch) -> None:
    fake_pkg = tmp_path / "fake_asciidoctrine"
    fake_pkg.mkdir()
    init_py = fake_pkg / "__init__.py"
    init_py.write_text('__version__ = "0.2.0a8"\n', encoding="utf-8")
    lark_file = fake_pkg / "blocks.lark"
    lark_file.write_text("start: WORD\n", encoding="utf-8")
    pycache = fake_pkg / "__pycache__"
    pycache.mkdir()
    (pycache / "ignored.pyc").write_bytes(b"123")

    fake_mod = MagicMock()
    fake_mod.__version__ = "0.2.0a8"
    fake_mod.__file__ = str(init_py)
    monkeypatch.setattr("golem.staleness.asciidoctrine", fake_mod)

    tracker = StalenessTracker(GolemConfig(), BuildCache(tmp_path / "cache.json"), tmp_path)
    fp1 = tracker._get_engine_fingerprint()
    fp2 = tracker._get_engine_fingerprint()
    assert fp1 == fp2

    lark_file.write_text("start: WORD+\n", encoding="utf-8")
    fp3 = tracker._get_engine_fingerprint()
    assert fp3 != fp1


def test_staleness_invalidates_when_engine_fingerprint_changes(tmp_path: Path, monkeypatch) -> None:
    content_dir = tmp_path / "docs"
    content_dir.mkdir()
    cache = BuildCache(tmp_path / "cache.json")
    cache.data["meta"] = {"engine_fingerprint": "stale-digest"}

    tracker = StalenessTracker(GolemConfig(content_dir=str(content_dir)), cache, content_dir)
    monkeypatch.setattr(tracker, "_get_engine_fingerprint", lambda: "new-digest")

    global_changed, _, _ = tracker._detect_global_changes(commit=True)
    assert global_changed is True
    assert cache.data["meta"]["engine_fingerprint"] == "new-digest"


def test_staleness_does_not_invalidate_when_engine_fingerprint_absent(tmp_path: Path, monkeypatch) -> None:
    content_dir = tmp_path / "docs"
    content_dir.mkdir()
    cache = BuildCache(tmp_path / "cache.json")
    cache.data["meta"] = {}

    tracker = StalenessTracker(GolemConfig(content_dir=str(content_dir)), cache, content_dir)
    monkeypatch.setattr(tracker, "_get_engine_fingerprint", lambda: "new-digest")

    global_changed, _, _ = tracker._detect_global_changes(commit=False)
    assert global_changed is False
    assert "engine_fingerprint" not in cache.data["meta"]


def test_discover_and_snapshot_engine_files(tmp_path: Path) -> None:
    dirs = discover_engine_watch_dirs()
    assert len(dirs) >= 2
    assert any(d.name == "golem" for d in dirs)
    assert any(d.name == "asciidoctrine" for d in dirs)

    watch_dir = tmp_path / "pkg"
    watch_dir.mkdir()
    py_file = watch_dir / "mod.py"
    py_file.write_text("x = 1\n", encoding="utf-8")
    lark_file = watch_dir / "g.lark"
    lark_file.write_text("start: 'a'\n", encoding="utf-8")
    (watch_dir / "notes.txt").write_text("ignore\n", encoding="utf-8")
    pycache = watch_dir / "__pycache__"
    pycache.mkdir()
    (pycache / "mod.cpython-313.pyc").write_bytes(b"0")

    snap = _snapshot_engine_files([watch_dir, tmp_path / "missing"])
    assert str(py_file) in snap
    assert str(lark_file) in snap
    assert all("notes.txt" not in k and "__pycache__" not in k for k in snap)


def test_terminate_process_graceful_and_timeout_kill() -> None:
    proc_ok = MagicMock()
    proc_ok.poll.return_value = None
    _terminate_process(proc_ok, timeout=1.0)
    proc_ok.terminate.assert_called_once()
    proc_ok.kill.assert_not_called()

    proc_hung = MagicMock()
    proc_hung.poll.return_value = None
    proc_hung.wait.side_effect = [subprocess.TimeoutExpired(cmd="x", timeout=1.0), None]
    _terminate_process(proc_hung, timeout=1.0)
    proc_hung.terminate.assert_called_once()
    proc_hung.kill.assert_called_once()


def test_run_with_engine_reload_restarts_on_change_and_handles_sigint(tmp_path: Path) -> None:
    watch_dir = tmp_path / "engine"
    watch_dir.mkdir()
    engine_file = watch_dir / "parser.py"
    engine_file.write_text("v = 1\n", encoding="utf-8")

    proc1 = MagicMock()
    proc1.poll.return_value = None
    proc2 = MagicMock()
    proc2.poll.return_value = None

    sleep_calls = 0

    def fake_sleep(_interval: float) -> None:
        nonlocal sleep_calls
        sleep_calls += 1
        if sleep_calls == 1:
            engine_file.write_text("v = 22\n", encoding="utf-8")
        elif sleep_calls == 2:
            raise KeyboardInterrupt

    with (
        patch("golem.server.subprocess.Popen", side_effect=[proc1, proc2]) as popen_mock,
        patch("golem.server.time.sleep", side_effect=fake_sleep),
    ):
        run_with_engine_reload(["python", "-m", "golem.cli", "serve"], [watch_dir], env={})

    assert popen_mock.call_count == 2
    assert popen_mock.call_args_list[0].kwargs["env"][ENGINE_RELOAD_ENV] == "1"
    proc1.terminate.assert_called_once()
    proc2.terminate.assert_called_once()


def test_cli_serve_reload_engine_invokes_supervisor(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv(ENGINE_RELOAD_ENV, raising=False)
    called: list[tuple[list[str], list[Path]]] = []

    def fake_supervisor(cmd: list[str], watch_dirs: list[Path], **_kwargs) -> None:
        called.append((cmd, watch_dirs))

    monkeypatch.setattr("golem.server.run_with_engine_reload", fake_supervisor)
    runner = CliRunner()
    result = runner.invoke(
        main,
        ["serve", "--reload-engine", "--port", "8123", "--host", "0.0.0.0", "--strict", "-C", str(tmp_path)],
    )
    assert result.exit_code == 0
    assert len(called) == 1
    cmd, _ = called[0]
    assert "--port" in cmd and "8123" in cmd
    assert "--host" in cmd and "0.0.0.0" in cmd
    assert "--strict" in cmd
    assert "-C" in cmd and str(tmp_path) in cmd


def test_check_listing_views_warns_on_non_asciidoc_derived_views() -> None:
    from golem.views import check_listing_views

    asg = {
        "name": "document",
        "blocks": [
            {
                "name": "listing",
                "language": "python",
                "attributes": {"render": "source,preview"},
                "location": [{"line": 12, "col": 1}],
            },
            {
                "name": "listing",
                "language": "asciidoc",
                "attributes": {"render": "source,asg,html,preview"},
                "location": [{"line": 20, "col": 1}],
            },
            {
                "name": "listing",
                "language": "python",
                "attributes": {},
                "location": [{"line": 30, "col": 1}],
            },
        ],
    }
    diags = check_listing_views(asg, "docs/about/showcase.adoc")
    assert len(diags) == 1
    assert diags[0].severity == "warning"
    assert diags[0].line == 12
    assert "python" in diags[0].message
