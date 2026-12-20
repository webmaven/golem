from __future__ import annotations

import zlib

from golem.plugins.apidoc.core.intersphinx import parse_objects_inv, parse_objects_inv_file


def _make_inv_bytes(entries: list[tuple[str, str, str, str, str]]) -> bytes:
    """Build a minimal Sphinx objects.inv v2 file from entry tuples."""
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


def test_fetch_objects_inv_network_error(monkeypatch, tmp_path):
    """Network errors return empty dict without crashing."""
    from golem.plugins.apidoc.core.intersphinx import fetch_objects_inv

    def boom(url, timeout=30):
        raise OSError("connection refused")

    monkeypatch.setattr("urllib.request.urlopen", boom)
    result, error = fetch_objects_inv("https://example.com/objects.inv", cache_dir=tmp_path)
    assert result == {}
    assert error is not None


def test_build_link_map_intersphinx_short_name():
    """Interspix inventory entries are found by short name (e.g. 'Path' for 'pathlib.Path')."""
    import sys
    import tempfile
    import os

    from golem.plugins.apidoc import AsciiDocApi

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
            api.intersphinx_inventory = {
                "pathlib.Path": {
                    "domain": "py",
                    "type": "class",
                    "priority": "1",
                    "uri": "https://docs.python.org/3/library/pathlib.html#pathlib.Path",
                    "display": "Path",
                },
                "os.path.join": {
                    "domain": "py",
                    "type": "function",
                    "priority": "1",
                    "uri": "https://docs.python.org/3/library/os.path.html#os.path.join",
                    "display": "join",
                },
            }

            pkg = api.load_package("__init__")
            link_map = api._build_link_map(pkg)

            # Short name "Path" should resolve to pathlib.Path entry
            assert "Path" in link_map
            assert link_map["Path"]["target"] == "https://docs.python.org/3/library/pathlib.html#pathlib.Path"

            # Short name "join" should resolve to os.path.join entry
            assert "join" in link_map
            assert link_map["join"]["target"] == "https://docs.python.org/3/library/os.path.html#os.path.join"
            assert link_map["join"]["kind"] == "Function"

            # Fully-qualified names should also be present
            assert "pathlib.Path" in link_map
            assert "os.path.join" in link_map
        finally:
            sys.path.remove(pkg_dir)
    finally:
        import shutil

        shutil.rmtree(pkg_dir)


def test_collect_all_members():
    """collect_all_members should collect classes, functions, attributes, and methods."""
    import sys
    import tempfile
    import os

    from golem.plugins.apidoc import AsciiDocApi

    pkg_dir = tempfile.mkdtemp()
    try:
        pkg_init = os.path.join(pkg_dir, "__init__.py")
        pkg_content = '''"""Test package."""
class MyClass:
    """A test class."""

    def my_method(self):
        """A method."""

        pass

    my_attr: int = 0
    """An attribute."""

def module_func():
    """A module function."""

    pass

module_attr: str = "hello"
"""A module attribute."""
'''
        with open(pkg_init, "w") as f:
            f.write(pkg_content)

        sys.path.insert(0, pkg_dir)
        try:
            api = AsciiDocApi(search_paths=[pkg_dir])
            members = api.collect_all_members("__init__")

            # Classes
            class_names = [m["name"] for m in members["classes"]]
            assert "MyClass" in class_names

            # Functions (module-level)
            func_names = [m["name"] for m in members["functions"]]
            assert "module_func" in func_names

            # Attributes (module-level)
            attr_names = [m["name"] for m in members["attributes"]]
            assert "module_attr" in attr_names

            # Methods
            method_names = [m["name"] for m in members["methods"]]
            assert "my_method" in method_names

            # Check qualname format
            my_class = next(m for m in members["classes"] if m["name"] == "MyClass")
            assert my_class["qualname"] == "__init__.MyClass"

            # Check module field
            assert my_class["module"] == "__init__"

            # Check kind
            assert my_class["kind"] == "Class"
        finally:
            sys.path.remove(pkg_dir)
    finally:
        import shutil

        shutil.rmtree(pkg_dir)


