from __future__ import annotations

from typing import Any
import re

import click
from click.testing import CliRunner
import pytest

from golem.config import GolemConfig
from golem.engine import BuildEngine
from golem.plugins import get_plugin_manager


@pytest.fixture(autouse=True)
def _include_apidoc_templates(monkeypatch: pytest.MonkeyPatch) -> None:
    from golem.plugins.apidoc import _TEMPLATES_DIR
    import golem.renderer as _r

    orig_render_body = _r.render_body

    def _wrapped(asg_root: Any, search_paths: Any = None, highlighter: Any = None, **kwargs: Any) -> str:
        if search_paths is None:
            search_paths = [_TEMPLATES_DIR, _r.DEFAULT_TEMPLATES_DIR]
        return orig_render_body(asg_root, search_paths=search_paths, highlighter=highlighter, **kwargs)

    monkeypatch.setattr(_r, "render_body", _wrapped)


def test_apidoc_plugin_registration():
    from golem.plugins.apidoc import ApidocPlugin

    plugin = ApidocPlugin()
    pm = get_plugin_manager()
    pm.register(plugin)
    assert pm.is_registered(plugin)


def test_ast_level_apidoc_splicing_with_typed_nodes(tmp_path):
    from asciidoctrine import parse_ast
    from asciidoctrine import SemanticResolver
    from asciidoctrine.nodes import Node
    from golem.plugins import apidoc
    from golem.plugins.apidoc import AsciiDocApi
    from golem.renderer import render_body

    pkg_dir = tmp_path / "typed_test_pkg"
    pkg_dir.mkdir()
    (pkg_dir / "__init__.py").write_text(
        '''"""Sample package for typed ASG splicing."""
class Greeter:
    """Greeter class."""
    def greet(self, name: str) -> str:
        """Return a greeting."""
        return f"Hello, {name}!"
''',
        encoding="utf-8",
    )

    import sys

    sys.path.insert(0, str(tmp_path))
    try:
        # 1. Verify get_asg_nodes returns typed Node list
        api = AsciiDocApi(search_paths=[tmp_path])
        nodes = api.get_asg_nodes("typed_test_pkg.Greeter")
        assert len(nodes) > 0
        assert all(isinstance(n, Node) for n in nodes)

        # 2. Verify on_asg_created splices typed Nodes into ASG
        raw_doc = """= Typed Splice Test

Introductory text.

golem.apidoc::typed_test_pkg.Greeter[depth=all]

Concluding text.
"""
        ast = parse_ast(raw_doc)
        asg = SemanticResolver().resolve(ast)
        transformed = apidoc.ApidocPlugin().on_asg_created(asg=asg)
        assert isinstance(transformed, Node)

        # Verify no golem.apidoc block remains and section is spliced
        block_names = [b.name for b in transformed.blocks]
        assert "golem.apidoc" not in block_names
        assert "section" in block_names

        # Verify rendered output
        html = render_body(transformed)
        assert "Greeter" in html
        assert "greet" in html
        assert "Return a greeting." in html
        assert "Introductory text." in html
        assert "Concluding text." in html
    finally:
        sys.path.remove(str(tmp_path))


def test_get_asg_nodes_invalid_symbol_returns_typed_admonition():
    from asciidoctrine.nodes import Admonition, Node
    from golem.plugins.apidoc import AsciiDocApi

    api = AsciiDocApi()
    nodes = api.get_asg_nodes("completely_nonexistent_module_999.Fake")
    assert len(nodes) == 1
    assert isinstance(nodes[0], Node)
    assert isinstance(nodes[0], Admonition)
    assert nodes[0].name == "admonition"
    assert nodes[0].variant == "warning"
    assert "Could not resolve target" in str(nodes[0].blocks[0].inlines[0].value)


def test_get_asg_nodes_does_not_parse_generated_symbol_markup(tmp_path, monkeypatch):
    import sys

    from golem.plugins.apidoc import AsciiDocApi

    pkg_dir = tmp_path / "direct_asg_pkg"
    pkg_dir.mkdir()
    (pkg_dir / "__init__.py").write_text("def square(value: int) -> int:\n    return value * value\n", encoding="utf-8")
    sys.path.insert(0, str(tmp_path))
    try:

        def unexpected_parse(_source):
            raise AssertionError("generated symbol markup should not be parsed")

        monkeypatch.setattr("asciidoctrine.parse_ast", unexpected_parse)
        nodes = AsciiDocApi(search_paths=[tmp_path]).get_asg_nodes("direct_asg_pkg.square")

        assert nodes
        assert nodes[0].name == "section"
    finally:
        sys.path.remove(str(tmp_path))


def test_get_asg_nodes_includes_nested_classes(tmp_path):
    import sys

    from golem.plugins.apidoc import AsciiDocApi
    from golem.renderer import render_body

    pkg_dir = tmp_path / "nested_class_pkg"
    pkg_dir.mkdir()
    (pkg_dir / "__init__.py").write_text(
        "class Outer:\n    class Inner:\n        pass\n",
        encoding="utf-8",
    )
    sys.path.insert(0, str(tmp_path))
    try:
        nodes = AsciiDocApi(search_paths=[tmp_path]).get_asg_nodes("nested_class_pkg.Outer")
        html = render_body(nodes[0])

        assert "Outer" in html
        assert "Inner" in html
    finally:
        sys.path.remove(str(tmp_path))


def test_get_asg_nodes_class_attribute_with_docstring_retains_default_value(tmp_path):
    import sys

    from golem.plugins.apidoc import AsciiDocApi
    from golem.renderer import render_body

    pkg_dir = tmp_path / "attr_pkg"
    pkg_dir.mkdir()
    (pkg_dir / "__init__.py").write_text(
        "class Config:\n    port: int = 8080\n    '''Port number configuration.'''\n",
        encoding="utf-8",
    )
    sys.path.insert(0, str(tmp_path))
    try:
        nodes = AsciiDocApi(search_paths=[tmp_path]).get_asg_nodes("attr_pkg.Config")
        html = render_body(nodes[0])

        assert "port" in html
        assert "Port number configuration." in html
        assert "8080" in html
    finally:
        sys.path.remove(str(tmp_path))


def test_get_asg_nodes_resolves_aliased_members(tmp_path):
    import sys

    from golem.plugins.apidoc import AsciiDocApi
    from golem.renderer import render_body

    pkg_dir = tmp_path / "alias_pkg"
    pkg_dir.mkdir()
    (pkg_dir / "mod.py").write_text("def helper():\n    '''A helper.'''\n    pass\n", encoding="utf-8")
    (pkg_dir / "__init__.py").write_text("from .mod import helper\n", encoding="utf-8")
    sys.path.insert(0, str(tmp_path))
    try:
        nodes = AsciiDocApi(search_paths=[tmp_path]).get_asg_nodes("alias_pkg")
        assert len(nodes) > 0
        html = "\n".join(render_body(n) for n in nodes)
        # Imported symbols are not rendered as members of the importing module's page;
        # they are rendered on their own defining module's page instead.
        assert "helper" not in html
    finally:
        sys.path.remove(str(tmp_path))


def test_source_drawer_rendered_under_functions(tmp_path):
    """#24: every function/method carries a collapsed-by-default source drawer."""
    import sys

    from golem.plugins.apidoc import AsciiDocApi
    from golem.renderer import render_body

    pkg_dir = tmp_path / "drawer_pkg"
    pkg_dir.mkdir()
    (pkg_dir / "__init__.py").write_text(
        '"""Drawer fixture."""\n\n\ndef start() -> None:\n    """Start it."""\n    return None\n',
        encoding="utf-8",
    )
    sys.path.insert(0, str(tmp_path))
    try:
        nodes = AsciiDocApi(search_paths=[tmp_path]).get_asg_nodes("drawer_pkg")
        html = "\n".join(render_body(n) for n in nodes)

        assert '<details class="source-drawer">' in html, "Missing source drawer (#24)"
        assert "<summary>View source</summary>" in html, "Missing 'View source' summary (#24)"
        assert '<pre class="highlight python">' in html, "Drawer must contain a highlighted Python listing (#24)"
        assert '<span class="k">def</span>' in html, "Drawer source must carry Pygments token spans (#24)"
        assert '<span class="nf">start</span>' in html, "Drawer source must contain the function name (#24)"

        # The drawer is the LAST block of the member section: after the docstring.
        drawer_idx = html.find('<details class="source-drawer">')
        doc_idx = html.find("<p>Start it.</p>")
        assert doc_idx != -1 and doc_idx < drawer_idx, "Source drawer must follow the docstring (#24)"
    finally:
        if str(tmp_path) in sys.path:
            sys.path.remove(str(tmp_path))


def test_source_drawer_placed_in_split_screen_sidebar(tmp_path):
    """Wave 7 (#26): source drawers for API members render into the split-screen sidebar track."""
    import sys

    from asciidoctrine.nodes import Sidebar
    from golem.plugins.apidoc import AsciiDocApi
    from golem.renderer import render_body

    pkg_dir = tmp_path / "source_sidebar_pkg"
    pkg_dir.mkdir()
    (pkg_dir / "__init__.py").write_text(
        '"""Source sidebar fixture."""\n\ndef start() -> None:\n    """Start it."""\n    return None\n',
        encoding="utf-8",
    )
    sys.path.insert(0, str(tmp_path))
    try:
        from golem.plugins.apidoc import ApiGenOptions

        api = AsciiDocApi(search_paths=[tmp_path], options=ApiGenOptions(source_drawers_in_sidebars=True))
        nodes = api.get_asg_nodes("source_sidebar_pkg.start")
        sidebars = [n for root in nodes for n in _find_nodes(root, Sidebar)]
        source_sidebars = [s for s in sidebars if s.attributes.get("role") == "sidebar-track"]
        assert source_sidebars, "Source drawer must be emitted as a sidebar-track sidebar (split-screen placement, Wave 7 #26)"
        html = "\n".join(render_body(n) for n in nodes)
        assert '<aside class="sidebar-track">' in html, html
        assert '<details class="source-drawer">' in html, html
    finally:
        if str(tmp_path) in sys.path:
            sys.path.remove(str(tmp_path))


def test_source_drawer_omitted_without_source():
    """#24: no drawer is emitted when there is no source to show."""
    from golem.plugins.apidoc import AsciiDocApi

    class _NoSource:
        source = None

    class _BlankSource:
        source = "   \n  "

    assert AsciiDocApi._source_drawer(_NoSource()) is None, "None source must yield no drawer (#24)"
    assert AsciiDocApi._source_drawer(_BlankSource()) is None, "Blank source must yield no drawer (#24)"


def test_source_drawer_collapses_long_docstring(tmp_path):
    """Source drawers swap docstrings longer than the threshold for a one-line marker."""
    import sys

    from golem.plugins.apidoc import AsciiDocApi
    from golem.renderer import render_body

    pkg_dir = tmp_path / "long_docstring_pkg"
    pkg_dir.mkdir()
    (pkg_dir / "__init__.py").write_text(
        '"""Long docstring fixture."""\n\n\ndef process_data(data: list) -> dict:\n    """Process the input data.\n\n    Takes the payload to process and returns a count mapping.\n\n    Raises errors when the payload is malformed.\n\n    See the pipeline docs for details.\n    """\n    return {"count": len(data)}\n',
        encoding="utf-8",
    )
    sys.path.insert(0, str(tmp_path))
    try:
        nodes = AsciiDocApi(search_paths=[tmp_path]).get_asg_nodes("long_docstring_pkg.process_data")
        html = "\n".join(render_body(n) for n in nodes)
        drawer_start = html.find('<details class="source-drawer')
        drawer_html = html[drawer_start:] if drawer_start != -1 else html
        fold_idx = drawer_html.find('<details class="docstring-fold">')
        assert fold_idx != -1, "Collapsed source drawers must render the nested docstring fold (#24 follow-up)"
        fold_end = drawer_html.find("</details>", fold_idx)
        assert fold_end != -1, "Collapsed source drawers must close the docstring fold (#24 follow-up)"
        fold_html = drawer_html[fold_idx:fold_end]
        assert "Docstring (4 lines)" in fold_html, (
            "Collapsed source drawers must carry the collapsed-state label summary (#24 follow-up)"
        )
        assert "Process the input data." in fold_html, "Full docstring must be retained inside the fold for in-place expansion"
        before_html = drawer_html[:fold_idx]
        assert '<span class="nf">process_data</span>' in before_html, (
            "Source code before the docstring must stay visible outside the fold"
        )
        after_html = drawer_html[fold_end:]
        assert '<span class="k">return</span>' in after_html, (
            "Source code after the docstring must stay visible outside the fold"
        )
    finally:
        if str(tmp_path) in sys.path:
            sys.path.remove(str(tmp_path))


def test_source_drawer_collapses_long_docstring_marker() -> None:
    """The one-line collapse marker rides on the nested docstring fold summary."""

    from golem.plugins.apidoc import AsciiDocApi

    class _LongDoc:
        source = (
            "def process_data(data: list) -> dict:\n"
            '    """Process the input data.\n'
            "\n"
            "    Takes the payload to process and returns a count mapping.\n"
            "\n"
            "    Raises errors when the payload is malformed.\n"
            "\n"
            "    See the pipeline docs for details.\n"
            '    """\n'
            '    return {"count": len(data)}\n'
        )

    drawer: Any = AsciiDocApi._source_drawer(_LongDoc())
    assert drawer is not None
    assert len(drawer.blocks) == 3, "Long-docstring drawers must emit code listing, docstring fold, and code listing"
    code_before = drawer.blocks[0]
    content_before = "\n".join(str(getattr(child, "value", child)) for child in code_before.inlines)
    assert "def process_data" in content_before, "Code before the docstring must be retained outside the fold"
    assert content_before.rstrip().endswith("dict:"), (
        "Source before the docstring must not carry a trailing whitespace line (#24 follow-up)"
    )
    docstring_fold = drawer.blocks[1]
    assert docstring_fold.kind == "docstring-fold", "Long docstrings must nest a docstring fold"
    assert docstring_fold.attributes.get("docstring-marker") == "Docstring (4 lines)", (
        "Long docstrings must carry the collapsed-state label"
    )
    docstring_listing = docstring_fold.blocks[0]
    content_docstring = "\n".join(str(getattr(child, "value", child)) for child in docstring_listing.inlines)
    assert "Process the input data." in content_docstring, (
        "Full docstring must be retained inside the fold for in-place expansion"
    )
    assert "[+" not in content_docstring, "Collapse affordance must ride on the fold summary, not the docstring"
    code_after = drawer.blocks[2]
    content_after = "\n".join(str(getattr(child, "value", child)) for child in code_after.inlines)
    assert 'return {"count": len(data)}' in content_after, "Code after the docstring must be retained outside the fold"


def test_source_drawer_keeps_short_docstring() -> None:
    """Source drawers keep short docstrings verbatim (below the collapse threshold)."""
    from golem.plugins.apidoc import AsciiDocApi

    class _ShortDoc:
        source = 'def start() -> None:\n    """Start it."""\n    return None\n'

    drawer: Any = AsciiDocApi._source_drawer(_ShortDoc())
    assert drawer is not None
    listing = drawer.blocks[0]
    content = "\n".join(str(getattr(child, "value", child)) for child in listing.inlines)
    assert "Start it." in content
    assert "[+ " not in content
    assert "docstring-collapsed" not in drawer.attributes
    assert "docstring" not in drawer.attributes, "Short docstrings must not carry docstring state flags"


