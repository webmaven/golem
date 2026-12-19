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
from typing import Any, cast

from asciidoctrine import parse, serialize_to_asg
from asciidoctrine.nodes import Document, Listing, Node
from asciidoctype import ViewSpec
import asciidoctype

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


def check_listing_views(asg: Node, doc_path: Any) -> list[Diagnostic]:
    """Return warning diagnostics for derived AsciiDoc views on non-AsciiDoc listings."""
    if not isinstance(asg, Node):
        raise TypeError(f"Expected Node, got {type(asg).__name__}")

    diagnostics: list[Diagnostic] = []
    for listing in asg.find_all(Listing):
        attrs = listing.attributes
        lang = listing.language or attrs.get("language")
        views = parse_views_attribute(attrs)
        derived = [v for v in views if v in DERIVED_ASCIIDOC_VIEWS]
        if derived and isinstance(lang, str) and lang.strip() and lang.strip().lower() not in ASCIIDOC_LANGUAGES:
            line = listing.location.start_line if listing.location is not None else None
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
    return diagnostics


def _strip_view_attributes(node: Node) -> None:
    """Recursively strip multi-view render attributes from Node trees to prevent infinite recursion."""
    if not isinstance(node, Node):
        return
    for descendant in node.walk():
        for k in VIEW_ATTRIBUTES:
            descendant.attributes.pop(k, None)
        if descendant.title is not None:
            _strip_view_attributes(descendant.title)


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
) -> list[ViewSpec]:
    """Synthesize multi-representation derived views for an AsciiDoc snippet.

    Processes an AsciiDoc code listing into multiple derived representations at build time:
    - `source`: syntax-highlighted AsciiDoc input markup.
    - `asg`: parsed Document serialized via `serialize_to_asg`, formatted as JSON, and syntax-highlighted.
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
    `list[ViewSpec]`:: List of typed `ViewSpec` descriptors for each requested view.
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

        def _fallback_render(asg: Node, search_paths: Any = None, highlighter: Any = None) -> str:
            if isinstance(asg, Document):
                return "\n".join(
                    asciidoctype.render(b, search_paths=search_paths, highlighter=highlighter) for b in asg.blocks
                )
            return asciidoctype.render(asg, search_paths=search_paths, highlighter=highlighter)

        active_renderer = _fallback_render

    # Cached intermediate representations
    asg_node: Document | None = None
    parse_error: str | None = None
    rendered_html_str: str | None = None

    def _get_asg() -> Document | None:
        nonlocal asg_node, parse_error
        if asg_node is not None or parse_error is not None:
            return asg_node
        try:
            asg_node = parse(code_text, preprocess_directives=False)
        except Exception as err:
            logger.warning("Failed to parse AsciiDoc snippet: %s", err)
            parse_error = str(err)
        return asg_node

    def _get_rendered_html() -> str:
        nonlocal rendered_html_str
        if rendered_html_str is not None:
            return rendered_html_str
        resolved_asg = _get_asg()
        if resolved_asg is None:
            rendered_html_str = f'<div class="error">{html.escape(parse_error or "Parse error")}</div>'
            return rendered_html_str
        try:
            asg_to_render = copy.deepcopy(resolved_asg)
            _strip_view_attributes(asg_to_render)
            rendered_html_str = active_renderer(asg_to_render, highlighter=active_highlighter)
        except Exception as err:
            logger.warning("Failed to render ASG to HTML: %s", err)
            rendered_html_str = f'<div class="error">{html.escape(str(err))}</div>'
        return rendered_html_str

    result: list[ViewSpec] = []

    for view_id in canonical_views:
        label = VIEW_LABELS.get(view_id, view_id.capitalize())

        if view_id == "source":
            highlighted = active_highlighter(code_text, source_language)
            if not highlighted:
                highlighted = f'<pre class="highlight {source_language}"><code class="language-{source_language}">{html.escape(code_text)}</code></pre>'
            result.append(
                ViewSpec(
                    id="source",
                    label=label,
                    content=highlighted,
                    content_type="html",
                    language=source_language,
                )
            )

        elif view_id == "asg":
            resolved_doc = _get_asg()
            data_dict: Any = serialize_to_asg(resolved_doc) if resolved_doc is not None else {"error": parse_error}
            json_str = json.dumps(data_dict, indent=2, default=str)
            highlighted_json = active_highlighter(json_str, "json")
            if not highlighted_json:
                highlighted_json = (
                    f'<pre class="highlight json"><code class="language-json">{html.escape(json_str)}</code></pre>'
                )
            result.append(
                ViewSpec(
                    id="asg",
                    label=label,
                    content=highlighted_json,
                    content_type="html",
                    language="json",
                )
            )

        elif view_id == "html":
            rendered_html = _get_rendered_html()
            highlighted_html = active_highlighter(rendered_html.strip(), "html")
            if not highlighted_html:
                highlighted_html = (
                    f'<pre class="highlight html"><code class="language-html">{html.escape(rendered_html)}</code></pre>'
                )
            result.append(
                ViewSpec(
                    id="html",
                    label=label,
                    content=highlighted_html,
                    content_type="html",
                    language="html",
                )
            )

        elif view_id == "preview":
            rendered_html = _get_rendered_html()
            preview_content = f'<div class="rendered-preview">\n{rendered_html}\n</div>'
            result.append(
                ViewSpec(
                    id="preview",
                    label=label,
                    content=preview_content,
                    content_type="html",
                    language="preview",
                )
            )

    return result


def extract_listing_views(
    node: Node,
    highlighter: Callable[[str, str], str | None] | None = None,
    renderer_func: Callable[..., str] | None = None,
    renderer: Callable[..., str] | None = None,
) -> list[ViewSpec]:
    """Extract requested derived views from a typed listing `Node`.

    [parameters]
    `node` (Node):: Typed AsciiDoc listing `Node`.
    `highlighter` (Callable[[str, str], str | None] | None, optional):: Syntax highlighter callable. Defaults to `None`.
    `renderer_func` (Callable[..., str] | None, optional):: Body renderer callable. Defaults to `None`.
    `renderer` (Callable[..., str] | None, optional):: Body renderer callable alias. Defaults to `None`.

    [returns]
    `list[ViewSpec]`:: List of derived `ViewSpec` representations, or an empty list if no views were requested.
    """
    if not isinstance(node, Node):
        return []

    attributes = node.attributes
    views = parse_views_attribute(attributes)
    if not views:
        return []

    active_renderer = renderer if renderer is not None else renderer_func
    code_text = node.plain_text

    attr_map = cast(dict[Any, Any], attributes)
    source_language = str(
        attr_map.get("language") or attr_map.get(1) or attr_map.get("1") or getattr(node, "language", None) or "asciidoc"
    )

    return generate_asciidoc_views(
        code_text=code_text,
        views=views,
        highlighter=highlighter,
        renderer=active_renderer,
        source_language=source_language,
    )
