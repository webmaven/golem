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

            # Short-name key should resolve to the same entry as the fully-qualified name
            api.intersphinx_inventory = {
                "pathlib.Path": {
                    "domain": "py",
                    "type": "class",
                    "priority": "1",
                    "uri": "https://docs.python.org/3/library/pathlib.html#pathlib.Path",
                    "display": "Path",
                },
            }
            link_map_short = api._build_link_map(pkg)
            assert "Path" in link_map_short
            assert link_map_short["Path"]["target"] == "https://docs.python.org/3/library/pathlib.html#pathlib.Path"
            assert link_map_short["Path"]["kind"] == "Class"
        finally:
            sys.path.remove(pkg_dir)
    finally:
        import shutil

        shutil.rmtree(pkg_dir)


def test_build_link_map_intersphinx_full_qualified_and_short_name():
    """Both fully-qualified and short names should resolve intersphinx entries."""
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


def test_generate_api_docs_with_intersphinx_links_external_types():
    """generate_api_docs should render external type-popover links for types
    resolved via intersphinx inventory (#31)."""
    import sys
    import tempfile
    import os

    from golem.plugins.apidoc import generate_api_docs

    # Create a package with type annotations referencing external types
    pkg_dir = tempfile.mkdtemp()
    try:
        pkg_init = os.path.join(pkg_dir, "__init__.py")
        pkg_content = '''"""Test package with external types."""
from pathlib import Path

def load_config(config_path: Path) -> Path:
    """Load config from a path."""
    return config_path

def process(data: Path) -> Path:
    """Process a path."""
    return data
'''
        with open(pkg_init, "w") as f:
            f.write(pkg_content)

        out_dir = tempfile.mkdtemp()
        try:
            sys.path.insert(0, pkg_dir)
            try:
                # Build a minimal intersphinx inventory for pathlib.Path
                from golem.plugins.apidoc.core.intersphinx import parse_objects_inv
                import zlib

                entries = [
                    ("pathlib.Path", "py:class", "1",
                     "https://docs.python.org/3/library/pathlib.html#pathlib.Path", "-"),
                ]
                header = (
                    b"# Sphinx inventory version 2\n"
                    b"# Project: test\n"
                    b"# Version: 1.0\n"
                    b"# The remainder of this file is zlib-compressed.\n"
                )
                body = "\n".join(
                    f"{name} {domain_type} {priority} {uri} {display}"
                    for name, domain_type, priority, uri, display in entries
                ).encode("utf-8")
                inv_data = header + zlib.compress(body)

                # Directly inject into API via generate_api_docs is not possible
                # without modifying the API, so we test via generate_all_docs path
                # Instead, verify via generate_api_docs with a patched fetch
                from golem.plugins.apidoc import generate_api_docs

                # Monkey-patch fetch_objects_inv to return our test inventory
                import golem.plugins.apidoc.core.api as api_module
                original_fetch = api_module.fetch_objects_inv if hasattr(api_module, 'fetch_objects_inv') else None

                def fake_fetch(url, timeout=30):
                    if 'python.org' in url:
                        return parse_objects_inv(inv_data), None
                    return {}, None

                api_module.fetch_objects_inv = fake_fetch

                try:
                    docs = generate_api_docs(
                        packages=["__init__"],
                        output_dir=out_dir,
                        search_paths=[pkg_dir],
                        intersphinx_mapping={
                            "python": ("https://docs.python.org/3/objects.inv", ""),
                        },
                    )

                    # Check that generated HTML has type-popover links for Path
                    html_files = list(Path(out_dir).glob("*.html"))
                    assert len(html_files) >= 1, f"Expected HTML files in {out_dir}, got {html_files}"

                    html_content = html_files[0].read_text(encoding="utf-8")

                    # Check that Path is rendered as a clickable popover link
                    assert 'class="type-popover"' in html_content, \
                        f"Expected type-popover class in {html_files[0]}, got: {html_content[:500]}"
                    assert 'data-popover-title="Class: pathlib.Path"' in html_content, \
                        f"Expected popover title for Path in {html_files[0]}"
                    assert 'href="https://docs.python.org/3/library/pathlib.html#pathlib.Path"' in html_content, \
                        f"Expected external link for Path in {html_files[0]}"

                    # Check that local symbols (Str, bool) still render as plain spans
                    # (they're not in our test inventory)
                finally:
                    api_module.fetch_objects_inv = original_fetch
            finally:
                sys.path.remove(pkg_dir)
                import shutil
                shutil.rmtree(pkg_dir)
        finally:
            pass  # closes outer try from line 440


def test_generate_api_docs_without_intersphinx_does_not_add_popovers():
    """generate_api_docs without intersphinx_mapping should render types as plain spans."""
    import sys
    import tempfile
    import os

    from golem.plugins.apidoc import generate_api_docs

    # Create a package with type annotations
    pkg_dir = tempfile.mkdtemp()
    try:
        pkg_init = os.path.join(pkg_dir, "__init__.py")
        pkg_content = '''"""Test package."""
from pathlib import Path

def load_config(config_path: Path) -> Path:
    """Load config from a path."""
    return config_path
'''
        with open(pkg_init, "w") as f:
            f.write(pkg_content)

        out_dir = tempfile.mkdtemp()
        try:
            sys.path.insert(0, pkg_dir)
            try:
                docs = generate_api_docs(
                    packages=["__init__"],
                    output_dir=out_dir,
                    search_paths=[pkg_dir],
                )

                html_files = list(Path(out_dir).glob("*.html"))
                assert len(html_files) >= 1

                html_content = html_files[0].read_text(encoding='utf-8')

                # Without intersphinx, Path should be rendered as a plain span
                # (no type-popover class, no external link)
                assert 'type-popover' not in html_content, \
                    f"Expected no type-popover without intersphinx, got: {html_content[:500]}"
                assert '<span class="ast-token">Path</span>' in html_content, \
                    f"Expected plain span for Path without intersphinx"
            finally:
                sys.path.remove(pkg_dir)
    finally:
        import shutil

        shutil.rmtree(pkg_dir)
