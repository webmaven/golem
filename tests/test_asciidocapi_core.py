from __future__ import annotations

import ast
import subprocess
import sys
from pathlib import Path

import pytest


def test_zero_golem_dependencies_in_core_static():
    """Verify statically via AST that src/golem/plugins/apidoc/core/ has NO imports

    from golem.config, golem.engine, golem.cli, golem.renderer, or pluggy.
    """
    core_dir = Path(__file__).parent.parent / "src" / "golem" / "plugins" / "apidoc" / "core"
    assert core_dir.exists(), f"Core directory {core_dir} must exist"

    forbidden_prefixes = (
        "golem.config",
        "golem.engine",
        "golem.cli",
        "golem.renderer",
        "pluggy",
    )

    violations = []

    for py_file in core_dir.rglob("*.py"):
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if any(alias.name == f or alias.name.startswith(f + ".") for f in forbidden_prefixes):
                        violations.append(f"{py_file.name}:{node.lineno} imports '{alias.name}'")
            elif isinstance(node, ast.ImportFrom):
                if node.module:
                    if any(node.module == f or node.module.startswith(f + ".") for f in forbidden_prefixes):
                        violations.append(f"{py_file.name}:{node.lineno} imports from '{node.module}'")

    assert not violations, f"Architectural boundary violated in core: {violations}"


def test_zero_golem_dependencies_in_core_dynamic():
    """Verify dynamically in a fresh Python process that importing core as a standalone engine

    does NOT load golem, golem.config, golem.engine, golem.cli, golem.renderer, or pluggy into sys.modules.
    """
    check_code = """
import sys
from pathlib import Path

# Standalone import test: simulate standalone packaging
sys.path.insert(0, str(Path("src/golem/plugins/apidoc").resolve()))
import core
from core import AsciiDocApi, ApiGenOptions

forbidden = ["golem.config", "golem.engine", "golem.cli", "golem.renderer", "pluggy", "golem"]
violations = [m for m in forbidden if m in sys.modules]
if violations:
    print(f"VIOLATIONS:{','.join(violations)}")
    sys.exit(1)
print("OK")
"""
    res = subprocess.run(
        [sys.executable, "-c", check_code],
        capture_output=True,
        text=True,
        cwd=str(Path(__file__).parent.parent),
    )
    assert res.returncode == 0, f"Dynamic import check failed: {res.stdout}\n{res.stderr}"
    assert "OK" in res.stdout


def test_asciidocapi_initialization():
    from golem.plugins.apidoc.core import ApiGenOptions, AsciiDocApi

    options = ApiGenOptions(docstring_style="google", depth="methods")
    api = AsciiDocApi(search_paths=["src"], options=options)
    assert api.options.docstring_style == "google"
    assert api.options.depth == "methods"
    assert "src" in [str(p) for p in api.search_paths]


def test_load_package_and_render_module(tmp_path):
    from golem.plugins.apidoc.core import AsciiDocApi

    # Create dummy package
    pkg_dir = tmp_path / "sample_pkg"
    pkg_dir.mkdir()
    (pkg_dir / "__init__.py").write_text(
        '''"""Sample package root docstring.

This package provides demo utilities.
"""

__version__ = "1.0.0"

def root_func(val: int) -> str:
    """Transform integer value to string.

    Args:
        val: Input number.

    Returns:
        String representation.
    """
    return str(val)
''',
        encoding="utf-8",
    )

    api = AsciiDocApi(search_paths=[str(tmp_path)])
    mod = api.load_package("sample_pkg")
    assert mod.name == "sample_pkg"

    from golem.plugins.apidoc.core.primitives import _nodes_to_adoc

    mod_blocks = api.render_module(mod)
    doc = _nodes_to_adoc(mod_blocks)
    assert "Sample package root docstring." in doc
    assert "== root_func" in doc or "=== root_func" in doc
    assert "def root_func(val: int) -> str:" in doc


def test_render_class_with_methods_and_docstrings(tmp_path):
    from golem.plugins.apidoc.core import AsciiDocApi

    pkg_dir = tmp_path / "class_pkg"
    pkg_dir.mkdir()
    (pkg_dir / "__init__.py").write_text(
        '''"""Class package."""

class Calculator:
    """A simple arithmetic calculator.

    Attributes:
        precision: Decimal precision places.
    """

    precision: int = 2

    def __init__(self, precision: int = 2) -> None:
        """Initialize calculator."""
        self.precision = precision

    def add(self, a: float, b: float) -> float:
        """Add two numbers.

        Args:
            a: First operand.
            b: Second operand.

        Returns:
            The sum of a and b.
        """
        return a + b

    @classmethod
    def standard(cls) -> "Calculator":
        """Create standard instance."""
        return cls(2)
''',
        encoding="utf-8",
    )

    api = AsciiDocApi(search_paths=[str(tmp_path)])
    cls_obj = api.resolve_symbol("class_pkg.Calculator")
    assert cls_obj is not None

    from golem.plugins.apidoc.core.primitives import _nodes_to_adoc

    rendered = _nodes_to_adoc(api.render_class(cls_obj))
    assert "class Calculator" in rendered
    assert "A simple arithmetic calculator." in rendered
    assert "def add(self, a: float, b: float) -> float:" in rendered
    assert "Add two numbers." in rendered
    assert "standard" in rendered


def test_render_symbol_depth(tmp_path):
    from golem.plugins.apidoc.core import AsciiDocApi

    pkg_dir = tmp_path / "depth_pkg"
    pkg_dir.mkdir()
    (pkg_dir / "__init__.py").write_text(
        '''
class Greeter:
    """Greeting class."""
    def say_hello(self, name: str) -> str:
        """Greet someone."""
        return f"Hello, {name}!"
''',
        encoding="utf-8",
    )

    api = AsciiDocApi(search_paths=[str(tmp_path)])
    # Render with summary depth
    from golem.plugins.apidoc.core.primitives import _nodes_to_adoc

    summary_doc = _nodes_to_adoc(api.render_symbol("depth_pkg.Greeter", depth="summary"))
    assert "class Greeter" in summary_doc
    assert "Greeting class." in summary_doc


