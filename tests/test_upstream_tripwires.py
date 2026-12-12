"""Tests for upstream behaviors.

Previous tripwires in this file have been resolved upstream and removed.
"""

from __future__ import annotations

import asciidoctrine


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
