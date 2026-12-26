from pathlib import Path
from typing import Any

from golem.cache import BuildCache
from golem.config import GolemConfig
from golem.engine import BuildEngine
from golem.plugins import hookimpl


class PartialSignaturePlugin:
    """Plugin with partial signatures: only primary argument, omitting doc_path."""

    def __init__(self) -> None:
        self.asg_called = False
        self.context_called = False

    @hookimpl
    def on_asg_created(self, asg: dict[str, Any]) -> dict[str, Any]:
        self.asg_called = True
        return asg

    @hookimpl
    def on_template_context(self, context: dict[str, Any]) -> dict[str, Any]:
        self.context_called = True
        context["partial_hook_injected"] = "partial_signature_works"
        return context


class FullSignaturePlugin:
    """Plugin with full signatures: primary argument and doc_path."""

    def __init__(self) -> None:
        self.received_asg_doc_path: Path | None = None
        self.received_context_doc_path: Path | None = None

    @hookimpl
    def on_asg_created(self, asg: dict[str, Any], doc_path: Path) -> dict[str, Any]:
        self.received_asg_doc_path = doc_path
        return asg

    @hookimpl
    def on_template_context(self, context: dict[str, Any], doc_path: Path) -> dict[str, Any]:
        self.received_context_doc_path = doc_path
        return context


def test_invoke_doc_hook_direct(tmp_path: Path) -> None:
    """Unit test for _invoke_pluggy_impl helper supporting both full and partial signatures."""

    class DummyImpl:
        def __init__(self, fn: Any, argnames: tuple[str, ...]) -> None:
            self.function = fn
            self.argnames = argnames

    # Partial signature for asg
    impl_partial_asg = DummyImpl(lambda asg: f"processed_{asg}", ("asg",))
    res = BuildEngine._call_hookimpl(impl_partial_asg, asg="test_val", doc_path=Path("dummy.adoc"))
    assert res == "processed_test_val"

    # Partial signature for context
    impl_partial_ctx = DummyImpl(lambda context: {"k": "v"}, ("context",))
    res_ctx = BuildEngine._call_hookimpl(impl_partial_ctx, context={"old": 1}, doc_path=Path("dummy.adoc"))
    assert res_ctx == {"k": "v"}

    # Full signature
    impl_full = DummyImpl(lambda context, doc_path: f"ctx_{context}_{doc_path.name}", ("context", "doc_path"))
    res_full = BuildEngine._call_hookimpl(impl_full, context="val", doc_path=Path("dummy.adoc"))
    assert res_full == "ctx_val_dummy.adoc"

    # Full signature including cache: cache must be forwarded when accepted
    cache_obj = BuildCache(tmp_path / "cache.json")
    impl_full_cache = DummyImpl(
        lambda context, doc_path, cache: f"ctx_{context}_{doc_path.name}_{type(cache).__name__}",
        ("context", "doc_path", "cache"),
    )
    res_full_cache = BuildEngine._call_hookimpl(impl_full_cache, context="val", doc_path=Path("dummy.adoc"), cache=cache_obj)
    assert res_full_cache == "ctx_val_dummy.adoc_BuildCache"

    # Partial signature without cache: cache must not be forwarded
    impl_partial_cache = DummyImpl(lambda context, cache=None: {"k": cache}, ("context",))
    res_partial_cache = BuildEngine._call_hookimpl(
        impl_partial_cache, context={"old": 1}, doc_path=Path("dummy.adoc"), cache=cache_obj
    )
    assert res_partial_cache == {"k": None}

    # Strict flag must be forwarded when the impl accepts it
    impl_strict = DummyImpl(lambda asg, strict: f"strict_{strict}", ("asg", "strict"))
    res_strict = BuildEngine._call_hookimpl(impl_strict, asg="test_val", doc_path=Path("dummy.adoc"), strict=True)
    assert res_strict == "strict_True"


def test_partial_signature_plugins_dispatch(tmp_path: Path) -> None:
    content_dir = tmp_path / "content"
    content_dir.mkdir()
    doc_file = content_dir / "index.adoc"
    doc_file.write_text("= Test Page\n\nContent.\n", encoding="utf-8")

    templates_dir = tmp_path / "templates"
    templates_dir.mkdir()
    (templates_dir / "page.pt").write_text(
        '<html><body><span>${partial_hook_injected}</span><div tal:content="structure body_html"/></body></html>',
        encoding="utf-8",
    )

    config = GolemConfig(
        content_dir=str(content_dir),
        output_dir=str(tmp_path / "dist"),
        templates_dir=str(templates_dir),
    )
    engine = BuildEngine(config)
    plugin = PartialSignaturePlugin()
    full_plugin = FullSignaturePlugin()
    engine.pm.register(plugin)
    engine.pm.register(full_plugin)

    compiled = engine.build_site()
    assert len(compiled) == 1
    assert plugin.asg_called is True
    assert plugin.context_called is True
    assert full_plugin.received_asg_doc_path == doc_file
    assert full_plugin.received_context_doc_path == doc_file
    html = compiled[0].read_text(encoding="utf-8")
    assert "<span>partial_signature_works</span>" in html


class PartialAstAndCheckPlugin:
    """Plugin declaring subset signatures for all engine-dispatched hooks."""

    def __init__(self) -> None:
        self.build_start_called = False
        self.ast_doc_path: Path | None = None
        self.check_doc_path: Path | None = None
        self.nav_built_called = False
        self.post_render_called = False

    @hookimpl
    def on_build_start(self) -> None:
        self.build_start_called = True

    @hookimpl
    def on_ast_created(self, ast: Any, doc_path: Path) -> Any:
        self.ast_doc_path = doc_path
        return ast

    @hookimpl
    def on_check_document(self, asg: Any, doc_path: Path) -> list[Any]:
        self.check_doc_path = doc_path
        return []

    @hookimpl
    def on_navigation_built(self, nav_tree: list[dict[str, Any]]) -> list[dict[str, Any]]:
        self.nav_built_called = True
        return nav_tree

    @hookimpl
    def on_post_render(self, html_content: str) -> str:
        self.post_render_called = True
        return html_content


def test_partial_signature_ast_created_and_check_document(tmp_path: Path) -> None:
    content_dir = tmp_path / "content"
    content_dir.mkdir()
    doc_file = content_dir / "index.adoc"
    doc_file.write_text("= Test Page\n\nContent.\n", encoding="utf-8")

    config = GolemConfig(
        content_dir=str(content_dir),
        output_dir=str(tmp_path / "dist"),
        strict=True,
    )
    engine = BuildEngine(config)
    plugin = PartialAstAndCheckPlugin()
    engine.pm.register(plugin)

    diags = engine.check()
    assert not [d for d in diags if d.severity == "error"]
    assert plugin.build_start_called is True
    assert plugin.ast_doc_path == doc_file
    assert plugin.check_doc_path == doc_file

    compiled = engine.build_site()
    assert len(compiled) == 1
    assert plugin.nav_built_called is True
    assert plugin.post_render_called is True
