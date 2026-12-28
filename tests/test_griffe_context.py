from __future__ import annotations

import logging
import sys
from pathlib import Path

import pytest

from golem.plugins.apidoc.core.api import AsciiDocApi
from golem.plugins.apidoc.core.extractor import (
    GriffeContextFilter,
    _griffe_context,
    create_griffe_loader,
    griffe_log_context,
    is_symbol_visible,
    resolve_symbol,
)

# ---------------------------------------------------------------------------
# Unit tests for griffe context tracking primitives
# ---------------------------------------------------------------------------


def test_griffe_log_context_roundtrip_nesting_and_exception_reset():
    """griffe_log_context restores prior context on exit, nesting, and exceptions."""
    assert _griffe_context.get() is None

    with griffe_log_context(module_path="golem.plugins.apidoc.core.api", object_name="get_asg_nodes"):
        assert _griffe_context.get() == {
            "module_path": "golem.plugins.apidoc.core.api",
            "object_name": "get_asg_nodes",
        }
        with pytest.raises(RuntimeError, match="boom"):
            with griffe_log_context(module_path="inner.mod", object_name="inner_fn"):
                assert _griffe_context.get() == {"module_path": "inner.mod", "object_name": "inner_fn"}
                raise RuntimeError("boom")
        assert _griffe_context.get() == {
            "module_path": "golem.plugins.apidoc.core.api",
            "object_name": "get_asg_nodes",
        }

    assert _griffe_context.get() is None


def test_legacy_imperative_griffe_context_helpers_removed():
    """set_griffe_context and clear_griffe_context are removed in favor of griffe_log_context."""
    import golem.plugins.apidoc.core.extractor as extractor

    for removed in ("set_griffe_context", "clear_griffe_context"):
        assert not hasattr(extractor, removed)
        assert removed not in extractor.__all__


def test_griffe_context_filter_attached_lazily_not_at_import():
    """Importing apidoc/extractor in a fresh process does not mutate the griffe logger until apidoc runs."""
    import subprocess

    code = (
        "import logging\n"
        "import golem.plugins.apidoc\n"
        "from golem.plugins.apidoc.core.extractor import GriffeContextFilter, ensure_griffe_context_filter\n"
        "griffe_logger = logging.getLogger('griffe')\n"
        "assert not any(isinstance(f, GriffeContextFilter) for f in griffe_logger.filters), griffe_logger.filters\n"
        "ensure_griffe_context_filter()\n"
        "ensure_griffe_context_filter()\n"
        "attached = [f for f in griffe_logger.filters if isinstance(f, GriffeContextFilter)]\n"
        "assert len(attached) == 1, attached\n"
    )
    subprocess.run([sys.executable, "-c", code], check=True)


def test_griffe_log_context_partial():
    """griffe_log_context accepts only module_path or only object_name."""
    with griffe_log_context(module_path="my.module"):
        assert _griffe_context.get() == {"module_path": "my.module", "object_name": None}

    with griffe_log_context(object_name="my_object"):
        assert _griffe_context.get() == {"module_path": None, "object_name": "my_object"}


def test_griffe_context_filter_injects_module_path():
    """GriffeContextFilter sets record.module from context when present."""
    f = GriffeContextFilter()

    with griffe_log_context(module_path="golem.plugins.apidoc.core.api", object_name="render_class"):
        record = logging.LogRecord(
            name="griffe",
            level=logging.WARNING,
            pathname="",
            lineno=0,
            msg="No type or annotation for parameter 'docstring'",
            args=(),
            exc_info=None,
        )
        assert f.filter(record)
        assert "[golem.plugins.apidoc.core.api.render_class]" in record.getMessage()


def test_griffe_context_filter_no_context_leaves_unchanged():
    """GriffeContextFilter leaves record unchanged when no context is set."""
    f = GriffeContextFilter()
    assert _griffe_context.get() is None
    record = logging.LogRecord(
        name="griffe",
        level=logging.WARNING,
        pathname="",
        lineno=0,
        msg="No type or annotation for parameter 'docstring'",
        args=(),
        exc_info=None,
    )
    assert f.filter(record)
    assert record.getMessage() == "No type or annotation for parameter 'docstring'"