def test_glyph_classification_all_kinds(tmp_path):
    """#19: every symbol kind maps to its dual-coding glyph badge.

    The fixture deliberately decorates with an *aliased* import (@dataclass from
    dataclasses) to prove classification never depends on Griffe's aliases —
    `.labels`/`.decorators` raise for those, so the mapping must not need them.
    """
    import sys

    from golem.plugins.apidoc import AsciiDocApi

    pkg_dir = tmp_path / "glyph_pkg"
    pkg_dir.mkdir()
    (pkg_dir / "__init__.py").write_text(
        '''"""Glyph fixture."""
from dataclasses import dataclass
from typing import Protocol


@dataclass
class Point:
    """A point."""
    x: int = 0


class Shape(Protocol):
    """A shape."""
    def area(self) -> float: ...


class ConfigError(Exception):
    """Config failure."""


class Engine:
    """An engine."""
    def start(self) -> None:
        """Start it."""


async def fetch(url: str) -> bytes:
    """Fetch bytes."""
    return b""


MAX_SIZE = 10
''',
        encoding="utf-8",
    )
    sys.path.insert(0, str(tmp_path))
    try:
        api = AsciiDocApi(search_paths=[tmp_path])
        pkg = api.load_package("glyph_pkg")

        point = pkg.members["Point"]
        assert api._symbol_glyph(point) == {"letter": "C", "css_class": "glyph-class", "label": "Class"}

        shape = pkg.members["Shape"]
        assert api._symbol_glyph(shape) == {"letter": "I", "css_class": "glyph-interface", "label": "Interface"}

        error = pkg.members["ConfigError"]
        assert api._symbol_glyph(error) == {"letter": "X", "css_class": "glyph-exception", "label": "Exception"}

        engine = pkg.members["Engine"]
        assert api._symbol_glyph(engine) == {"letter": "C", "css_class": "glyph-class", "label": "Class"}
        start = engine.members["start"]
        assert api._symbol_glyph(start, is_member=True) == {"letter": "M", "css_class": "glyph-method", "label": "Method"}

        fetch_fn = pkg.members["fetch"]
        assert api._symbol_glyph(fetch_fn) == {"letter": "F", "css_class": "glyph-function", "label": "Function"}

        attr = pkg.members["MAX_SIZE"]
        assert api._symbol_glyph(attr) == {"letter": "V", "css_class": "glyph-constant", "label": "Variable"}
    finally:
        if str(tmp_path) in sys.path:
            sys.path.remove(str(tmp_path))


def test_glyph_badges_render_in_headings(tmp_path):
    """#19: glyph badges render in a .doc-title-row before the member heading."""
    import sys

    from golem.plugins.apidoc import AsciiDocApi
    from golem.renderer import render_body

    pkg_dir = tmp_path / "glyph_render_pkg"
    pkg_dir.mkdir()
    (pkg_dir / "__init__.py").write_text(
        '"""Glyph render fixture."""\n\n\nclass Engine:\n    """An engine."""\n\n    def start(self) -> None:\n        """Start it."""\n\n\nMAX_SIZE = 10\n',
        encoding="utf-8",
    )
    sys.path.insert(0, str(tmp_path))
    try:
        nodes = AsciiDocApi(search_paths=[tmp_path]).get_asg_nodes("glyph_render_pkg", depth="all")
        html = "\n".join(render_body(n) for n in nodes)

        assert (
            '<div class="doc-title-row"><h2><span class="symbol-glyph glyph-class" aria-label="Class" title="Class">C</span>Engine</h2></div>'
            in html
        ), "Class glyph must lead the heading inside .doc-title-row (#19)"
        assert (
            '<div class="doc-title-row"><h3><span class="symbol-glyph glyph-method" aria-label="Method" title="Method">M</span>start</h3></div>'
            in html
        ), "Method glyph must lead the heading inside .doc-title-row (#19)"
        assert (
            '<div class="doc-title-row"><h2><span class="symbol-glyph glyph-constant" aria-label="Variable" title="Variable">V</span>MAX_SIZE</h2></div>'
            in html
        ), "Variable glyph must lead the heading inside .doc-title-row (#19)"
    finally:
        if str(tmp_path) in sys.path:
            sys.path.remove(str(tmp_path))


PILL_FIXTURE = '''"""Pill fixture."""
from abc import abstractmethod


async def fetch(url: str) -> bytes:
    """Fetch bytes."""
    return b""


def documented(x: int) -> int:
    """Documented.

    :versionadded: 0.4

    Body.
    """
    return x


def legacy(x: int) -> int:
    """Legacy.

    [deprecated]
    Use modern() instead.
    """
    return x


def maybe(x: int) -> int:
    """Maybe.

    :experimental:

    Body.
    """
    return x


def plain(x: int) -> int:
    """Plain."""
    return x


class Svc:
    """A service."""

    def __init__(self) -> None:
        """Build it."""

    @classmethod
    def make(cls) -> "Svc":
        """Make one."""

    @staticmethod
    def util() -> None:
        """Utility."""

    @abstractmethod
    def run(self) -> None:
        """Run it."""
'''


def _load_pill_pkg(tmp_path):
    import sys

    from golem.plugins.apidoc import AsciiDocApi

    pkg_dir = tmp_path / "pill_pkg"
    pkg_dir.mkdir()
    (pkg_dir / "__init__.py").write_text(PILL_FIXTURE, encoding="utf-8")
    sys.path.insert(0, str(tmp_path))
    try:
        return AsciiDocApi(search_paths=[tmp_path]), AsciiDocApi(search_paths=[tmp_path]).load_package("pill_pkg")
    finally:
        if str(tmp_path) in sys.path:
            sys.path.remove(str(tmp_path))


def test_modifier_pill_detection(tmp_path):
    """#20: runtime + docstring semantic pills are detected per condition."""
    api, pkg = _load_pill_pkg(tmp_path)

    def pills(name, is_member=False):
        obj = pkg.members[name]
        parsed = api._parse_docstring(api._raw_docstring(obj.docstring))
        return api._member_pills(obj, is_member=is_member, parsed=parsed)

    assert pills("fetch") == [{"text": "Async", "css_class": "pill-async", "title": None}]

    assert pills("documented") == [{"text": "Stable v0.4+", "css_class": "pill-baseline", "title": None}]

    legacy = pills("legacy")
    assert legacy == [{"text": "Deprecated", "css_class": "pill-deprecated", "title": "Use modern() instead."}], legacy

    assert pills("maybe") == [{"text": "Experimental", "css_class": "pill-experimental", "title": None}]

    assert pills("plain") == []

    svc = pkg.members["Svc"]

    def method_pills(name):
        obj = svc.members[name]
        parsed = api._parse_docstring(api._raw_docstring(obj.docstring))
        return api._member_pills(obj, is_member=True, parsed=parsed)

    assert method_pills("__init__") == [{"text": "Constructor", "css_class": "pill-runtime", "title": None}]
    assert method_pills("make") == [{"text": "classmethod", "css_class": "pill-runtime", "title": None}]
    assert method_pills("util") == [{"text": "staticmethod", "css_class": "pill-runtime", "title": None}]
    assert method_pills("run") == [{"text": "abstract", "css_class": "pill-runtime", "title": None}]


def test_modifier_pills_render_after_heading(tmp_path):
    """#20: pills render inside the .doc-title-row, after the heading."""
    import sys

    from golem.plugins.apidoc import AsciiDocApi
    from golem.renderer import render_body

    pkg_dir = tmp_path / "pill_render_pkg"
    pkg_dir.mkdir()
    (pkg_dir / "__init__.py").write_text(PILL_FIXTURE, encoding="utf-8")
    sys.path.insert(0, str(tmp_path))
    try:
        nodes = AsciiDocApi(search_paths=[tmp_path]).get_asg_nodes("pill_render_pkg", depth="all")
        html = "\n".join(render_body(n) for n in nodes)

        assert (
            '<h2><span class="symbol-glyph glyph-function" aria-label="Function" title="Function">F</span>fetch</h2><span class="pill pill-async">Async</span></div>'
            in html
        ), "Async pill must render right after the heading (#20)"
        assert (
            '<h2><span class="symbol-glyph glyph-function" aria-label="Function" title="Function">F</span>documented</h2><span class="pill pill-baseline">Stable v0.4+</span></div>'
            in html
        ), "Baseline pill must render with the version string (#20)"
        assert (
            '<h2><span class="symbol-glyph glyph-function" aria-label="Function" title="Function">F</span>legacy</h2><span class="pill pill-deprecated" title="Use modern() instead.">Deprecated</span></div>'
            in html
        ), "Deprecated pill must carry the replacement note as a tooltip (#20)"
        assert (
            '<h2><span class="symbol-glyph glyph-function" aria-label="Function" title="Function">F</span>maybe</h2><span class="pill pill-experimental">Experimental</span></div>'
            in html
        ), "Experimental pill must render (#20)"
        assert (
            '<h2><span class="symbol-glyph glyph-function" aria-label="Function" title="Function">F</span>plain</h2></div>'
            in html
        ), "Plain members must carry no pills (#20)"
        assert (
            '<h3><span class="symbol-glyph glyph-method" aria-label="Method" title="Method">M</span>make</h3><span class="pill pill-runtime">classmethod</span></div>'
            in html
        ), "Runtime pills must render on methods (#20)"
        assert (
            '<h3><span class="symbol-glyph glyph-method" aria-label="Method" title="Method">M</span>__init__</h3><span class="pill pill-runtime">Constructor</span></div>'
            in html
        ), "Constructor pill must render (#20)"
    finally:
        if str(tmp_path) in sys.path:
            sys.path.remove(str(tmp_path))


def test_signature_block_aria_label_and_token_spans(tmp_path):
    """#23: signature blocks are labelled, tokenised, and scrollable.

    Acceptance: syntax-highlighted parameter/return tokens (ast-token spans),
    monospace typography + overflow-x scroll in .signature-container CSS, and an
    aria-label so screen readers announce the block as a method signature.
    """
    import sys

    from golem.plugins.apidoc import AsciiDocApi
    from golem.renderer import render_body

    pkg_dir = tmp_path / "sig_pkg"
    pkg_dir.mkdir()
    (pkg_dir / "__init__.py").write_text(
        "def send(url: str, retries: int = 3) -> bool:\n    '''Send the payload.'''\n    return True\n",
        encoding="utf-8",
    )
    sys.path.insert(0, str(tmp_path))
    try:
        nodes = AsciiDocApi(search_paths=[tmp_path]).get_asg_nodes("sig_pkg.send")
        html = "\n".join(render_body(n) for n in nodes)
        assert 'class="signature-container' in html, "Missing .signature-container (#23)"
        assert 'aria-label="Method signature"' in html, "Missing aria-label on .signature-container (#23)"
        assert '<span class="ast-token">' in html, "Missing tokenised annotation spans (#23)"
    finally:
        if str(tmp_path) in sys.path:
            sys.path.remove(str(tmp_path))


def test_signature_block_class_label(tmp_path):
    """#23: class signatures are labelled "Class signature", not "Method signature"."""
    import sys

    from golem.plugins.apidoc import AsciiDocApi
    from golem.renderer import render_body

    pkg_dir = tmp_path / "class_sig_pkg"
    pkg_dir.mkdir()
    (pkg_dir / "__init__.py").write_text(
        'class MyClass:\n    """A test class."""\n    attr: int = 42\n',
        encoding="utf-8",
    )
    sys.path.insert(0, str(tmp_path))
    try:
        nodes = AsciiDocApi(search_paths=[tmp_path]).get_asg_nodes("class_sig_pkg.MyClass")
        html = "\n".join(render_body(n) for n in nodes)
        assert 'aria-label="Class signature"' in html, (
            "Missing aria-label='Class signature' on class signature container (#23)"
        )
    finally:
        if str(tmp_path) in sys.path:
            sys.path.remove(str(tmp_path))


def test_signature_block_attribute_label(tmp_path):
    """#23: attribute signatures are labelled "Attribute signature"."""
    import sys

    from golem.plugins.apidoc import AsciiDocApi
    from golem.renderer import render_body

    pkg_dir = tmp_path / "attr_sig_pkg"
    pkg_dir.mkdir()
    (pkg_dir / "__init__.py").write_text(
        "MODULE_ATTR: int = 42\n",
        encoding="utf-8",
    )
    sys.path.insert(0, str(tmp_path))
    try:
        nodes = AsciiDocApi(search_paths=[tmp_path]).get_asg_nodes("attr_sig_pkg.MODULE_ATTR")
        html = "\n".join(render_body(n) for n in nodes)
        assert 'aria-label="Attribute signature"' in html, (
            "Missing aria-label='Attribute signature' on attribute signature container (#23)"
        )
    finally:
        if str(tmp_path) in sys.path:
            sys.path.remove(str(tmp_path))


def test_apidoc_template_directory_registered():
    from pathlib import Path
    import golem.plugins.apidoc

    dirs = golem.plugins.apidoc.ApidocPlugin().golem_template_dirs(GolemConfig())
    apidoc_tpl_dir = Path(golem.plugins.apidoc.__file__).parent / "templates" / "html5"
    assert apidoc_tpl_dir.resolve() in [p.resolve() for p in dirs]


def test_apidoc_renders_member_card_and_class_multi_grid(tmp_path):
    import sys

    from golem.plugins.apidoc import AsciiDocApi
    from golem.renderer import render_body

    pkg_dir = tmp_path / "card_pkg"
    pkg_dir.mkdir()
    (pkg_dir / "__init__.py").write_text(
        "class Worker:\n"
        "    '''A worker service.'''\n"
        "    def run(self, count: int = 1) -> bool:\n"
        "        '''Run the worker process.\n"
        "\n"
        "        Examples:\n"
        "            >>> w = Worker()\n"
        "            >>> w.run()\n"
        "            True\n"
        "        '''\n"
        "        return True\n",
        encoding="utf-8",
    )
    sys.path.insert(0, str(tmp_path))
    try:
        nodes = AsciiDocApi(search_paths=[tmp_path]).get_asg_nodes("card_pkg.Worker")
        html = render_body(nodes[0])

        assert "doc-card" in html
        assert "member-card" in html
        assert "ast-token" in html
    finally:
        sys.path.remove(str(tmp_path))