def test_generate_package_docs(tmp_path):
    from golem.plugins.apidoc.core import AsciiDocApi

    pkg_dir = tmp_path / "multi_pkg"
    pkg_dir.mkdir()
    (pkg_dir / "__init__.py").write_text(
        '''"""Multi package root."""
def main_entry() -> None:
    pass
''',
        encoding="utf-8",
    )

    sub_dir = pkg_dir / "utils"
    sub_dir.mkdir()
    (sub_dir / "__init__.py").write_text(
        '''"""Utils submodule."""
def helper() -> bool:
    return True
''',
        encoding="utf-8",
    )

    api = AsciiDocApi(search_paths=[str(tmp_path)])
    docs = api.generate_package_docs("multi_pkg")
    assert isinstance(docs, dict)
    assert len(docs) >= 1
    assert any("multi_pkg" in k for k in docs.keys())
    for adoc_path, content in docs.items():
        assert adoc_path.endswith(".adoc")
        assert "golem.apidoc::" in content


def test_parameter_signature_variations(tmp_path):
    from golem.plugins.apidoc.core import AsciiDocApi

    pkg_dir = tmp_path / "sig_pkg"
    pkg_dir.mkdir()
    (pkg_dir / "__init__.py").write_text(
        '''
def complex_fn(pos1: int, /, normal: str, default_val: float = 3.14, *args: int, kw_only: bool = True, **kwargs: str) -> bool:
    """Function with comprehensive parameter kinds."""
    return True
''',
        encoding="utf-8",
    )

    api = AsciiDocApi(search_paths=[str(tmp_path)])
    func_obj = api.resolve_symbol("sig_pkg.complex_fn")
    from golem.plugins.apidoc.core.primitives import _nodes_to_adoc

    rendered = _nodes_to_adoc(api.render_function(func_obj))
    assert "pos1: int, /, normal: str" in rendered
    assert "*args: int" in rendered
    assert "kw_only: bool = True" in rendered
    assert "**kwargs: str" in rendered
    assert "-> bool:" in rendered


def test_async_and_decorators(tmp_path):
    from golem.plugins.apidoc.core import AsciiDocApi

    pkg_dir = tmp_path / "async_pkg"
    pkg_dir.mkdir()
    (pkg_dir / "__init__.py").write_text(
        '''
class AsyncWorker:
    @property
    def is_running(self) -> bool:
        """Check if worker is running."""
        return True

    @staticmethod
    async def fetch_data(url: str) -> str:
        """Fetch remote data asynchronously."""
        return "data"
''',
        encoding="utf-8",
    )

    api = AsciiDocApi(search_paths=[str(tmp_path)])
    cls_obj = api.resolve_symbol("async_pkg.AsyncWorker")
    from golem.plugins.apidoc.core.primitives import _nodes_to_adoc

    rendered = _nodes_to_adoc(api.render_class(cls_obj))
    assert "is_running" in rendered
    assert "@staticmethod" in rendered
    assert "async def fetch_data" in rendered


def test_docstring_styles(tmp_path):
    from golem.plugins.apidoc.core import ApiGenOptions, AsciiDocApi

    pkg_dir = tmp_path / "doc_pkg"
    pkg_dir.mkdir()
    (pkg_dir / "__init__.py").write_text(
        '''
def google_style(x: int) -> int:
    """Google style function.

    Args:
        x: An integer input.

    Returns:
        The incremented value.

    Raises:
        ValueError: If x is negative.
    """
    if x < 0:
        raise ValueError("negative")
    return x + 1

def numpy_style(y: float) -> float:
    """NumPy style function.

    Parameters
    ----------
    y : float
        Float input value.

    Returns
    -------
    float
        Doubled value.
    """
    return y * 2.0
''',
        encoding="utf-8",
    )

    api = AsciiDocApi(search_paths=[str(tmp_path)], options=ApiGenOptions(docstring_style="auto"))
    from golem.plugins.apidoc.core.primitives import _nodes_to_adoc

    g_rendered = _nodes_to_adoc(api.render_symbol("doc_pkg.google_style"))
    assert "Google style function." in g_rendered
    assert "An integer input." in g_rendered
    assert "incremented value" in g_rendered

    n_rendered = _nodes_to_adoc(api.render_symbol("doc_pkg.numpy_style"))
    assert "NumPy style function." in n_rendered


def test_get_asg_nodes_returns_list(tmp_path):
    from golem.plugins.apidoc.core import AsciiDocApi

    pkg_dir = tmp_path / "asg_func_pkg"
    pkg_dir.mkdir()
    (pkg_dir / "__init__.py").write_text(
        '''"""Math utilities."""
def add(a: int, b: int) -> int:
    """Add two integers.

    Args:
        a: First operand.
        b: Second operand.

    Returns:
        Sum of a and b.
    """
    return a + b
''',
        encoding="utf-8",
    )

    api = AsciiDocApi(search_paths=[str(tmp_path)])
    nodes = api.get_asg_nodes("asg_func_pkg.add")

    assert isinstance(nodes, list)
    assert len(nodes) >= 1
    assert any(n.name in ("section", "paragraph", "listing") for n in nodes)


def test_get_asg_nodes_structure(tmp_path):
    from golem.model import Node
    from golem.plugins.apidoc.core import AsciiDocApi

    pkg_dir = tmp_path / "asg_cls_pkg"
    pkg_dir.mkdir()
    (pkg_dir / "__init__.py").write_text(
        '''"""Class package."""
class Service:
    """A background worker service."""
    port: int = 8080
    """Port number."""

    def start(self) -> bool:
        """Start the worker."""
        return True
''',
        encoding="utf-8",
    )

    api = AsciiDocApi(search_paths=[str(tmp_path)])
    all_nodes = api.get_asg_nodes("asg_cls_pkg.Service", depth="all")
    assert isinstance(all_nodes, list)
    assert len(all_nodes) >= 1
    for node in all_nodes:
        assert isinstance(node, Node)
        assert hasattr(node, "name")


def test_get_asg_nodes_missing_symbol_warning(tmp_path):
    from asciidoctrine.nodes import Admonition
    from golem.model import Node
    from golem.plugins.apidoc.core import AsciiDocApi

    api = AsciiDocApi(search_paths=[str(tmp_path)])
    nodes = api.get_asg_nodes("nonexistent_pkg_xyz.missing_symbol")
    assert len(nodes) == 1
    assert isinstance(nodes[0], Node)
    assert isinstance(nodes[0], Admonition)
    assert nodes[0].variant == "warning"
    assert "Could not resolve target" in str(nodes[0].blocks[0].inlines[0].value)