def test_render_member_index_asciidoc():
    """render_member_index_asciidoc should render all member types."""
    from golem.plugins.apidoc import AsciiDocApi

    api = AsciiDocApi(search_paths=[])
    members = {
        "classes": [
            {
                "name": "MyClass",
                "qualname": "mypkg.MyClass",
                "module": "mypkg",
                "kind": "Class",
                "description": "A test class.",
                "line": 10,
            },
        ],
        "functions": [
            {
                "name": "my_func",
                "qualname": "mypkg.my_func",
                "module": "mypkg",
                "kind": "Function",
                "description": "A test function.",
                "line": 20,
            },
        ],
        "attributes": [
            {
                "name": "my_attr",
                "qualname": "mypkg.my_attr",
                "module": "mypkg",
                "kind": "Attribute",
                "description": "A test attribute.",
                "line": 30,
            },
        ],
        "methods": [
            {
                "name": "my_method",
                "qualname": "mypkg.MyClass.my_method",
                "module": "mypkg",
                "class": "MyClass",
                "kind": "Method",
                "description": "A test method.",
                "line": 40,
            },
        ],
    }

    result = api.render_member_index_asciidoc(members)

    # Check structure
    assert "= API Member Index" in result
    assert "== Classes" in result
    assert "== Functions" in result
    assert "== Attributes" in result
    assert "== Methods" in result

    # Check member names appear
    assert "MyClass" in result
    assert "my_func" in result
    assert "my_attr" in result
    assert "my_method" in result

    # Check descriptions appear
    assert "A test class." in result
    assert "A test function." in result
    assert "A test attribute." in result
    assert "A test method." in result


def test_render_member_index_asciidoc_empty():
    """render_member_index_asciidoc with empty members should render empty sections."""
    from golem.plugins.apidoc import AsciiDocApi

    api = AsciiDocApi(search_paths=[])
    members = {
        "classes": [],
        "functions": [],
        "attributes": [],
        "methods": [],
    }

    result = api.render_member_index_asciidoc(members)

    assert "= API Member Index" in result
    # No type sections should appear for empty lists
    assert "== Classes" not in result
    assert "== Functions" not in result


# ---------------------------------------------------------------------------
# fetch_objects_inv — successful fetch with URI prefixing
# ---------------------------------------------------------------------------


def test_fetch_objects_inv_success_prefixes_relative_uris(monkeypatch, tmp_path):
    """fetch_objects_inv prefixes relative inventory URIs with the base URL."""
    from golem.plugins.apidoc.core.intersphinx import fetch_objects_inv

    import zlib

    header = (
        b"# Sphinx inventory version 2\n# Project: test\n# Version: 1.0\n# The remainder of this file is zlib-compressed.\n"
    )
    body = b"pathlib.Path py:class 1 library/pathlib.html#pathlib.Path -\nos.path py:module 1 lib/os.html -\n"
    data = header + zlib.compress(body)

    class FakeResponse:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self):
            return data

    def fake_urlopen(req, timeout=30):
        return FakeResponse()

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)

    inventory, error = fetch_objects_inv("https://docs.python.org/3", cache_dir=tmp_path)

    assert error is None
    assert "pathlib.Path" in inventory
    assert inventory["pathlib.Path"]["uri"] == ("https://docs.python.org/3/library/pathlib.html#pathlib.Path")
    assert "os.path" in inventory
    assert inventory["os.path"]["uri"] == "https://docs.python.org/3/lib/os.html"


def test_fetch_objects_inv_success_absolute_uris_unchanged(monkeypatch, tmp_path):
    """fetch_objects_inv leaves already-absolute URIs untouched."""
    from golem.plugins.apidoc.core.intersphinx import fetch_objects_inv

    import zlib

    header = (
        b"# Sphinx inventory version 2\n# Project: test\n# Version: 1.0\n# The remainder of this file is zlib-compressed.\n"
    )
    body = b"SomeClass py:class 1 https://example.com/someclass.html -\n"
    data = header + zlib.compress(body)

    class FakeResponse:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self):
            return data

    def fake_urlopen(req, timeout=30):
        return FakeResponse()

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)

    inventory, error = fetch_objects_inv("https://docs.python.org/3", cache_dir=tmp_path)

    assert error is None
    assert "SomeClass" in inventory
    assert inventory["SomeClass"]["uri"] == "https://example.com/someclass.html"


def test_fetch_objects_inv_strips_objects_inv_from_base_url(monkeypatch, tmp_path):
    """fetch_objects_inv strips a trailing /objects.inv from the base URL so
    that relative inventory URIs do not end up with objects.inv in the path."""
    from golem.plugins.apidoc.core.intersphinx import fetch_objects_inv

    import zlib

    header = (
        b"# Sphinx inventory version 2\n# Project: test\n# Version: 1.0\n# The remainder of this file is zlib-compressed.\n"
    )
    body = b"TypedDict py:class 1 library/typing.html#$ -\n"
    data = header + zlib.compress(body)

    class FakeResponse:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self):
            return data

    def fake_urlopen(req, timeout=30):
        return FakeResponse()

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)

    inventory, error = fetch_objects_inv("https://docs.python.org/3/objects.inv", cache_dir=tmp_path)

    assert error is None
    assert "TypedDict" in inventory
    # $ placeholder should be substituted to TypedDict
    assert inventory["TypedDict"]["uri"].endswith("#TypedDict")
    # Base URL should NOT contain objects.inv
    assert "/objects.inv" not in inventory["TypedDict"]["uri"]