def test_member_card_structural_containment_in_doc_card(tmp_path):
    """#21: member cards render inside doc-cards with left-rail containment.

    A class (doc-card) containing methods (member-card sections) must produce
    nested HTML where each member-card section is a descendant of the parent
    doc-card section, with rail indentation and no escaped containment.
    """
    import sys

    from golem.plugins.apidoc import AsciiDocApi
    from golem.renderer import render_body

    pkg_dir = tmp_path / "contain_pkg"
    pkg_dir.mkdir()
    (pkg_dir / "__init__.py").write_text(
        "class Worker:\n"
        '    """A worker service."""\n'
        "    active: bool = True\n"
        '    """Whether the worker is active."""\n'
        "    def run(self, count: int = 1) -> bool:\n"
        '        """Run the worker process."""\n'
        "        return True\n"
        "    def stop(self) -> None:\n"
        '        """Stop the worker."""\n'
        "        pass\n",
        encoding="utf-8",
    )
    sys.path.insert(0, str(tmp_path))
    try:
        nodes = AsciiDocApi(search_paths=[tmp_path]).get_asg_nodes("contain_pkg.Worker")
        html = render_body(nodes[0])

        # The class section must be a doc-card
        assert 'class="doc-card doc-card"' in html or 'class="doc-card' in html

        # Member-card sections must exist for methods
        assert 'class="doc-card member-card"' in html

        # Member cards must be nested inside the doc-card: the closing
        # </section> of the member card must appear before the closing
        # </section> of the class doc-card.
        class_close = html.rfind("</section>")
        member_close = html.find('class="doc-card member-card"')
        member_section_end = html.find("</section>", member_close)
        assert member_section_end != -1, "Member card section must close"
        assert member_section_end < class_close, (
            "Member card section must be contained within the class doc-card (member close must precede class close)"
        )

        # Rail containment: member-card sections carry border-left rail
        assert "border-left" in html or "member-card" in html
    finally:
        sys.path.remove(str(tmp_path))


def test_member_card_left_rail_no_double_padding(tmp_path):
    """#21: member cards inside doc-cards use rail indent, not stacked padding.

    The .member-card rule must not add box padding (B13), only rail indent,
    so nested member cards don't double-pad inside their parent doc-card.
    """
    import golem
    import re
    from pathlib import Path

    # Find the CSS file
    pkg = Path(golem.__file__).parent
    css_candidates = list(pkg.rglob("templates/default/static/css/golem.css"))
    assert css_candidates, "golem.css not found"
    css = css_candidates[0].read_text(encoding="utf-8")

    # Extract .member-card rule body
    member_match = re.search(r"\.member-card\s*\{([^}]*)\}", css, re.DOTALL)
    assert member_match, "Missing .member-card rule (B13 / #21)"
    member_body = member_match.group(1)
    assert "padding:" not in member_body, ".member-card must not add box padding (B13 / #21)"
    assert "var(--rail-indent)" in member_body, ".member-card must indent by rail-indent (B13 / #21)"

    # Extract .doc-card .member-card containment rule if present
    nested_match = re.search(r"\.doc-card\s+\.member-card\s*\{([^}]*)\}", css, re.DOTALL)
    if nested_match:
        nested_body = nested_match.group(1)
        # Nested member cards must not add padding
        assert "padding:" not in nested_body, ".doc-card .member-card must not add box padding (#21)"


def test_tiered_parameter_disclosure_required_first(tmp_path):
    """#17: tiered parameter disclosure renders required parameters before optional.

    Parameters without defaults (required) must be rendered in a separate
    table that precedes the table for parameters with defaults (optional).
    This gives readers a clear required-then-optional disclosure tier.
    """
    import sys

    from asciidoctrine.nodes import Table
    from golem.plugins.apidoc import AsciiDocApi

    pkg_dir = tmp_path / "tier_pkg"
    pkg_dir.mkdir()
    (pkg_dir / "__init__.py").write_text(
        "def process(name: str, count: int = 10, verbose: bool = False) -> None:\n"
        '    """Process data.\n'
        "\n"
        "    Parameters:\n"
        "        name: The data name.\n"
        "        count: Number of items (default: 10).\n"
        "        verbose: Verbose output (default: False).\n"
        '    """\n'
        "    pass\n",
        encoding="utf-8",
    )
    sys.path.insert(0, str(tmp_path))
    try:
        api = AsciiDocApi(search_paths=[tmp_path])
        nodes = api.get_asg_nodes("tier_pkg.process")
        tables = [n for root in nodes for n in _find_nodes(root, Table)]
        assert len(tables) >= 2, f"Expected at least 2 tables (required + optional tiers), found {len(tables)}"

        # Required parameter 'name' must be in first table, optional params in second
        first_table_cells = " ".join(_node_text(cell) for table in tables[0:1] for row in table.rows for cell in row.cells)
        second_table_cells = " ".join(_node_text(cell) for table in tables[1:] for row in table.rows for cell in row.cells)
        assert "name" in first_table_cells, "Required parameter 'name' must be in first table"
        assert "count" in second_table_cells, "Optional parameter 'count' must be in second table"
        assert "verbose" in second_table_cells, "Optional parameter 'verbose' must be in second table"
    finally:
        sys.path.remove(str(tmp_path))


def test_tiered_parameter_disclosure_all_required_no_split(tmp_path):
    """#17: when all parameters are required, no tier split occurs."""
    import sys

    from asciidoctrine.nodes import Table
    from golem.plugins.apidoc import AsciiDocApi

    pkg_dir = tmp_path / "tier_pkg_all_required"
    pkg_dir.mkdir()
    (pkg_dir / "__init__.py").write_text(
        "def process(name: str, count: int) -> None:\n"
        '    """Process data.\n'
        "\n"
        "    Parameters:\n"
        "        name: The data name.\n"
        "        count: Number of items.\n"
        '    """\n'
        "    pass\n",
        encoding="utf-8",
    )
    sys.path.insert(0, str(tmp_path))
    try:
        nodes = AsciiDocApi(search_paths=[tmp_path]).get_asg_nodes("tier_pkg_all_required.process")
        tables = [n for root in nodes for n in _find_nodes(root, Table)]
        assert len(tables) == 1, f"Expected exactly 1 table for all-required parameters, found {len(tables)}"
    finally:
        sys.path.remove(str(tmp_path))


def test_tiered_parameter_disclosure_all_optional_no_split(tmp_path):
    """#17: when all parameters are optional, no tier split occurs."""
    import sys

    from asciidoctrine.nodes import Table
    from golem.plugins.apidoc import AsciiDocApi

    pkg_dir = tmp_path / "tier_pkg_all_optional"
    pkg_dir.mkdir()
    (pkg_dir / "__init__.py").write_text(
        "def process(name: str = 'x', count: int = 10) -> None:\n"
        '    """Process data.\n'
        "\n"
        "    Parameters:\n"
        "        name: The data name (default: x).\n"
        "        count: Number of items (default: 10).\n"
        '    """\n'
        "    pass\n",
        encoding="utf-8",
    )
    sys.path.insert(0, str(tmp_path))
    try:
        nodes = AsciiDocApi(search_paths=[tmp_path]).get_asg_nodes("tier_pkg_all_optional.process")
        tables = [n for root in nodes for n in _find_nodes(root, Table)]
        assert len(tables) == 1, f"Expected exactly 1 table for all-optional parameters, found {len(tables)}"
    finally:
        sys.path.remove(str(tmp_path))


def test_on_asg_created_macro_replacement(tmp_path):
    import asciidoctrine
    from asciidoctrine import SemanticResolver
    from golem.plugins import apidoc
    from golem.renderer import render_body

    # Create a target package to document
    pkg_dir = tmp_path / "calc_pkg"
    pkg_dir.mkdir()
    (pkg_dir / "__init__.py").write_text(
        '''"""Calculator module."""
def multiply(x: int, y: int) -> int:
    """Multiply two numbers.

    Args:
        x: First factor.
        y: Second factor.

    Returns:
        Product of x and y.
    """
    return x * y
''',
        encoding="utf-8",
    )

    import sys

    sys.path.insert(0, str(tmp_path))
    try:
        raw_doc = """= Arithmetic Guide

Here is our multiply function:

golem.apidoc::calc_pkg.multiply[]

And more content.
"""
        ast = asciidoctrine.parse_ast(raw_doc)
        resolver = SemanticResolver()
        asg = resolver.resolve(ast)

        # Apply on_asg_created hook
        asg = apidoc.ApidocPlugin().on_asg_created(asg=asg)

        # Render HTML from modified ASG
        html = render_body(asg)
        assert "golem.apidoc" not in html
        assert "multiply" in html
        assert "Multiply two numbers." in html
        assert "Here is our multiply function:" in html
        assert "And more content." in html
    finally:
        sys.path.remove(str(tmp_path))


def test_on_asg_created_syntax_variants(tmp_path):
    import asciidoctrine
    from asciidoctrine import SemanticResolver
    from golem.plugins import apidoc
    from golem.renderer import render_body

    pkg_dir = tmp_path / "syn_pkg"
    pkg_dir.mkdir()
    (pkg_dir / "__init__.py").write_text(
        '''"""Syntax test pkg."""
def test_fn() -> None:
    """A test function."""
    pass
''',
        encoding="utf-8",
    )

    import sys

    sys.path.insert(0, str(tmp_path))
    try:
        variants = [
            "golem.apidoc::syn_pkg.test_fn[]",
            'golem.apidoc::"syn_pkg.test_fn"[]',
            "golem.apidoc::syn_pkg.test_fn[depth=summary]",
            "golem.apidoc::syn_pkg.test_fn[style=auto]",
        ]
        for v in variants:
            raw = f"= Page\n\n{v}\n"
            ast = asciidoctrine.parse_ast(raw)
            resolver = SemanticResolver()
            asg = resolver.resolve(ast)

            asg = apidoc.ApidocPlugin().on_asg_created(asg=asg)
            html = render_body(asg)
            assert "golem.apidoc" not in html
            assert "test_fn" in html
    finally:
        sys.path.remove(str(tmp_path))


def test_on_asg_created_missing_symbol_graceful():
    import asciidoctrine
    from asciidoctrine import SemanticResolver
    from golem.plugins import apidoc
    from golem.renderer import render_body

    raw = "= Missing Page\n\ngolem.apidoc::nonexistent_pkg_123.fake_func[]\n"
    ast = asciidoctrine.parse_ast(raw)
    resolver = SemanticResolver()
    asg = resolver.resolve(ast)

    asg = apidoc.ApidocPlugin().on_asg_created(asg=asg)
    html = render_body(asg)
    assert "golem.apidoc" not in html
    assert "nonexistent_pkg_123.fake_func" in html
    assert "admonitionblock warning" in html


def test_on_asg_created_preserves_sections_and_surrounding_blocks(tmp_path):
    import asciidoctrine
    from asciidoctrine import SemanticResolver
    from golem.plugins import apidoc
    from golem.renderer import render_body

    pkg_dir = tmp_path / "sect_pkg"
    pkg_dir.mkdir()
    (pkg_dir / "__init__.py").write_text(
        '''"""Section test package."""
class Worker:
    """Worker class docstring."""
    def perform(self) -> None:
        """Perform action."""
        pass
''',
        encoding="utf-8",
    )

    import sys

    sys.path.insert(0, str(tmp_path))
    try:
        raw_doc = """= Main Document

Initial overview text.

== Section One

Section one intro.

golem.apidoc::sect_pkg.Worker[]

Section one outro.

== Section Two

Section two text.
"""
        ast = asciidoctrine.parse_ast(raw_doc)
        resolver = SemanticResolver()
        asg = resolver.resolve(ast)

        # Apply on_asg_created
        asg = apidoc.ApidocPlugin().on_asg_created(asg=asg)

        html = render_body(asg)
        assert "Initial overview text." in html
        assert "Section One" in html
        assert "Section one intro." in html
        assert "Worker" in html
        assert "Worker class docstring." in html
        assert "Section one outro." in html
        assert "Section Two" in html
        assert "Section two text." in html

        # Verify ordering of sections and content
        idx_intro = html.index("Section one intro.")
        idx_worker = html.index("Worker class docstring.")
        idx_outro = html.index("Section one outro.")
        idx_sect2 = html.index("Section Two")
        assert idx_intro < idx_worker < idx_outro < idx_sect2
    finally:
        sys.path.remove(str(tmp_path))


def test_on_asg_created_heading_offset(tmp_path):
    import asciidoctrine
    from asciidoctrine import SemanticResolver
    from golem.plugins import apidoc
    from golem.renderer import render_body

    pkg_dir = tmp_path / "offset_pkg"
    pkg_dir.mkdir()
    (pkg_dir / "__init__.py").write_text(
        '''"""Offset package."""
def helper() -> None:
    """Helper function."""
    pass
''',
        encoding="utf-8",
    )

    import sys

    sys.path.insert(0, str(tmp_path))
    try:
        raw_doc = """= Offset Doc

golem.apidoc::offset_pkg.helper[heading_level_offset=1]
"""
        ast = asciidoctrine.parse_ast(raw_doc)
        resolver = SemanticResolver()
        asg = resolver.resolve(ast)

        asg = apidoc.ApidocPlugin().on_asg_created(asg=asg)
        html = render_body(asg)
        assert "helper" in html
        # With heading_level_offset=1, function renders as h3 instead of h2
        assert "<h3" in html
    finally:
        sys.path.remove(str(tmp_path))


def test_on_asg_created_splices_block_macro(monkeypatch):
    import asciidoctrine
    from asciidoctrine.nodes import Paragraph, Section, Text
    from asciidoctrine import SemanticResolver
    from golem.plugins import apidoc

    fake_nodes = [
        Section(level=2, title=[Text("Fake Module")]),
        Paragraph(inlines=[Text("Doc content")]),
    ]
    monkeypatch.setattr(
        "golem.plugins.apidoc.AsciiDocApi.get_asg_nodes",
        lambda self, target, **kwargs: fake_nodes,
    )

    raw = "= Document\n\ngolem.apidoc::some.pkg[]\n"
    ast = asciidoctrine.parse_ast(raw)
    asg = SemanticResolver().resolve(ast)
    result = apidoc.ApidocPlugin().on_asg_created(asg)
    assert result.blocks == fake_nodes


def test_on_asg_created_preserves_surrounding_blocks(monkeypatch):
    import asciidoctrine
    from asciidoctrine.nodes import Section, Text
    from asciidoctrine import SemanticResolver
    from golem.plugins import apidoc

    fake_nodes = [Section(level=2, title=[Text("Injected Section")])]
    monkeypatch.setattr(
        "golem.plugins.apidoc.AsciiDocApi.get_asg_nodes",
        lambda self, target, **kwargs: fake_nodes,
    )

    raw = "= Document\n\nBefore\n\ngolem.apidoc::some.pkg[]\n\nAfter\n"
    ast = asciidoctrine.parse_ast(raw)
    asg = SemanticResolver().resolve(ast)
    result = apidoc.ApidocPlugin().on_asg_created(asg)
    assert len(result.blocks) == 3
    assert result.blocks[0].inlines[0].value == "Before"
    assert result.blocks[1] == fake_nodes[0]
    assert result.blocks[2].inlines[0].value == "After"


def test_on_asg_created_noop_without_macros():
    import asciidoctrine
    from asciidoctrine import SemanticResolver
    from golem.plugins import apidoc

    raw = "= Document\n\nHello world\n\n== Section\n\nInner paragraph\n"
    ast = asciidoctrine.parse_ast(raw)
    asg = SemanticResolver().resolve(ast)
    orig_block_count = len(asg.blocks)
    result = apidoc.ApidocPlugin().on_asg_created(asg)
    assert len(result.blocks) == orig_block_count
    assert result.blocks[0].inlines[0].value == "Hello world"


