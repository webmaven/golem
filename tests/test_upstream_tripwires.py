"""Tests for upstream behaviors and tripwires.

Tripwires track upstream missing features/bugs in dependencies (asciidoctrine,
asciidoctype, asciidocstring, asciidoctest) and fail with XPASS once fixed upstream.
"""

from __future__ import annotations

import pytest
import asciidocstring
import asciidoctype
import asciidoctrine
from asciidoctrine.resolver import ASGResolver
from golem.highlighting import make_highlighter


def _top_level_blocks(source: str) -> list:
    """Parse *source* and return its top-level ASG blocks."""
    ast = asciidoctrine.parse_to_ast(source)
    return list(getattr(ast, "blocks", None) or [])


def _block_names(blocks: list) -> list[str]:
    """Return the lowercase node names of *blocks*."""
    return [getattr(block, "name", "").lower() for block in blocks]


def test_star_delimited_block_yields_sidebar_node():
    """Regression guard: the `****` delimiter yields a `sidebar` node."""
    assert "sidebar" in _block_names(_top_level_blocks("****\nSidebar prose.\n****\n"))


@pytest.mark.xfail(
    strict=True,
    reason="Upstream bug webmaven/asciidoctype#9: remove GolemRenderer.highlight_code callout workaround when fixed",
)
def test_tripwire_asciidoctype_highlight_code_preserves_callouts():
    """Tripwire: fails with XPASS once base AsciiDoctypeRenderer preserves callouts during syntax highlighting."""
    source = "[source,python]\n----\nprint('hello') <1>\n----\n<1> Prints greeting\n"
    ast = asciidoctrine.parse_to_ast(source)
    asg = ASGResolver().resolve(ast)
    listing_node = asg["blocks"][0]

    renderer = asciidoctype.AsciiDoctypeRenderer(highlighter=make_highlighter())
    html = renderer.render(listing_node)
    assert 'class="conum"' in html or 'data-value="1"' in html


@pytest.mark.xfail(
    strict=True,
    reason="Upstream feature webmaven/asciidoctype#10: remove GolemRenderer.get_listing_uid workaround when fixed",
)
def test_tripwire_asciidoctype_listing_uid():
    """Tripwire: fails with XPASS once base AsciiDoctypeRenderer supports get_listing_uid or emits listing IDs."""
    assert hasattr(asciidoctype.AsciiDoctypeRenderer, "get_listing_uid")


@pytest.mark.xfail(
    strict=True,
    reason="Upstream feature webmaven/asciidocstring#13: remove Golem's _parse_docstring style fallback when fixed",
)
def test_tripwire_asciidocstring_parse_style_auto():
    """Tripwire: fails with XPASS once asciidocstring.parse supports style='auto' fallback."""
    # Native AsciiDoc format
    adoc_doc = asciidocstring.parse(  # type: ignore[call-arg]
        "Summary.\n\n[parameters]\n`x` (int):: Value.\n",
        style="auto",
    )
    assert adoc_doc.parameters and adoc_doc.parameters[0].name == "x"

    # Google format
    google_doc = asciidocstring.parse(  # type: ignore[call-arg]
        "Summary.\n\nArgs:\n    y (str): Another value.\n",
        style="auto",
    )
    assert google_doc.parameters and google_doc.parameters[0].name == "y"