# ---------------------------------------------------------------------------
# _build_link_map — intersphinx entries use absolute external URLs
# ---------------------------------------------------------------------------


def test_build_link_map_intersphinx_entries_are_external(tmp_path):
    """Intersphinx inventory entries produce absolute external link targets
    (not broken relative local paths)."""
    from golem.plugins.apidoc import AsciiDocApi

    # Create a minimal package to render.
    pkg_dir = tmp_path / "mypkg"
    pkg_dir.mkdir()
    pkg_init = pkg_dir / "__init__.py"
    pkg_init.write_text("class MyClass:\n    def my_method(self, path: str) -> None: ...\n")

    sys_path = [str(tmp_path)]
    api = AsciiDocApi(search_paths=sys_path)
    api.intersphinx_inventory = {
        "pathlib.Path": {
            "domain": "py",
            "type": "class",
            "priority": "1",
            "uri": "https://docs.python.org/3/library/pathlib.html#pathlib.Path",
            "display": "Path",
        },
        "os.path": {
            "domain": "py",
            "type": "module",
            "priority": "1",
            "uri": "https://docs.python.org/3/lib/os.html",
            "display": "os.path",
        },
    }

    obj = api.load_package("mypkg")
    link_map = api._build_link_map(obj)

    # Local symbols should still be local fragment anchors.
    assert "MyClass" in link_map
    assert link_map["MyClass"]["target"].startswith("#")

    # Intersphinx symbols should have absolute external URLs as targets.
    assert "pathlib.Path" in link_map
    assert link_map["pathlib.Path"]["target"].startswith("https://")
    assert link_map["pathlib.Path"]["target"] == ("https://docs.python.org/3/library/pathlib.html#pathlib.Path")
    assert link_map["pathlib.Path"]["kind"] == "Class"

    # Short-name keys should also point to external URLs.
    assert "Path" in link_map
    assert link_map["Path"]["target"].startswith("https://")


# ---------------------------------------------------------------------------
# _tokenize_signature — external intersphinx tokens render as external links
# ---------------------------------------------------------------------------


def test_tokenize_signature_external_intersphinx_token():
    """Type tokens resolving to intersphinx entries render with external class
    and full URL href (not a broken local relative link)."""
    from golem.plugins.apidoc import AsciiDocApi

    link_map = {
        "Path": {
            "target": "https://docs.python.org/3/library/pathlib.html#pathlib.Path",
            "kind": "Class",
            "description": "Path object",
        },
        "os.path": {
            "target": "https://docs.python.org/3/lib/os.html",
            "kind": "Module",
            "description": "OS path utilities",
        },
    }

    html = AsciiDocApi._tokenize_signature("def load(path: Path) -> None:", link_map=link_map)

    # External intersphinx link should have full URL and external class.
    assert "https://docs.python.org/3/library/pathlib.html#pathlib.Path" in html
    assert 'class="type-popover external"' in html
    assert "data-popover-title" in html

    # Local unresolved token should remain a plain span.
    assert '<span class="ast-token">None</span>' in html


def test_parse_objects_inv_malformed_line_is_skipped():
    """Lines with fewer than five fields are ignored during parsing."""
    from golem.plugins.apidoc.core.intersphinx import parse_objects_inv

    header = (
        b"# Sphinx inventory version 2\n# Project: test\n# Version: 1.0\n# The remainder of this file is zlib-compressed.\n"
    )
    body = b"Good py:class 1 page.html#good -\nshortline\nAnotherThing py:class 1 page2.html#another -"
    data = header + zlib.compress(body)
    result = parse_objects_inv(data)

    assert "Good" in result
    assert "AnotherThing" in result
    assert "shortline" not in result


def test_parse_objects_inv_raw_deflate_fallback():
    """Inventories using raw deflate (no zlib wrapper) are decompressed."""
    from golem.plugins.apidoc.core.intersphinx import parse_objects_inv

    header = (
        b"# Sphinx inventory version 2\n# Project: test\n# Version: 1.0\n# The remainder of this file is zlib-compressed.\n"
    )
    body = b"RawDeflateClass py:class 1 page.html#raw -"
    compressor = zlib.compressobj(9, zlib.DEFLATED, -15)
    data = header + compressor.compress(body) + compressor.flush()
    result = parse_objects_inv(data)

    assert "RawDeflateClass" in result
    assert result["RawDeflateClass"]["uri"] == "page.html#raw"


def test_fetch_objects_inv_http_error_returns_message(monkeypatch, tmp_path):
    """HTTP errors from the inventory fetch produce a descriptive error."""
    import urllib.error

    from golem.plugins.apidoc.core.intersphinx import fetch_objects_inv

    def boom(req, timeout=30):
        raise urllib.error.HTTPError(req.full_url, 404, "Not Found", None, None)

    monkeypatch.setattr("urllib.request.urlopen", boom)
    inventory, error = fetch_objects_inv("https://docs.python.org/3/objects.inv", cache_dir=tmp_path)

    assert inventory == {}
    assert error is not None
    assert "HTTP 404" in error