def test_get_asg_nodes_heading_level_offset(tmp_path):
    from golem.plugins.apidoc.core import AsciiDocApi

    pkg_dir = tmp_path / "asg_offset_pkg"
    pkg_dir.mkdir()
    (pkg_dir / "__init__.py").write_text(
        '''"""Offset test package."""
def compute() -> None:
    """Compute something."""
    pass
''',
        encoding="utf-8",
    )

    api = AsciiDocApi(search_paths=[str(tmp_path)])
    base_nodes = api.get_asg_nodes("asg_offset_pkg.compute", heading_level_offset=0)
    offset_nodes = api.get_asg_nodes("asg_offset_pkg.compute", heading_level_offset=1)

    assert isinstance(base_nodes, list)
    assert isinstance(offset_nodes, list)
    base_section = next((n for n in base_nodes if n.name == "section"), None)
    offset_section = next((n for n in offset_nodes if n.name == "section"), None)
    if base_section and offset_section:
        assert getattr(offset_section, "level", 0) == getattr(base_section, "level", 0) + 1


def test_get_asg_nodes_collapses_long_docstring_into_details(tmp_path):
    """Long docstrings are rendered inline (no collapse) — source-drawer fold remains separate."""
    from golem.plugins.apidoc.core import AsciiDocApi

    pkg_dir = tmp_path / "collapse_pkg"
    pkg_dir.mkdir()
    # Docstring with 25 non-empty content rows (previously would have been collapsed)
    docstring_lines = "\n\n".join(f"    Row {i}." for i in range(1, 26))
    (pkg_dir / "__init__.py").write_text(
        f'"""Collapse fixture."""\n\ndef long_description() -> None:\n    """\n{docstring_lines}\n    """\n    return None\n',
        encoding="utf-8",
    )

    api = AsciiDocApi(search_paths=[str(tmp_path)])
    nodes = api.get_asg_nodes("collapse_pkg.long_description")
    section = next((n for n in nodes if getattr(n, "name", "") == "section"), None)
    assert section is not None, "Expected a typed Section node for the function"
    blocks = list(getattr(section, "blocks", None) or [])
    doc_blocks = blocks[1:]  # Skip the leading signature listing block.
    assert doc_blocks, "Expected docstring blocks after the signature listing"
    # No collapsible wrapper: all blocks passed through unchanged
    assert not any(getattr(b, "name", "") == "collapsible" for b in doc_blocks), (
        "Long docstrings must NOT be wrapped in a collapsible element anymore"
    )
    # Verify the docstring text appears directly (as Paragraph blocks)
    para_blocks = [b for b in doc_blocks if getattr(b, "name", "") == "paragraph"]
    assert len(para_blocks) > 0, "Expected paragraph blocks from the docstring content"
    # Check first paragraph contains some content
    first_para = para_blocks[0]
    first_text = "".join(inlines.value if hasattr(inlines, "value") else str(inlines) for inlines in first_para.inlines)
    assert len(first_text) > 0, "Expected first paragraph to have content"


def test_get_asg_nodes_does_not_collapse_short_docstring(tmp_path):
    """Docstrings within the row threshold pass through uncollapsed."""

    from golem.plugins.apidoc.core import AsciiDocApi

    pkg_dir = tmp_path / "short_doc_pkg"
    pkg_dir.mkdir()
    (pkg_dir / "__init__.py").write_text(
        '"""Short fixture."""\n\ndef brief() -> None:\n    """One row only."""\n    return None\n',
        encoding="utf-8",
    )

    api = AsciiDocApi(search_paths=[str(tmp_path)])
    nodes = api.get_asg_nodes("short_doc_pkg.brief")
    section = next((n for n in nodes if getattr(n, "name", "") == "section"), None)
    assert section is not None
    blocks = list(getattr(section, "blocks", None) or [])
    doc_blocks = blocks[1:]
    assert doc_blocks
    assert all(getattr(b, "name", "") != "collapsible" for b in doc_blocks)
    assert any(getattr(b, "name", "") == "paragraph" for b in doc_blocks)


def test_docstring_rot_detected_against_signature(tmp_path):
    """Docstrings declaring parameters absent from the code signature raise drift warnings."""
    from golem.plugins.apidoc.core import ApiGenOptions, AsciiDocApi

    pkg_dir = tmp_path / "rot_pkg"
    pkg_dir.mkdir()
    (pkg_dir / "__init__.py").write_text(
        '"""Rot fixture."""\n\ndef compute(x: int) -> int:\n'
        '    """Compute x.\n\n'
        "    Args:\n"
        "        x: The input.\n"
        "        ghost: Phantom parameter.\n\n"
        "    Returns:\n"
        "        The result.\n"
        '    """\n'
        "    return int(x)\n",
        encoding="utf-8",
    )

    api = AsciiDocApi(search_paths=[str(tmp_path)], options=ApiGenOptions(docstring_style="google"))
    fn = api.load_package("rot_pkg").functions["compute"]
    parsed = api._parse_docstring(api._raw_docstring(fn.docstring))
    warnings = api._docstring_rot_warnings(fn, parsed)
    assert any("ghost" in warning for warning in warnings), warnings


def test_function_node_warns_on_docstring_rot(tmp_path, caplog):
    """The function node pipeline emits a documentation drift warning for stale docstrings."""
    import logging

    from asciidoctrine.nodes import Section
    from golem.model import Node
    from golem.plugins.apidoc.core import ApiGenOptions, AsciiDocApi

    pkg_dir = tmp_path / "rot_warn_pkg"
    pkg_dir.mkdir()
    (pkg_dir / "__init__.py").write_text(
        '"""Rot warn fixture."""\n\ndef compute(x: int) -> int:\n'
        '    """Compute x.\n\n'
        "    Args:\n"
        "        x: The input.\n"
        "        ghost: Phantom parameter.\n\n"
        "    Returns:\n"
        "        The result.\n"
        '    """\n'
        "    return int(x)\n",
        encoding="utf-8",
    )

    api = AsciiDocApi(search_paths=[str(tmp_path)], options=ApiGenOptions(docstring_style="google"))
    fn = api.load_package("rot_warn_pkg").functions["compute"]
    with caplog.at_level(logging.WARNING, logger="golem.plugins.apidoc"):
        section = api._function_node(fn, "all", 2)
    assert isinstance(section, Section)
    assert isinstance(section, Node)
    messages = [record.message for record in caplog.records if "Documentation drift detected" in record.message]
    assert any("ghost" in message for message in messages), messages