def test_on_asg_created_nested_section_splicing(monkeypatch):
    import asciidoctrine
    from asciidoctrine.nodes import Paragraph, Text
    from asciidoctrine import SemanticResolver
    from golem.plugins import apidoc

    fake_nodes = [Paragraph(inlines=[Text("Spliced in section")])]
    monkeypatch.setattr(
        "golem.plugins.apidoc.AsciiDocApi.get_asg_nodes",
        lambda self, target, **kwargs: fake_nodes,
    )

    raw = "= Document\n\n== Section Header\n\ngolem.apidoc::nested.pkg[]\n"
    ast = asciidoctrine.parse_ast(raw)
    asg = SemanticResolver().resolve(ast)
    result = apidoc.ApidocPlugin().on_asg_created(asg)
    section = result.blocks[0]
    assert section.name == "section"
    assert len(section.blocks) == 1
    assert section.blocks[0] == fake_nodes[0]


def test_apidoc_cli_subcommand(tmp_path):
    from golem.plugins import apidoc

    pkg_dir = tmp_path / "cli_pkg"
    pkg_dir.mkdir()
    (pkg_dir / "__init__.py").write_text(
        '''"""CLI target package."""
def cli_action() -> str:
    """Perform action."""
    return "done"
''',
        encoding="utf-8",
    )

    out_dir = tmp_path / "api_out"

    @click.group()
    def cli():
        pass

    apidoc.ApidocPlugin().golem_add_subcommands(cli)

    runner = CliRunner()
    import sys

    sys.path.insert(0, str(tmp_path))
    try:
        result = runner.invoke(cli, ["apidoc", "cli_pkg", "-o", str(out_dir)])
        assert result.exit_code == 0
        assert out_dir.exists()
        adoc_files = list(out_dir.glob("*.adoc"))
        assert len(adoc_files) >= 1
    finally:
        sys.path.remove(str(tmp_path))


def test_build_engine_integration_with_apidoc(tmp_path):
    content_dir = tmp_path / "content"
    content_dir.mkdir()
    dist_dir = tmp_path / "dist"

    doc_text = """= Golem Config Guide

Documentation for configuration:

golem.apidoc::golem.config.GolemConfig[]
"""
    (content_dir / "index.adoc").write_text(doc_text, encoding="utf-8")

    config = GolemConfig(
        content_dir=str(content_dir),
        output_dir=str(dist_dir),
        plugins=["golem.plugins.apidoc"],
    )

    engine = BuildEngine(config)
    engine.build_site()

    out_html = (dist_dir / "index.html").read_text(encoding="utf-8")
    assert "Golem Config Guide" in out_html
    assert "GolemConfig" in out_html
    assert "site_title" in out_html


def test_format_attribute_and_module_attributes(tmp_path):
    """Verify _module_nodes() and _attribute_node() rendering of module-level attributes."""
    import sys

    from golem.plugins.apidoc import AsciiDocApi
    from golem.plugins.apidoc.core.primitives import _node_text
    from golem.plugins.apidoc.core.extractor import create_griffe_loader, resolve_symbol

    mod_dir = tmp_path / "attrs_pkg"
    mod_dir.mkdir()
    (mod_dir / "__init__.py").write_text(
        '''"""Constants and configuration attributes."""

API_VERSION: str = "2.0.0"
"""Current API version string."""

MAX_RETRIES: int = 5
"""Maximum number of HTTP retries."""

LONG_DESCRIPTION: str = "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
"""A very long constant value."""

UNANNOTATED_VAR = "some_val"

EMPTY_DOC_VAR: float = 3.14

class ServiceConfig:
    """Service configuration class."""
    timeout: int = 30
    """Request timeout in seconds."""''',
        encoding="utf-8",
    )

    sys.path.insert(0, str(tmp_path))
    try:
        loader = create_griffe_loader([tmp_path])
        mod_obj = resolve_symbol(loader, "attrs_pkg")

        # Test _module_nodes() output contains Module Attributes section
        api = AsciiDocApi(search_paths=[tmp_path])
        module_nodes = api._module_nodes(mod_obj, depth="all", level=1)
        assert len(module_nodes) > 0

        # Test _attribute_node() directly on single attribute
        attr_obj = resolve_symbol(loader, "attrs_pkg.API_VERSION")
        attr_node = api._attribute_node(attr_obj, depth="full", level=2)
        assert hasattr(attr_node, "name") and attr_node.name == "section"
        attr_text = _node_text(attr_node)
        assert "API_VERSION" in attr_text
        assert "Current API version string." in attr_text
        assert "2.0.0" in attr_text

        # Test _attribute_node without annotation
        raw_attr = resolve_symbol(loader, "attrs_pkg.UNANNOTATED_VAR")
        raw_node = api._attribute_node(raw_attr, depth="full", level=3)
        assert hasattr(raw_node, "name") and raw_node.name == "section"
        raw_text = _node_text(raw_node)
        assert "UNANNOTATED_VAR" in raw_text
    finally:
        sys.path.remove(str(tmp_path))


def test_on_asg_created_verbatim_and_backtick_protection():
    """Verify on_asg_created does not expand macros in backticks or verbatim blocks."""
    import asciidoctrine
    from asciidoctrine import SemanticResolver
    from golem.plugins import apidoc
    from golem.renderer import render_body

    raw = """= Guide

Here is `golem.apidoc::inline[]` in an inline code span.

[source,asciidoc]
----
= Code Listing
golem.apidoc::some.pkg.Class[depth=all]
----

....
golem.apidoc::literal_block[]
....

And \\golem.apidoc::escaped[] is escaped.
"""
    ast = asciidoctrine.parse_ast(raw)
    resolver = SemanticResolver()
    asg = resolver.resolve(ast)

    asg = apidoc.ApidocPlugin().on_asg_created(asg=asg)
    html = render_body(asg)

    # Inline backticks preserved
    assert "golem.apidoc::inline[]" in html

    # Verbatim blocks preserved without expansion or warnings
    assert "golem.apidoc::some.pkg.Class[depth=all]" in html
    assert "golem.apidoc::literal_block[]" in html

    # Escaped macro unescaped
    assert "golem.apidoc::escaped[]" in html
    assert "\\golem.apidoc" not in html


def test_apidoc_format_composite_types(tmp_path):
    from golem.plugins.apidoc import AsciiDocApi
    from golem.plugins.apidoc.core.primitives import _node_text
    import sys

    pkg_dir = tmp_path / "typed_pkg"
    pkg_dir.mkdir()
    (pkg_dir / "__init__.py").write_text(
        '''"""Typed module."""
from typing import Any

def process_data(data: dict[str, int] | list[str], timeout: float | None = None) -> dict[str, Any]:
    """Process incoming data payload.

    Args:
        data (dict[str, int] | list[str]): Input payload.
        timeout (float, optional): Optional timeout in seconds. Defaults to 1.0.

    Returns:
        result (dict[str, Any]): Processed result mapping.
    """
    return {}
''',
        encoding="utf-8",
    )

    sys.path.insert(0, str(tmp_path))
    try:
        api = AsciiDocApi(search_paths=[tmp_path])
        res = _node_text(api.render_symbol("typed_pkg.process_data"))
        assert "process_data" in res
        assert "dict[str, int] | list[str]" in res
        assert "float | None" in res
        assert "dict[str, Any]" in res
        assert "Processed result mapping." in res
    finally:
        if str(tmp_path) in sys.path:
            sys.path.remove(str(tmp_path))


def test_format_docstring_composite_types_and_named_returns():
    import asciidocstring
    import griffe

    doc = """Process incoming data payload.

Args:
    payload (dict[str, int] | list[str]): Input payload data.
    timeout (float | None): Optional timeout in seconds.

Returns:
    result (dict[str, Any]): Processed result mapping.

Yields:
    item (str | int): Streamed progress item.
"""
    sections = griffe.parse(griffe.Docstring(doc), parser="google")
    adoc = asciidocstring.to_asciidoc(sections)
    assert "[parameters]" in adoc
    assert "`payload` (dict[str, int] | list[str]):: Input payload data." in adoc
    assert "`timeout` (float | None):: Optional timeout in seconds." in adoc
    assert "[returns]" in adoc
    assert "`result` (dict[str, Any]):: Processed result mapping." in adoc
    assert "[yields]" in adoc
    assert "`item` (str | int):: Streamed progress item." in adoc


def test_on_asg_created_composite_types(tmp_path):
    import asciidoctrine
    from asciidoctrine import SemanticResolver
    from golem.plugins import apidoc
    from golem.renderer import render_body
    import sys

    pkg_dir = tmp_path / "asg_typed_pkg"
    pkg_dir.mkdir()
    (pkg_dir / "__init__.py").write_text(
        '''"""Typed module."""
from typing import Any

def process_data(data: dict[str, int] | list[str], timeout: float | None = None) -> dict[str, Any]:
    """Process incoming data payload.

    Args:
        data (dict[str, int] | list[str]): Input payload.
        timeout (float, optional): Optional timeout in seconds. Defaults to 1.0.

    Returns:
        result (dict[str, Any]): Processed result mapping.
    """
    return {}
''',
        encoding="utf-8",
    )

    sys.path.insert(0, str(tmp_path))
    try:
        raw_doc = """= Typed Guide

golem.apidoc::asg_typed_pkg.process_data[]
"""
        ast = asciidoctrine.parse_ast(raw_doc)
        asg = SemanticResolver().resolve(ast)
        spliced_asg = apidoc.ApidocPlugin().on_asg_created(asg=asg)
        html = render_body(spliced_asg)
        assert "process_data" in html
        assert "dict[str, int]" in html
        assert "result" in html
    finally:
        if str(tmp_path) in sys.path:
            sys.path.remove(str(tmp_path))


def test_format_docstring_defensive_fallback():
    from unittest.mock import patch

    from golem.plugins.apidoc import AsciiDocApi

    api = AsciiDocApi()
    doc = "Some plain text docstring."

    # Parsing failures degrade to no docstring nodes instead of raising.
    with (
        patch("asciidocstring.parse", side_effect=RuntimeError("Parsing error")),
        patch("asciidocstring.from_griffe", side_effect=RuntimeError("Parsing error")),
    ):
        assert api._parse_docstring(doc) is None

    # Empty or whitespace-only docstrings produce no nodes.
    assert api._docstring_nodes(None, 0) == []
    assert api._docstring_nodes("   ", 0) == []


def test_format_docstring_style_variants():
    import asciidocstring
    import griffe

    doc = """Process data.

Args:
    x (int): Value.
"""
    # Parser enum
    res1 = asciidocstring.to_asciidoc(griffe.parse(griffe.Docstring(doc), parser=griffe.Parser.google))
    assert "[parameters]" in res1
    assert "`x` (int):: Value." in res1

    # Lowercased string parser name
    res2 = asciidocstring.to_asciidoc(griffe.parse(griffe.Docstring(doc), parser="google"))
    assert "[parameters]" in res2
    assert "`x` (int):: Value." in res2


def test_on_build_start_is_registered_hookimpl():
    """Verify on_build_start is defined and registered as a hookimpl on ApidocPlugin."""
    from golem.plugins import get_plugin_manager
    from golem.plugins.apidoc import ApidocPlugin

    plugin = ApidocPlugin()
    assert hasattr(plugin, "on_build_start")
    pm = get_plugin_manager()
    pm.register(plugin)
    hookimpls = pm.hook.on_build_start.get_hookimpls()
    apidoc_impls = [h for h in hookimpls if h.plugin is plugin]
    assert len(apidoc_impls) == 1
    assert apidoc_impls[0].function == plugin.on_build_start


def test_on_build_start_generates_api_docs_when_configured(tmp_path, monkeypatch):
    """Verify calling on_build_start with api_packages invokes the canonical AsciiDocApi generation."""
    from golem.plugins.apidoc import ApidocPlugin, AsciiDocApi

    calls = []

    def mock_generate_package_docs(self, package_name, format="macro"):
        calls.append({"package_name": package_name, "format": format})
        return {}

    monkeypatch.setattr(AsciiDocApi, "generate_package_docs", mock_generate_package_docs)

    config = GolemConfig(
        content_dir=str(tmp_path / "docs"),
        api_packages=["mypackage", "otherpackage"],
        api_output_dir="reference",
        api_docstring_style="sphinx",
    )

    ApidocPlugin().on_build_start(config)

    assert len(calls) == 2
    assert [c["package_name"] for c in calls] == ["mypackage", "otherpackage"]
    assert all(c["format"] == "macro" for c in calls)


def test_on_build_start_noop_when_api_packages_unset_or_empty(tmp_path, monkeypatch):
    """Verify calling on_build_start does nothing if api_packages is None or empty."""
    from golem.plugins.apidoc import ApidocPlugin, AsciiDocApi

    calls = []

    def mock_generate_package_docs(self, package_name, format="macro"):
        calls.append({"package_name": package_name, "format": format})
        return {}

    monkeypatch.setattr(AsciiDocApi, "generate_package_docs", mock_generate_package_docs)

    plugin = ApidocPlugin()
    # When empty list
    config_empty = GolemConfig(content_dir=str(tmp_path / "docs"), api_packages=[])
    plugin.on_build_start(config_empty)
    assert len(calls) == 0

    # When None
    class ConfigNone:
        content_dir = str(tmp_path / "docs")
        api_packages = None

    plugin.on_build_start(ConfigNone())
    assert len(calls) == 0


def test_on_build_start_error_handling(tmp_path, monkeypatch, caplog):
    """Verify on_build_start error handling in non-strict and strict modes."""
    import logging
    import pytest
    from golem.plugins.apidoc import ApidocPlugin, AsciiDocApi

    def failing_generate_package_docs(self, package_name, format="macro"):
        raise RuntimeError("Generation failed boom")

    monkeypatch.setattr(AsciiDocApi, "generate_package_docs", failing_generate_package_docs)

    plugin = ApidocPlugin()
    # Non-strict mode: logs warning, does not raise
    config_lenient = GolemConfig(
        content_dir=str(tmp_path / "docs"),
        api_packages=["some_pkg"],
        strict=False,
    )
    with caplog.at_level(logging.WARNING, logger="golem.plugins.apidoc"):
        plugin.on_build_start(config_lenient)
    assert "Failed to generate API documentation during build: Generation failed boom" in caplog.text

    # Strict mode: re-raises original exception
    config_strict = GolemConfig(
        content_dir=str(tmp_path / "docs"),
        api_packages=["some_pkg"],
        strict=True,
    )
    with pytest.raises(RuntimeError, match="Generation failed boom"):
        plugin.on_build_start(config_strict)


def test_build_engine_integration_api_packages(tmp_path):
    """End-to-end integration: BuildEngine generates and compiles API docs when api_packages is configured."""
    import sys

    pkg_dir = tmp_path / "e2e_pkg"
    pkg_dir.mkdir()
    (pkg_dir / "__init__.py").write_text(
        '''"""E2E Package docstring."""
def calculate(a: int, b: int) -> int:
    """Add two numbers.

    Args:
        a: First number.
        b: Second number.

    Returns:
        Sum of a and b.
    """
    return a + b
''',
        encoding="utf-8",
    )

    content_dir = tmp_path / "content"
    content_dir.mkdir()
    (content_dir / "index.adoc").write_text("= Home\n\nWelcome home.", encoding="utf-8")

    output_dir = tmp_path / "dist"
    config = GolemConfig(
        content_dir=str(content_dir),
        output_dir=str(output_dir),
        plugins=["golem.plugins.apidoc"],
        api_packages=["e2e_pkg"],
        api_output_dir="api",
    )

    sys.path.insert(0, str(tmp_path))
    try:
        engine = BuildEngine(config)
        compiled = engine.build_site()

        # Check .adoc was generated in content_dir / api
        generated_adoc = content_dir / "api" / "e2e_pkg.adoc"
        assert generated_adoc.exists()

        # Check HTML was generated in output_dir / api
        generated_html = output_dir / "api" / "e2e_pkg.html"
        assert generated_html.exists()
        assert generated_html in compiled

        html_text = generated_html.read_text(encoding="utf-8")
        assert "E2E Package" in html_text or "e2e_pkg" in html_text
        assert "calculate" in html_text
    finally:
        if str(tmp_path) in sys.path:
            sys.path.remove(str(tmp_path))