def test_fetch_objects_inv_url_error_returns_message(monkeypatch, tmp_path):
    """URLError from the inventory fetch produces a descriptive error."""
    import urllib.error

    from golem.plugins.apidoc.core.intersphinx import fetch_objects_inv

    def boom(req, timeout=30):
        raise urllib.error.URLError("connection refused")

    monkeypatch.setattr("urllib.request.urlopen", boom)
    inventory, error = fetch_objects_inv("https://docs.python.org/3/objects.inv", cache_dir=tmp_path)

    assert inventory == {}
    assert error is not None
    assert "cannot reach" in error


def test_fetch_objects_inv_parse_failure_returns_error(monkeypatch, tmp_path):
    """A parse failure while fetching the inventory produces a descriptive error."""
    from golem.plugins.apidoc.core.intersphinx import fetch_objects_inv

    def boom(*args, **kwargs):
        raise ValueError("bad inventory")

    monkeypatch.setattr("golem.plugins.apidoc.core.intersphinx.parse_objects_inv", boom)
    inventory, error = fetch_objects_inv("https://docs.python.org/3/objects.inv", cache_dir=tmp_path)

    assert inventory == {}
    assert error is not None
    assert "failed to parse" in error


def test_fetch_objects_inv_absolute_path_uri_prefixes_base(monkeypatch, tmp_path):
    """Absolute-path inventory URIs are prefixed with the base URL origin."""
    from golem.plugins.apidoc.core.intersphinx import fetch_objects_inv

    import zlib

    header = (
        b"# Sphinx inventory version 2\n# Project: test\n# Version: 1.0\n# The remainder of this file is zlib-compressed.\n"
    )
    body = b"SomeClass py:class 1 /library/someclass.html#someclass -\n"
    data = header + zlib.compress(body)

    class FakeResponse:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self):
            return data

    def fake_urlopen(req, timeout=30):
        return FakeResponse()

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)

    inventory, error = fetch_objects_inv("https://docs.python.org/3", cache_dir=tmp_path)

    assert error is None
    assert "SomeClass" in inventory
    assert inventory["SomeClass"]["uri"] == "https://docs.python.org/library/someclass.html#someclass"


def test_fetch_objects_inv_skips_entries_with_empty_uri(monkeypatch, tmp_path):
    """Inventory entries whose URI is empty are skipped."""
    from golem.plugins.apidoc.core.intersphinx import fetch_objects_inv

    import zlib

    header = (
        b"# Sphinx inventory version 2\n# Project: test\n# Version: 1.0\n# The remainder of this file is zlib-compressed.\n"
    )
    body = b"SomeClass py:class 1 page.html#someclass -\nEmptyThing py:class 1  -\n"
    data = header + zlib.compress(body)

    class FakeResponse:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self):
            return data

    def fake_urlopen(req, timeout=30):
        return FakeResponse()

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)

    inventory, error = fetch_objects_inv("https://docs.python.org/3", cache_dir=tmp_path)

    assert error is None
    assert "SomeClass" in inventory
    assert inventory["SomeClass"]["uri"] == "https://docs.python.org/3/page.html#someclass"
    # Entries with an empty URI are skipped during prefixing.
    assert inventory["EmptyThing"]["uri"] == ""


def _fake_urlopen_for(inventory_data: bytes):
    class FakeResponse:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self):
            return inventory_data

    def fake_urlopen(req, timeout=30):
        return FakeResponse()

    return fake_urlopen


def test_fetch_objects_inv_writes_cache_on_success(tmp_path, monkeypatch):
    """First successful fetch persists the inventory into cache_dir."""
    import zlib

    from golem.plugins.apidoc.core.intersphinx import fetch_objects_inv

    header = (
        b"# Sphinx inventory version 2\n# Project: test\n# Version: 1.0\n# The remainder of this file is zlib-compressed.\n"
    )
    body = b"SomeClass py:class 1 page.html#someclass -\n"
    data = header + zlib.compress(body)

    monkeypatch.setattr("urllib.request.urlopen", _fake_urlopen_for(data))
    inventory, error = fetch_objects_inv("https://example.com/inv", cache_dir=tmp_path)
    assert error is None
    assert "SomeClass" in inventory

    # A cache file should now exist in cache_dir
    cache_files = list(tmp_path.glob("*.json"))
    assert len(cache_files) == 1


