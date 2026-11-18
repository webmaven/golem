"""Source rendering mixins for the AsciiDoc API doc generator."""

from __future__ import annotations

import re
from typing import Any

import griffe
from asciidoctrine.nodes import (
    Listing,
    Node,
    Open,
    Text,
)

from .docstrings import DocstringsMixin
from .primitives import (
    _COLLAPSED_DOCSTRING_MARKER_TEMPLATE,
    _DECORATOR_RE,
    _MAX_COLLAPSED_DOCSTRING_ROWS,
)

_SOURCE_LISTING_ATTRIBUTES: dict[str, Any] = {"style": "source", "language": "python"}


class SourcesMixin(DocstringsMixin):
    """Render raw source listings and signature drawers for documented members."""

    @staticmethod
    def _decorator_names(obj: Any) -> set[str]:
        """Best-effort decorator base names.

        ``obj.decorators`` resolves Griffe aliases and raises for decorators
        imported from modules outside the loaded collection (for example
        ``@dataclass`` from ``dataclasses``), so the object's source text is
        used as the fallback.
        """
        names: set[str] = set()
        try:
            for dec in getattr(obj, "decorators", None) or []:
                value = getattr(dec, "value", dec)
                names.add(str(value).rsplit(".", 1)[-1].rstrip("()"))
        except Exception:
            names = set()
        if names:
            return names
        try:
            source = str(getattr(obj, "source", "") or "")
        except Exception:
            return names
        for match in _DECORATOR_RE.finditer(source):
            names.add(match.group(1).rsplit(".", 1)[-1])
        return names

    @staticmethod
    def _is_async(obj: Any) -> bool:
        """Report whether a Griffe function is ``async def``.

        Tries labels first and falls back to the source text: ``labels`` resolves
        aliases and can raise for decorated members (see `_decorator_names`), and
        the ``async`` keyword is never aliased.
        """
        try:
            if "async" in set(obj.labels):
                return True
        except Exception:
            pass
        try:
            return bool(re.match(r"\s*async\s+def", str(getattr(obj, "source", "") or "")))
        except Exception:
            return False

    @staticmethod
    def _source_docstring_span(source: str) -> re.Match[str] | None:
        """Return the raw source span of the docstring embedded in *source*, if any."""
        return re.search(r'"""[\s\S]*?"""|\'\'\'[\s\S]*\'\'\'', source)

    @staticmethod
    def _source_docstring_rows(source: str) -> int:
        """Count the non-empty content rows of the docstring embedded in *source*."""
        span = SourcesMixin._source_docstring_span(source)
        if span is None:
            return 0
        text = span.group(0)
        quote = '"""' if text.startswith('"""') else "'''"
        inner = text[len(quote) : -len(quote)].strip()
        return len([line for line in inner.splitlines() if line.strip()])

    @staticmethod
    def _source_listing(text: str, *, listing_id: str) -> Listing:
        """Wrap raw source *text* in a source listing node.

        Every source fragment a source drawer emits (whole listing, pre-docstring
        code, docstring, post-docstring code) goes through this constructor so the
        listing chrome is identical no matter how the source is fragmented.
        """
        return Listing(
            inlines=[Text(text)],
            attributes={**_SOURCE_LISTING_ATTRIBUTES, "id": listing_id},
        )

    @staticmethod
    def _source_drawer(func: Any) -> Open | None:
        """Represent a member's raw source as a closed-by-default source drawer (#24).

        Emits a renamed ``Open`` node (``source-drawer``) that the ``source-drawer.html``
        template renders as a ``<details>``/``<summary>`` drawer which is closed by default
        and opens to reveal the source listing.

        Docstrings longer than ``_MAX_COLLAPSED_DOCSTRING_ROWS`` content rows are
        redundant with the richly rendered member documentation, so the docstring is
        wrapped in a nested ``docstring-fold`` ``<details>`` whose summary carries a
        collapsed-state label and whose content holds the full docstring. The code
        surrounding the docstring stays outside the fold, so the rest of the source is
        always visible once the source drawer is open and only the docstring toggles
        (via the nested fold summary) to reveal it in place.

        Docstrings within the threshold, and sources without a docstring, render the full
        source listing with no fold at all.
        """
        try:
            source = str(getattr(func, "source", "") or "").strip()
        except Exception:
            return None
        if not source:
            return None
        try:
            rows = SourcesMixin._source_docstring_rows(source)
            if rows > _MAX_COLLAPSED_DOCSTRING_ROWS:
                span = SourcesMixin._source_docstring_span(source)
                before = source[: span.start()].rstrip() if span is not None else source
                docstring = source[span.start() : span.end()] if span is not None else source
                after = source[span.end() :] if span is not None else source
                blocks: list[Node] = []
                if before.strip():
                    blocks.append(
                        SourcesMixin._source_listing(before, listing_id="source-before"),
                    )
                docstring_listing = SourcesMixin._source_listing(docstring, listing_id="docstring-full")
                docstring_fold = Open(blocks=[docstring_listing])
                docstring_fold.name = "docstring-fold"
                docstring_fold.attributes["docstring-marker"] = _COLLAPSED_DOCSTRING_MARKER_TEMPLATE.format(count=rows)
                blocks.append(docstring_fold)
                if after.strip():
                    blocks.append(
                        SourcesMixin._source_listing(after, listing_id="source-after"),
                    )
                drawer = Open(blocks=blocks)
                drawer.name = "source-drawer"
                return drawer
            drawer = Open(
                blocks=[
                    SourcesMixin._source_listing(source, listing_id="docstring-full"),
                ],
            )
            drawer.name = "source-drawer"
            return drawer
        except Exception:
            return None

    @staticmethod
    def _signature_listing(
        signature: str,
        *,
        aria_label: str = "Method signature",
        link_map: dict[str, dict[str, str]] | None = None,
    ) -> Listing:
        """Represent a Python declaration as a typed source listing node.

        Emits an ``apidoc-signature`` node (a renamed Listing) carrying both the
        raw signature text in ``inlines`` and a pre-tokenised HTML rendering in
        ``attributes['signature_html']`` so the Chameleon template can inject
        ``ast-token`` spans without re-parsing. ``aria_label`` is stored on the
        node so the template can emit a symbol-type-specific label (e.g.
        "Class signature" for classes, "Attribute signature" for attributes).

        `link_map` maps type names as they appear in the signature to fragment
        anchors (e.g. ``#symbol-name``). When a type token resolves in the map it
        is wrapped in an ``<a>`` link; otherwise it renders as a plain
        ``<span class="ast-token">`` as before.
        """
        node = Listing(inlines=[Text(signature)], attributes={**_SOURCE_LISTING_ATTRIBUTES})
        node.name = "apidoc-signature"
        node.attributes["signature_html"] = SourcesMixin._tokenize_signature(signature, link_map=link_map)
        node.attributes["aria-label"] = aria_label
        return node

    @classmethod
    def _build_signature_listing(cls, obj: Any) -> str:
        """Build a signature string from a Griffe object (Function, Class, or Attribute).

        Returns a raw text signature suitable for passing to ``_signature_listing``.

        Functions render as source-like declarations — decorators, the ``async`` flag
        and the full parameter list (annotations, defaults, positional-only markers,
        ``*args``/``**kwargs``) plus the return annotation all appear verbatim, e.g.
        ``def add(self, a: float, b: float) -> float:`` or
        ``@staticmethod async def fetch_data(url: str) -> str:``.
        """
        if isinstance(obj, griffe.Function):
            return cls._function_signature(obj)
        if isinstance(obj, griffe.Class):
            return f"class {obj.name}"
        if isinstance(obj, griffe.Attribute):
            if obj.annotation:
                return f"{obj.name} ({obj.annotation})"
            return obj.name
        return str(obj)

    @classmethod
    def _function_signature(cls, func: griffe.Function) -> str:
        """Return the source-like signature line for *func*, decorators included."""
        source = str(getattr(func, "source", "") or "").strip()
        if source:
            lines = source.splitlines()
            def_index = 0
            for index, line in enumerate(lines):
                if re.match(r"\s*(async\s+def|def)\b", line):
                    def_index = index
                    break
            if def_index < len(lines):
                decorators = [line.strip() for line in lines[:def_index] if line.strip()]
                signature = " ".join([*decorators, lines[def_index].strip()]).strip()
                if signature:
                    return signature
        # Fallback: synthesise a source-like signature from the inspected parameters.
        parts: list[str] = []
        for p in func.parameters:
            if p.name is None:
                continue
            if p.kind == griffe.ParameterKind.positional_only:
                parts.append(f"{p.name}: {p.annotation}" if p.annotation else str(p.name))
                parts.append("/")
            elif p.kind == griffe.ParameterKind.var_positional:
                parts.append(f"*{p.name}: {p.annotation}" if p.annotation else f"*{p.name}")
            elif p.kind == griffe.ParameterKind.var_keyword:
                parts.append(f"**{p.name}: {p.annotation}" if p.annotation else f"**{p.name}")
            else:
                token = f"{p.name}: {p.annotation}" if p.annotation else str(p.name)
                default = getattr(p, "default", None)
                if default is not None and p.kind not in (
                    griffe.ParameterKind.var_positional,
                    griffe.ParameterKind.var_keyword,
                ):
                    token = f"{token} = {default}"
                parts.append(token)
        args = ", ".join(parts)
        ret = f" -> {func.returns}:" if func.returns else ""
        prefix = "async " if cls._is_async(func) else ""
        for decorator in sorted(cls._decorator_names(func)):
            prefix = f"{prefix}@{decorator} ".rstrip()
        return f"{prefix}def {func.name}({args}){ret}"

    @staticmethod
    def _tokenize_signature(signature: str, link_map: dict[str, dict[str, str]] | None = None) -> str:
        """Wrap Python type annotation tokens with <span class="ast-token"> markup.

        Escapes the raw signature for HTML, then walks the string tracking bracket
        depth so that nested generics (List[Dict[str, int]]), callables
        (Callable[[int], str]), and unions (str | None | int) are captured in full
        rather than truncated at the first closing bracket.

        When `link_map` is provided and a type token resolves in it, the token is
        wrapped in an ``<a href="{anchor}" role="type-popover"
        data-popover-title="...">`` link so readers can navigate to the symbol's
        canonical documentation and see a hover tooltip with the type's kind and
        description (#25). Unresolved tokens render as plain
        ``<span class="ast-token">`` (byte-identical to the previous behaviour).
        """
        import html as _html

        escaped = _html.escape(signature)
        result: list[str] = []
        i = 0
        n = len(escaped)

        def _emit_token(type_name: str) -> str:
            if link_map and type_name in link_map:
                info = link_map[type_name]
                target = info["target"]
                kind = info.get("kind", "")
                desc = info.get("description", "")
                title = f"{kind}: {type_name}" if kind else target
                if desc:
                    title = f"{title}\n{desc}"
                is_external = target.startswith("http://") or target.startswith("https://")
                if is_external:
                    title = f"{title}\nExternal link"
                css_class = "type-popover external" if is_external else "type-popover"
                return (
                    '<a href="' + target + '" class="' + css_class + '" role="type-popover" '
                    'data-popover-title="' + _html.escape(title, quote=True) + '">'
                    '<span class="ast-token ast-token-link">' + type_name + "</span></a>"
                )
            return '<span class="ast-token">' + type_name + "</span>"

        while i < n:
            c = escaped[i]

            # Parameter/return type annotation marker ": " at top level.
            if c == ":" and i + 1 < n and escaped[i + 1] == " ":
                j = i + 2  # skip past ": "
                start = j
                inner_depth = 0
                while j < n:
                    cc = escaped[j]
                    if cc in "([{":
                        inner_depth += 1
                    elif cc in ")]}":
                        if inner_depth == 0:
                            break
                        inner_depth -= 1
                    elif cc in ",)= :" and inner_depth == 0:
                        break
                    j += 1
                type_name = escaped[start:j].strip().rstrip(":")
                if type_name:
                    result.append(": " + _emit_token(type_name))
                else:
                    result.append(": ")
                i = j
                continue

            # Return annotation marker "-> " at top level (HTML-escaped as "-&gt; ").
            if c == "-" and escaped[i : i + 5] == "-&gt;" and i + 5 < n and escaped[i + 5] == " ":
                j = i + 6  # skip past "-&gt; "
                start = j
                inner_depth = 0
                while j < n:
                    cc = escaped[j]
                    if cc in "([{":
                        inner_depth += 1
                    elif cc in ")]}":
                        if inner_depth == 0:
                            break
                        inner_depth -= 1
                    elif cc in ",)= :" and inner_depth == 0:
                        break
                    j += 1
                type_name = escaped[start:j].strip().rstrip(":")
                if type_name:
                    result.append("-&gt; " + _emit_token(type_name))
                else:
                    result.append("-&gt; ")
                i = j
                continue

            # Class inheritance bases: class Name(Base1, Base2, ...) — tokenize each base
            # so user-defined parent classes render as clickable popover links (#25).
            # Only match at the start of a line (position 0 or after \n) to avoid
            # false positives like default values containing "class_factory()".
            if (
                c == "c"
                and escaped[i : i + 5] == "class"
                and i + 5 < n
                and escaped[i + 5] == " "
                and (i == 0 or escaped[i - 1] == "\n")
            ):
                k = i + 6  # skip past "class "
                while k < n and escaped[k] not in "(":
                    k += 1
                if k < n and escaped[k] == "(":
                    result.append(escaped[i : k + 1])  # "class Name("
                    i = k + 1
                    depth = 0
                    bracket_depth = 0
                    start = i
                    while i < n:
                        cc = escaped[i]
                        if cc == "(":
                            depth += 1
                        elif cc == ")":
                            if depth == 0:
                                break
                            depth -= 1
                        elif cc == "[":
                            bracket_depth += 1
                        elif cc == "]":
                            if bracket_depth > 0:
                                bracket_depth -= 1
                        elif cc == "," and depth == 0 and bracket_depth == 0:
                            base_name = escaped[start:i].strip().rstrip(":")
                            if base_name:
                                result.append(_emit_token(base_name))
                            result.append(", ")
                            start = i + 1
                        i += 1
                    base_name = escaped[start:i].strip().rstrip(":")
                    if base_name:
                        result.append(_emit_token(base_name))
                    result.append(escaped[i])  # ")"
                    i += 1
                    continue

            # Regular character — pass through unchanged.
            result.append(c)
            i += 1

        return "".join(result)