def test_function_node_source_drawer_in_sidebar_option(tmp_path):
    """source_drawers_in_sidebars option controls source drawer sidebar placement."""
    from asciidoctrine.nodes import Sidebar
    from golem.plugins.apidoc.core import ApiGenOptions, AsciiDocApi

    pkg_dir = tmp_path / "source_opt_pkg"
    pkg_dir.mkdir()
    (pkg_dir / "__init__.py").write_text(
        '"""Source opt fixture."""\n\ndef compute(x: int) -> int:\n    """Compute x.\n    """\n    return int(x)\n',
        encoding="utf-8",
    )

    api_default = AsciiDocApi(
        search_paths=[str(tmp_path)],
        options=ApiGenOptions(docstring_style="google"),
    )
    fn_default = api_default.load_package("source_opt_pkg").functions["compute"]
    section_default = api_default._function_node(fn_default, "all", 2)
    assert not any(isinstance(b, Sidebar) and b.attributes.get("role") == "sidebar-track" for b in section_default.blocks), (
        "source drawer must render in prose flow when source_drawers_in_sidebars is unset (default False)"
    )
    assert any(getattr(b, "kind", "") == "source-drawer" for b in section_default.blocks)

    api = AsciiDocApi(
        search_paths=[str(tmp_path)],
        options=ApiGenOptions(docstring_style="google", source_drawers_in_sidebars=True),
    )
    fn = api.load_package("source_opt_pkg").functions["compute"]
    section = api._function_node(fn, "all", 2)
    assert any(isinstance(b, Sidebar) and b.attributes.get("role") == "sidebar-track" for b in section.blocks), (
        "source drawer must render in sidebar-track when source_drawers_in_sidebars is True"
    )

    api_off = AsciiDocApi(
        search_paths=[str(tmp_path)],
        options=ApiGenOptions(docstring_style="google", source_drawers_in_sidebars=False),
    )
    fn_off = api_off.load_package("source_opt_pkg").functions["compute"]
    section_off = api_off._function_node(fn_off, "all", 2)
    assert any(getattr(b, "kind", "") == "source-drawer" for b in section_off.blocks)
    assert not any(isinstance(b, Sidebar) and b.attributes.get("role") == "sidebar-track" for b in section_off.blocks)


def test_generate_all_docs_loads_intersphinx_inventory(monkeypatch, tmp_path):
    """generate_all_docs merges fetched intersphinx inventories into the link map."""
    from golem.plugins.apidoc.core import AsciiDocApi
    from golem.plugins.apidoc.core import intersphinx as intersphinx_module

    pkg_dir = tmp_path / "all_docs_pkg"
    pkg_dir.mkdir()
    (pkg_dir / "__init__.py").write_text('"""All docs fixture."""\n', encoding="utf-8")

    inventory = {
        "pathlib.Path": {
            "domain": "py",
            "type": "class",
            "priority": "1",
            "uri": "https://docs.python.org/3/library/pathlib.html#pathlib.Path",
            "display": "Path",
        },
    }

    def fake_fetch(url, cache_dir=None, timeout=30, cache_ttl=86400):
        return inventory, None

    monkeypatch.setattr(intersphinx_module, "fetch_objects_inv", fake_fetch)

    api = AsciiDocApi(search_paths=[str(tmp_path)])
    docs = api.generate_all_docs(
        packages=["all_docs_pkg"],
        output_dir=tmp_path / "out",
        search_paths=[str(tmp_path)],
        intersphinx_mapping={"python": ("https://docs.python.org/3", "")},
    )

    assert docs["index.adoc"]
    assert "pathlib.Path" in api.intersphinx_inventory


def test_load_package_raises_when_loaded_object_is_not_a_module(monkeypatch, tmp_path):
    """load_package raises a TypeError when the loader resolves a non-module."""
    from golem.plugins.apidoc.core import AsciiDocApi

    api = AsciiDocApi(search_paths=[str(tmp_path)])
    monkeypatch.setattr(api._loader, "load", lambda name: "not-a-module")

    with pytest.raises(TypeError):
        api.load_package("whatever_module")


def test_render_symbol_unsupported_type_raises():
    """render_symbol raises a TypeError for unsupported symbol kinds."""
    from golem.plugins.apidoc.core import AsciiDocApi

    api = AsciiDocApi(search_paths=["src"])
    api.resolve_symbol = lambda symbol_path: object()

    with pytest.raises(TypeError):
        api.render_symbol("whatever.Symbol")


def test_generate_package_docs_full_format_renders_submodules(tmp_path):
    """generate_package_docs with format="full" emits one adoc per submodule."""
    from golem.plugins.apidoc.core import AsciiDocApi

    subpkg_dir = tmp_path / "subpkg"
    subpkg_dir.mkdir()
    (subpkg_dir / "__init__.py").write_text('"""Sub package."""\n', encoding="utf-8")
    (subpkg_dir / "child.py").write_text(
        '"""Child module."""\n\n\ndef child_func() -> None:\n    """Child func."""\n',
        encoding="utf-8",
    )

    api = AsciiDocApi(search_paths=[str(tmp_path)])
    docs = api.generate_package_docs("subpkg", format="full")

    assert "subpkg/index.adoc" in docs
    assert "subpkg/child.adoc" in docs


def test_generate_package_docs_macro_format_renders_submodules(tmp_path):
    """generate_package_docs with format="macro" emits one macro call per module."""
    from golem.plugins.apidoc.core import AsciiDocApi

    subpkg_dir = tmp_path / "subpkg"
    subpkg_dir.mkdir()
    (subpkg_dir / "__init__.py").write_text('"""Sub package."""\n', encoding="utf-8")
    (subpkg_dir / "child.py").write_text('"""Child module."""\n', encoding="utf-8")

    api = AsciiDocApi(search_paths=[str(tmp_path)])
    docs = api.generate_package_docs("subpkg")

    assert docs == {
        "subpkg/index.adoc": "= Subpkg\n:nav_title: Subpkg\n\ngolem.apidoc::subpkg[depth=all]\n",
        "subpkg/child.adoc": "golem.apidoc::subpkg.child[depth=all]\n",
    }


def test_decorator_names_fall_back_to_source():
    """_decorator_names falls back to source parsing when decorators are absent."""
    from types import SimpleNamespace

    from golem.plugins.apidoc.core import AsciiDocApi

    source = "@dataclass\n@some.module.thing\nclass Foo:\n    pass\n"
    obj = SimpleNamespace(source=source)
    names = AsciiDocApi._decorator_names(obj)
    assert "dataclass" in names
    assert "thing" in names