def test_fetch_objects_inv_cache_hit_avoids_network(tmp_path, monkeypatch):
    """A fresh cache hit is returned without touching the network."""
    import zlib

    from golem.plugins.apidoc.core.intersphinx import fetch_objects_inv

    header = (
        b"# Sphinx inventory version 2\n# Project: test\n# Version: 1.0\n# The remainder of this file is zlib-compressed.\n"
    )
    body = b"SomeClass py:class 1 page.html#someclass -\n"
    data = header + zlib.compress(body)

    monkeypatch.setattr("urllib.request.urlopen", _fake_urlopen_for(data))
    inventory, error = fetch_objects_inv("https://example.com/inv", cache_dir=tmp_path)
    assert error is None
    assert "SomeClass" in inventory

    # Second call: block the network and expect the cached inventory.
    def boom(req, timeout=30):
        raise OSError("network blocked")

    monkeypatch.setattr("urllib.request.urlopen", boom)
    inventory2, error2 = fetch_objects_inv("https://example.com/inv", cache_dir=tmp_path)
    assert error2 is None
    assert "SomeClass" in inventory2
    assert inventory2["SomeClass"]["uri"] == "https://example.com/inv/page.html#someclass"


def test_fetch_objects_inv_stale_cache_used_on_network_error(tmp_path, monkeypatch):
    """When the network fails and the cache is stale, the stale inventory is returned with an error."""
    import zlib
    import os
    import time

    from golem.plugins.apidoc.core.intersphinx import fetch_objects_inv

    header = (
        b"# Sphinx inventory version 2\n# Project: test\n# Version: 1.0\n# The remainder of this file is zlib-compressed.\n"
    )
    body = b"SomeClass py:class 1 page.html#someclass -\n"
    data = header + zlib.compress(body)

    monkeypatch.setattr("urllib.request.urlopen", _fake_urlopen_for(data))
    inventory, error = fetch_objects_inv("https://example.com/inv", cache_dir=tmp_path)
    assert error is None

    # Age the cache entry beyond the TTL
    cache_files = list(tmp_path.glob("*.json"))
    assert len(cache_files) == 1
    old = time.time() - 10 * 86400
    os.utime(cache_files[0], (old, old))

    # Now the network is blocked
    def boom(req, timeout=30):
        raise OSError("network blocked")

    monkeypatch.setattr("urllib.request.urlopen", boom)
    inventory2, error2 = fetch_objects_inv("https://example.com/inv", cache_dir=tmp_path)
    # Stale inventory is returned, but an error is reported
    assert inventory2, "stale cache inventory should be returned"
    assert "SomeClass" in inventory2
    assert error2 is not None


def test_fetch_objects_inv_corrupt_cache_falls_back_to_network(tmp_path, monkeypatch):
    """A corrupt cache file is ignored and the fetch is retried over the network."""
    import zlib
    import hashlib
    import json

    from golem.plugins.apidoc.core.intersphinx import fetch_objects_inv

    header = (
        b"# Sphinx inventory version 2\n# Project: test\n# Version: 1.0\n# The remainder of this file is zlib-compressed.\n"
    )
    body = b"SomeClass py:class 1 page.html#someclass -\n"
    data = header + zlib.compress(body)

    # Compute cache file name and write a corrupt cache file
    url = "https://example.com/inv/objects.inv"
    key = hashlib.sha256(url.encode("utf-8")).hexdigest()[:16]
    cache_file = tmp_path / f"{key}.json"
    cache_file.write_text("not json", encoding="utf-8")

    monkeypatch.setattr("urllib.request.urlopen", _fake_urlopen_for(data))
    inventory, error = fetch_objects_inv("https://example.com/inv", cache_dir=tmp_path)
    assert error is None
    assert "SomeClass" in inventory
    # Cache should now contain valid JSON
    with open(cache_file, encoding="utf-8") as f:
        loaded = json.load(f)
    assert "SomeClass" in loaded


def test_fetch_objects_inv_different_urls_independent_cache(tmp_path, monkeypatch):
    """Different inventory URLs are cached separately."""
    import zlib

    from golem.plugins.apidoc.core.intersphinx import fetch_objects_inv

    header = (
        b"# Sphinx inventory version 2\n# Project: test\n# Version: 1.0\n# The remainder of this file is zlib-compressed.\n"
    )
    body1 = b"SomeClass py:class 1 page.html#someclass -\n"
    body2 = b"OtherClass py:class 1 other.html#otherclass -\n"
    data1 = header + zlib.compress(body1)
    data2 = header + zlib.compress(body2)

    monkeypatch.setattr("urllib.request.urlopen", _fake_urlopen_for(data1))
    inv1, err1 = fetch_objects_inv("https://example.com/inv1", cache_dir=tmp_path)
    assert err1 is None
    monkeypatch.setattr("urllib.request.urlopen", _fake_urlopen_for(data2))
    inv2, err2 = fetch_objects_inv("https://example.com/inv2", cache_dir=tmp_path)
    assert err2 is None
    assert "SomeClass" in inv1
    assert "OtherClass" in inv2
    # Two cache files
    assert len(list(tmp_path.glob("*.json"))) == 2


