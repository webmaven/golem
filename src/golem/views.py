"""AsciiDoc derived multi-view compilation engine for Golem.

Provides build-time synthesis of multi-view tabs from AsciiDoc listings:
1. `source`: syntax-highlighted AsciiDoc input (label: "AsciiDoc")
2. `asg`: parsed AST -> ASG JSON -> syntax-highlighted JSON (label: "ASG")
3. `html`: rendered HTML source -> syntax-highlighted HTML (label: "HTML")
4. `preview`: live rendered HTML wrapped in `<div class="rendered-preview">` (label: "Preview")
"""

from __future__ import annotations

import copy
import html
import json
import logging
from collections.abc import Callable, Sequence
from typing import Any

from asciidoctrine import extract_plain_text, parse_to_asg

from golem.diagnostics import Diagnostic
from golem.highlighting import make_highlighter

logger = logging.getLogger(__name__)

VIEW_ATTRIBUTES: tuple[str, ...] = ("render", "views", "display", "formats")

CANONICAL_VIEW_MAP: dict[str, str] = {
    "source": "source",
    "asciidoc": "source",
    "adoc": "source",
    "src": "source",
    "asg": "asg",
    "ast": "asg",
    "json": "asg",
    "html": "html",
    "rendered-html": "html",
    "markup": "html",
    "preview": "preview",
    "live": "preview",
    "rendered": "preview",
    "view": "preview",
}

VIEW_LABELS: dict[str, str] = {
    "source": "AsciiDoc",
    "asg": "ASG",
    "html": "HTML",
    "preview": "Preview",
}

ASCIIDOC_LANGUAGES: frozenset[str] = frozenset({"asciidoc", "adoc"})
DERIVED_ASCIIDOC_VIEWS: frozenset[str] = frozenset({"asg", "html", "preview"})


def check_listing_views(asg: Any, doc_path: Any) -> list[Diagnostic]:
    """Return warning diagnostics for derived AsciiDoc views on non-AsciiDoc listings."""
    diagnostics: list[Diagnostic] = []

    def _visit(node: Any) -> None:
        if node is None:
            return
        if isinstance(node, list):
            for item in node:
                _visit(item)
            return

        name = node.get("name") if isinstance(node, dict) else getattr(node, "name", None)
        if name == "listing":
            attrs = node.get("attributes") if isinstance(node, dict) else getattr(node, "attributes", None)
            lang = node.get("language") if isinstance(node, dict) else getattr(node, "language", None)
            if not lang and isinstance(attrs, dict):
                lang = attrs.get("language")
            views = parse_views_attribute(attrs if isinstance(attrs, dict) else None)
            derived = [v for v in views if v in DERIVED_ASCIIDOC_VIEWS]
            if derived and isinstance(lang, str) and lang.strip() and lang.strip().lower() not in ASCIIDOC_LANGUAGES:
                loc = node.get("location") if isinstance(node, dict) else getattr(node, "location", None)
                line: int | None = None
                if isinstance(loc, list) and loc and isinstance(loc[0], dict):
                    raw_line = loc[0].get("line")
                    if isinstance(raw_line, int):
                        line = raw_line
                diagnostics.append(
                    Diagnostic(
                        severity="warning",
                        message=(
                            f"Derived multi-view render ({', '.join(derived)}) on a "
                            f"'{lang}' listing block only makes sense for AsciiDoc blocks."
                        ),
                        file=str(doc_path),
                        line=line,
                        code="invalid-listing-view",
                    )
                )

        for child_attr in ("blocks", "items", "rows", "cells"):
            child = node.get(child_attr) if isinstance(node, dict) else getattr(node, child_attr, None)
            if child:
                _visit(child)

    _visit(asg)
    return diagnostics


def _strip_view_attributes(node: Any) -> None:
    """Recursively strip multi-view render attributes from node structures to prevent infinite recursion."""
    if not node:
        return
    if isinstance(node, list):
        for item in node:
            _strip_view_attributes(item)
        return
    if isinstance(node, dict):
        attrs = node.get("attributes")
        if isinstance(attrs, dict):
            for k in VIEW_ATTRIBUTES:
                attrs.pop(k, None)
        for key in ("blocks", "children", "items", "inlines"):
            if key in node and isinstance(node[key], list):
                for child in node[key]:
                    _strip_view_attributes(child)