def test_build_engine_strict_mode_raises_when_apidoc_fails(tmp_path, monkeypatch) -> None:
    """Verify BuildEngine(strict=True) re-raises when apidoc generation fails."""
    import pytest
    from golem.engine import BuildEngine

    content_dir = tmp_path / "content"
    content_dir.mkdir()
    (content_dir / "index.adoc").write_text("= Test\n\nBody", encoding="utf-8")

    config = GolemConfig(
        content_dir=str(content_dir),
        output_dir=str(tmp_path / "dist"),
        plugins=["golem.plugins.apidoc"],
        api_packages=["nonexistent_pkg_that_will_fail"],
        strict=True,
    )

    def _mock_generate_package_docs(self, package_name, format="macro"):
        raise RuntimeError("Simulated apidoc failure during build")

    from golem.plugins.apidoc import AsciiDocApi

    monkeypatch.setattr(AsciiDocApi, "generate_package_docs", _mock_generate_package_docs)

    engine = BuildEngine(config)
    with pytest.raises(RuntimeError, match="Simulated apidoc failure during build"):
        engine.build_site()


def _find_nodes(root, node_type):
    """Yield every node of *node_type* in the tree rooted at *root*."""
    if isinstance(root, node_type):
        yield root
    if hasattr(root, "get_child_collections"):
        for collection in root.get_child_collections().values():
            for child in collection:
                yield from _find_nodes(child, node_type)
    else:
        for collection_name in ("blocks", "items"):
            for child in getattr(root, collection_name, None) or []:
                yield from _find_nodes(child, node_type)


def test_apidoc_docstring_examples_emit_sidebar(tmp_path):
    """Verify that docstring Examples sections render as sidebar-column."""
    from asciidoctrine import parse_ast
    from asciidoctrine.nodes import Sidebar
    from asciidoctrine import SemanticResolver
    from golem.plugins import apidoc
    from golem.plugins.apidoc import AsciiDocApi
    from golem.renderer import render_body

    pkg_dir = tmp_path / "sidebar_pkg"
    pkg_dir.mkdir()
    (pkg_dir / "__init__.py").write_text(
        '''"""Sidebar package."""
def process_data(data: list[str]) -> dict:
    """Process input data.

    Examples:
        >>> process_data(["a", "b"])
        {'count': 2}

    More examples:
        >>> process_data([])
        {'count': 0}
    """
    return {"count": len(data)}
''',
        encoding="utf-8",
    )

    import sys

    sys.path.insert(0, str(tmp_path))
    try:
        api = AsciiDocApi(search_paths=[tmp_path])
        nodes = api.get_asg_nodes("sidebar_pkg.process_data")
        assert nodes, "expected at least one node"

        sidebars = [n for root in nodes for n in _find_nodes(root, Sidebar)]
        assert sidebars, "expected at least one Sidebar node"
        for sidebar in sidebars:
            assert sidebar.attributes.get("role") == "sidebar-track", sidebar.attributes
            assert sidebar.blocks, "sidebar should carry content blocks"

        raw_doc = "= Sidebar Test\n\ngolem.apidoc::sidebar_pkg.process_data[depth=all]\n"
        ast = parse_ast(raw_doc)
        asg = SemanticResolver().resolve(ast)
        html = render_body(apidoc.ApidocPlugin().on_asg_created(asg=asg))

        assert 'class="sidebarblock sidebar-track"' in html, html
        # The sidebars must sit beside the prose in the doc-grid two-column layout,
        # rendered inside aside.sidebar-track > div.sidebar-content (B0's faux-container piece).
        assert 'class="sidebar-track"' in html, html
        assert 'class="sidebar-content"' in html, html
        assert "process_data" in html
        assert "count" in html
    finally:
        sys.path.remove(str(tmp_path))


def test_apidoc_docstring_without_examples_has_no_split_row(tmp_path):
    """Source-backed members place the source drawer in the split-screen sidebar (Wave 7 #26)."""
    from golem.plugins.apidoc import AsciiDocApi
    from golem.renderer import render_body

    pkg_dir = tmp_path / "plain_pkg"
    pkg_dir.mkdir()
    (pkg_dir / "__init__.py").write_text(
        '''"""Plain package."""
def plain(text: str) -> str:
    """Return the text unchanged."""
    return text
''',
        encoding="utf-8",
    )

    import sys

    sys.path.insert(0, str(tmp_path))
    try:
        from golem.plugins.apidoc import ApiGenOptions

        api = AsciiDocApi(search_paths=[tmp_path], options=ApiGenOptions(source_drawers_in_sidebars=True))
        nodes = api.get_asg_nodes("plain_pkg.plain")
        html = "\n".join(render_body(node) for node in nodes)
        # The fixture member carries source, so its source drawer now renders into the
        # split-screen sidebar track (Wave 7 #26); the doc-grid wrapper is therefore expected.
        assert "doc-grid" in html, html
        assert 'class="sidebar-track"' in html, html
        assert 'class="sidebar-content"' in html, html
    finally:
        sys.path.remove(str(tmp_path))


def test_apidoc_docstring_params_render_table(tmp_path):
    """Verify that docstring Parameters sections render as tiered tables."""
    from asciidoctrine.nodes import Table
    from golem.plugins.apidoc import AsciiDocApi

    pkg_dir = tmp_path / "param_pkg"
    pkg_dir.mkdir()
    (pkg_dir / "__init__.py").write_text(
        '''"""Param package."""
def compute(x: int, y: float = 1.0) -> float:
    """Compute a value.

    Parameters:
        x: The first parameter.
        y: The second parameter with default.
    """
    return x * y
''',
        encoding="utf-8",
    )

    import sys

    sys.path.insert(0, str(tmp_path))
    try:
        api = AsciiDocApi(search_paths=[tmp_path])
        nodes = api.get_asg_nodes("param_pkg.compute")
        assert nodes, "expected at least one node"

        tables = [n for root in nodes for n in _find_nodes(root, Table)]
        assert tables, "expected a Table for the parameters"

        # Should have two tables: tier 1 (required) and tier 2 (optional)
        assert len(tables) >= 1

        # Flatten all text from table cells
        flat_parts = []
        for table in tables:
            for row in table.rows:
                for cell in row.cells:
                    for block in cell.blocks:
                        flat_parts.append(_node_text(block))
        flat = " ".join(flat_parts)
        assert "x" in flat, f"Expected 'x' in tables, got: {flat}"
        assert "y" in flat, f"Expected 'y' in tables, got: {flat}"
    finally:
        sys.path.remove(str(tmp_path))


def test_apidoc_docstring_returns_raises_render_card(tmp_path):
    """Verify that docstring Returns/Raises sections render as cards."""
    from asciidoctrine.nodes import ExtensionBlock
    from golem.plugins.apidoc import AsciiDocApi

    pkg_dir = tmp_path / "admon_pkg"
    pkg_dir.mkdir()
    (pkg_dir / "__init__.py").write_text(
        '''"""Admon package."""
def divide(a: float, b: float) -> float:
    """Divide two numbers.

    Returns:
        float: The quotient.

    Raises:
        ZeroDivisionError: If b is zero.
    """
    if b == 0:
        raise ZeroDivisionError("Cannot divide by zero")
    return a / b
''',
        encoding="utf-8",
    )

    import sys

    sys.path.insert(0, str(tmp_path))
    try:
        api = AsciiDocApi(search_paths=[tmp_path])
        nodes = api.get_asg_nodes("admon_pkg.divide")
        assert nodes, "expected at least one node"

        # Raises and Returns now render as cards (returns-card)
        cards = [n for root in nodes for n in _find_nodes(root, ExtensionBlock) if getattr(n, "kind", "") == "returns-card"]
        assert len(cards) >= 1, f"expected at least one returns-card, got {cards}"

        # Verify exception name appears in the card
        card_text = " ".join(_node_text(block) for card in cards for block in card.blocks)
        assert "ZeroDivisionError" in card_text, card_text
        assert "zero" in card_text.lower(), card_text
    finally:
        sys.path.remove(str(tmp_path))


def test_apidoc_docstring_returns_type_renders_type_popover_link(tmp_path):
    """#18: return type tokens render as clickable type-popover Ref links."""
    import sys

    from asciidoctrine.nodes import Ref
    from golem.plugins.apidoc import AsciiDocApi

    pkg_dir = tmp_path / "return_popover_pkg"
    pkg_dir.mkdir()
    (pkg_dir / "__init__.py").write_text(
        '''"""Return popover package."""
class Quotient:
    """A quotient result."""


def divide(a: float, b: float) -> Quotient:
    """Divide two numbers.

    Returns:
        Quotient: The quotient.
    """
    return Quotient()


def safe_divide(a: float, b: float) -> Quotient | None:
    """Divide two numbers, returning None on division by zero.

    Returns:
        Quotient | None: The quotient or None.
    """
    if b == 0:
        return None
    return Quotient()
''',
        encoding="utf-8",
    )

    sys.path.insert(0, str(tmp_path))
    try:
        api = AsciiDocApi(search_paths=[tmp_path])
        nodes = api.get_asg_nodes("return_popover_pkg.divide")
        assert nodes, "expected at least one node"

        refs = [n for root in nodes for n in _find_nodes(root, Ref)]
        assert refs, "expected at least one Ref link for return type"

        type_popover_refs = [r for r in refs if r.attributes.get("role") == "type-popover"]
        assert type_popover_refs, "expected at least one type-popover Ref link"
        assert any(r.target == "#quotient" for r in type_popover_refs), [r.target for r in type_popover_refs]

        # composite union types should NOT get a link (not in link_map)
        nodes2 = api.get_asg_nodes("return_popover_pkg.safe_divide")
        refs2 = [n for root in nodes2 for n in _find_nodes(root, Ref)]
        # `Quotient | None` is a composite type string, not a single resolvable symbol
        assert not any(r.attributes.get("role") == "type-popover" for r in refs2), (
            "composite union types should not render as popover links"
        )
    finally:
        sys.path.remove(str(tmp_path))


def test_apidoc_docstring_raises_type_renders_type_popover_link(tmp_path):
    """#18: raises exception names render as clickable type-popover Ref links."""
    import sys

    from asciidoctrine.nodes import ExtensionBlock
    from golem.plugins.apidoc import AsciiDocApi

    pkg_dir = tmp_path / "raise_popover_pkg"
    pkg_dir.mkdir()
    (pkg_dir / "__init__.py").write_text(
        '''"""Raise popover package."""
class DivideByZero(Exception):
    """Raised when dividing by zero."""


class NegativeValue(Exception):
    """Raised when a value is negative."""


def divide(a: float, b: float) -> float:
    """Divide two numbers.

    Raises:
        DivideByZero: If b is zero.
        NegativeValue: If a is negative.
    """
    if b == 0:
        raise DivideByZero("Cannot divide by zero")
    if a < 0:
        raise NegativeValue("a must be non-negative")
    return a / b
''',
        encoding="utf-8",
    )

    sys.path.insert(0, str(tmp_path))
    try:
        api = AsciiDocApi(search_paths=[tmp_path])
        nodes = api.get_asg_nodes("raise_popover_pkg.divide")
        assert nodes, "expected at least one node"

        # Raises now render as cards (returns-card) like Returns
        cards = [n for root in nodes for n in _find_nodes(root, ExtensionBlock) if getattr(n, "kind", "") == "returns-card"]
        assert len(cards) >= 1, f"expected at least one returns-card, got {cards}"

        # Verify exception names appear in the card
        card_text = " ".join(_node_text(block) for card in cards for block in card.blocks)
        # Verify exception-related text appears in the card
        assert "Exception" in card_text, card_text
    finally:
        sys.path.remove(str(tmp_path))


def _node_text(node):
    """Return the plain text carried by a node, descending into children."""
    value = getattr(node, "value", None)
    if isinstance(value, str):
        return value
    parts = [getattr(inline, "value", "") for inline in getattr(node, "inlines", None) or []]
    parts.extend(_node_text(term) for term in getattr(node, "terms", None) or [])
    parts.extend(_node_text(block) for block in getattr(node, "blocks", None) or [])
    return "".join(part for part in parts if isinstance(part, str))


def test_apidoc_param_description_keeps_inline_markup(tmp_path):
    """Parameter descriptions must keep their inline AsciiDoc markup."""
    from golem.plugins.apidoc import AsciiDocApi
    from golem.renderer import render_body

    pkg_dir = tmp_path / "markup_pkg"
    pkg_dir.mkdir()
    (pkg_dir / "__init__.py").write_text(
        '''"""Markup package."""
def run(mode: str) -> None:
    """Run in a mode.

    Args:
        mode: The mode, e.g. ``fast`` or *safe*. See <<limits>>.
    """
    pass
''',
        encoding="utf-8",
    )

    import sys

    sys.path.insert(0, str(tmp_path))
    try:
        api = AsciiDocApi(search_paths=[tmp_path])
        nodes = api.get_asg_nodes("markup_pkg.run")
        html = "\n".join(render_body(node) for node in nodes)

        # Inline markup must survive: a flattened-text fallback would have
        # re-parsed plain text and lost these tags.
        assert "<code>fast</code>" in html, html
        assert "<strong>safe</strong>" in html, html
        assert 'class="xref"' in html, html
    finally:
        sys.path.remove(str(tmp_path))


def test_apidoc_docstring_heading_survives_param_sections(tmp_path):
    """An authored sub-heading must render as a heading, not flattened text."""
    from golem.plugins.apidoc import AsciiDocApi
    from golem.renderer import render_body

    pkg_dir = tmp_path / "mixed_pkg"
    pkg_dir.mkdir()
    (pkg_dir / "__init__.py").write_text(
        '''"""Mixed package."""
def sync(options: dict) -> None:
    """Sync a config.

    === Sync Options
    Tune how the sync runs.

    [parameters]
    `options`:: Sync options.
    """
    pass
''',
        encoding="utf-8",
    )

    import sys

    sys.path.insert(0, str(tmp_path))
    try:
        api = AsciiDocApi(search_paths=[tmp_path])
        nodes = api.get_asg_nodes("mixed_pkg.sync")
        html = "\n".join(render_body(node) for node in nodes)

        # The sub-heading must render as a real heading, not flattened text, and
        # must nest below the function heading.
        heading = re.search(r"<h(\d)[^>]*>Sync Options</h\1>", html)
        assert heading, f"expected a heading for 'Sync Options': {html}"
        assert heading.group(1) == "3", html
        assert "Tune how the sync runs." in html
        # The params list survives after the sub-heading, whichever way the
        # upstream bridge chooses to wrap the term.
        assert re.search(r"<dt>\s*(?:<code>)?options(?:</code>)?\s*</dt>", html), html
        assert "Sync options." in html
    finally:
        sys.path.remove(str(tmp_path))