def test_write_objects_inv_round_trip(tmp_path):
    """write_objects_inv writes a valid Sphinx v2 inventory readable by parse_objects_inv_file."""
    from golem.plugins.apidoc.core.intersphinx import write_objects_inv

    dest = tmp_path / "objects.inv"
    write_objects_inv(
        [
            ("mypkg", "py:module", "api/mypkg/index.html", "-"),
            ("mypkg.Widget", "py:class", "api/mypkg/index.html#mypkg.Widget", "-"),
            ("mypkg.helper", "py:function", "api/mypkg/index.html#mypkg.helper", "-"),
        ],
        project="mypkg",
        version="0.1.0",
        output_path=dest,
    )
    assert dest.is_file()
    parsed = parse_objects_inv_file(dest)
    assert parsed["mypkg"]["type"] == "module"
    assert parsed["mypkg"]["uri"] == "api/mypkg/index.html"
    assert parsed["mypkg.Widget"]["type"] == "class"
    assert parsed["mypkg.helper"]["type"] == "function"


def test_on_build_finish_emits_objects_inv(tmp_path):
    """on_build_finish emits <output_dir>/objects.inv when api_packages is configured."""
    from golem.config import GolemConfig
    from golem.plugins.apidoc import on_build_finish

    src_dir = tmp_path / "src" / "samplepkg"
    src_dir.mkdir(parents=True)
    (src_dir / "__init__.py").write_text('"""Sample."""\n\nclass Demo:\n    pass\n', encoding="utf-8")

    content_dir = tmp_path / "docs"
    content_dir.mkdir()
    out_dir = tmp_path / "dist"
    out_dir.mkdir()

    cfg_empty = GolemConfig(content_dir=content_dir, output_dir=out_dir, api_packages=[])
    on_build_finish(cfg_empty, None)
    assert not (out_dir / "objects.inv").exists()

    cfg = GolemConfig(content_dir=content_dir, output_dir=out_dir, api_packages=["samplepkg"], site_title="Sample")
    on_build_finish(cfg, None)
    inv_path = out_dir / "objects.inv"
    assert inv_path.is_file()
    parsed = parse_objects_inv_file(inv_path)
    assert "samplepkg" in parsed
    assert "samplepkg.Demo" in parsed


def test_load_objects_inv_prefers_local_path_and_absolutizes_uris(tmp_path):
    """load_objects_inv reads local_path when present and prefixes relative URIs with url."""
    from golem.plugins.apidoc.core.intersphinx import load_objects_inv, write_objects_inv

    sibling_dist = tmp_path / "sibling" / "dist"
    sibling_dist.mkdir(parents=True)
    inv_file = sibling_dist / "objects.inv"
    write_objects_inv(
        [("asciidoctrine.Document", "py:class", "api/asciidoctrine/nodes.html#Document", "-")],
        project="AsciiDoctrine",
        version="0.3.0a1",
        output_path=inv_file,
    )

    project_root = tmp_path / "consumer"
    project_root.mkdir()
    inv, err = load_objects_inv(
        "https://webmaven.github.io/asciidoctrine/",
        "../sibling/dist/objects.inv",
        cache_dir=project_root / ".cache",
        base_dir=project_root,
    )
    assert err is None
    assert inv["asciidoctrine.Document"]["uri"] == (
        "https://webmaven.github.io/asciidoctrine/api/asciidoctrine/nodes.html#Document"
    )


def test_intersphinx_prefers_imported_package_and_skips_non_py_domains():
    """External imported aliases resolve to their owning package inventory and skip C-API params."""
    from types import SimpleNamespace
    from golem.plugins.apidoc.core.symbols import SymbolsMixin

    class _Helper(SymbolsMixin):
        def __init__(self, inv):
            self.intersphinx_inventory = inv

    inv = {
        "PyConfig_SetBytesString.str": {
            "domain": "c",
            "type": "functionParam",
            "uri": "https://docs.python.org/3/c-api/init_config.html#c.PyConfig_SetBytesString",
            "display": "PyConfig_SetBytesString.str",
        },
        "locale.str": {
            "domain": "py",
            "type": "function",
            "uri": "https://docs.python.org/3/library/locale.html#locale.str",
            "display": "locale.str",
        },
        "str": {
            "domain": "py",
            "type": "class",
            "uri": "https://docs.python.org/3/library/stdtypes.html#str",
            "display": "str",
        },
        "xml.dom.Node": {
            "domain": "py",
            "type": "class",
            "uri": "https://docs.python.org/3/library/xml.dom.html#xml.dom.Node",
            "display": "xml.dom.Node",
        },
        "asciidoctrine.nodes.Node": {
            "domain": "py",
            "type": "class",
            "uri": "https://webmaven.github.io/asciidoctrine/api/asciidoctrine/nodes.html#asciidoctrine.nodes.Node",
            "display": "asciidoctrine.nodes.Node",
        },
    }
    alias = SimpleNamespace(name="Node", is_alias=True, is_imported=True, target_path="asciidoctrine.Node")
    mod = SimpleNamespace(
        path="golem.renderer",
        classes={},
        functions={},
        attributes={},
        members={"Node": alias},
    )
    fn = SimpleNamespace(module=mod, classes={}, functions={}, attributes={})

    link_map = _Helper(inv)._build_link_map(fn)
    assert link_map["str"]["target"] == "https://docs.python.org/3/library/stdtypes.html#str"
    assert link_map["Node"]["target"] == (
        "https://webmaven.github.io/asciidoctrine/api/asciidoctrine/nodes.html#asciidoctrine.nodes.Node"
    )