def test_is_async_falls_back_to_source():
    """_is_async falls back to source parsing when labels are unavailable."""
    from types import SimpleNamespace

    from golem.plugins.apidoc.core import AsciiDocApi

    class _RaisingLabels:
        @property
        def labels(self):
            raise RuntimeError("boom")

    obj = SimpleNamespace(labels=_RaisingLabels(), source="async def fetch() -> None:\n    ...")
    assert AsciiDocApi._is_async(obj) is True

    plain = SimpleNamespace(source="def fetch() -> None:\n    ...")
    assert AsciiDocApi._is_async(plain) is False


def test_generate_all_docs_includes_member_index(tmp_path):
    """generate_all_docs emits module docs plus a member index page."""
    from golem.plugins.apidoc.core import AsciiDocApi

    pkg_dir = tmp_path / "all_docs_pkg"
    pkg_dir.mkdir()
    (pkg_dir / "__init__.py").write_text(
        '"""All docs fixture."""\n\n\nclass Widget:\n    """A widget."""\n',
        encoding="utf-8",
    )

    api = AsciiDocApi(search_paths=[str(tmp_path)])
    docs = api.generate_all_docs(
        packages=["all_docs_pkg"],
        output_dir=tmp_path / "out",
        search_paths=[str(tmp_path)],
    )

    assert "all_docs_pkg.adoc" in docs
    assert "index.adoc" in docs
    assert isinstance(docs["index.adoc"], str)
    assert "= API Member Index" in docs["index.adoc"]


def test_generate_all_docs_full_format_emits_hand_rolled_docs(tmp_path):
    """generate_all_docs with format="full" emits hand-rolled AsciiDoc source."""
    from golem.plugins.apidoc.core import AsciiDocApi

    pkg_dir = tmp_path / "all_docs_pkg"
    pkg_dir.mkdir()
    (pkg_dir / "__init__.py").write_text(
        '"""All docs fixture."""\n\n\nclass Widget:\n    """A widget."""\n',
        encoding="utf-8",
    )

    api = AsciiDocApi(search_paths=[str(tmp_path)])
    docs = api.generate_all_docs(
        packages=["all_docs_pkg"],
        output_dir=tmp_path / "out",
        search_paths=[str(tmp_path)],
        format="full",
    )

    assert "all_docs_pkg.adoc" in docs
    assert "index.adoc" in docs
    assert "Widget" in docs["all_docs_pkg.adoc"]


def test_unwrap_member_returns_alias_when_target_unresolvable():
    """_unwrap_member keeps an alias whose target cannot be resolved."""
    import griffe

    from golem.plugins.apidoc.core import AsciiDocApi

    alias = griffe.Alias(name="Broken", target="golem.no_such_module.NoSuch")
    api = AsciiDocApi(search_paths=["src"])
    assert api._unwrap_member(alias) is alias


def test_base_names_ignores_unresolvable_bases():
    """_base_names tolerates objects whose bases cannot be inspected."""
    from golem.plugins.apidoc.core import AsciiDocApi

    class _RaisingBases:
        @property
        def bases(self):
            raise RuntimeError("boom")

    assert AsciiDocApi._base_names(_RaisingBases()) == set()


def test_docstring_pills_none_returns_empty():
    """_docstring_pills returns no pills when there is no parsed document."""
    from golem.plugins.apidoc.core import AsciiDocApi

    assert AsciiDocApi._docstring_pills(None) == []


def test_symbol_glyph_module_kind_returns_none():
    """_symbol_glyph returns no glyph for module-like objects."""
    from types import SimpleNamespace

    from golem.plugins.apidoc.core import AsciiDocApi

    assert AsciiDocApi._symbol_glyph(SimpleNamespace(kind="module")) is None


def test_symbol_glyph_typeddict_class_uses_type_glyph():
    """_symbol_glyph maps a TypedDict subclass to the 'Type' glyph."""
    from golem.plugins.apidoc.core import AsciiDocApi

    class _TypedDict:
        kind = "class"
        bases = ("TypedDict",)

    assert AsciiDocApi._symbol_glyph(_TypedDict())["label"] == "Type"


def test_relative_html_path_same_directory():
    """_relative_html_path returns a same-directory relative html path."""
    from golem.plugins.apidoc.core import AsciiDocApi

    assert AsciiDocApi._relative_html_path("golem.plugins.Foo", "golem.plugins.bar.Baz") == "bar/Baz.html"


def test_relative_html_path_up_one_level():
    """_relative_html_path walks up when the target lives in another package."""
    from golem.plugins.apidoc.core import AsciiDocApi

    assert AsciiDocApi._relative_html_path("golem.plugins.Foo", "golem.other.Bar") == "../other/Bar.html"


def test_relative_html_path_module_page_target():
    """_relative_html_path returns just the module filename for module pages."""
    from golem.plugins.apidoc.core import AsciiDocApi

    assert AsciiDocApi._relative_html_path("golem.mod.Foo", "golem.mod") == "mod.html"


def test_link_target_imported_without_resolvable_target():
    """_link_target falls back to the member path when no alias target resolves."""
    from types import SimpleNamespace

    from golem.plugins.apidoc.core import AsciiDocApi

    member = SimpleNamespace(is_imported=True, name="Foo", path="pkg.Foo")
    result = AsciiDocApi._link_target(member, "golem.plugins")
    assert "#foo" in result


def test_apidoc_resolves_modules_with_multihop_external_reexports():
    """Modules importing external symbols re-exported within the package render cleanly."""
    from pathlib import Path

    from golem.plugins.apidoc.core import ApiGenOptions, AsciiDocApi

    src_root = Path(__file__).resolve().parent.parent / "src"
    api = AsciiDocApi(search_paths=[str(src_root)], options=ApiGenOptions(depth="all"))

    for target in (
        "golem.plugins.index_glossary",
        "golem.plugins.apidoc",
        "golem.plugins.apidoc.core.docstrings",
    ):
        nodes = api.get_asg_nodes(target)
        warnings = [
            n
            for n in nodes
            if getattr(n, "variant", None) == "warning" and "Could not resolve target" in getattr(n, "plain_text", "")
        ]
        assert warnings == [], f"Unexpected warning for {target}: {[w.plain_text for w in warnings]}"


