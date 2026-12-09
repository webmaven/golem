"""Unit tests for golem.plugins.apidoc.core.api helper functions."""

from __future__ import annotations


def test_inline_text_accepts_plain_string():
    """_inline_text passes plain strings through unchanged."""
    from golem.plugins.apidoc.core.primitives import _inline_text

    assert _inline_text("hello") == "hello"
    assert _inline_text("hello world") == "hello world"


def test_node_text_accepts_plain_string_and_value():
    """_node_text accepts plain strings and resolves node values."""
    from golem.plugins.apidoc.core.primitives import _node_text

    assert _node_text("plain") == "plain"

    class _ValueNode:
        value = "the-value"

    assert _node_text(_ValueNode()) == "the-value"


def test_node_text_resolves_text_via_title():
    """_node_text resolves text through a node's title."""
    from golem.plugins.apidoc.core.primitives import _node_text

    class _Title:
        value = "Title text"

    class _Parent:
        title = _Title()

    assert _node_text(_Parent()) == "Title text"


def test_iter_nodes_rejects_non_node():
    """_iter_nodes yields nothing for objects without child collections."""
    from golem.plugins.apidoc.core.primitives import _iter_nodes

    assert list(_iter_nodes("not-a-node")) == []
    assert list(_iter_nodes(None)) == []


def test_short_description_variants():
    """_short_description handles missing docstrings, empty descriptions, and first-line truncation."""
    from golem.plugins.apidoc.core.primitives import _short_description

    assert _short_description(None) == ""
    assert _short_description(object()) == ""

    class _EmptyDoc:
        description = []

    assert _short_description(_EmptyDoc()) == ""

    class _Doc:
        class _Docstring:
            description = [type("D", (), {"value": "First line.\nSecond line."})()]

        docstring = _Docstring()

    assert _short_description(_Doc()) == "First line."


def test_source_drawer_returns_none_when_source_access_raises():
    """_source_drawer returns None when reading the source raises."""
    from golem.plugins.apidoc.core.api import AsciiDocApi

    class _Exploding:
        @property
        def source(self) -> str:
            raise RuntimeError("boom")

    assert AsciiDocApi._source_drawer(_Exploding()) is None


def test_link_target_empty_name_returns_fragment():
    """_link_target maps an empty member name to a bare fragment anchor."""
    from golem.plugins.apidoc.core.api import AsciiDocApi

    assert AsciiDocApi._link_target(type("M", (), {"name": ""})()) == "#"


def test_source_docstring_span_missing_returns_none():
    """_source_docstring_span returns None when source has no docstring literal."""
    from golem.plugins.apidoc.core.api import AsciiDocApi

    assert AsciiDocApi._source_docstring_span("def f() -> None:\n    pass\n") is None


def test_source_docstring_rows_missing_returns_zero():
    """_source_docstring_rows returns zero rows when source has no docstring."""
    from golem.plugins.apidoc.core.api import AsciiDocApi

    assert AsciiDocApi._source_docstring_rows("def f() -> None:\n    pass\n") == 0


def test_kind_label_variants():
    """_kind_label maps griffe kinds (and special bases) to human-readable labels."""
    from golem.plugins.apidoc.core.symbols import SymbolsMixin

    class _KindStr:
        value = "class"

    class _Member:
        def __init__(self, kind, bases=()):
            self.kind = kind
            self.bases = list(bases)

    assert SymbolsMixin._kind_label(_Member(None)) == ""

    assert SymbolsMixin._kind_label(_Member(_KindStr(), bases=[])) == "Class"

    assert SymbolsMixin._kind_label(_Member(_KindStr(), bases=["Exception"])) == "Exception"

    assert SymbolsMixin._kind_label(_Member(_KindStr(), bases=["Protocol"])) == "Interface"

    assert SymbolsMixin._kind_label(_Member(_KindStr(), bases=["TypedDict"])) == "Type"

    assert SymbolsMixin._kind_label(_Member("function")) == "Function"


def test_python_module_files_memoization():
    """_python_module_files caches import closure walks by module path."""
    from golem.plugins.apidoc import ApidocMacroTransformer
    from pathlib import Path

    ApidocMacroTransformer._module_file_cache.clear()

    class DummyModule:
        def __init__(self, path):
            self.path = path
            self.filepath = path

    class DummyObj:
        def __init__(self, filepath, module_path):
            self.filepath = filepath
            self.module = DummyModule(module_path)

    t = ApidocMacroTransformer()

    # First call with module_path "/tmp/mod.py"
    obj1 = DummyObj("/tmp/a.py", "/tmp/mod.py")
    files1 = t._python_module_files(obj1)
    assert files1 == {Path("/tmp/a.py").resolve(), Path("/tmp/mod.py").resolve()}

    # Second call with different object but same module path
    obj2 = DummyObj("/tmp/b.py", "/tmp/mod.py")
    files2 = t._python_module_files(obj2)

    # Should return the cached closure (doesn't include /tmp/b.py)
    assert files2 == files1
    # memoized: /tmp/b.py must NOT have been walked again