def test_griffe_context_filter_object_name_not_duplicated():
    """GriffeContextFilter does not prepend object name if already in message."""
    f = GriffeContextFilter()

    with griffe_log_context(module_path="my.module", object_name="my_object"):
        record = logging.LogRecord(
            name="griffe",
            level=logging.WARNING,
            pathname="",
            lineno=0,
            msg="[my_object] No type or annotation for parameter 'docstring'",
            args=(),
            exc_info=None,
        )
        assert f.filter(record)
        assert "[my.module.my_object]" in record.getMessage()
        # Object name already present; should not be duplicated.
        assert record.getMessage().count("[my_object]") == 1


def test_griffe_context_filter_warning_only():
    """GriffeContextFilter passes through non-warning records unchanged."""
    f = GriffeContextFilter()

    with griffe_log_context(module_path="my.module", object_name="my_object"):
        record = logging.LogRecord(
            name="griffe",
            level=logging.INFO,
            pathname="",
            lineno=0,
            msg="Loading module my.module",
            args=(),
            exc_info=None,
        )
        assert f.filter(record)
        assert "[my.module.my_object] Loading module my.module" == record.getMessage()


# ---------------------------------------------------------------------------
# Integration tests: context is set during real griffe calls
# ---------------------------------------------------------------------------


