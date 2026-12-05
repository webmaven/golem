"""Docstring interpretation mixins for the AsciiDoc API doc generator."""

from __future__ import annotations

import textwrap
from typing import Any, ClassVar, cast
from collections.abc import Sequence

import asciidocstring
import asciidoctrine
import griffe

from asciidoctrine.nodes import (
    Admonition,
    Collapsible,
    DescriptionList,
    DescriptionListItem,
    DescriptionListTerm,
    Listing,
    Node,
    Open,
    Paragraph,
    Ref,
    Sidebar,
    Span,
    Text,
    Title,
)

from .primitives import (
    _DEPRECATED_LABELS,
    _EXAMPLE_BLOCKS,
    _inline_text,
    _iter_nodes,
    _MAX_COLLAPSED_DOCSTRING_ROWS,
    _node_text,
    _semantic_role,
    _shift_headings,
    _SUPPORTED_STYLES,
    BridgeStyle,
    DocstringStyle,
)


import re as _re

# Docstrings that contain AsciiDoc block or inline constructs need the native
# Lark parser; plain prose docstrings are handled fine by the Griffe bridge.
_AuthoredAsciiDocIndicators = frozenset(
    {
        "[parameters]",
        "[returns]",
        "[raises]",
        "[receives]",
        "[warns]",
        "[deprecated]",
        "[examples]",
        "xref:",
        "link:",
        "image:",
        "video:",
        "include::",
        "if::",
        "ifdef::",
        "ifndef::",
        "ifeval::",
        "|=== ",  # table opening
        "----",  # listing block
        "....",  # literal block
        "****",  # sidebar block
        "____",  # quote block
        "=====",  # example block
    }
)


def _looks_like_authored_asciidoc(raw: str) -> bool:
    """Return True when the raw docstring contains AsciiDoc constructs that
    require the native Lark parser (e.g. ``[source,python]``, ``----``, ``|===``
    tables, admonitions, etc.).  Plain prose returns False so that the Griffe
    bridge can be used instead."""
    # Quick check for admonition/source blocks [name] on their own line
    if _re.search(r"^\s*\[(parameters|returns|raises|receives|warns|deprecated|examples)\s*\].*$", raw, _re.MULTILINE):
        return True
    # Check for block delimiters (lines that start with 4+ repeat chars, or |===)
    if _re.search(r"^\s*[\-\=\*\<\>]\s*\n|^\s*\|=== ", raw, _re.MULTILINE):
        return True
    # Check for AsciiDoc inline macro prefixes on their own line
    if _re.search(r"^\s*(include|if|ifdef|ifndef|ifeval)::", raw, _re.MULTILINE):
        return True
    return False


