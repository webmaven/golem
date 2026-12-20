from __future__ import annotations

from golem.plugins.apidoc import AsciiDocApi


class _MockKind:
    """Minimal mock for a Griffe kind object."""

    def __init__(self, value: str) -> None:
        self.value = value


class _MockMember:
    """Minimal mock for a Griffe member object."""

    def __init__(self, kind_value: str) -> None:
        self.kind = _MockKind(kind_value)


def _make_link_map(names: list[str]) -> dict[str, dict[str, str]]:
    """Build a minimal link_map for testing tokenization."""
    link_map: dict[str, dict[str, str]] = {}
    for name in names:
        link_map[name] = {
            "target": f"#{name.lower()}",
            "kind": "Class",
            "description": f"A {name} class.",
        }
    return link_map


def test_tokenize_signature_class_inheritance_bases():
    """#25: class inheritance base names render as clickable popover links."""
    api = AsciiDocApi.__new__(AsciiDocApi)
    link_map = _make_link_map(["SourceLinksContext", "NavHelpersContext", "IndexContext"])

    signature = "class PageContext(SourceLinksContext, NavHelpersContext, IndexContext):"
    html = api._tokenize_signature(signature, link_map=link_map)

    # All three bases should be wrapped in type-popover links
    for base in ["SourceLinksContext", "NavHelpersContext", "IndexContext"]:
        assert f'<a href="#{base.lower()}"' in html, html
        assert 'class="type-popover" role="type-popover"' in html, html
        assert f'data-popover-title="Class: {base}' in html, html
        assert f'ast-token-link">{base}</span></a>' in html, html


def test_tokenize_signature_single_base():
    """#25: a single inheritance base gets tokenized."""
    api = AsciiDocApi.__new__(AsciiDocApi)
    link_map = _make_link_map(["TypedDict"])

    signature = "class MyDict(TypedDict):"
    html = api._tokenize_signature(signature, link_map=link_map)

    assert 'href="#typeddict"' in html, html
    assert 'class="type-popover"' in html, html


def test_tokenize_signature_empty_bases():
    """#25: a class with no inheritance bases renders plainly."""
    api = AsciiDocApi.__new__(AsciiDocApi)
    link_map: dict[str, dict[str, str]] = {}

    signature = "class Greeter:"
    html = api._tokenize_signature(signature, link_map=link_map)

    # No <a> links at all when link_map is empty
    assert "<a " not in html, html


def test_tokenize_signature_nested_generics_in_base():
    """#25/#52: nested generics in a base name link resolved identifiers while preserving generic args."""
    api = AsciiDocApi.__new__(AsciiDocApi)
    link_map = _make_link_map(["Base"])

    signature = "class Child(Base[Callable[[int], str]]):"
    html = api._tokenize_signature(signature, link_map=link_map)

    assert 'href="#base"' in html, html
    assert '<span class="ast-token ast-token-link">Base</span></a>[Callable[[int], str]]</span>' in html, html


def test_tokenize_signature_class_false_positive():
    """#25: a default value containing \"class_factory()\" must NOT trigger base tokenization."""
    api = AsciiDocApi.__new__(AsciiDocApi)
    link_map: dict[str, dict[str, str]] = {}

    signature = "def make_factory(cls: type = class_factory()) -> type:"
    html = api._tokenize_signature(signature, link_map=link_map)

    # No <a> links: no link_map, and "class_factory()" must not be treated as inheritance
    assert "<a " not in html, html
    # The whole signature should pass through unchanged
    assert "class_factory()" in html, html


def test_tokenize_signature_colon_stripping():
    """#25: trailing colon after return type is stripped before lookup."""
    api = AsciiDocApi.__new__(AsciiDocApi)
    link_map = _make_link_map(["GolemConfig"])

    signature = "def load_config(config_path: Path) -> GolemConfig:"
    html = api._tokenize_signature(signature, link_map=link_map)

    assert 'href="#golemconfig"' in html, html
    # title includes kind + name + optional description (newline separated)
    assert 'data-popover-title="Class: GolemConfig' in html, html
    assert 'ast-token-link">GolemConfig</span></a>:' in html, html


def test_kind_label_exception_class():
    """Popover kind label for Exception subclasses matches glyph badge."""
    from golem.plugins.apidoc.core.symbols import SymbolsMixin

    assert SymbolsMixin._class_kind_label({"Exception"}) == "Exception"
    assert SymbolsMixin._class_kind_label({"BaseException"}) == "Exception"


def test_kind_label_protocol_class():
    """Popover kind label for Protocol subclasses matches glyph badge."""
    from golem.plugins.apidoc.core.symbols import SymbolsMixin

    assert SymbolsMixin._class_kind_label({"Protocol"}) == "Interface"


def test_kind_label_typeddict_class():
    """Popover kind label for TypedDict subclasses matches glyph badge."""
    from golem.plugins.apidoc.core.symbols import SymbolsMixin

    assert SymbolsMixin._class_kind_label({"TypedDict"}) == "Type"


def test_kind_label_plain_class():
    """Popover kind label for plain classes falls back to 'Class'."""
    from golem.plugins.apidoc.core.symbols import SymbolsMixin

    # _kind_label is module-level; call it directly with a mock member
    plain = _MockMember("class")
    assert SymbolsMixin._kind_label(plain) == "Class"


def test_function_signature_extracts_multiline_def_headers():
    """Multi-line def/async def headers are not truncated at the first open parenthesis."""
    from types import SimpleNamespace
    from golem.plugins.apidoc.core.sources import SourcesMixin

    func = SimpleNamespace(
        source=(
            "@classmethod\n"
            "def run_all(\n"
            "    self,\n"
            "    paths: list[Path],\n"
            '    sep: str = "): ",\n'
            "    *,\n"
            "    strict: bool = True,\n"
            ") -> DoctestSummary:\n"
            '    """Run all tests."""\n'
            "    return DoctestSummary()\n"
        )
    )
    sig = SourcesMixin._function_signature(func)
    assert (
        sig == '@classmethod def run_all(self, paths: list[Path], sep: str = "): ", *, strict: bool = True) -> DoctestSummary:'
    )