def parse_views_attribute(attributes: dict[str, Any] | None) -> list[str]:
    """Extract and normalize requested view identifiers from node attributes.

    Inspects the provided attributes mapping for any of the supported alias keys
    (`render`, `views`, `display`, `formats`). Returns a list of canonical view
    identifiers in the order requested.

    [parameters]
    `attributes` (dict[str, Any] | None):: Node attribute dictionary.

    [returns]
    `list[str]`:: Normalized list of canonical view identifiers (e.g. `["source", "preview"]`).
    """
    if not isinstance(attributes, dict):
        return []

    raw_views: list[str] = []
    for key in VIEW_ATTRIBUTES:
        val = attributes.get(key)
        if val is not None:
            if isinstance(val, str):
                raw_views = [v.strip().lower() for v in val.split(",") if v.strip()]
                break
            if isinstance(val, (list, tuple, set)):
                raw_views = [str(v).strip().lower() for v in val if str(v).strip()]
                break

    canonical_views: list[str] = []
    for v in raw_views:
        c = CANONICAL_VIEW_MAP.get(v, v)
        if c not in canonical_views:
            canonical_views.append(c)

    return canonical_views


def generate_asciidoc_views(
    code_text: str,
    views: str | Sequence[str],
    highlighter: Callable[[str, str], str | None] | None = None,
    renderer_func: Callable[..., str] | None = None,
    renderer: Callable[..., str] | None = None,
    source_language: str = "asciidoc",
) -> list[dict[str, str]]:
    """Synthesize multi-representation derived views for an AsciiDoc snippet.

    Processes an AsciiDoc code listing into multiple derived representations at build time:
    - `source`: syntax-highlighted AsciiDoc input markup.
    - `asg`: parsed AST converted to ASG dictionary, formatted as JSON, and syntax-highlighted.
    - `html`: rendered HTML source markup, syntax-highlighted.
    - `preview`: live rendered HTML wrapped in a `<div class="rendered-preview">` container.

    [parameters]
    `code_text` (str):: Raw AsciiDoc source snippet to compile.
    `views` (str | Sequence[str]):: Comma-separated string or sequence of requested view names.
    `highlighter` (Callable[[str, str], str | None] | None, optional):: Syntax highlighter callable. Defaults to `None`.
    `renderer_func` (Callable[..., str] | None, optional):: Body renderer callable. Defaults to `None`.
    `renderer` (Callable[..., str] | None, optional):: Body renderer callable alias. Defaults to `None`.
    `source_language` (str, optional):: Declared language of the source snippet for syntax highlighting. Defaults to `"asciidoc"`.

    [returns]
    `list[dict[str, str]]`:: List of view dictionaries, each containing `id`, `label`, `content`, and `language`.
    """
    if isinstance(views, str):
        raw_list = [v.strip().lower() for v in views.split(",") if v.strip()]
    else:
        raw_list = [str(v).strip().lower() for v in views if str(v).strip()]

    canonical_views: list[str] = []
    for v in raw_list:
        c = CANONICAL_VIEW_MAP.get(v, v)
        if c not in canonical_views:
            canonical_views.append(c)

    if not canonical_views:
        return []

    active_highlighter = highlighter if highlighter is not None else make_highlighter()
    active_renderer = renderer if renderer is not None else renderer_func
    if active_renderer is None:
        import asciidoctype

        def _fallback_render(asg: dict[str, Any], search_paths: Any = None, highlighter: Any = None) -> str:
            if isinstance(asg, dict) and asg.get("name") == "document":
                return "\n".join(
                    asciidoctype.render(b, search_paths=search_paths, highlighter=highlighter) for b in asg.get("blocks", [])
                )
            return asciidoctype.render(asg, search_paths=search_paths, highlighter=highlighter)

        active_renderer = _fallback_render

    # Cached intermediate representations
    asg_dict: dict[str, Any] | None = None
    rendered_html_str: str | None = None

    def _get_asg() -> dict[str, Any]:
        nonlocal asg_dict
        if asg_dict is not None:
            return asg_dict
        try:
            asg_dict = parse_to_asg(code_text, preprocess_directives=False, safe_mode=20)
        except Exception as err:
            logger.warning("Failed to parse AsciiDoc snippet into ASG: %s", err)
            asg_dict = {"error": str(err)}
        return asg_dict

    def _get_rendered_html() -> str:
        nonlocal rendered_html_str
        if rendered_html_str is not None:
            return rendered_html_str
        resolved_asg = _get_asg()
        try:
            if active_renderer is not None:
                asg_to_render = copy.deepcopy(resolved_asg)
                _strip_view_attributes(asg_to_render)
                rendered_html_str = active_renderer(asg_to_render, highlighter=active_highlighter)
            else:
                logger.warning("No HTML body renderer provided for derived view rendering")
                rendered_html_str = '<div class="rendered-preview"><!-- HTML renderer not configured --></div>'
        except Exception as err:
            logger.warning("Failed to render ASG to HTML: %s", err)
            rendered_html_str = f'<div class="error">{html.escape(str(err))}</div>'
        return rendered_html_str

    result: list[dict[str, str]] = []

    for view_id in canonical_views:
        label = VIEW_LABELS.get(view_id, view_id.capitalize())

        if view_id == "source":
            highlighted = active_highlighter(code_text, source_language)
            if not highlighted:
                highlighted = f'<pre class="highlight {source_language}"><code class="language-{source_language}">{html.escape(code_text)}</code></pre>'
            result.append(
                {
                    "id": "source",
                    "label": label,
                    "content": highlighted,
                    "language": source_language,
                }
            )

        elif view_id == "asg":
            data_dict = _get_asg()
            json_str = json.dumps(data_dict, indent=2, default=str)
            highlighted_json = active_highlighter(json_str, "json")
            if not highlighted_json:
                highlighted_json = (
                    f'<pre class="highlight json"><code class="language-json">{html.escape(json_str)}</code></pre>'
                )
            result.append(
                {
                    "id": "asg",
                    "label": label,
                    "content": highlighted_json,
                    "language": "json",
                }
            )

        elif view_id == "html":
            rendered_html = _get_rendered_html()
            highlighted_html = active_highlighter(rendered_html.strip(), "html")
            if not highlighted_html:
                highlighted_html = (
                    f'<pre class="highlight html"><code class="language-html">{html.escape(rendered_html)}</code></pre>'
                )
            result.append(
                {
                    "id": "html",
                    "label": label,
                    "content": highlighted_html,
                    "language": "html",
                }
            )

        elif view_id == "preview":
            rendered_html = _get_rendered_html()
            preview_content = f'<div class="rendered-preview">\n{rendered_html}\n</div>'
            result.append(
                {
                    "id": "preview",
                    "label": label,
                    "content": preview_content,
                    "language": "preview",
                }
            )

    return result


