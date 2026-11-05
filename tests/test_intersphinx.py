from __future__ import annotations

import zlib


from golem.plugins.apidoc.core.intersphinx import parse_objects_inv, parse_objects_inv_file


def _make_inv_bytes(entries: list[tuple[str, str, str, str, str]]) -> bytes:
    """Build a minimal Sphinx objects.inv v2 file from entry tuples.

    Each entry is (name, domain:type, priority, uri, display_name).
    """
    header = (
        b"# Sphinx inventory version 2\n# Project: test\n# Version: 1.0\n# The remainder of this file is zlib-compressed.\n"
    )
    lines = []
    for name, domain_type, priority, uri, display in entries:
        lines.append(f"{name} {domain_type} {priority} {uri} {display}")
    body = "\n".join(lines).encode("utf-8")
    return header + zlib.compress(body)


def test_parse_objects_inv_valid():
    """Parse a valid objects.inv v2 file."""
    data = _make_inv_bytes(
        [
            ("GolemConfig", "py:class", "1", "api/golem/config.html#golemconfig", "-"),
            ("load_config", "py:function", "1", "api/golem/config.html#golemconfig.load_config", "-"),
            ("BuildEngine", "py:class", "1", "api/golem/engine.html#buildengine", "Build Engine"),
        ]
    )
    result = parse_objects_inv(data)

    assert "GolemConfig" in result
    assert result["GolemConfig"]["domain"] == "py"
    assert result["GolemConfig"]["type"] == "class"
    assert result["GolemConfig"]["uri"] == "api/golem/config.html#golemconfig"

    assert "load_config" in result
    assert result["load_config"]["type"] == "function"

    assert "BuildEngine" in result
    assert result["BuildEngine"]["uri"] == "api/golem/engine.html#buildengine"
    assert result["BuildEngine"]["display"] == "Build Engine"


def test_parse_objects_inv_uri_name_substitution():
    """$name in URI is replaced with the actual symbol name."""
    data = _make_inv_bytes(
        [
            ("SomeClass", "py:class", "1", "docs.html#$name", "-"),
        ]
    )
    result = parse_objects_inv(data)
    assert result["SomeClass"]["uri"] == "docs.html#SomeClass"


def test_parse_objects_inv_display_dash():
    """display_name '-' falls back to the symbol name."""
    data = _make_inv_bytes(
        [
            ("SomeClass", "py:class", "1", "docs.html#someclass", "-"),
        ]
    )
    result = parse_objects_inv(data)
    assert result["SomeClass"]["display"] == "SomeClass"


def test_parse_objects_inv_invalid_header():
    """Non-inventory data returns empty dict."""
    assert parse_objects_inv(b"not an inventory file") == {}
    assert parse_objects_inv(b"# Sphinx inventory version 1\n# rest\n") == {}


def test_parse_objects_inv_empty():
    """Empty data returns empty dict."""
    assert parse_objects_inv(b"") == {}


def test_parse_objects_inv_zlib_error():
    """Data with valid header but bad compression returns empty dict."""
    data = b"# Sphinx inventory version 2\n# Project: test\n# Version: 1.0\n# The remainder of this file is zlib-compressed.\nnot valid zlib"
    assert parse_objects_inv(data) == {}


def test_parse_objects_inv_file(tmp_path):
    """Parse objects.inv from a file path."""

    data = _make_inv_bytes(
        [
            ("MyClass", "py:class", "1", "page.html#myclass", "-"),
        ]
    )
    inv_path = tmp_path / "objects.inv"
    inv_path.write_bytes(data)

    result = parse_objects_inv_file(str(inv_path))
    assert "MyClass" in result
    assert result["MyClass"]["uri"] == "page.html#myclass"


def test_parse_objects_inv_file_missing(tmp_path):
    """Missing file returns empty dict."""
    result = parse_objects_inv_file(str(tmp_path / "nonexistent.inv"))
    assert result == {}


def test_fetch_objects_inv_network_error(monkeypatch):
    """Network errors return empty dict without crashing."""
    from golem.plugins.apidoc.core.intersphinx import fetch_objects_inv

    def boom(url, timeout=30):
        raise OSError("connection refused")

    monkeypatch.setattr("urllib.request.urlopen", boom)
    result, error = fetch_objects_inv("https://example.com/objects.inv")
    assert result == {}
    assert error is not None


def test_build_link_map_includes_intersphinx():
    """Intersphinx inventory entries are merged into the link map for unresolvable symbols."""
    import sys
    import tempfile
    import os

    from golem.plugins.apidoc import AsciiDocApi

    # Create a minimal package with one class
    pkg_dir = tempfile.mkdtemp()
    try:
        pkg_init = os.path.join(pkg_dir, "__init__.py")
        pkg_content = '''"""Test package."""
class LocalClass:
    """A local class."""
    pass

def local_func():
    """A local function."""
    pass
'''
        with open(pkg_init, "w") as f:
            f.write(pkg_content)

        sys.path.insert(0, pkg_dir)
        try:
            api = AsciiDocApi(search_paths=[pkg_dir])
            # Manually set intersphinx inventory
            api.intersphinx_inventory = {
                "ExternalClass": {
                    "domain": "py",
                    "type": "class",
                    "priority": "1",
                    "uri": "https://docs.example.com/external.html#externalclass",
                    "display": "ExternalClass",
                },
                "LocalClass": {
                    "domain": "py",
                    "type": "class",
                    "priority": "1",
                    "uri": "https://docs.example.com/should-be-overridden.html#localclass",
                    "display": "External LocalClass",
                },
            }

            # Load the package
            pkg = api.load_package("__init__")

            # Build link map for the module (covers module-level members)
            link_map = api._build_link_map(pkg)

            # LocalClass should use the LOCAL target (not intersphinx override)
            assert "LocalClass" in link_map
            assert link_map["LocalClass"]["target"].startswith("#"), link_map["LocalClass"]["target"]

            # ExternalClass should come from intersphinx
            assert "ExternalClass" in link_map
            assert link_map["ExternalClass"]["target"] == "https://docs.example.com/external.html#externalclass"
            assert link_map["ExternalClass"]["kind"] == "Class"
        finally:
            sys.path.remove(pkg_dir)
    finally:
        import shutil

        shutil.rmtree(pkg_dir)