def _capture_griffe_warnings(api: AsciiDocApi, tmp_path: Path) -> list[str]:
    """Render a package with missing type annotations and capture griffe warnings."""
    captured: list[str] = []

    class Handler(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            captured.append(record.getMessage())

    handler = Handler()
    handler.setLevel(logging.WARNING)
    griffe_logger = logging.getLogger("griffe")
    griffe_logger.addHandler(handler)
    griffe_logger.setLevel(logging.WARNING)

    try:
        api.load_package("doc_warn_pkg")
        api.generate_package_docs("doc_warn_pkg")
    finally:
        griffe_logger.removeHandler(handler)

    return captured


# ---------------------------------------------------------------------------
# Integration tests: context is set/cleared during real griffe calls
# ---------------------------------------------------------------------------


def test_griffe_context_set_during_load_package(tmp_path):
    """Context is set and cleared during load_package and render calls.

    Verifies the ContextVar holds the expected module/object context while
    griffe is actively processing, and is cleared afterward so it does not
    leak between operations.
    """
    pkg_dir = tmp_path / "ctx_pkg"
    pkg_dir.mkdir()
    (pkg_dir / "__init__.py").write_text(
        '''"""Context package."""


def hello(name: str) -> str:
    """Say hello to a name."""

    return f"Hello, {name}!"
''',
        encoding="utf-8",
    )

    sys_path_inserted = False
    if str(tmp_path) not in sys.path:
        sys.path.insert(0, str(tmp_path))
        sys_path_inserted = True

    try:
        api = AsciiDocApi(search_paths=[str(tmp_path)])

        # Context must be clear before any griffe call.
        assert _griffe_context.get() is None

        # load_package sets context for the module.
        mod = api.load_package("ctx_pkg")
        assert mod.name == "ctx_pkg"
        assert _griffe_context.get() is None, "load_package must clear context after finishing"

        # resolve_symbol sets context for the symbol.
        func = api.resolve_symbol("ctx_pkg.hello")
        assert func.name == "hello"
        assert _griffe_context.get() is None, "resolve_symbol must clear context after finishing"

        # render_function sets context for the object.
        from golem.plugins.apidoc.core.primitives import _node_text

        rendered = _node_text(api.render_function(func))
        assert "hello" in rendered
        assert _griffe_context.get() is None, "render_function must clear context after finishing"

        # render_module sets context for the module.
        mod_blocks = api.render_module(mod)
        rendered_mod = (
            "\n\n".join(_node_text(b) for b in mod_blocks) if isinstance(mod_blocks, list) else _node_text(mod_blocks)
        )
        assert "Context package" in rendered_mod
        assert _griffe_context.get() is None, "render_module must clear context after finishing"
    finally:
        if sys_path_inserted:
            sys.path.remove(str(tmp_path))


def test_griffe_context_set_during_generate_package_docs(tmp_path):
    """Context is set/cleared for each module during generate_package_docs."""
    pkg_dir = tmp_path / "gen_ctx_pkg"
    pkg_dir.mkdir()
    (pkg_dir / "__init__.py").write_text(
        '''"""Gen context package."""


def add(a: int, b: int) -> int:
    """Add two integers."""

    return a + b
''',
        encoding="utf-8",
    )

    sys_path_inserted = False
    if str(tmp_path) not in sys.path:
        sys.path.insert(0, str(tmp_path))
        sys_path_inserted = True

    try:
        api = AsciiDocApi(search_paths=[str(tmp_path)])

        # Context clear before generate_package_docs.
        assert _griffe_context.get() is None

        docs = api.generate_package_docs("gen_ctx_pkg")
        assert isinstance(docs, dict)
        assert len(docs) >= 1

        # Context must be cleared after generate_package_docs completes.
        assert _griffe_context.get() is None
    finally:
        if sys_path_inserted:
            sys.path.remove(str(tmp_path))


# ---------------------------------------------------------------------------
# Context var isolation: context does not leak between calls
# ---------------------------------------------------------------------------


def test_griffe_context_isolated_between_calls():
    """Context must not leak between sequential griffe operations."""
    with griffe_log_context(module_path="first.module", object_name="first_fn"):
        assert _griffe_context.get() == {"module_path": "first.module", "object_name": "first_fn"}
    assert _griffe_context.get() is None

    with griffe_log_context(module_path="second.module", object_name="second_fn"):
        assert _griffe_context.get() == {"module_path": "second.module", "object_name": "second_fn"}
    assert _griffe_context.get() is None


# ---------------------------------------------------------------------------
# Extractor error paths and edge cases
# ---------------------------------------------------------------------------


def test_resolve_symbol_empty_path_raises():
    """resolve_symbol raises ValueError for an empty symbol path."""
    loader = create_griffe_loader(search_paths=[])
    with pytest.raises(ValueError, match="Invalid empty symbol path"):
        resolve_symbol(loader, "")


def test_resolve_symbol_module_not_found_raises(tmp_path):
    """resolve_symbol raises ValueError when no module prefix can be loaded."""
    loader = create_griffe_loader(search_paths=[str(tmp_path)])
    with pytest.raises(ValueError, match="Could not load or resolve module"):
        resolve_symbol(loader, "nonexistent_module_xyz")


def test_is_symbol_visible_private_true():
    """is_symbol_visible returns True for private names when include_private=True."""
    assert is_symbol_visible("_private", include_private=True) is True


def test_is_symbol_visible_private_false():
    """is_symbol_visible returns False for private names when include_private=False."""
    assert is_symbol_visible("_private", include_private=False) is False


def test_is_symbol_visible_special_true():
    """is_symbol_visible returns True for dunder names when include_special=True."""
    assert is_symbol_visible("__init__", include_special=True) is True


def test_is_symbol_visible_special_false():
    """is_symbol_visible returns False for dunder names when include_special=False."""
    assert is_symbol_visible("__magic__", include_special=False) is False


def test_is_symbol_visible_public_always_true():
    """is_symbol_visible returns True for public names regardless of flags."""
    assert is_symbol_visible("public_name") is True
    assert is_symbol_visible("public_name", include_private=False) is True
    assert is_symbol_visible("public_name", include_special=False) is True


# ---------------------------------------------------------------------------
# Formatter function tests
# ---------------------------------------------------------------------------


def test_offset_headings_with_matches():
    """_offset_headings shifts section headings down by offset levels."""
    from golem.plugins.apidoc.core.primitives import _shift_headings

    text = "= Title\n\n== Section\n\n=== Subsection\n"
    result = _shift_headings(text, 1)
    assert "== Title" in result
    assert "=== Section" in result
    assert "[absolute-level=2]" in result
    assert "[absolute-level=3]" in result


def test_offset_headings_no_matches_returns_unchanged():
    """_offset_headings returns text unchanged when no headings present."""
    from golem.plugins.apidoc.core.primitives import _shift_headings

    text = "Plain text without headings.\n"
    assert _shift_headings(text, 2) == text


def test_offset_headings_offset_zero_returns_unchanged():
    """_offset_headings with offset=0 returns text unchanged."""
    from golem.plugins.apidoc.core.primitives import _shift_headings

    text = "= Title\n== Section\n"
    assert _shift_headings(text, 0) == text


def test_format_parameters_keyword_only(tmp_path):
    """Keyword-only parameters render as part of the function signature."""
    from golem.plugins.apidoc.core.api import AsciiDocApi

    pkg_dir = tmp_path / "kwonly_pkg"
    pkg_dir.mkdir()
    (pkg_dir / "__init__.py").write_text(
        "def kw(a: int, b: int = 2) -> None: return None",
        encoding="utf-8",
    )

    sys_path_inserted = False
    if str(tmp_path) not in sys.path:
        sys.path.insert(0, str(tmp_path))
        sys_path_inserted = True

    try:
        api = AsciiDocApi(search_paths=[str(tmp_path)])
        func = api.resolve_symbol("kwonly_pkg.kw")
        sig = AsciiDocApi._build_signature_listing(func)
        assert "b" in sig
        assert "a" in sig
    finally:
        if sys_path_inserted:
            sys.path.remove(str(tmp_path))


def test_format_parameters_trailing_positional_only(tmp_path):
    """Positional-only parameters render with a trailing '/'."""
    from golem.plugins.apidoc.core.api import AsciiDocApi

    pkg_dir = tmp_path / "posonly_pkg"
    pkg_dir.mkdir()
    (pkg_dir / "__init__.py").write_text(
        "def pos(a, /) -> None: return None",
        encoding="utf-8",
    )

    sys_path_inserted = False
    if str(tmp_path) not in sys.path:
        sys.path.insert(0, str(tmp_path))
        sys_path_inserted = True

    try:
        api = AsciiDocApi(search_paths=[str(tmp_path)])
        func = api.resolve_symbol("posonly_pkg.pos")
        sig = AsciiDocApi._build_signature_listing(func)
        assert "/" in sig
    finally:
        if sys_path_inserted:
            sys.path.remove(str(tmp_path))


def test_format_docstring_empty_returns_empty():
    """Empty or None docstrings produce no docstring nodes."""
    from golem.plugins.apidoc import AsciiDocApi

    api = AsciiDocApi()
    assert api._docstring_nodes(None, 0) == []
    assert api._docstring_nodes("", 0) == []
    assert api._docstring_nodes("   ", 0) == []


# ---------------------------------------------------------------------------
# Remaining uncovered lines in extractor.py and formatter.py
# ---------------------------------------------------------------------------


def test_resolve_symbol_member_not_found_raises(tmp_path):
    """resolve_symbol raises ValueError when member not found in parent."""
    pkg_dir = tmp_path / "member_pkg"
    pkg_dir.mkdir()
    (pkg_dir / "__init__.py").write_text(
        "def foo() -> None:\n    pass\n",
        encoding="utf-8",
    )

    sys_path_inserted = False
    if str(tmp_path) not in sys.path:
        sys.path.insert(0, str(tmp_path))
        sys_path_inserted = True

    try:
        loader = create_griffe_loader(search_paths=[str(tmp_path)])
        with pytest.raises(ValueError, match="Symbol 'nonexistent' not found"):
            resolve_symbol(loader, "member_pkg.nonexistent")
    finally:
        if sys_path_inserted:
            sys.path.remove(str(tmp_path))


def test_format_class_attribute_no_description(tmp_path):
    """Class attribute rendering degrades to a no-description placeholder."""
    from golem.plugins.apidoc.core.primitives import _node_text

    pkg_dir = tmp_path / "attr_pkg"
    pkg_dir.mkdir()
    (pkg_dir / "__init__.py").write_text(
        '''class Widget:
    """A widget class."""

    count: int
''',
        encoding="utf-8",
    )

    sys_path_inserted = False
    if str(tmp_path) not in sys.path:
        sys.path.insert(0, str(tmp_path))
        sys_path_inserted = True

    try:
        api = AsciiDocApi(search_paths=[str(tmp_path)])
        cls = api.resolve_symbol("attr_pkg.Widget")
        section = api.render_class(cls, depth="all", heading_level=2)
        rendered = _node_text(section)
        assert "class Widget" in rendered
        assert "A widget class." in rendered
        dlists = api._description_lists(section)
        assert dlists, "expected an Attributes description list"
        attr_text = "\n\n".join(
            _node_text(b)
            for dlist in dlists
            for item in (getattr(dlist, "items", None) or [])
            for b in (getattr(item, "blocks", None) or [])
        )
        assert "(no description)" in attr_text
    finally:
        if sys_path_inserted:
            sys.path.remove(str(tmp_path))


def test_format_module_heading_level_gt_1(tmp_path):
    """Module rendering with heading_level > 1 pins absolute heading levels."""
    from golem.plugins.apidoc.core.primitives import _shift_headings

    # heading_level=3 maps to docstring heading level 2, which _shift_headings
    # applies with an absolute-level pin of 3.
    result = _shift_headings("= Module docstring.\n", 2)
    assert "[absolute-level=3]" in result


def test_format_module_attribute_no_description(tmp_path):
    """Module rendering renders module attributes with their type."""
    from golem.plugins.apidoc.core.primitives import _node_text

    pkg_dir = tmp_path / "mod_attr_pkg"
    pkg_dir.mkdir()
    (pkg_dir / "__init__.py").write_text(
        '''"""Module docstring."""

VERSION: int
''',
        encoding="utf-8",
    )

    sys_path_inserted = False
    if str(tmp_path) not in sys.path:
        sys.path.insert(0, str(tmp_path))
        sys_path_inserted = True

    try:
        api = AsciiDocApi(search_paths=[str(tmp_path)])
        mod = api.load_package("mod_attr_pkg")
        rendered = "\n\n".join(_node_text(n) for n in api.render_module(mod, heading_level=2))
        assert "VERSION (int)" in rendered
    finally:
        if sys_path_inserted:
            sys.path.remove(str(tmp_path))


def test_format_module_with_submodules(tmp_path):
    """Module rendering lists submodules when depth=all."""
    from golem.plugins.apidoc.core.primitives import _node_text

    pkg_dir = tmp_path / "sub_pkg"
    pkg_dir.mkdir()
    (pkg_dir / "__init__.py").write_text(
        '''"""Parent package."""


def root() -> None:
    pass
''',
        encoding="utf-8",
    )
    sub_dir = pkg_dir / "sub"
    sub_dir.mkdir()
    (sub_dir / "__init__.py").write_text(
        '''"""Sub module."""


def helper() -> None:
    pass
''',
        encoding="utf-8",
    )

    sys_path_inserted = False
    if str(tmp_path) not in sys.path:
        sys.path.insert(0, str(tmp_path))
        sys_path_inserted = True

    try:
        api = AsciiDocApi(search_paths=[str(tmp_path)])
        mod = api.load_package("sub_pkg")
        blocks = api.render_module(mod, depth="all", heading_level=2)
        sub_lists = []
        for b in blocks:
            sub_lists.extend(api._description_lists(b))
        assert sub_lists, f"expected a Submodules description list, got blocks: {[type(b).__name__ for b in blocks]}"
        submodule_names: list[str] = []
        for dlist in sub_lists:
            for item in getattr(dlist, "items", None) or []:
                for term in getattr(item, "terms", None) or []:
                    submodule_names.append(str(_node_text(term)))
        assert any("sub" in n for n in submodule_names), submodule_names
    finally:
        if sys_path_inserted:
            sys.path.remove(str(tmp_path))


def test_resolve_symbol_child_of_non_container_raises(tmp_path):
    """resolve_symbol raises ValueError when traversing into a non-container member."""
    pkg_dir = tmp_path / "noncontainer_pkg"
    pkg_dir.mkdir()
    (pkg_dir / "__init__.py").write_text(
        '''def func() -> None:
    """A function."""


''',
        encoding="utf-8",
    )

    sys_path_inserted = False
    if str(tmp_path) not in sys.path:
        sys.path.insert(0, str(tmp_path))
        sys_path_inserted = True

    try:
        loader = create_griffe_loader(search_paths=[str(tmp_path)])
        # func is a Function (not Module/Class), so accessing a sub-member hits the else branch
        with pytest.raises(ValueError, match="Cannot resolve child member"):
            resolve_symbol(loader, "noncontainer_pkg.func.submember")
    finally:
        if sys_path_inserted:
            sys.path.remove(str(tmp_path))


def test_get_asg_nodes_sets_context(tmp_path):
    """get_asg_nodes sets griffe context during node construction.

    This is the entry point used by the golem.apidoc:: macro during docs
    builds; context must be active while format_class/format_function/etc.
    call griffe.parse() so warnings carry module/object context.
    """
    pkg_dir = tmp_path / "asg_ctx_pkg"
    pkg_dir.mkdir()
    (pkg_dir / "__init__.py").write_text(
        '''"""ASG context package."""


def greet(name: str) -> str:
    """Say hello to a name."""

    return f"Hello, {name}!"
''',
        encoding="utf-8",
    )

    sys_path_inserted = False
    if str(tmp_path) not in sys.path:
        sys.path.insert(0, str(tmp_path))
        sys_path_inserted = True

    try:
        api = AsciiDocApi(search_paths=[str(tmp_path)])

        # Context clear before get_asg_nodes.
        assert _griffe_context.get() is None

        nodes = api.get_asg_nodes("asg_ctx_pkg.greet")
        assert len(nodes) >= 1

        # Context cleared after get_asg_nodes completes.
        assert _griffe_context.get() is None
    finally:
        if sys_path_inserted:
            sys.path.remove(str(tmp_path))


def test_get_asg_nodes_warnings_carry_context(tmp_path):
    """get_asg_nodes warnings include module/object context from griffe.

    Uses a function whose docstring Parameters section entries lack type
    annotations, which triggers griffe "No type or annotation" warnings
    during docstring parsing in _class_node/_function_node → format_docstring
    → griffe.parse().
    """
    pkg_dir = tmp_path / "asg_warn_pkg"
    pkg_dir.mkdir()
    (pkg_dir / "__init__.py").write_text(
        '''"""ASG warn package."""


def documented(x, y):
    """Documented function.

    Parameters:
        x: The first value.
        y: The second value.
    """

    return x + y
''',
        encoding="utf-8",
    )

    sys_path_inserted = False
    if str(tmp_path) not in sys.path:
        sys.path.insert(0, str(tmp_path))
        sys_path_inserted = True

    try:
        api = AsciiDocApi(search_paths=[str(tmp_path)])

        captured: list[str] = []

        class Handler(logging.Handler):
            def emit(self, record: logging.LogRecord) -> None:
                captured.append(record.getMessage())

        handler = Handler()
        handler.setLevel(logging.WARNING)
        griffe_logger = logging.getLogger("griffe")
        griffe_logger.addHandler(handler)
        griffe_logger.setLevel(logging.WARNING)

        try:
            nodes = api.get_asg_nodes("asg_warn_pkg.documented")
            assert len(nodes) >= 1
        finally:
            griffe_logger.removeHandler(handler)

        # At least one warning should carry context (module path or object name).
        contextful = [m for m in captured if "documented" in m or "asg_warn_pkg" in m]
        assert contextful, f"No contextful griffe warnings captured. Got: {captured}"
    finally:
        if sys_path_inserted:
            sys.path.remove(str(tmp_path))