def extract_listing_views(
    node: dict[str, Any],
    highlighter: Callable[[str, str], str | None] | None = None,
    renderer_func: Callable[..., str] | None = None,
    renderer: Callable[..., str] | None = None,
) -> list[dict[str, str]]:
    """Extract requested derived views from an ASG listing block node.

    [parameters]
    `node` (dict[str, Any]):: ASG listing node dictionary.
    `highlighter` (Callable[[str, str], str | None] | None, optional):: Syntax highlighter callable. Defaults to `None`.
    `renderer_func` (Callable[..., str] | None, optional):: Body renderer callable. Defaults to `None`.
    `renderer` (Callable[..., str] | None, optional):: Body renderer callable alias. Defaults to `None`.

    [returns]
    `list[dict[str, str]]`:: List of derived view representations, or an empty list if no views were requested.
    """
    if not isinstance(node, dict):
        return []

    attributes = node.get("attributes")
    if not isinstance(attributes, dict):
        return []

    views = parse_views_attribute(attributes)
    if not views:
        return []

    active_renderer = renderer if renderer is not None else renderer_func

    code_text = node.get("value")
    if code_text is None:
        inlines = node.get("inlines", [])
        if inlines:
            code_text = extract_plain_text(inlines)
        else:
            code_text = ""

    source_language = str(
        attributes.get("language") or attributes.get(1) or attributes.get("1") or node.get("language") or "asciidoc"
    )

    return generate_asciidoc_views(
        code_text=str(code_text),
        views=views,
        highlighter=highlighter,
        renderer=active_renderer,
        source_language=source_language,
    )