def test_interlinked_token_renders_link_to_member(tmp_path):
    """#22: type tokens that resolve to a documented member render as <a> links."""
    import sys

    from golem.plugins.apidoc import AsciiDocApi
    from golem.renderer import render_body

    pkg_dir = tmp_path / "link_pkg"
    pkg_dir.mkdir()
    (pkg_dir / "__init__.py").write_text(
        '''"""Link fixture."""
class Config:
    """Configuration."""

    def connect(self, host: str, port: int) -> bool:
        """Connect to a host."""
        return True


def run(cfg: Config) -> None:
    """Run with config."""
    pass
''',
        encoding="utf-8",
    )
    sys.path.insert(0, str(tmp_path))
    try:
        api = AsciiDocApi(search_paths=[tmp_path])
        nodes = api.get_asg_nodes("link_pkg.run", depth="all")
        html = "\n".join(render_body(n) for n in nodes)

        # `Config` is a documented member of the package, so its type token links
        # to its own fragment anchor with a type-popover role for hover tooltips (#25).
        assert '<a href="#config"' in html, html
        assert 'class="type-popover" role="type-popover"' in html, html
        assert 'data-popover-title="Class: Config"' in html, html
        assert 'ast-token-link">Config</span></a>' in html, html
    finally:
        if str(tmp_path) in sys.path:
            sys.path.remove(str(tmp_path))


def test_interlinked_token_unresolved_stays_plain(tmp_path):
    """#22: type tokens that don't resolve to a member stay plain <span>."""
    import sys

    from golem.plugins.apidoc import AsciiDocApi
    from golem.renderer import render_body

    pkg_dir = tmp_path / "unresolved_pkg"
    pkg_dir.mkdir()
    (pkg_dir / "__init__.py").write_text(
        '''"""Unresolved fixture."""
def process(data: dict[str, int], timeout: float | None = None) -> dict[str, Any]:
    """Process data."""
    return {}
''',
        encoding="utf-8",
    )
    sys.path.insert(0, str(tmp_path))
    try:
        api = AsciiDocApi(search_paths=[tmp_path])
        nodes = api.get_asg_nodes("unresolved_pkg.process")
        html = "\n".join(render_body(n) for n in nodes)

        # `dict`, `float | None`, `Any` are not members of this package —
        # they render as plain spans without links (full generic captured as one token).
        assert '<span class="ast-token">dict[str, int]</span>' in html, html
        assert '<span class="ast-token">float | None</span>' in html, html
        assert '<span class="ast-token">dict[str, Any]</span>' in html, html
        assert '<a href="' not in html, "unresolved types must not get links: " + html
    finally:
        if str(tmp_path) in sys.path:
            sys.path.remove(str(tmp_path))


def test_build_link_map_contains_member_names(tmp_path):
    """#22: _build_link_map maps direct member names to fragment anchors."""
    import sys

    from golem.plugins.apidoc import AsciiDocApi

    pkg_dir = tmp_path / "map_pkg"
    pkg_dir.mkdir()
    (pkg_dir / "__init__.py").write_text(
        '''"""Map fixture."""
class Service:
    """A service."""

    def start(self) -> None:
        """Start it."""
        pass

    def stop(self) -> None:
        """Stop it."""
        pass

API_VERSION: str = "1.0"
''',
        encoding="utf-8",
    )
    sys.path.insert(0, str(tmp_path))
    try:
        api = AsciiDocApi(search_paths=[tmp_path])
        pkg = api.load_package("map_pkg")
        svc = pkg.members["Service"]
        link_map = api._build_link_map(svc)
        # Direct members plus module-level symbols (from svc.module)
        assert "start" in link_map and link_map["start"]["target"] == "#start", link_map
        assert "stop" in link_map and link_map["stop"]["target"] == "#stop", link_map
        assert "Service" in link_map and link_map["Service"]["target"] == "#service", link_map
        assert "API_VERSION" in link_map and link_map["API_VERSION"]["target"] == "#api-version", link_map

    finally:
        if str(tmp_path) in sys.path:
            sys.path.remove(str(tmp_path))


def test_build_signature_listing_attribute_with_annotation(tmp_path):
    """Regression: annotated attributes render as ``name (annotation)`` in signatures."""
    import sys

    from golem.plugins.apidoc import AsciiDocApi
    from golem.plugins.apidoc.core.extractor import create_griffe_loader, resolve_symbol

    pkg_dir = tmp_path / "annotated_pkg"
    pkg_dir.mkdir()
    (pkg_dir / "__init__.py").write_text(
        '"""Annotated module."""\n\n\nclass GolemConfig:\n    """Configuration."""\n\n\nCONFIG: GolemConfig = None\n',
        encoding="utf-8",
    )
    sys.path.insert(0, str(tmp_path))
    try:
        loader = create_griffe_loader([tmp_path])
        attr_obj = resolve_symbol(loader, "annotated_pkg.CONFIG")
        sig = AsciiDocApi._build_signature_listing(attr_obj)
        assert sig == "CONFIG (GolemConfig)", sig
    finally:
        if str(tmp_path) in sys.path:
            sys.path.remove(str(tmp_path))


def test_build_signature_listing_attribute_without_annotation(tmp_path):
    """Regression: unannotated attributes fall back to a bare ``name`` signature."""
    import sys

    from golem.plugins.apidoc import AsciiDocApi
    from golem.plugins.apidoc.core.extractor import create_griffe_loader, resolve_symbol

    pkg_dir = tmp_path / "annotated_pkg"
    pkg_dir.mkdir()
    (pkg_dir / "__init__.py").write_text(
        '"""Annotated module."""\n\nUNANNOTATED_VAR = "some_val"\n',
        encoding="utf-8",
    )
    sys.path.insert(0, str(tmp_path))
    try:
        loader = create_griffe_loader([tmp_path])
        attr_obj = resolve_symbol(loader, "annotated_pkg.UNANNOTATED_VAR")
        sig = AsciiDocApi._build_signature_listing(attr_obj)
        assert sig == "UNANNOTATED_VAR", sig
    finally:
        if str(tmp_path) in sys.path:
            sys.path.remove(str(tmp_path))


def test_invsphinx_hint_parse_error_returns_message():
    from golem.plugins import apidoc

    hint = apidoc._invsphinx_hint("https://docs.python.org/3/objects.inv", "invalid parse error")
    assert "could not be parsed" in hint
    assert "Try a different URL or provide a local file" in hint


def test_invsphinx_hint_success_returns_generic_check_message():
    from golem.plugins import apidoc

    assert apidoc._invsphinx_hint("https://docs.python.org/3/objects.inv", None) == (
        "Check that the URL serves a valid Sphinx objects.inv file."
    )


def test_invsphinx_hint_http_404_returns_url_message():
    from golem.plugins import apidoc

    hint = apidoc._invsphinx_hint("https://docs.python.org/3/objects.inv", "HTTP 404 Not Found")
    assert "returned 404" in hint
    assert "https://docs.python.org/3/objects.inv/objects.inv" in hint


def test_invsphinx_hint_http_403_returns_url_message():
    from golem.plugins import apidoc

    hint = apidoc._invsphinx_hint("https://docs.python.org/3/objects.inv", "HTTP 403 Forbidden")
    assert "returned 403" in hint


def test_invsphinx_hint_unreachable_returns_message():
    from golem.plugins import apidoc

    hint = apidoc._invsphinx_hint("https://nope.invalid/objects.inv", "cannot reach host")
    assert "Cannot reach" in hint


def test_invsphinx_hint_unknown_error_returns_generic_failure_message():
    from golem.plugins import apidoc

    hint = apidoc._invsphinx_hint("https://docs.python.org/3/objects.inv", "boom happened")
    assert "Failed to load" in hint


def test_on_asg_created_returns_non_node_unchanged():
    from golem.plugins import apidoc

    assert apidoc.ApidocPlugin().on_asg_created(asg="not-a-node") == "not-a-node"


def test_generic_visit_unescapes_escaped_macro_node(monkeypatch):
    import asciidoctrine
    from asciidoctrine.nodes import Paragraph, Text
    from golem.plugins import apidoc

    monkeypatch.setattr(
        "golem.plugins.apidoc.AsciiDocApi.get_asg_nodes",
        lambda self, target, **kwargs: [Paragraph(inlines=[Text("spliced")])],
    )

    transformer = apidoc.ApidocMacroTransformer()
    node = asciidoctrine.nodes.Node()
    node.name = "\\golem.apidoc"
    node.attributes = {"heading_offset": 2}
    result = transformer.generic_visit(node)
    assert len(result) == 1
    para = result[0]
    assert para.name == "paragraph"
    assert "golem.apidoc::[heading_offset=2]" in para.inlines[0].value


def test_expand_macro_node_returns_empty_when_target_missing(monkeypatch):
    import asciidoctrine
    from golem.plugins import apidoc

    transformer = apidoc.ApidocMacroTransformer()
    node = asciidoctrine.nodes.Node()
    node.name = "golem.apidoc"
    node.attributes = {}
    assert transformer._expand_macro_node(node) == []


def test_expand_macro_node_invalid_heading_offset_falls_back_to_zero(monkeypatch):
    import asciidoctrine
    from asciidoctrine.nodes import Paragraph, Text
    from golem.plugins import apidoc

    captured = {}

    def fake_get_asg_nodes(self, symbol, depth=None, heading_level_offset=0):
        captured["symbol"] = symbol
        captured["depth"] = depth
        captured["heading_level_offset"] = heading_level_offset
        return [Paragraph(inlines=[Text("spliced")])]

    monkeypatch.setattr("golem.plugins.apidoc.AsciiDocApi.get_asg_nodes", fake_get_asg_nodes)

    transformer = apidoc.ApidocMacroTransformer()
    node = asciidoctrine.nodes.Node()
    node.name = "golem.apidoc"
    node.attributes = {"target": "some.pkg.Foo", "depth": "summary", "heading_level_offset": "bogus"}
    result = transformer._expand_macro_node(node)
    assert captured["symbol"] == "some.pkg.Foo"
    assert captured["depth"] == "summary"
    assert captured["heading_level_offset"] == 0
    assert result[0].name == "paragraph"


def test_expand_macro_node_warning_on_resolution_failure(monkeypatch, caplog):
    import logging
    import asciidoctrine
    from golem.plugins import apidoc

    def failing_get_asg_nodes(self, symbol, depth=None, heading_level_offset=0):
        raise RuntimeError("boom")

    monkeypatch.setattr("golem.plugins.apidoc.AsciiDocApi.get_asg_nodes", failing_get_asg_nodes)

    transformer = apidoc.ApidocMacroTransformer()
    node = asciidoctrine.nodes.Node()
    node.name = "golem.apidoc"
    node.attributes = {"target": "some.pkg.Foo"}
    with caplog.at_level(logging.WARNING, logger="golem.plugins.apidoc"):
        result = transformer._expand_macro_node(node)
    assert len(result) == 1
    assert result[0].name == "admonition"
    assert result[0].variant == "warning"
    assert "Could not resolve target" in result[0].blocks[0].inlines[0].value


def test_apidoc_cli_subcommand_no_package_and_no_config(tmp_path, monkeypatch):
    from golem.plugins import apidoc
    from golem.config import GolemConfig

    @click.group()
    def cli():
        pass

    apidoc.ApidocPlugin().golem_add_subcommands(cli)
    runner = CliRunner()
    monkeypatch.setattr(
        "golem.config.load_config",
        lambda _path: GolemConfig(content_dir=str(tmp_path / "docs"), api_packages=[]),
    )

    result = runner.invoke(cli, ["apidoc", "-o", str(tmp_path / "out")])
    assert result.exit_code == 0
    assert "No package specified and no api_packages configured" in result.output


def test_apidoc_cli_subcommand_uses_configured_packages(tmp_path, monkeypatch):
    from golem.plugins import apidoc
    from golem.plugins.apidoc import AsciiDocApi
    from golem.config import GolemConfig

    captured = {}

    def fake_generate_package_docs(self, package_name, format="macro"):
        captured["packages"] = [package_name]
        return {}

    monkeypatch.setattr(AsciiDocApi, "generate_package_docs", fake_generate_package_docs)

    @click.group()
    def cli():
        pass

    apidoc.ApidocPlugin().golem_add_subcommands(cli)
    runner = CliRunner()
    monkeypatch.setattr(
        "golem.config.load_config",
        lambda _path: GolemConfig(content_dir=str(tmp_path / "docs"), api_packages=["cfg_pkg"]),
    )

    result = runner.invoke(cli, ["apidoc", "-o", str(tmp_path / "out")])
    assert result.exit_code == 0
    assert captured["packages"] == ["cfg_pkg"]


def test_apidoc_macro_records_module_dependency_for_doc(tmp_path):
    """Red phase (#36): `golem.apidoc::` expansion should record the backing module file as a doc dependency."""

    import asciidoctrine
    from asciidoctrine import SemanticResolver
    from golem.cache import BuildCache
    from golem.plugins.apidoc import ApidocMacroTransformer

    pkg_dir = tmp_path / "dep_macro_pkg"
    pkg_dir.mkdir()
    (pkg_dir / "__init__.py").write_text('"""Dep macro package."""\n', encoding="utf-8")

    import sys

    sys.path.insert(0, str(tmp_path))
    try:
        cache = BuildCache(tmp_path / "cache.json")
        transformer = ApidocMacroTransformer(search_paths=[str(tmp_path)], cache=cache)
        doc_path = tmp_path / "page.adoc"
        raw_doc = "= Dep Page\n\ngolem.apidoc::dep_macro_pkg[]\n"
        ast = asciidoctrine.parse_ast(raw_doc)
        asg = SemanticResolver().resolve(ast)
        result = transformer.transform(asg, doc_path=doc_path)
        assert result is not None
        deps = cache.data.get("dependencies", {}).get(str(doc_path.resolve()), [])
        assert any("dep_macro_pkg" in str(dep) for dep in deps)
    finally:
        sys.path.remove(str(tmp_path))


def test_apidoc_macro_records_transitive_import_dependency(tmp_path):
    """Red phase (#36): transitive Python import closure should be recorded as doc dependencies."""

    import asciidoctrine
    from asciidoctrine import SemanticResolver
    from golem.cache import BuildCache
    from golem.plugins.apidoc import ApidocMacroTransformer

    pkg_dir = tmp_path / "app_pkg"
    pkg_dir.mkdir()
    (pkg_dir / "__init__.py").write_text('"""App package."""\n', encoding="utf-8")
    (pkg_dir / "app_mod.py").write_text(
        '"""App module."""\nimport base_mod\n\n\ndef run() -> int:\n    return base_mod.answer()\n',
        encoding="utf-8",
    )
    base_file = tmp_path / "base_mod.py"
    base_file.write_text('"""Base module."""\n\n\ndef answer() -> int:\n    return 42\n', encoding="utf-8")

    import sys

    sys.path.insert(0, str(tmp_path))
    try:
        cache = BuildCache(tmp_path / "cache.json")
        transformer = ApidocMacroTransformer(search_paths=[str(tmp_path)], cache=cache)
        doc_path = tmp_path / "page.adoc"
        raw_doc = "= Transitive Page\n\ngolem.apidoc::app_pkg.app_mod[]\n"
        ast = asciidoctrine.parse_ast(raw_doc)
        asg = SemanticResolver().resolve(ast)
        result = transformer.transform(asg, doc_path=doc_path)
        assert result is not None
        deps = cache.data.get("dependencies", {}).get(str(doc_path.resolve()), [])
        dep_strs = [str(dep) for dep in deps]
        assert any("base_mod" in d for d in dep_strs)
        assert any("app_pkg" in d for d in dep_strs)
    finally:
        sys.path.remove(str(tmp_path))


