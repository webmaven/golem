"""Tests for golem.cache BuildCache persistence, hashing, and cleanup behaviors."""

from pathlib import Path

import pytest

from golem.cache import BuildCache


def test_build_cache_loads_missing_cache_file(tmp_path: Path) -> None:
    """Verify a missing cache file initializes an empty cache schema."""
    cache = BuildCache(tmp_path / "cache.json")
    assert cache.data == {"files": {}, "dependencies": {}, "metadata": {}}


def test_build_cache_loads_valid_cache_records(tmp_path: Path) -> None:
    """Verify a valid persisted cache file is hydrated into memory."""
    cache_file = tmp_path / "cache.json"
    cache_file.write_text(
        '{"files": {"content/index.adoc": "abc123"}, "dependencies": {}, "metadata": {}}',
        encoding="utf-8",
    )
    cache = BuildCache(cache_file)
    assert cache.data["files"]["content/index.adoc"] == "abc123"


def test_build_cache_recovers_from_corrupt_cache(tmp_path: Path) -> None:
    """Verify a corrupt cache file is discarded and replaced with an empty schema."""
    cache_file = tmp_path / "cache.json"
    cache_file.write_text("not-valid-json{{{", encoding="utf-8")

    cache = BuildCache(cache_file)

    assert cache.data == {"files": {}, "dependencies": {}, "metadata": {}}
    assert not cache_file.exists()


def test_build_cache_recovers_from_corrupt_cache_unlink_failure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify corrupt cache recovery tolerates cache-file unlink failures."""

    def _failing_unlink(self: Path, missing_ok: bool = False) -> None:
        raise OSError("unlink locked")

    monkeypatch.setattr(Path, "unlink", _failing_unlink)
    cache_file = tmp_path / "cache.json"
    cache_file.write_text("not-valid-json{{{", encoding="utf-8")

    cache = BuildCache(cache_file)

    assert cache.data == {"files": {}, "dependencies": {}, "metadata": {}}


def test_build_cache_save_and_reload_round_trip(tmp_path: Path) -> None:
    """Verify cache persistence round-trips file hashes into a reloaded instance."""
    cache = BuildCache(tmp_path / "cache.json")
    cache.data["files"]["content/index.adoc"] = "abc123"
    cache.save_cache()

    assert (tmp_path / "cache.json").exists()

    reloaded = BuildCache(tmp_path / "cache.json")
    assert reloaded.data["files"]["content/index.adoc"] == "abc123"


def test_build_cache_save_failure_cleans_temporary_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify save failures propagate after cleaning up the temporary cache file."""

    def _failing_replace(*args: object, **kwargs: object) -> None:
        raise OSError("replace failed")

    monkeypatch.setattr("golem.cache.os.replace", _failing_replace)

    cache = BuildCache(tmp_path / "cache.json")
    cache.data["files"]["content/index.adoc"] = "abc123"

    with pytest.raises(OSError):
        cache.save_cache()


def test_build_cache_clean_resets_state(tmp_path: Path) -> None:
    """Verify clean purges cached records and resets in-memory state."""
    cache = BuildCache(tmp_path / "cache.json")
    cache.data["files"]["content/index.adoc"] = "abc123"
    cache.clean()

    assert cache.data == {"files": {}, "dependencies": {}, "metadata": {}}
    assert cache._sha_cache == {}