def test_build_link_map_follows_multihop_external_aliases_and_uses_intersphinx(tmp_path):
    """Two-hop re-exports to external packages skip broken local links and honor intersphinx."""
    from golem.plugins.apidoc.core import ApiGenOptions, AsciiDocApi

    pkg = tmp_path / "demo_pkg"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "reexport.py").write_text("from ext_lib.types import ExtSym\n", encoding="utf-8")
    (pkg / "consumer.py").write_text(
        "from demo_pkg.reexport import ExtSym\n\ndef use(x: ExtSym) -> None:\n    pass\n",
        encoding="utf-8",
    )

    api = AsciiDocApi(search_paths=[str(tmp_path)], options=ApiGenOptions(depth="all"))
    consumer = api.resolve_symbol("demo_pkg.consumer")
    link_map_no_inv = api._build_link_map(consumer)
    assert "ExtSym" not in link_map_no_inv

    api_inv = AsciiDocApi(search_paths=[str(tmp_path)], options=ApiGenOptions(depth="all"))
    api_inv.intersphinx_inventory = {
        "ext_lib.types.ExtSym": {
            "domain": "py",
            "type": "class",
            "uri": "https://example.invalid/ext_lib.html#ExtSym",
            "display": "ExtSym",
        }
    }
    consumer_inv = api_inv.resolve_symbol("demo_pkg.consumer")
    link_map_inv = api_inv._build_link_map(consumer_inv)
    assert link_map_inv["ExtSym"]["target"] == "https://example.invalid/ext_lib.html#ExtSym"


def test_link_target_and_short_description_survive_alias_resolution_errors():
    """Unresolvable or cyclic Griffe aliases never crash _link_target() or _short_description()."""
    from types import SimpleNamespace

    import griffe

    from golem.plugins.apidoc.core import AsciiDocApi
    from golem.plugins.apidoc.core.primitives import _short_description

    class BrokenAlias:
        is_imported = True
        name = "Broken"
        path = "pkg.consumer.Broken"
        target_path = "pkg.missing.Broken"

        @property
        def target(self):
            raise griffe.AliasResolutionError(self)  # type: ignore[arg-type]

        @property
        def docstring(self):
            raise griffe.AliasResolutionError(self)  # type: ignore[arg-type]

    class MultiHopBrokenAlias(BrokenAlias):
        target_path = "pkg.reexport.Broken"
        modules_collection = SimpleNamespace(
            get_member=lambda p: SimpleNamespace(target_path="pkg.terminal.Broken", modules_collection=None)
        )

    class CyclicAlias:
        is_imported = True
        name = "Loop"
        path = "pkg.a.Loop"
        target_path = "pkg.b.Loop"

        @property
        def target(self):
            raise griffe.CyclicAliasError(["pkg.a.Loop", "pkg.b.Loop"])

        @property
        def docstring(self):
            raise griffe.CyclicAliasError(["pkg.a.Loop", "pkg.b.Loop"])

    assert AsciiDocApi._link_target(BrokenAlias(), "pkg.consumer") == "missing.html#broken"
    assert AsciiDocApi._link_target(MultiHopBrokenAlias(), "pkg.consumer") == "terminal.html#broken"
    assert _short_description(BrokenAlias()) == ""
    assert AsciiDocApi._link_target(CyclicAlias(), "pkg.a") == "b.html#loop"
    assert _short_description(CyclicAlias()) == ""


def test_resolve_alias_target_path_terminates_on_cycle_and_alias_errors():
    """_resolve_alias_target_path handles synthesized wrapper cycles and alias lookup errors."""
    from types import SimpleNamespace

    import griffe

    from golem.plugins.apidoc.core.symbols import SymbolsMixin

    # Fresh wrapper objects on every get_member call ensure termination relies on target_path, not id().
    targets = {"pkg.a.Loop": "pkg.b.Loop", "pkg.b.Loop": "pkg.a.Loop"}
    col = SimpleNamespace(get_member=lambda p: SimpleNamespace(target_path=targets[p], modules_collection=col))
    start = SimpleNamespace(target_path="pkg.b.Loop", modules_collection=col)
    assert SymbolsMixin._resolve_alias_target_path(start) == "pkg.a.Loop"

    err_alias = SimpleNamespace(
        target_path="pkg.ext_mod.Sym",
        modules_collection=SimpleNamespace(
            get_member=lambda _p: (_ for _ in ()).throw(griffe.AliasResolutionError(start))  # type: ignore[arg-type]
        ),
    )
    assert SymbolsMixin._resolve_alias_target_path(err_alias) == "pkg.ext_mod.Sym"

    cyc_alias = SimpleNamespace(
        target_path="pkg.cyc_mod.Sym",
        modules_collection=SimpleNamespace(
            get_member=lambda _p: (_ for _ in ()).throw(griffe.CyclicAliasError(["pkg.cyc_mod.Sym"]))
        ),
    )
    assert SymbolsMixin._resolve_alias_target_path(cyc_alias) == "pkg.cyc_mod.Sym"


def test_description_list_without_items_returns_empty():
    """_description_list returns no nodes when the list has no items."""
    from types import SimpleNamespace

    from golem.plugins.apidoc.core import AsciiDocApi

    assert AsciiDocApi._description_list(SimpleNamespace(items=[]), [], 2) == []


def test_description_list_uses_plain_item_without_entry():
    """_description_list keeps items that no semantic entry claims verbatim."""
    from types import SimpleNamespace

    from golem.plugins.apidoc.core import AsciiDocApi

    item = SimpleNamespace(terms=[], blocks=[])
    result = AsciiDocApi._description_list(SimpleNamespace(items=[item]), [], 2)
    assert len(result) == 1


def test_description_blocks_uses_item_blocks():
    """_description_blocks prefers the item's own parsed blocks."""
    from types import SimpleNamespace

    from golem.plugins.apidoc.core import AsciiDocApi

    item = SimpleNamespace(blocks=["block"])
    entry = SimpleNamespace(description="ignored", default=None)
    assert AsciiDocApi._description_blocks(item, entry, 2) == ["block"]


def test_description_blocks_uses_entry_default():
    """_description_blocks falls back to the entry default when description is empty."""
    from types import SimpleNamespace

    from golem.plugins.apidoc.core import AsciiDocApi
    from asciidoctrine.nodes import Paragraph

    item = SimpleNamespace(blocks=None)
    entry = SimpleNamespace(description="", default=3)
    result = AsciiDocApi._description_blocks(item, entry, 2)
    assert isinstance(result, list) and len(result) == 1
    assert isinstance(result[0], Paragraph)


def test_build_source_nodes_empty_code_returns_empty():
    """_build_source_nodes returns no nodes for empty source."""
    from types import SimpleNamespace

    from golem.plugins.apidoc.core import AsciiDocApi

    assert AsciiDocApi._build_source_nodes("", SimpleNamespace()) == []