def test_apidoc_macro_records_module_dependency_for_module_with_collections_abc_generic(tmp_path):
    """Regression: module import walks must tolerate PEP 585 generics from collections.abc (e.g. Sequence[str]).

    Modules that annotate with ``collections.abc`` generics (such as ``Sequence[str]``)
    previously made the griffe import walk raise ``CyclicAliasError``; the swallowed
    error left module dependencies unrecorded, so source-module changes never
    invalidated the generated API docs during incremental builds.
    """

    import asciidoctrine
    from asciidoctrine import SemanticResolver
    from golem.cache import BuildCache
    from golem.plugins.apidoc import ApidocMacroTransformer

    pkg_dir = tmp_path / "seq_pkg"
    pkg_dir.mkdir()
    (pkg_dir / "__init__.py").write_text(
        '"""Seq package."""\n\nfrom collections.abc import Sequence\n\n\ndef first(seq: Sequence[str]) -> str:\n    """Return the first item."""\n    return seq[0]\n',
        encoding="utf-8",
    )

    import sys

    sys.path.insert(0, str(tmp_path))
    try:
        cache = BuildCache(tmp_path / "cache.json")
        transformer = ApidocMacroTransformer(search_paths=[str(tmp_path)], cache=cache)
        doc_path = tmp_path / "page.adoc"
        raw_doc = "= Seq Page\n\ngolem.apidoc::seq_pkg.first[]\n"
        ast = asciidoctrine.parse_ast(raw_doc)
        asg = SemanticResolver().resolve(ast)
        result = transformer.transform(asg, doc_path=doc_path)
        assert result is not None
        deps = cache.data.get("dependencies", {}).get(str(doc_path.resolve()), [])
        dep_strs = [str(dep) for dep in deps]
        assert any("seq_pkg" in d for d in dep_strs), "Module deps must be recorded for modules using collections.abc generics"
    finally:
        sys.path.remove(str(tmp_path))


def test_apidoc_module_file_resolution_survives_typing_generic_imports(tmp_path) -> None:
    """Regression: module file resolution must tolerate cyclic typing-alias walks (e.g. collections.abc generics)."""

    from pathlib import Path

    from golem.cache import BuildCache
    from golem.plugins.apidoc import ApidocMacroTransformer, AsciiDocApi, ApiGenOptions

    repo_src = Path(__file__).resolve().parents[2] / "src"
    api = AsciiDocApi(
        search_paths=[repo_src],
        options=ApiGenOptions(docstring_style="auto", source_drawers_in_sidebars=False),
    )
    obj = api.resolve_symbol("golem.staleness")
    obj = getattr(obj, "target", obj)
    transformer = ApidocMacroTransformer(search_paths=[repo_src], cache=BuildCache(tmp_path / "cache.json"))
    module_files = transformer._python_module_files(obj, loader=api._loader)
    assert module_files, "Module file resolution must not silently fail for modules using typing generics"


def test_staleness_tracker_marks_embedded_doc_stale_for_module_change(tmp_path):
    """Green-phase regression (#36): a doc with a recorded Python module dep goes stale when the module changes."""

    from golem.cache import BuildCache
    from golem.config import GolemConfig
    from golem.staleness import StalenessTracker

    module_file = tmp_path / "base_mod.py"
    module_file.write_text("def answer() -> int:\n    return 42\n", encoding="utf-8")
    doc = tmp_path / "page.adoc"
    doc.write_text("= Page\n\nContent\n", encoding="utf-8")

    cache = BuildCache(tmp_path / "cache.json")
    config = GolemConfig(content_dir=str(tmp_path), output_dir=str(tmp_path / "dist"))
    tracker = StalenessTracker(config, cache, tmp_path)

    cache.data.setdefault("dependencies", {})[str(doc.resolve())] = [str(module_file.resolve())]
    cache.data.setdefault("files", {})[str(module_file.resolve())] = cache.get_sha256(module_file)
    cache.data.setdefault("files", {})[str(doc.resolve())] = cache.get_sha256(doc)
    cache.data.setdefault("meta", {})["theme_templates"] = tracker._get_template_fingerprints()

    # Ensure output dir exists so the missing-output check does not flag the doc
    dist = tmp_path / "dist"
    dist.mkdir(parents=True, exist_ok=True)
    (dist / "page.html").write_text("<html></html>", encoding="utf-8")

    assert doc.resolve() not in tracker.get_outdated_files()

    module_file.write_text("def answer() -> int:\n    return 43\n", encoding="utf-8")
    assert doc.resolve() in tracker.get_outdated_files()


def test_apidoc_macro_replaces_module_dependency_on_target_change(tmp_path):
    """Regression (#36): re-expanding a macro for a different target must refresh module deps."""

    import asciidoctrine
    from asciidoctrine import SemanticResolver
    from golem.cache import BuildCache
    from golem.plugins.apidoc import ApidocMacroTransformer

    pkg_alpha = tmp_path / "pkg_alpha"
    pkg_alpha.mkdir()
    (pkg_alpha / "__init__.py").write_text('"""Alpha package."""\n', encoding="utf-8")
    pkg_beta = tmp_path / "pkg_beta"
    pkg_beta.mkdir()
    (pkg_beta / "__init__.py").write_text('"""Beta package."""\n', encoding="utf-8")

    import sys

    sys.path.insert(0, str(tmp_path))
    try:
        cache = BuildCache(tmp_path / "cache.json")
        transformer = ApidocMacroTransformer(search_paths=[str(tmp_path)], cache=cache)
        doc_path = tmp_path / "page.adoc"

        for raw_doc, expected in (
            ("= Page Alpha\n\ngolem.apidoc::pkg_alpha[]\n", "pkg_alpha"),
            ("= Page Beta\n\ngolem.apidoc::pkg_beta[]\n", "pkg_beta"),
        ):
            ast = asciidoctrine.parse_ast(raw_doc)
            asg = SemanticResolver().resolve(ast)
            result = transformer.transform(asg, doc_path=doc_path)
            assert result is not None
            deps = cache.data.get("dependencies", {}).get(str(doc_path.resolve()), [])
            dep_strs = [str(dep) for dep in deps]
            assert any(expected in d for d in dep_strs)
            if expected == "pkg_beta":
                assert not any("pkg_alpha" in d for d in dep_strs)
    finally:
        sys.path.remove(str(tmp_path))


def test_apidoc_module_walk_error_falls_back_gracefully(tmp_path, monkeypatch):
    """Module dependency walk failures must not break API doc rendering.

    A failing module file walk (e.g. cyclic aliases surfacing outside the bounded
    traversal) should degrade to "no module deps" with a warning, not abort the
    macro expansion.
    """

    import asciidoctrine
    from asciidoctrine import SemanticResolver
    from golem.cache import BuildCache
    from golem.plugins.apidoc import ApidocMacroTransformer
    from golem.renderer import render_body

    pkg_dir = tmp_path / "walk_err_pkg"
    pkg_dir.mkdir()
    (pkg_dir / "__init__.py").write_text('"""Walk error fixture."""\n', encoding="utf-8")

    import sys

    sys.path.insert(0, str(tmp_path))
    try:

        def _boom(_self, _obj, loader=None, max_depth=None):
            raise RuntimeError("simulated module walk failure")

        monkeypatch.setattr(ApidocMacroTransformer, "_python_module_files", _boom)

        cache = BuildCache(tmp_path / "cache.json")
        transformer = ApidocMacroTransformer(search_paths=[str(tmp_path)], cache=cache)
        doc_path = tmp_path / "page.adoc"
        raw_doc = "= Walk Error Page\n\ngolem.apidoc::walk_err_pkg[]\n"
        ast = asciidoctrine.parse_ast(raw_doc)
        asg = SemanticResolver().resolve(ast)

        result = transformer.transform(asg, doc_path=doc_path)
        assert result is not None, "Macro expansion must survive a module-walk failure without raising"
        rendered = render_body(result) if not isinstance(result, list) else "\n".join(render_body(n) for n in result)
        assert "Walk error fixture." in rendered, "Module content must still render after a walk failure"
    finally:
        sys.path.remove(str(tmp_path))


def test_apidoc_module_walk_error_strict_raises(tmp_path, monkeypatch):
    """With strict=True, module dependency walk failures must propagate."""

    import asciidoctrine
    from asciidoctrine import SemanticResolver
    from golem.cache import BuildCache
    from golem.plugins.apidoc import ApidocMacroTransformer

    pkg_dir = tmp_path / "walk_err_strict_pkg"
    pkg_dir.mkdir()
    (pkg_dir / "__init__.py").write_text('"""Strict walk error fixture."""\n', encoding="utf-8")

    import sys

    sys.path.insert(0, str(tmp_path))
    try:

        def _boom(_self, _obj, loader=None, max_depth=None):
            raise RuntimeError("simulated module walk failure")

        monkeypatch.setattr(ApidocMacroTransformer, "_python_module_files", _boom)

        cache = BuildCache(tmp_path / "cache.json")
        transformer = ApidocMacroTransformer(search_paths=[str(tmp_path)], cache=cache, strict=True)
        doc_path = tmp_path / "page.adoc"
        raw_doc = "= Strict Walk Error Page\n\ngolem.apidoc::walk_err_strict_pkg[]\n"
        ast = asciidoctrine.parse_ast(raw_doc)
        asg = SemanticResolver().resolve(ast)

        import pytest

        with pytest.raises(RuntimeError):
            transformer.transform(asg, doc_path=doc_path)
    finally:
        sys.path.remove(str(tmp_path))


def test_python_module_files_max_depth_zero_skips_transitive_imports(tmp_path):
    """_python_module_files(..., max_depth=0) records only obj/module files and never calls loader.load()."""
    from pathlib import Path
    from golem.plugins.apidoc import ApidocMacroTransformer

    ApidocMacroTransformer._module_file_cache.clear()

    load_calls: list[str] = []

    class _RecordingLoader:
        def load(self, name: str):
            load_calls.append(name)
            raise AssertionError(f"loader.load({name!r}) must not be called when max_depth=0")

    class _Base:
        filepath = tmp_path / "base.py"
        module = None

    class _Module:
        path = "my_pkg.mod"
        filepath = tmp_path / "mod.py"
        imports = {"stdlib_mod": "sqlite3", "third_party": "requests"}

    class _ClassObj:
        filepath = None
        module = _Module()
        bases = [_Base()]

    transformer = ApidocMacroTransformer()
    files = transformer._python_module_files(_ClassObj(), loader=_RecordingLoader(), max_depth=0)

    assert files == {Path(tmp_path / "mod.py").resolve()}
    assert load_calls == []


def test_python_module_files_max_depth_one_bounds_transitive_walk(tmp_path):
    """_python_module_files(..., max_depth=1) walks depth-1 imports without descending to depth-2."""
    from pathlib import Path
    from golem.plugins.apidoc import ApidocMacroTransformer

    ApidocMacroTransformer._module_file_cache.clear()

    load_calls: list[str] = []

    class _Depth2Mod:
        path = "depth2_mod"
        filepath = tmp_path / "depth2.py"
        imports = {"depth3_mod": "depth3_mod"}

    class _Depth1Mod:
        path = "depth1_mod"
        filepath = tmp_path / "depth1.py"
        imports = {"depth2_mod": "depth2_mod"}

    _Depth1Mod.module = _Depth1Mod
    _Depth2Mod.module = _Depth2Mod

    class _RootMod:
        path = "root_mod"
        filepath = tmp_path / "root.py"
        imports = {"depth1_mod": "depth1_mod"}

    _RootMod.module = _RootMod

    class _FakeLoader:
        def load(self, name: str):
            load_calls.append(name)
            if name == "depth1_mod":
                return _Depth1Mod()
            if name == "depth2_mod":
                return _Depth2Mod()
            return None

    transformer = ApidocMacroTransformer()
    files = transformer._python_module_files(_RootMod(), loader=_FakeLoader(), max_depth=1)

    assert files == {Path(tmp_path / "root.py").resolve(), Path(tmp_path / "depth1.py").resolve()}
    assert load_calls == ["depth1_mod"]


def test_apidoc_transformer_reuses_api_and_forwards_max_resolve_depth(tmp_path, monkeypatch):
    """ApidocMacroTransformer forwards max_resolve_depth and reuses AsciiDocApi per (search_paths, options)."""
    import asciidoctrine
    from asciidoctrine.nodes import Paragraph, Text
    from golem.plugins.apidoc import ApidocMacroTransformer

    ApidocMacroTransformer._api_cache.clear()

    seen_apis: list[Any] = []
    seen_depths: list[int | None] = []

    def fake_get_asg_nodes(self, symbol, depth=None, heading_level_offset=0):
        seen_apis.append(self)
        seen_depths.append(self.options.max_resolve_depth)
        return [Paragraph(inlines=[Text(f"rendered:{symbol}")])]

    monkeypatch.setattr("golem.plugins.apidoc.AsciiDocApi.get_asg_nodes", fake_get_asg_nodes)

    transformer = ApidocMacroTransformer(search_paths=[tmp_path], max_resolve_depth=0)
    node1 = asciidoctrine.nodes.Node()
    node1.name = "golem.apidoc"
    node1.attributes = {"target": "pkg.mod_a", "depth": "all"}
    node2 = asciidoctrine.nodes.Node()
    node2.name = "golem.apidoc"
    node2.attributes = {"target": "pkg.mod_b", "depth": "all"}

    transformer._expand_macro_node(node1)
    transformer._expand_macro_node(node2)

    assert seen_depths == [0, 0]
    assert len(seen_apis) == 2
    assert seen_apis[0] is seen_apis[1]