def test_build_cache_clean_swallows_unlink_errors(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify clean tolerates cache and lockfile unlink failures."""

    def _failing_unlink(self: Path, missing_ok: bool = False) -> None:
        raise OSError("unlink locked")

    monkeypatch.setattr(Path, "unlink", _failing_unlink)

    cache = BuildCache(tmp_path / "cache.json")
    cache.clean()

    assert cache.data == {"files": {}, "dependencies": {}, "metadata": {}}


def test_build_cache_get_sha256_missing_file_returns_empty(tmp_path: Path) -> None:
    """Verify SHA-256 lookup for absent files yields an empty digest."""
    cache = BuildCache(tmp_path / "cache.json")
    assert cache.get_sha256(tmp_path / "missing.adoc") == ""


def test_build_cache_get_sha256_unreadable_file_returns_empty(tmp_path: Path) -> None:
    """Verify SHA-256 lookup failures (for example directory paths) yield an empty digest."""
    cache = BuildCache(tmp_path / "cache.json")
    assert cache.get_sha256(tmp_path) == ""


def test_build_cache_get_sha256_internal_alias(tmp_path: Path) -> None:
    """Verify the internal SHA-256 alias delegates to the public lookup."""
    cache = BuildCache(tmp_path / "cache.json")
    target = tmp_path / "index.adoc"
    target.write_text("hello world", encoding="utf-8")

    assert cache._get_sha256(target) == cache.get_sha256(target)
    assert len(cache.get_sha256(target)) == 64


def test_build_cache_file_stats_skips_rehash_when_stat_unchanged(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify unchanged (st_mtime_ns, st_size) skips opening and hashing the file across reloads."""
    import os

    target = tmp_path / "index.adoc"
    target.write_text("hello world", encoding="utf-8")
    st = os.stat(target)

    cache_file = tmp_path / "cache.json"
    cache = BuildCache(cache_file)
    digest = cache.get_sha256(target)
    cache.data["files"][str(target.resolve())] = digest
    cache.save_cache()

    reloaded = BuildCache(cache_file)
    assert reloaded.data["file_stats"][str(target.resolve())] == [st.st_mtime_ns, st.st_size, digest]

    def _fail_sha256(*args: object, **kwargs: object) -> object:
        raise AssertionError("hashlib.sha256 must not be called when stat matches")

    monkeypatch.setattr("golem.cache.hashlib.sha256", _fail_sha256)
    assert reloaded.get_sha256(target) == digest


def test_build_cache_file_stats_rehashes_when_stat_changes(tmp_path: Path) -> None:
    """Verify modifying file content updates (st_mtime_ns, st_size) and recomputes SHA-256."""
    import os

    target = tmp_path / "index.adoc"
    target.write_text("hello world", encoding="utf-8")

    cache_file = tmp_path / "cache.json"
    cache = BuildCache(cache_file)
    old_digest = cache.get_sha256(target)
    cache.data["files"][str(target.resolve())] = old_digest
    cache.save_cache()

    target.write_text("hello world updated!", encoding="utf-8")
    new_st = os.stat(target)

    reloaded = BuildCache(cache_file)
    new_digest = reloaded.get_sha256(target)
    assert new_digest != old_digest
    assert reloaded.data["file_stats"][str(target.resolve())] == [new_st.st_mtime_ns, new_st.st_size, new_digest]


def test_build_cache_evict_files_clears_all_tables_and_sha_cache(tmp_path: Path) -> None:
    """evict_files removes all per-file cache entries and in-memory SHA memoization."""
    cache = BuildCache(tmp_path / "cache.json")
    target = tmp_path / "deleted.adoc"
    target.write_text("bye", encoding="utf-8")
    key = str(target.resolve())

    cache.get_sha256(target)
    cache.data["files"][key] = "hash"
    cache.data["dependencies"][key] = ["dep.adoc"]
    cache.data["metadata"][key] = {"title": "Deleted"}
    cache.data.setdefault("diagnostics", {})[key] = [{"code": "w"}]
    assert key in cache._sha_cache

    other_key = str((tmp_path / "keep.adoc").resolve())
    cache.data["files"][other_key] = "keep-hash"

    cache.evict_files([key, "nonexistent-key"])

    for table in ("files", "file_stats", "dependencies", "metadata", "diagnostics"):
        assert key not in cache.data.get(table, {})
    assert key not in cache._sha_cache
    assert cache.data["files"][other_key] == "keep-hash"