def test_compound_generic_type_tokens_split_into_per_identifier_links():
    """Compound/generic annotations link each resolved identifier individually (#52)."""
    from asciidoctrine.nodes import Listing, Paragraph, Ref, Text
    from golem.plugins.apidoc.core.docstrings import DocstringsMixin
    from golem.plugins.apidoc.core.sources import SourcesMixin

    link_map = {
        "Node": {
            "target": "https://webmaven.github.io/asciidoctrine/api/asciidoctrine/nodes.html#Node",
            "kind": "Class",
            "description": "Base AST node",
        },
        "Document": {
            "target": "https://webmaven.github.io/asciidoctrine/api/asciidoctrine/nodes.html#Document",
            "kind": "Class",
            "description": "Root document",
        },
        "ViewSpec": {
            "target": "https://webmaven.github.io/asciidoctype/api/asciidoctype/renderer.html#ViewSpec",
            "kind": "Class",
            "description": "Derived view",
        },
        "pathlib.Path": {
            "target": "https://docs.python.org/3/library/pathlib.html#pathlib.Path",
            "kind": "Class",
            "description": "Path",
        },
    }

    # 1. Signatures: list[Node], Node | None, dict[str, Document], nested Callable, dotted pathlib.Path | None
    sig = (
        "def f(a: list[Node], b: Node | None, c: dict[str, Document], "
        "d: Callable[[Node], Sequence[ViewSpec] | None], e: pathlib.Path | None, "
        "u: dict[str, int]) -> list[ViewSpec] | None:"
    )
    html = SourcesMixin._tokenize_signature(sig, link_map=link_map)
    assert "https://webmaven.github.io/asciidoctrine/api/asciidoctrine/nodes.html#Node" in html
    assert "https://webmaven.github.io/asciidoctrine/api/asciidoctrine/nodes.html#Document" in html
    assert "https://webmaven.github.io/asciidoctype/api/asciidoctype/renderer.html#ViewSpec" in html
    assert "https://docs.python.org/3/library/pathlib.html#pathlib.Path" in html
    # Unlinked compound annotation stays a single plain ast-token span
    assert '<span class="ast-token">dict[str, int]</span>' in html
    # Structural syntax preserved around linked identifiers
    assert '<span class="ast-token">list[<a href="https://webmaven.github.io/asciidoctrine/' in html
    assert "</span></a> | None</span>" in html

    # 2. Docstring parameter/return type listings & inlines
    blocks = DocstringsMixin._type_listings("list[Node] | None", link_map=link_map)
    assert len(blocks) == 1 and isinstance(blocks[0], Paragraph)
    refs = [n for n in blocks[0].inlines if isinstance(n, Ref)]
    assert len(refs) == 1
    assert refs[0].target == link_map["Node"]["target"]
    assert "".join(n.plain_text if not isinstance(n, Text) else n.value for n in blocks[0].inlines) == "list[Node] | None"

    plain_blocks = DocstringsMixin._type_listings("dict[str, int]", link_map=link_map)
    assert len(plain_blocks) == 1 and isinstance(plain_blocks[0], Listing)

    ret_inlines = DocstringsMixin._type_info_inlines("dict[str, Document]", link_map=link_map)
    ret_refs = [n for n in ret_inlines if isinstance(n, Ref)]
    assert len(ret_refs) == 1 and ret_refs[0].target == link_map["Document"]["target"]