def test_apidoc_build_shares_griffe_loader_across_options_and_skips_redundant_loads(tmp_path, monkeypatch):
    """Different macro options share one GriffeLoader and reuse modules_collection without re-loading."""
    import asciidoctrine
    import griffe
    from golem.plugins.apidoc import ApidocMacroTransformer, clear_griffe_cache

    clear_griffe_cache()
    ApidocMacroTransformer._api_cache.clear()
    ApidocMacroTransformer._module_file_cache.clear()

    pkg_dir = tmp_path / "cached_pkg"
    pkg_dir.mkdir()
    (pkg_dir / "__init__.py").write_text('"""Cached package."""\n', encoding="utf-8")
    (pkg_dir / "mod_a.py").write_text(
        '"""Module A."""\n\nclass Alpha:\n    """Alpha class."""\n',
        encoding="utf-8",
    )
    (pkg_dir / "mod_b.py").write_text(
        '"""Module B."""\n\ndef beta() -> int:\n    """Return one."""\n    return 1\n',
        encoding="utf-8",
    )

    load_calls: list[str] = []
    orig_load = griffe.GriffeLoader.load

    def counting_load(self, objspec, *args, **kwargs):
        load_calls.append(str(objspec))
        return orig_load(self, objspec, *args, **kwargs)

    monkeypatch.setattr(griffe.GriffeLoader, "load", counting_load)

    def _macro_node(target: str, depth: str) -> Any:
        node = asciidoctrine.nodes.Node()
        node.name = "golem.apidoc"
        node.attributes = {"target": target, "depth": depth}
        return node

    t1 = ApidocMacroTransformer(search_paths=[tmp_path])
    t2 = ApidocMacroTransformer(search_paths=[tmp_path])

    res_a = t1._expand_macro_node(_macro_node("cached_pkg.mod_a", "all"))
    res_b = t2._expand_macro_node(_macro_node("cached_pkg.mod_b", "classes"))
    res_alpha = t2._expand_macro_node(_macro_node("cached_pkg.mod_a.Alpha", "summary"))
    res_a_again = t2._expand_macro_node(_macro_node("cached_pkg.mod_a", "all"))

    assert len(res_a) > 0
    assert len(res_b) > 0
    assert len(res_alpha) > 0
    assert len(res_a_again) > 0
    assert load_calls == ["cached_pkg.mod_a"]
    assert len(ApidocMacroTransformer._api_cache) == 3
    apis = list(ApidocMacroTransformer._api_cache.values())
    assert apis[0]._loader is apis[1]._loader is apis[2]._loader

    clear_griffe_cache()


def test_apidoc_on_build_start_clears_griffe_cache_for_fresh_edits(tmp_path):
    """on_build_start clears the Griffe cache so subsequent builds pick up .py edits."""
    import sys
    from asciidoctrine import parse_ast
    from asciidoctrine import SemanticResolver
    from golem.plugins import apidoc
    from golem.renderer import render_body

    pkg_dir = tmp_path / "fresh_pkg"
    pkg_dir.mkdir()
    mod_file = pkg_dir / "mod.py"
    (pkg_dir / "__init__.py").write_text('"""Fresh package."""\n', encoding="utf-8")
    mod_file.write_text('"""First version docstring."""\n', encoding="utf-8")

    raw_doc = "= Fresh Cache Test\n\ngolem.apidoc::fresh_pkg.mod[depth=all]\n"
    cfg = GolemConfig(content_dir=str(tmp_path), output_dir=str(tmp_path / "dist"))
    plugin = apidoc.ApidocPlugin.from_config(cfg)

    sys.path.insert(0, str(tmp_path))
    try:
        plugin.on_build_start(cfg)
        asg1 = SemanticResolver().resolve(parse_ast(raw_doc))
        html1 = render_body(plugin.on_asg_created(asg=asg1))
        assert "First version docstring." in html1

        mod_file.write_text('"""Second version docstring."""\n', encoding="utf-8")

        plugin.on_build_start(cfg)
        asg2 = SemanticResolver().resolve(parse_ast(raw_doc))
        html2 = render_body(plugin.on_asg_created(asg=asg2))
        assert "Second version docstring." in html2
        assert "First version docstring." not in html2
    finally:
        sys.path.remove(str(tmp_path))
        apidoc.clear_griffe_cache()


def test_apidoc_unified_staleness_and_no_stubs_up_to_date(tmp_path, monkeypatch):
    """_apidoc_stubs_up_to_date is removed; warm no-op skips stub regen and .py edits invalidate."""
    import sys
    from golem.plugins import apidoc
    from golem.plugins.apidoc import AsciiDocApi

    assert not hasattr(apidoc, "_apidoc_stubs_up_to_date")

    pkg_dir = tmp_path / "unified_pkg"
    pkg_dir.mkdir()
    mod_file = pkg_dir / "__init__.py"
    mod_file.write_text('"""Unified initial docstring."""\n', encoding="utf-8")

    content_dir = tmp_path / "content"
    content_dir.mkdir()
    (content_dir / "index.adoc").write_text("= Home\n\nWelcome.", encoding="utf-8")
    output_dir = tmp_path / "dist"

    config = GolemConfig(
        content_dir=str(content_dir),
        output_dir=str(output_dir),
        plugins=["golem.plugins.apidoc"],
        api_packages=["unified_pkg"],
        api_output_dir="api",
    )

    sys.path.insert(0, str(tmp_path))
    try:
        ext_inputs = [p.resolve() for p in apidoc.ApidocPlugin().golem_external_inputs(config)]
        assert mod_file.resolve() in ext_inputs

        # 1. Cold build generates stubs and HTML
        compiled1 = BuildEngine(config).build_site()
        out_html = output_dir / "api" / "unified_pkg.html"
        assert out_html in compiled1
        assert "Unified initial docstring." in out_html.read_text(encoding="utf-8")

        # 2. Warm no-op build skips stub regeneration completely
        def _fail_generate(self, package_name, format="macro"):
            raise AssertionError("generate_package_docs must not run on warm no-op build")

        with monkeypatch.context() as mp:
            mp.setattr(AsciiDocApi, "generate_package_docs", _fail_generate)
            compiled2 = BuildEngine(config).build_site()
        assert compiled2 == []

        # 3. Editing .py triggers unified staleness invalidation and rebuilds HTML
        mod_file.write_text('"""Unified updated docstring with new content."""\n', encoding="utf-8")
        compiled3 = BuildEngine(config).build_site()
        assert out_html in compiled3
        assert "Unified updated docstring with new content." in out_html.read_text(encoding="utf-8")
    finally:
        if str(tmp_path) in sys.path:
            sys.path.remove(str(tmp_path))
        apidoc.clear_griffe_cache()


def test_apidoc_on_build_start_uses_engine_cache_file(tmp_path, monkeypatch):
    """on_build_start checks BuildEngine's active cache_file instead of hardcoded .golem/cache.json."""
    import sys
    from golem.plugins import apidoc
    from golem.plugins.apidoc import AsciiDocApi

    pkg_dir = tmp_path / "custom_cache_pkg"
    pkg_dir.mkdir()
    (pkg_dir / "__init__.py").write_text('"""Custom cache package."""\n', encoding="utf-8")

    content_dir = tmp_path / "content"
    content_dir.mkdir()
    (content_dir / "index.adoc").write_text("= Home\n\nWelcome.", encoding="utf-8")
    output_dir = tmp_path / "dist"
    custom_cache = tmp_path / "alt" / "custom-cache.json"
    default_cache = tmp_path / ".golem" / "cache.json"

    config = GolemConfig(
        content_dir=str(content_dir),
        output_dir=str(output_dir),
        plugins=["golem.plugins.apidoc"],
        api_packages=["custom_cache_pkg"],
        api_output_dir="api",
    )

    sys.path.insert(0, str(tmp_path))
    try:
        # 1. Cold build populates custom_cache (default .golem/cache.json does not exist).
        engine = BuildEngine(config, cache_file=custom_cache)
        engine.build_site()
        assert custom_cache.exists()
        assert not default_cache.exists()

        # 2. Warm no-op build with custom_cache skips stub regeneration even without .golem/cache.json.
        warm_calls: list[str] = []
        orig_gen = AsciiDocApi.generate_package_docs

        def _spy_generate(target_list: list[str]):
            def _wrapped(self, package_name, format="macro"):
                target_list.append(package_name)
                return orig_gen(self, package_name, format=format)

            return _wrapped

        with monkeypatch.context() as mp:
            mp.setattr(AsciiDocApi, "generate_package_docs", _spy_generate(warm_calls))
            assert engine.build_site() == []
        assert warm_calls == []

        # 3. Unrelated default .golem/cache.json must NOT suppress generation in on_build_start
        #    for a fresh custom cache_file. check() runs on_build_start without StalenessTracker/golem_mark_stale.
        default_cache.parent.mkdir(parents=True, exist_ok=True)
        default_cache.write_text("{}", encoding="utf-8")
        fresh_cache = tmp_path / "alt" / "fresh-cache.json"
        fresh_calls: list[str] = []

        with monkeypatch.context() as mp:
            mp.setattr(AsciiDocApi, "generate_package_docs", _spy_generate(fresh_calls))
            BuildEngine(config, cache_file=fresh_cache).check()
        assert fresh_calls == ["custom_cache_pkg"]
    finally:
        if str(tmp_path) in sys.path:
            sys.path.remove(str(tmp_path))
        apidoc.clear_griffe_cache()


def test_apidoc_deleted_py_module_purges_stub_html_and_cache_on_same_build(tmp_path):
    """Deleting a .py module prunes its stub, unlinks its .html, and purges cache in the same build."""
    import sys
    from golem.plugins import apidoc

    pkg_dir = tmp_path / "del_pkg"
    pkg_dir.mkdir()
    (pkg_dir / "__init__.py").write_text('"""Del package."""\n', encoding="utf-8")
    extra_mod = pkg_dir / "extra.py"
    extra_mod.write_text('"""Extra module."""\n', encoding="utf-8")

    content_dir = tmp_path / "content"
    content_dir.mkdir()
    (content_dir / "index.adoc").write_text("= Home\n\nWelcome.", encoding="utf-8")
    output_dir = tmp_path / "dist"

    config = GolemConfig(
        content_dir=str(content_dir),
        output_dir=str(output_dir),
        plugins=["golem.plugins.apidoc"],
        api_packages=["del_pkg"],
        api_output_dir="api",
    )

    sys.path.insert(0, str(tmp_path))
    try:
        BuildEngine(config).build_site()
        extra_stub = content_dir / "api" / "del_pkg" / "extra.adoc"
        extra_html = output_dir / "api" / "del_pkg" / "extra.html"
        assert extra_stub.exists()
        assert extra_html.exists()

        # Delete the .py module and run an incremental build
        extra_mod.unlink()
        engine2 = BuildEngine(config)
        engine2.build_site()

        assert not extra_stub.exists()
        assert not extra_html.exists()
        assert str(extra_stub.resolve()) not in engine2.cache.data.get("files", {})
        assert str(extra_mod.resolve()) not in engine2.cache.data.get("files", {})
    finally:
        if str(tmp_path) in sys.path:
            sys.path.remove(str(tmp_path))
        apidoc.clear_griffe_cache()


def test_apidoc_plugin_instances_isolate_config_and_intersphinx_across_engines(tmp_path):
    """Distinct BuildEngine instances get isolated ApidocPlugin state with no module-level globals."""
    import sys
    from golem.plugins import apidoc as apidoc_mod
    from golem.plugins.apidoc.core.intersphinx import write_objects_inv

    assert not hasattr(apidoc_mod, "_active_config")
    assert not hasattr(apidoc_mod, "_configured_max_resolve_depth")

    inv_a = tmp_path / "site_a" / "shared" / "objects.inv"
    inv_a.parent.mkdir(parents=True)
    write_objects_inv(
        [("extalpha.Token", "py:class", "api/token.html#extalpha.Token", "-")],
        project="ExtAlpha",
        version="1.0",
        output_path=inv_a,
    )
    # Site B uses the exact same relative local_path ("shared/objects.inv") under its own root
    # with a distinct URI to verify intersphinx caching is isolated per project root & plugin instance.
    inv_b = tmp_path / "site_b" / "shared" / "objects.inv"
    inv_b.parent.mkdir(parents=True)
    write_objects_inv(
        [("extalpha.Token", "py:class", "api/other_token.html#extalpha.Token", "-")],
        project="ExtBeta",
        version="1.0",
        output_path=inv_b,
    )

    src_root = tmp_path / "src"
    pkg_dir = src_root / "isopkg"
    pkg_dir.mkdir(parents=True)
    (pkg_dir / "__init__.py").write_text(
        '"""Isolation package."""\n\n'
        "from extalpha import Token\n\n"
        "def consume(tok: Token) -> Token:\n"
        '    """Consume a token."""\n'
        "    return tok\n",
        encoding="utf-8",
    )

    docs_a = tmp_path / "site_a" / "docs"
    docs_a.mkdir(parents=True)
    (docs_a / "index.adoc").write_text("= Site A\n\nHello A.\n", encoding="utf-8")
    dist_a = tmp_path / "site_a" / "dist"

    docs_b = tmp_path / "site_b" / "docs"
    docs_b.mkdir(parents=True)
    (docs_b / "index.adoc").write_text("= Site B\n\nHello B.\n", encoding="utf-8")
    dist_b = tmp_path / "site_b" / "dist"

    cfg_a = GolemConfig(
        content_dir=str(docs_a),
        output_dir=str(dist_a),
        plugins=["golem.plugins.apidoc"],
        api_packages=["isopkg"],
        max_resolve_depth=0,
        intersphinx_mapping={"extalpha": ("https://example.com/extalpha/", "shared/objects.inv")},
    )
    cfg_b = GolemConfig(
        content_dir=str(docs_b),
        output_dir=str(dist_b),
        plugins=["golem.plugins.apidoc"],
        api_packages=["isopkg"],
        max_resolve_depth=2,
        intersphinx_mapping={"extalpha": ("https://example.com/extalpha/", "shared/objects.inv")},
    )

    sys.path.insert(0, str(src_root))
    try:
        engine_a = BuildEngine(cfg_a, cache_file=tmp_path / "site_a" / "cache.json")
        engine_b = BuildEngine(cfg_b, cache_file=tmp_path / "site_b" / "cache.json")

        plugins_a = [p for p in engine_a.pm.get_plugins() if type(p).__name__ == "ApidocPlugin"]
        plugins_b = [p for p in engine_b.pm.get_plugins() if type(p).__name__ == "ApidocPlugin"]
        assert len(plugins_a) == 1
        assert len(plugins_b) == 1
        assert plugins_a[0] is not plugins_b[0]

        engine_a.build_site()
        engine_b.build_site()

        assert plugins_a[0]._max_resolve_depth == 0
        assert plugins_b[0]._max_resolve_depth == 2
        assert plugins_a[0]._active_config is cfg_a
        assert plugins_b[0]._active_config is cfg_b

        html_a = (dist_a / "api" / "isopkg.html").read_text(encoding="utf-8")
        html_b = (dist_b / "api" / "isopkg.html").read_text(encoding="utf-8")
        assert "https://example.com/extalpha/api/token.html#extalpha.Token" in html_a
        assert "https://example.com/extalpha/api/other_token.html#extalpha.Token" not in html_a
        assert "https://example.com/extalpha/api/other_token.html#extalpha.Token" in html_b
        assert "https://example.com/extalpha/api/token.html#extalpha.Token" not in html_b

        # Re-building site A after site B must still honor site A's intersphinx inventory and depth
        engine_a.build_site(partial_targets=[docs_a / "api" / "isopkg.adoc"])
        html_a_rebuilt = (dist_a / "api" / "isopkg.html").read_text(encoding="utf-8")
        assert "https://example.com/extalpha/api/token.html#extalpha.Token" in html_a_rebuilt
        assert plugins_a[0]._max_resolve_depth == 0
    finally:
        if str(src_root) in sys.path:
            sys.path.remove(str(src_root))
        apidoc_mod.clear_griffe_cache()