def test_build_source_nodes_flags_interactive():
    """_build_source_nodes flags interactive example listings with a role."""
    from types import SimpleNamespace

    from asciidoctrine.nodes import Listing
    from golem.plugins.apidoc.core import AsciiDocApi

    example = SimpleNamespace(language="python", attributes={}, is_interactive=True)
    result = AsciiDocApi._build_source_nodes("print()", example)
    assert len(result) == 1
    assert isinstance(result[0], Listing)
    assert result[0].attributes.get("role") == "interactive"


def test_build_source_nodes_merges_example_attributes():
    """_build_source_nodes merges example attributes into the listing."""
    from types import SimpleNamespace

    from golem.plugins.apidoc.core import AsciiDocApi

    example = SimpleNamespace(language="bash", attributes={"id": "ex-1"}, is_interactive=False)
    result = AsciiDocApi._build_source_nodes("echo hi", example)
    assert len(result) == 1
    assert result[0].attributes.get("id") == "ex-1"
    assert result[0].attributes.get("language") == "bash"


def test_build_example_sidebars_skips_empty_examples():
    """_build_example_sidebars skips examples that produce no blocks."""
    from types import SimpleNamespace

    from golem.plugins.apidoc.core import AsciiDocApi

    sidebars = AsciiDocApi._build_example_sidebars([SimpleNamespace(content="")], 2)
    assert sidebars == []


def test_build_example_sidebars_returns_sidebar_per_example():
    """_build_example_sidebars builds one sidebar per non-empty example."""
    from types import SimpleNamespace

    from asciidoctrine.nodes import Sidebar
    from golem.plugins.apidoc.core import AsciiDocApi

    examples = [
        SimpleNamespace(code="print()", language="python", attributes={}, is_interactive=False),
        SimpleNamespace(code="", language="python", attributes={}, is_interactive=False),
    ]
    sidebars = AsciiDocApi._build_example_sidebars(examples, 2)
    assert len(sidebars) == 1
    assert isinstance(sidebars[0], Sidebar)


def test_deprecated_block_nodes_skips_deprecated_admonition_children():
    """_deprecated_block_nodes skips children already carrying deprecation labels."""
    from types import SimpleNamespace

    from asciidoctrine.nodes import Admonition
    from golem.plugins.apidoc.core import AsciiDocApi

    block = SimpleNamespace(
        blocks=[SimpleNamespace(name="paragraph"), SimpleNamespace(name="admonition")],
    )
    doc = SimpleNamespace(deprecated=SimpleNamespace(version="1.2"))
    result = AsciiDocApi._deprecated_block_nodes(block, doc, 2)
    admon = result[0]
    assert isinstance(admon, Admonition)
    assert admon.variant == "note"
    assert len(admon.blocks) == 2


def test_deprecated_block_nodes_defaults_to_plain_label():
    """_deprecated_block_nodes falls back to a plain deprecation label."""
    from types import SimpleNamespace

    from asciidoctrine.nodes import Admonition
    from golem.plugins.apidoc.core import AsciiDocApi

    block = SimpleNamespace(blocks=[])
    doc = SimpleNamespace(deprecated=None)
    result = AsciiDocApi._deprecated_block_nodes(block, doc, 2)
    admon = result[0]
    assert isinstance(admon, Admonition)
    assert admon.blocks[0].inlines[0].value == "Deprecated"


def test_docstring_attribute_nodes_emits_version_and_experimental_notices():
    """_docstring_attribute_nodes emits version_added/version_changed/experimental nodes."""
    from types import SimpleNamespace

    from golem.plugins.apidoc.core import AsciiDocApi

    doc = SimpleNamespace(
        version_added=SimpleNamespace(version="2.0"),
        version_changed=[SimpleNamespace(version="3.0")],
        is_experimental=True,
    )
    result = AsciiDocApi._docstring_attribute_nodes(doc, 2)
    assert isinstance(result, list)


def test_type_info_inlines_empty_type_returns_empty_text():
    """_type_info_inlines returns an empty text node for empty type names."""
    from asciidoctrine.nodes import Text
    from golem.plugins.apidoc.core import AsciiDocApi

    result = AsciiDocApi._type_info_inlines("")
    assert len(result) == 1
    assert isinstance(result[0], Text)
    assert result[0].value == ""


def test_type_info_inlines_resolves_popover_with_external_link():
    """_type_info_inlines resolves a linked type into a popover ref with kind label."""
    from asciidoctrine.nodes import Text
    from golem.plugins.apidoc.core import AsciiDocApi

    link_map = {
        "Foo": {"target": "https://example.com/foo.html#foo", "kind": "Class", "description": "A foo"},
    }
    result = AsciiDocApi._type_info_inlines("Foo", link_map=link_map)
    assert len(result) == 2
    ref = result[0]
    assert ref.attributes.get("role") == "type-popover external"
    assert "A foo" in ref.attributes.get("popover_title", "")
    assert isinstance(result[1], Text)
    assert "Class" in result[1].value


def test_type_info_inlines_unresolved_type_returns_plain_text():
    """_type_info_inlines falls back to plain text for unknown types."""
    from asciidoctrine.nodes import Text
    from golem.plugins.apidoc.core import AsciiDocApi

    result = AsciiDocApi._type_info_inlines("Missing")
    assert len(result) == 1
    assert isinstance(result[0], Text)
    assert result[0].value == "Missing"


def test_type_listings_empty_type_returns_empty_list():
    """_type_listings returns no listings for empty type names."""
    from golem.plugins.apidoc.core import AsciiDocApi

    assert AsciiDocApi._type_listings("") == []


def test_type_listings_unresolved_returns_plain_listing():
    """_type_listings falls back to a plain source listing when unresolved."""
    from asciidoctrine.nodes import Listing
    from golem.plugins.apidoc.core import AsciiDocApi

    result = AsciiDocApi._type_listings("Foo", link_map={})
    assert len(result) == 1
    assert isinstance(result[0], Listing)


def test_build_parameter_table_renders_typed_rows():
    """_build_parameter_table emits a header row plus one row per entry."""
    from types import SimpleNamespace

    from asciidoctrine.nodes import Table
    from golem.plugins.apidoc.core import AsciiDocApi

    item = SimpleNamespace(terms=[], blocks=None)
    entry = SimpleNamespace(name="x", type_name="int", description="desc", default=None)
    result = AsciiDocApi._build_parameter_table([item], [entry], 2, 1, link_map=None)
    assert len(result) == 1
    table = result[0]
    assert isinstance(table, Table)
    rows = list(getattr(table, "rows", None) or [])
    assert len(rows) == 2
    header = list(getattr(rows[0], "cells", None) or [])
    assert len(header) == 3
    data = list(getattr(rows[1], "cells", None) or [])
    assert len(data) == 3
    name_cell = data[0]
    assert len(getattr(name_cell, "blocks", None) or []) == 1