def test_ensure_intersphinx_loaded_populates_on_warm_rebuild(tmp_path):
    """_ensure_intersphinx_loaded populates _intersphinx_inventory even when on_build_start skips stub gen."""
    from golem.config import GolemConfig
    from golem.plugins import apidoc as apidoc_mod
    from golem.plugins.apidoc.core import api as api_mod
    from golem.plugins.apidoc.core.intersphinx import write_objects_inv

    inv_file = tmp_path / "external" / "objects.inv"
    inv_file.parent.mkdir(parents=True)
    write_objects_inv(
        [("griffe.GriffeLoader", "py:class", "reference/api/loader/#griffe.GriffeLoader", "-")],
        project="Griffe",
        version="1.0",
        output_path=inv_file,
    )

    content_dir = tmp_path / "docs"
    content_dir.mkdir()
    cfg = GolemConfig(
        content_dir=content_dir,
        output_dir=tmp_path / "dist",
        intersphinx_mapping={"griffe": ("https://mkdocstrings.github.io/griffe/", str(inv_file))},
    )

    prev_inv = dict(api_mod._intersphinx_inventory)
    prev_key = apidoc_mod._loaded_intersphinx_key
    try:
        api_mod._intersphinx_inventory.clear()
        apidoc_mod._loaded_intersphinx_key = None
        loaded = apidoc_mod._ensure_intersphinx_loaded(cfg)
        assert "griffe.GriffeLoader" in loaded
        assert loaded["griffe.GriffeLoader"]["uri"] == (
            "https://mkdocstrings.github.io/griffe/reference/api/loader/#griffe.GriffeLoader"
        )
    finally:
        api_mod._intersphinx_inventory.clear()
        api_mod._intersphinx_inventory.update(prev_inv)
        apidoc_mod._loaded_intersphinx_key = prev_key


def test_warm_incremental_build_preserves_intersphinx_links(tmp_path):
    """A warm/serve incremental rebuild re-renders API pages with intersphinx links intact."""
    import sys
    from golem.config import GolemConfig
    from golem.engine import BuildEngine
    from golem.plugins import apidoc as apidoc_mod
    from golem.plugins.apidoc.core import api as api_mod
    from golem.plugins.apidoc.core.intersphinx import write_objects_inv

    # 1. Create a tiny external inventory + local package referencing its type
    inv_file = tmp_path / "external" / "objects.inv"
    inv_file.parent.mkdir(parents=True)
    write_objects_inv(
        [("extpkg.Widget", "py:class", "api/widget.html#extpkg.Widget", "-")],
        project="ExtPkg",
        version="1.0",
        output_path=inv_file,
    )

    src_root = tmp_path / "src"
    pkg_dir = src_root / "demopkg"
    pkg_dir.mkdir(parents=True)
    init_py = pkg_dir / "__init__.py"
    init_py.write_text(
        '"""Demo package."""\n\n'
        "from extpkg import Widget\n\n"
        "def make_widget(item: Widget | None = None) -> list[Widget]:\n"
        '    """Build widgets."""\n'
        "    return []\n",
        encoding="utf-8",
    )

    content_dir = tmp_path / "docs"
    content_dir.mkdir()
    (content_dir / "index.adoc").write_text("= Home\n\nWelcome.\n", encoding="utf-8")
    out_dir = tmp_path / "dist"

    cfg = GolemConfig(
        content_dir=content_dir,
        output_dir=out_dir,
        plugins=["golem.plugins.apidoc"],
        api_packages=["demopkg"],
        intersphinx_mapping={"extpkg": ("https://example.com/extpkg/", str(inv_file))},
    )

    prev_inv = dict(api_mod._intersphinx_inventory)
    prev_key = apidoc_mod._loaded_intersphinx_key
    sys.path.insert(0, str(src_root))
    try:
        # Cold build
        BuildEngine(cfg).build_site()
        api_html = out_dir / "api" / "demopkg.html"
        assert api_html.is_file()
        assert "https://example.com/extpkg/api/widget.html#extpkg.Widget" in api_html.read_text(encoding="utf-8")

        # Simulate a warm/serve process where cache.json + stubs already exist,
        # in-memory _intersphinx_inventory starts empty, and the source file is edited.
        api_mod._intersphinx_inventory.clear()
        apidoc_mod._loaded_intersphinx_key = None
        init_py.write_text(
            '"""Demo package (edited)."""\n\n'
            "from extpkg import Widget\n\n"
            "def make_widget(item: Widget | None = None) -> list[Widget]:\n"
            '    """Build widgets (updated)."""\n'
            "    return []\n",
            encoding="utf-8",
        )

        # Warm incremental rebuild (on_build_start takes early-return path)
        BuildEngine(cfg).build_site()
        rebuilt_html = api_html.read_text(encoding="utf-8")
        assert "Build widgets (updated)." in rebuilt_html
        assert "https://example.com/extpkg/api/widget.html#extpkg.Widget" in rebuilt_html
    finally:
        sys.path.remove(str(src_root))
        api_mod._intersphinx_inventory.clear()
        api_mod._intersphinx_inventory.update(prev_inv)
        apidoc_mod._loaded_intersphinx_key = prev_key