class DocstringsMixin:
    """Interpret docstrings and emit typed ASG blocks for documented members."""

    options: Any

    def _docstring_nodes(
        self,
        docstring: griffe.Docstring | None,
        heading_offset: int,
        parsed: asciidocstring.AsciiDocStringDocument | None = None,
        link_map: dict[str, dict[str, str]] | None = None,
    ) -> list[Node]:
        """Convert a Griffe docstring into typed ASG nodes via asciidocstring.

        asciidocstring parses the docstring once and produces both the AsciiDoc ASG
        and the semantic models. Blocks the semantic models recognise (parameters,
        returns, raises, examples, ...) are emitted as typed ASG nodes; every other
        block passes through untouched so authored sub-headings, tables and inline
        markup survive intact.

        `parsed` lets callers that need the semantic models anyway (modifier pills)
        hand in the single parse instead of paying for a second one. `link_map`
        maps short type/exception names to link targets so return/raise type tokens
        can be rendered as clickable popover triggers (#18).
        """
        raw = self._raw_docstring(docstring)
        if not raw:
            return []

        doc = parsed if parsed is not None else self._parse_docstring(raw)
        if doc is None:
            return []

        ast = getattr(doc, "ast", None)
        blocks = list(getattr(ast, "blocks", None) or [])
        if not blocks:
            return []

        nodes: list[Node] = []
        for block in blocks:
            nodes.extend(self._docstring_block_nodes(block, doc, heading_offset, link_map=link_map))
        nodes.extend(self._docstring_attribute_nodes(doc, heading_offset))
        return self._collapse_long_docstring_blocks(nodes, raw)

    @staticmethod
    def _docstring_content_rows(raw: str) -> int:
        """Count the non-empty content rows of a cleaned docstring."""
        if not raw:
            return 0
        cleaned = textwrap.dedent(str(raw)).strip()
        return len([line for line in cleaned.splitlines() if line.strip()])

    @classmethod
    def _collapse_long_docstring_blocks(cls, blocks: Sequence[Node], raw: str) -> list[Node]:
        """Collapse docstrings longer than the row threshold into a details element.

        Docstrings whose cleaned content spans more than ``_MAX_COLLAPSED_DOCSTRING_ROWS``
        rows are wrapped in a ``Collapsible`` node (rendered as a ``<details>`` element with
        a summary) so long-form documentation collapses behind progressive disclosure. Docstrings
        authored with heading structure are returned untouched.

        [parameters]
        `blocks` (list[Node]):: Typed ASG blocks emitted for the docstring.

        `raw` (str):: Cleaned raw docstring text.

        [returns]
        `list[Node]`:: Blocks, optionally wrapped in a collapsible details element.
        """
        if not blocks:
            return list(blocks)
        if cls._docstring_content_rows(raw) <= _MAX_COLLAPSED_DOCSTRING_ROWS:
            return list(blocks)
        if any(getattr(block, "name", "") == "section" for block in blocks):
            # Authored heading structure takes precedence over auto-collapse.
            return list(blocks)
        if any(not isinstance(block, Paragraph) for block in blocks):
            # Structured content (parameters, returns cards, example sidebars, admonitions)
            # keeps its top-level placement so progressive disclosure layouts stay intact.
            return list(blocks)
        title_text = next((line.strip() for line in str(raw).splitlines() if line.strip()), "Description")
        if len(title_text) > 80:
            title_text = title_text[:77].rstrip() + "..."
        collapsible = Collapsible(title=Title(inlines=[Text(title_text)]), blocks=list(blocks))
        collapsible.name = "collapsible"
        return [collapsible]

    def _docstring_rot_warnings(
        self,
        func: Any,
        parsed: asciidocstring.AsciiDocStringDocument | None,
    ) -> list[str]:
        """Detect documentation rot between a docstring and the extracted signature.

        Compares parameter names declared in the docstring's semantic model against the
        parameter names present in the Griffe-extracted signature. A declaration the code
        no longer carries is documentation rot: the docstring documents an API that the
        implementation has since changed or removed.

        [parameters]
        `func` (Any):: Griffe function/attribute object being rendered.

        `parsed` (asciidocstring.AsciiDocStringDocument | None):: Pre-parsed docstring semantic model.

        [returns]
        `list[str]`:: Human-readable drift messages; empty when no rot is detected.
        """
        warnings: list[str] = []
        doc = parsed
        if doc is None:
            return warnings

        actual_names: list[str] = []
        for param in getattr(func, "parameters", None) or []:
            name = getattr(param, "name", None)
            if name:
                actual_names.append(str(name))

        declared_names: list[str] = []
        for entry in list(getattr(doc, "parameters", None) or []):
            name = str(getattr(entry, "name", "") or "").strip()
            # ``**kwargs`` catch-alls are authored as ``**name`` in docstrings but surface as
            # plain ``name`` (VAR_KEYWORD) parameters in the Griffe signature, so strip the
            # marker before comparing and avoid false-positive documentation-rot warnings.
            normalized = name[2:] if name.startswith("**") else name
            if normalized and normalized not in declared_names:
                declared_names.append(normalized)

        for name in declared_names:
            if name not in actual_names:
                warnings.append(f"Docstring declares parameter '{name}' but the signature has no such parameter.")
        return warnings

    @staticmethod
    def _raw_docstring(docstring: griffe.Docstring | None) -> str:
        """Return the cleaned raw text of a docstring, or an empty string."""
        if docstring is None:
            return ""
        value = getattr(docstring, "value", None)
        if value is None:
            return ""
        return textwrap.dedent(str(value)).strip()

    def _parse_docstring(self, raw: str) -> asciidocstring.AsciiDocStringDocument | None:
        """Parse raw docstring text into an AsciiDocStringDocument, or None on failure.

        `asciidoc` parses the docstring as native AsciiDoc; `auto` tries the Griffe
        bridge first and falls back to native parsing when no semantic sections appear.
        The remaining
        styles are delegated to asciidocstring's Griffe bridge, which converts the
        Google/NumPy/Sphinx sections back into the same AsciiDoc semantic models so
        every downstream builder sees one uniform representation.
        """
        style = self._docstring_style()
        cache = getattr(self, "_docstring_parse_cache", None)
        if cache is None:
            cache = {}
            self._docstring_parse_cache = cache
        if raw in cache:
            return cache[raw]
        try:
            if style in ("google", "numpy", "sphinx"):
                doc = asciidocstring.from_griffe(raw, style=cast(BridgeStyle, style))
                cache[raw] = doc
                return doc
            if style == "auto":
                # Try the Griffe bridge before native AsciiDoc parsing. Style-shaped
                # docstrings (Google/NumPy/Sphinx) use dash underlines that the native
                # AsciiDoc parser treats as unclosed listing blocks, so prefer the
                # bridge when it recognises semantic sections and only fall back to
                # native parsing for authored AsciiDoc content.
                bridge_doc = None
                try:
                    bridge_doc = asciidocstring.from_griffe(raw, style="auto")
                    if self._has_semantic_sections(bridge_doc):
                        cache[raw] = bridge_doc
                        return bridge_doc
                except Exception:
                    bridge_doc = None
                # Plain prose docstrings (no authored AsciiDoc constructs) are
                # fully handled by the Griffe bridge.  The native Lark parser is
                # extremely slow on docstrings of any size (O(n^3) Earley), so
                # skip it unless the raw text contains AsciiDoc block syntax that
                # the bridge does not model.
                if bridge_doc is not None and not _looks_like_authored_asciidoc(raw):
                    cache[raw] = bridge_doc
                    return bridge_doc
            doc = asciidocstring.parse(raw, safe_mode=True)
            if style == "auto" and not self._has_semantic_sections(doc):
                # Native AsciiDoc parsing found nothing structured; the docstring is
                # probably Google/NumPy/Sphinx, so let the bridge retry it.
                try:
                    alternate = asciidocstring.from_griffe(raw, style="auto")
                    if self._has_semantic_sections(alternate):
                        cache[raw] = alternate
                        return alternate
                except Exception:
                    pass
            cache[raw] = doc
            return doc
        except Exception:
            return None

    def _docstring_style(self) -> DocstringStyle:
        """Normalise the configured docstring style to one of the supported tokens."""
        raw = getattr(self.options.docstring_style, "value", self.options.docstring_style)
        style = str(raw).strip().lower() if raw is not None else "auto"
        if style not in _SUPPORTED_STYLES:
            return "auto"
        return cast(DocstringStyle, style)

    @staticmethod
    def _has_semantic_sections(doc: asciidocstring.AsciiDocStringDocument) -> bool:
        """Report whether the parsed docstring yielded any semantic sections."""
        return bool(
            doc.parameters
            or doc.attributes
            or doc.returns
            or doc.yields
            or doc.receives
            or doc.raises
            or doc.warns
            or doc.examples
            or doc.deprecated
        )

    @classmethod
    def _docstring_block_nodes(
        cls,
        block: Node,
        doc: asciidocstring.AsciiDocStringDocument,
        heading_offset: int,
        link_map: dict[str, dict[str, str]] | None = None,
    ) -> list[Node]:
        """Emit ASG nodes for one top-level docstring block.

        Returns the typed nodes for blocks the semantic models claim, or the block
        itself (shifted onto the host document's heading scale) when unrecognised.
        `link_map` maps short type/exception names to link targets so return/raise
        type tokens can be rendered as clickable popover triggers (#18).
        """
        kind = _semantic_role(block)
        if not kind and getattr(block, "name", "").lower() in _EXAMPLE_BLOCKS:
            # A bare source listing (or a `====` example block) is an example even
            # without an explicit role: asciidocstring classifies it the same way.
            kind = "examples"
        handler = cls._SEMANTIC_BLOCK_HANDLERS.get(kind)
        if handler is None:
            return cls._passthrough_block_nodes(block, heading_offset)
        nodes: list[Node] = getattr(cls, handler)(block, doc, heading_offset, link_map=link_map)
        return nodes

    @classmethod
    def _passthrough_block_nodes(cls, block: Node, heading_offset: int) -> list[Node]:
        """Emit an unrecognised block verbatim.

        `ensure_absolute_levels` pins any heading it contains onto the host
        document's scale once the docstring has been spliced in, so nothing needs
        to be rewritten here.
        """
        return [block]

    @classmethod
    def _example_blocks_from_section(
        cls, block: Node, doc: Any, heading_offset: int, link_map: dict[str, dict[str, str]] | None = None
    ) -> list[Node]:
        """Emit the listings carried by an examples-role block as sidebar Sidebars."""
        listings = [n for n in _iter_nodes(block) if getattr(n, "name", "").lower() == "listing"]
        sidebars: list[Node] = []
        for listing in listings:
            attributes = getattr(listing, "attributes", None) or {}
            language = str(attributes.get("language") or "python")
            content = "\n".join(_inline_text(i) for i in getattr(listing, "inlines", None) or [])
            if not content:
                content = str(getattr(listing, "value", "") or "")
            example = asciidocstring.DocstringExample(
                content=content,
                language=language,
                is_interactive=content.lstrip().startswith(">>> "),
                attributes=dict(attributes or {}),
            )
            sidebars.extend(cls._build_example_sidebars([example], heading_offset))
        return sidebars

    @classmethod
    def _list_blocks_from_section(
        cls, block: Node, doc: Any, heading_offset: int, link_map: dict[str, dict[str, str]] | None = None
    ) -> list[Node]:
        """Emit every list carried by a typed-role block as a DescriptionList.

        Used for parameter/attribute blocks that asciidocstring has already parsed
        into `DocstringParam`/`DocstringAttribute` models.

        Parameters are emitted with tiered disclosure (#17): required parameters
        (no default) in a first description list, optional parameters (with
        default) in a second description list wrapped in a Collapsible node.
        Attributes keep the existing single-list behavior.
        """
        kind = _semantic_role(block)
        model_name = "attributes" if kind == "attributes" else "parameters"
        entries = list(getattr(doc, model_name, None) or [])
        if not entries:
            return []

        # Parameters: tiered disclosure — required first, then optional (#17)
        if kind == "parameters":
            required = [e for e in entries if getattr(e, "default", None) is None]
            optional = [e for e in entries if getattr(e, "default", None) is not None]
            dlists = cls._description_lists(block)
            if not dlists:
                return []
            dlist = dlists[0]
            items = list(getattr(dlist, "items", None) or [])
            # Split items positionally to match the entry split
            req_items = items[: len(required)]
            opt_items = items[len(required) :]
            param_nodes: list[Node] = []
            if required:
                param_nodes = cls._build_parameter_table(req_items, required, heading_offset, tier=1, link_map=link_map)
            else:
                param_nodes = []
            if optional:
                opt_nodes = cls._build_parameter_table(opt_items, optional, heading_offset, tier=2, link_map=link_map)
                if opt_nodes:
                    opt_dl = opt_nodes[0]
                    # Wrap optional parameters in Collapsible for progressive disclosure
                    collapsible = Collapsible(
                        title=Title(inlines=[Text("Optional parameters")]),
                        blocks=[opt_dl],
                    )
                    param_nodes.append(collapsible)
            return param_nodes

        # Attributes: single description list (existing behavior)
        attr_nodes: list[Node] = []
        for dlist in cls._description_lists(block):
            attr_nodes.extend(cls._description_list(dlist, entries, heading_offset))
        return attr_nodes

    @classmethod
    def _build_parameter_table(
        cls,
        items: Sequence[Node],
        entries: Sequence[Any],
        heading_offset: int,
        tier: int,
        link_map: dict[str, dict[str, str]] | None = None,
    ) -> list[Node]:
        """Build a parameter table (tier 1 = required, tier 2 = optional)."""
        from asciidoctrine.nodes import Table, TableRow, TableCell

        rows: list[TableRow] = []

        # Header row
        header_cells = [
            TableCell(blocks=[Paragraph(inlines=[Text("Parameter")])]),
            TableCell(blocks=[Paragraph(inlines=[Text("Type")])]),
            TableCell(blocks=[Paragraph(inlines=[Text("Description")])]),
        ]
        rows.append(TableRow(cells=header_cells))

        for item, entry in zip(items, entries):
            name = str(getattr(entry, "name", "") or "")
            type_name = getattr(entry, "type_name", "")

            # Parameter name with required/optional tag
            param_name_parts: list = [Text(name)]
            if getattr(entry, "default", None) is None:
                tag = Span(variant="param-required-tag", inlines=[Text("*required")])
                tag.attributes = {"role": "param-required-tag"}
                param_name_parts.append(tag)
            else:
                default_val = getattr(entry, "default", None)
                if default_val is not None:
                    param_name_parts.append(Text(f"default: {default_val}"))

            name_cell = TableCell(blocks=[Paragraph(inlines=param_name_parts)])

            # Type cell — type popover link when resolvable, plain text otherwise (#25)
            if type_name and link_map and type_name in link_map:
                type_cell = TableCell(blocks=cls._type_listings(type_name, link_map=link_map))
            elif type_name:
                type_cell = TableCell(blocks=[Paragraph(inlines=[Text(type_name)])])
            else:
                type_cell = TableCell(blocks=[])

            # Description cell
            description = cls._description_blocks(item, entry, heading_offset)
            desc_cell = TableCell(blocks=description)

            rows.append(TableRow(cells=[name_cell, type_cell, desc_cell]))

        table = Table(rows=rows)
        # Mark the synthesized parameter/attribute table as having a header row so the
        # renderer emits <thead><th> for it. Without this the first row is treated as a
        # plain body row, so the emphasized-header default border treatment (Task B / Option D)
        # never renders for apidoc parameter tables.
        table.attributes = {"options": "header"}
        return [table]

    @classmethod
    def _build_description_item(
        cls,
        item: Node,
        entry: Any | None,
        heading_offset: int,
    ) -> DescriptionListItem:
        """Build a single DescriptionListItem from an item and its matching entry.

        If *entry* is None, preserves the item verbatim via `_plain_description_item`.
        Otherwise builds a term with name + type label and description blocks.
        """
        if entry is None:
            return cls._plain_description_item(item, heading_offset)

        name = str(getattr(entry, "name", "") or "")
        type_name = getattr(entry, "type_name", None)
        label = f"{name} ({type_name})" if type_name and name else name or _node_text(item)
        term = DescriptionListTerm(inlines=[Text(label)])
        blocks = cls._description_blocks(item, entry, heading_offset)
        return DescriptionListItem(terms=[term], blocks=blocks)

    @classmethod
    def _description_list_from_items(
        cls,
        dlist: Node,
        items: Sequence[Node],
        entries: Sequence[Any],
        heading_offset: int,
    ) -> list[Node]:
        """Build a DescriptionList from specific items and entry pairs.

        Same pairing logic as `_description_list`, but operates on explicit
        item/entry subsets rather than the full dlist. Used for tiered
        parameter disclosure (#17).
        """
        dlist_items: list[DescriptionListItem] = [
            cls._build_description_item(item, entry, heading_offset) for item, entry in zip(items, entries)
        ]
        if not dlist_items:
            return []
        return [DescriptionList(items=dlist_items)]

    @classmethod
    def _value_blocks_from_section(
        cls,
        block: Node,
        doc: Any,
        heading_offset: int,
        link_map: dict[str, dict[str, str]] | None = None,
    ) -> list[Node]:
        """Emit a returns/yields/receives/raises/warns-role block from its own items.

        The block's description-list items already carry the parsed description, so
        they are reused verbatim; the semantic model only contributes the cleaned-up
        type name. This matters: re-parsing the model's flattened description text
        would cost a full `asciidoctrine.parse_to_ast()` (Earley) pass per entry.

        `link_map` maps short type/exception names to link targets so return/raise
        type tokens can be rendered as clickable popover triggers (#18).
        """
        kind = _semantic_role(block)
        entries = list(getattr(doc, kind, None) or [])
        nodes: list[Node] = []
        index = 0
        for dlist in cls._description_lists(block):
            for item in getattr(dlist, "items", None) or []:
                entry = entries[index] if index < len(entries) else None
                index += 1
                description = list(getattr(item, "blocks", None) or [])
                if not description and entry is not None:
                    description = cls._build_paragraph_nodes(
                        str(getattr(entry, "description", "") or "").strip(), heading_offset
                    )
                nodes.extend(cls._make_value_node(kind, entry, item, description, link_map=link_map))
        return nodes

    @staticmethod
    def _description_lists(block: Node) -> list[Node]:
        """Return every description list inside *block*, including *block* itself."""
        return [n for n in _iter_nodes(block) if getattr(n, "name", "").lower() == "descriptionlist"]

    @classmethod
    def _type_listings(cls, type_name: str, link_map: dict[str, dict[str, str]] | None = None) -> list[Node]:
        """Return a source Listing for a type annotation, if there is one.

        When `link_map` is provided and the type name resolves in it, the type name
        is wrapped in a ``Ref`` node (rendered as an ``<a>``) pointing to the type's
        documentation page, carrying the ``type-popover`` role so the CSS tooltip
        can show the type definition inline (#18). Otherwise a plain Listing is
        returned, byte-identical to the previous behaviour.
        """
        if not type_name:
            return []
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
            ref = Ref(
                variant="link",
                target=target,
                inlines=[Text(type_name)],
            )
            ref.attributes = {
                "role": "type-popover external" if is_external else "type-popover",
                "popover_title": title,
            }
            return [Paragraph(inlines=[ref])]
        return [Listing(inlines=[Text(type_name)], attributes={"style": "source", "language": "python"})]

    @classmethod
    def _type_info_inlines(cls, type_name: str, link_map: dict[str, dict[str, str]] | None = None) -> list[Node]:
        """Return inline nodes for a return type name with kind label and popover.

        Returns a list of inline nodes: a ``Ref`` link to the type's page (with
        ``type-popover`` role), optionally followed by an em-dash kind label.
        When the type name doesn't resolve in *link_map*, returns plain text.
        """
        if not type_name:
            return [Text("")]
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
            ref = Ref(variant="link", target=target, inlines=[Text(type_name)])
            ref.attributes = {
                "role": "type-popover external" if is_external else "type-popover",
                "popover_title": title,
            }
            inlines: list[Node] = [ref]
            if kind:
                inlines.append(Text(f" — {kind}"))
            return inlines
        return [Text(type_name)]

    @classmethod
    def _make_value_node(
        cls,
        kind: str,
        entry: Any,
        item: Node,
        description: list[Node],
        link_map: dict[str, dict[str, str]] | None = None,
    ) -> list[Node]:
        """Build a labelled value node (card or admonition) for a value section.

        Creates either a returns-card (Open) for raises/returns/yields/receives,
        or a caution admonition for warns.
        """
        # Resolve the name used for label and card title
        name = (
            str(getattr(entry, "type_name", None) or getattr(entry, "name", "") or "").strip()
            if entry is not None
            else _node_text(getattr(item, "terms", [None])[0] if getattr(item, "terms", None) else None).strip()
        )

        # Build label inlines using _type_info_inlines logic
        label_inlines = cls._type_info_inlines(name, link_map=link_map)
        # Ensure we always have meaningful content
        if not label_inlines or (
            len(label_inlines) == 1 and isinstance(label_inlines[0], Text) and not label_inlines[0].value
        ):
            label_inlines = [Text(f"`{name}`" if name else "Exception")]

        blocks: list[Node] = [Paragraph(inlines=label_inlines)]
        blocks.extend(description)

        if kind == "warns":
            admon = Admonition(variant="caution", blocks=blocks)
            admon.name = "admonition"
            return [admon]
        card = Open(blocks=blocks)
        card.name = "returns-card"
        card.attributes = {"label": kind.upper()}
        return [card]

    @classmethod
    def _deprecated_block_nodes(
        cls, block: Node, doc: Any, heading_offset: int, link_map: dict[str, dict[str, str]] | None = None
    ) -> list[Node]:
        """Emit a deprecated-role block as a deprecation admonition.

        The block's own children are reused so inline markup survives; the model
        only supplies the version.
        """
        deprecation = getattr(doc, "deprecated", None)
        version = str(getattr(deprecation, "version", "") or "").strip() if deprecation else ""
        label = f"Deprecated since {version}" if version else "Deprecated"
        blocks: list[Node] = [Paragraph(inlines=[Text(label)])]
        for child in getattr(block, "blocks", None) or []:
            if getattr(child, "name", "").lower() in _DEPRECATED_LABELS:
                continue
            blocks.append(child)
        return [Admonition(variant="note", blocks=blocks)]

    @classmethod
    def _docstring_attribute_nodes(cls, doc: asciidocstring.AsciiDocStringDocument, heading_offset: int) -> list[Node]:
        """Emit attribute-driven notices (`:versionadded:` and friends).

        These are carried by AttributeEntry nodes, which render to nothing, so the
        typed admonitions are appended once the AST blocks have been walked.
        """
        nodes: list[Node] = []
        if doc.version_added:
            nodes.extend(cls._build_version_added_nodes(doc.version_added, heading_offset))
        for change in doc.version_changed:
            nodes.extend(cls._build_version_added_nodes(change, heading_offset))
        if doc.is_experimental:
            nodes.extend(cls._build_experimental_nodes(None, heading_offset))
        return nodes

    @classmethod
    def _build_example_sidebars(cls, examples: Sequence[Any], heading_offset: int) -> list[Node]:
        """Build sidebar-track Sidebar nodes, one per parsed example."""
        sidebars: list[Node] = []
        for example in examples:
            blocks = cls._build_source_nodes(getattr(example, "content", ""), example)
            if not blocks:
                continue
            sidebar = Sidebar(blocks=blocks)
            sidebar.attributes["role"] = "sidebar-track"
            sidebars.append(sidebar)
        return sidebars

    @classmethod
    def _description_list(cls, dlist: Node, entries: Sequence[Any], heading_offset: int) -> list[Node]:
        """Pair a description list's own items with the matching semantic entries.

        The entries are matched positionally, which is exact because asciidocstring
        appends them in document order as it walks the same block.
        """
        items: list[DescriptionListItem] = []
        for index, item in enumerate(getattr(dlist, "items", None) or []):
            entry = entries[index] if index < len(entries) else None
            if entry is None:
                items.append(cls._plain_description_item(item, heading_offset))
                continue
            name = str(getattr(entry, "name", "") or "")
            type_name = getattr(entry, "type_name", None)
            label = f"{name} ({type_name})" if type_name and name else name or _node_text(item)
            term = DescriptionListTerm(inlines=[Text(label)])
            blocks = cls._description_blocks(item, entry, heading_offset)
            items.append(DescriptionListItem(terms=[term], blocks=blocks))
        if not items:
            return []
        return [DescriptionList(items=items)]

    @classmethod
    def _description_blocks(cls, item: Node, entry: Any, heading_offset: int) -> list[Node]:
        """Return the description blocks for one entry.

        Prefers the item's own parsed blocks, which keep inline markup; falls back
        to re-parsing the model's flattened text when the item carries none.
        """
        blocks = list(getattr(item, "blocks", None) or [])
        if blocks:
            return blocks
        description = str(getattr(entry, "description", "") or "").strip()
        if description:
            return cls._build_paragraph_nodes(description, heading_offset)
        default = getattr(entry, "default", None)
        if default is not None:
            return [Paragraph(inlines=[Text(f"Default: `{default}`")])]
        return []

    @classmethod
    def _plain_description_item(cls, item: Node, heading_offset: int) -> DescriptionListItem:
        """Keep a description item that no semantic entry claims, verbatim."""
        return DescriptionListItem(
            terms=list(getattr(item, "terms", None) or []),
            blocks=list(getattr(item, "blocks", None) or []),
        )

    @staticmethod
    def _build_source_nodes(code: str, example: Any) -> list[Node]:
        """Build a source Listing for an example, flagging interactive (>>>) prompts."""
        if not code:
            return []
        language = str(getattr(example, "language", None) or "python")
        attributes: dict[str, Any] = {"style": "source", "language": language}
        for key, value in (getattr(example, "attributes", None) or {}).items():
            attributes[str(key)] = value
        listing = Listing(inlines=[Text(code)], attributes=attributes)
        if getattr(example, "is_interactive", False) and not attributes.get("role"):
            listing.attributes["role"] = "interactive"
        return [listing]

    @staticmethod
    def _build_paragraph_nodes(text: str, heading_offset: int) -> list[Node]:
        """Build paragraph nodes from text, parsing any AsciiDoc markup it contains."""
        if not text:
            return []
        if heading_offset > 0 and "==" in text:
            text = _shift_headings(text, heading_offset)
        try:
            ast = asciidoctrine.parse_to_ast(text)
            return list(ast.blocks)
        except Exception:
            return [Paragraph(inlines=[Text(text)])]

    @classmethod
    def _build_deprecated_nodes(cls, deprecation: Any, heading_offset: int) -> list[Node]:
        """Build a deprecated admonition with version and description."""
        blocks: list[Node] = []
        version = str(getattr(deprecation, "version", "") or "").strip()
        description = str(getattr(deprecation, "description", "") or "").strip()
        label = "Deprecated"
        if version:
            label += f" since {version}"
        blocks.append(Paragraph(inlines=[Text(label)]))
        if description:
            blocks.extend(cls._build_paragraph_nodes(description, heading_offset))
        return [Admonition(variant="note", blocks=blocks)]

    @classmethod
    def _build_version_added_nodes(cls, version: Any, heading_offset: int) -> list[Node]:
        """Build an 'Added in version X' admonition."""
        number = str(getattr(version, "version", "") or "").strip()
        description = str(getattr(version, "description", "") or "").strip()
        label = f"Added in version {number}" if number else "Added"
        blocks: list[Node] = [Paragraph(inlines=[Text(label)])]
        if description:
            blocks.extend(cls._build_paragraph_nodes(description, heading_offset))
        return [Admonition(variant="note", blocks=blocks)]

    @classmethod
    def _build_experimental_nodes(cls, _value: Any, heading_offset: int) -> list[Node]:
        """Build an 'experimental' admonition."""
        return [
            Admonition(
                variant="note",
                blocks=[Paragraph(inlines=[Text("This feature is experimental.")])],
            )
        ]

    _SEMANTIC_BLOCK_HANDLERS: ClassVar[dict[str, str]] = {
        "examples": "_example_blocks_from_section",
        "parameters": "_list_blocks_from_section",
        "attributes": "_list_blocks_from_section",
        "returns": "_value_blocks_from_section",
        "yields": "_value_blocks_from_section",
        "receives": "_value_blocks_from_section",
        "raises": "_value_blocks_from_section",
        "warns": "_value_blocks_from_section",
        "deprecated": "_deprecated_block_nodes",
    }