def test_build_description_item_without_entry_keeps_plain_item():
    """_build_description_item keeps an unclaimed item verbatim."""
    from types import SimpleNamespace

    from golem.plugins.apidoc.core import AsciiDocApi

    item = SimpleNamespace(terms=[], blocks=[])
    result = AsciiDocApi._build_description_item(item, None, 2)
    assert len(result.blocks) == 0


def test_build_description_item_with_entry_builds_term_and_blocks():
    """_build_description_item builds a typed term plus description blocks."""
    from types import SimpleNamespace

    from asciidoctrine.nodes import Paragraph
    from golem.plugins.apidoc.core import AsciiDocApi

    item = SimpleNamespace(terms=[], blocks=None)
    entry = SimpleNamespace(name="x", type_name="int", description="", default=5)
    result = AsciiDocApi._build_description_item(item, entry, 2)
    assert len(result.terms) == 1
    assert len(result.blocks) == 1
    assert isinstance(result.blocks[0], Paragraph)


def test_description_list_from_items_empty_returns_empty():
    """_description_list_from_items returns no nodes when there are no items."""
    from types import SimpleNamespace

    from golem.plugins.apidoc.core import AsciiDocApi

    assert AsciiDocApi._description_list_from_items(SimpleNamespace(), [], [], 2) == []


def test_description_list_from_items_pairs_item_and_entry():
    """_description_list_from_items pairs items with semantic entries positionally."""
    from types import SimpleNamespace

    from golem.plugins.apidoc.core import AsciiDocApi

    items = [SimpleNamespace(terms=[], blocks=None)]
    entries = [SimpleNamespace(name="x", type_name="int", description="", default=5)]
    result = AsciiDocApi._description_list_from_items(SimpleNamespace(), items, entries, 2)
    assert len(result) == 1


def test_type_listings_resolved_type_uses_popover_ref():
    """_type_listings wraps a resolved type name in a popover Ref when linked."""
    from asciidoctrine.nodes import Ref
    from golem.plugins.apidoc.core import AsciiDocApi

    link_map = {
        "Foo": {"target": "https://example.com/foo.html#foo", "kind": "Class", "description": "A foo"},
    }
    result = AsciiDocApi._type_listings("Foo", link_map=link_map)
    assert len(result) == 1
    para = result[0]
    assert para.name == "paragraph"
    ref = para.inlines[0]
    assert isinstance(ref, Ref)
    assert ref.attributes.get("role") == "type-popover external"
    popover_title = ref.attributes.get("popover_title", "")
    assert "Class: Foo" in popover_title
    assert "A foo" in popover_title
    assert "External link" in popover_title


def test_list_blocks_from_section_without_entries_returns_empty():
    """_list_blocks_from_section skips sections whose semantic model has no entries."""
    from types import SimpleNamespace

    from asciidoctrine.nodes import Paragraph
    from golem.plugins.apidoc.core import AsciiDocApi

    block = Paragraph(inlines=[])
    block.attributes = {"role": "parameters"}
    doc = SimpleNamespace(parameters=None, attributes=None)
    assert AsciiDocApi._list_blocks_from_section(block, doc, 2) == []


def test_list_blocks_from_section_without_dlists_returns_empty():
    """_list_blocks_from_section skips typed lists that carry no description lists."""
    from types import SimpleNamespace

    from asciidoctrine.nodes import Paragraph
    from golem.plugins.apidoc.core import AsciiDocApi

    block = Paragraph(inlines=[])
    block.attributes = {"role": "parameters"}
    doc = SimpleNamespace(parameters=[SimpleNamespace()], attributes=None)
    assert AsciiDocApi._list_blocks_from_section(block, doc, 2) == []


def test_example_blocks_from_section_falls_back_to_listing_value():
    """_example_blocks_from_section falls back to the raw listing value when inlines are empty."""
    from asciidoctrine.nodes import Listing
    from golem.plugins.apidoc.core import AsciiDocApi

    listing = Listing()
    listing.inlines = []
    listing.value = "print('hello')"
    listing.attributes = {"language": "python"}
    sidebars = AsciiDocApi._example_blocks_from_section(listing, None, 2)
    assert len(sidebars) == 1


def test_description_blocks_without_description_or_default_returns_empty():
    """_description_blocks returns no nodes when an entry has no text or default."""
    from types import SimpleNamespace

    from golem.plugins.apidoc.core import AsciiDocApi

    item = SimpleNamespace(blocks=[])
    entry = SimpleNamespace(description="", default=None)
    assert AsciiDocApi._description_blocks(item, entry, 2) == []


def test_build_paragraph_nodes_empty_text_returns_empty():
    """_build_paragraph_nodes returns no nodes for empty text."""
    from golem.plugins.apidoc.core import AsciiDocApi

    assert AsciiDocApi._build_paragraph_nodes("", 2) == []


def test_build_paragraph_nodes_shifts_headings_when_offset_positive():
    """_build_paragraph_nodes shifts AsciiDoc headings when a heading offset is set."""
    from golem.plugins.apidoc.core import AsciiDocApi

    nodes = AsciiDocApi._build_paragraph_nodes("== Heading\n\ntext", 2)
    assert len(nodes) == 1
    assert nodes[0].name == "section"


def test_build_paragraph_nodes_parse_failure_falls_back_to_paragraph(monkeypatch):
    """_build_paragraph_nodes falls back to a plain paragraph when parsing fails."""
    import asciidoctrine
    from asciidoctrine.nodes import Paragraph
    from golem.plugins.apidoc.core import AsciiDocApi

    def boom(text):
        raise RuntimeError("parse failed")

    monkeypatch.setattr(asciidoctrine, "parse_ast", boom)
    nodes = AsciiDocApi._build_paragraph_nodes("some text", 2)
    assert len(nodes) == 1
    assert isinstance(nodes[0], Paragraph)


def test_build_deprecated_nodes_with_description_extends_blocks():
    """_build_deprecated_nodes includes the deprecation description when present."""
    from types import SimpleNamespace

    from golem.plugins.apidoc.core import AsciiDocApi

    deprecation = SimpleNamespace(version="1.0", reason="Use something else.")
    nodes = AsciiDocApi._build_deprecated_nodes(deprecation, 2)
    assert len(nodes) == 1
    assert nodes[0].variant == "note"
    assert len(getattr(nodes[0], "blocks", None) or []) == 2
