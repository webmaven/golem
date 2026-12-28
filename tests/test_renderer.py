from pathlib import Path
import asciidoctrine
from asciidoctrine import SemanticResolver
from asciidoctrine.nodes import Admonition, Document, Listing, Paragraph, Section, Text, Title
from golem.renderer import GolemRenderer, render_body, generate_toc_html


def test_html_generation():
    adoc_source = """
= Main Document Header

This is a premier paragraph with *bold* text.

[source,python]
----
import sys
print(sys.version)
----
"""
    asg = asciidoctrine.parse(adoc_source)
    html = render_body(asg)
    assert "This is a premier paragraph with <strong>bold</strong> text" in html
    assert '<pre class="highlight python"><code class="language-python">' in html
    assert '<span class="kn">import</span>' in html
    assert '<span class="nn">sys</span>' in html


def test_html_listing_escaping():
    adoc_source = """
[source,python]
----
html = compiler.compile_page("Developer Guide", "<p>Content goes here</p>", "")
----
"""
    asg = asciidoctrine.parse(adoc_source)
    html_output = render_body(asg)
    # The literal '<p>' should be safely escaped in HTML rendering to '&lt;p&gt;'
    assert "&lt;p&gt;Content goes here&lt;/p&gt;" in html_output
    assert "<p>Content goes here</p>" not in html_output


def test_no_text_corruption():
    adoc_source = """
This is a standard text with 2 * 3 = 6 and a variable_name inside.
"""
    asg = asciidoctrine.parse(adoc_source)
    html = render_body(asg)
    assert "2 * 3 = 6" in html
    assert "variable_name" in html
    assert "<strong>" not in html
    assert "<em>" not in html


def test_render_paragraphs_and_headings():
    adoc_source = """
== First Heading

This is a paragraph with *bold*, _italic_, and normal text.

=== Sub Heading

Another paragraph in the subsection.
"""
    asg = asciidoctrine.parse(adoc_source)
    html = render_body(asg)
    assert "<h2>First Heading</h2>" in html
    assert "<h3>Sub Heading</h3>" in html
    assert "<p>This is a paragraph with <strong>bold</strong>, <em>italic</em>, and normal text.</p>" in html
    assert "<p>Another paragraph in the subsection.</p>" in html


def test_render_section_with_sidebar_track_uses_default_doc_grid():
    """Basic prose sidebars render into the split-screen doc-grid via the default theme.

    The split-screen layout (``doc-grid`` / ``prose-column`` / ``aside.sidebar-track`` /
    ``sidebar-content``) is default-theme behaviour and must not depend on the apidoc plugin
    being enabled or having registered its own section template.
    """
    from golem.renderer import DEFAULT_TEMPLATES_DIR

    adoc_source = """
= Sidebar Test

== Overview

Intro prose here.

[role="sidebar-track"]
****
[source,python]
----
x = 1
----
****
"""
    asg = asciidoctrine.parse(adoc_source)
    renderer = GolemRenderer(search_paths=[DEFAULT_TEMPLATES_DIR])
    html = renderer.render(asg)

    assert '<div class="doc-grid">' in html
    assert '<div class="prose-column">' in html
    assert '<aside class="sidebar-track">' in html
    assert '<div class="sidebar-content">' in html
    assert "<p>Intro prose here.</p>" in html


def test_render_admonitions():
    adoc_source = """
[NOTE]
====
This is a note admonition with *bold* emphasis.
====

[WARNING]
====
Danger ahead!
====
"""
    asg = asciidoctrine.parse(adoc_source)
    html = render_body(asg)
    assert "admonitionblock note" in html
    assert "This is a note admonition with <strong>bold</strong> emphasis." in html
    assert "admonitionblock warning" in html
    assert "Danger ahead!" in html


def test_render_listings_with_callouts_and_inlines():
    adoc_source = """
[source,python]
----
def greet(name): # <1>
    print(f"Hello, {name}!") # <2>
----
<1> Define function
<2> Print formatted greeting
"""
    asg = asciidoctrine.parse(adoc_source)
    html = render_body(asg)
    assert '<pre class="highlight python"><code class="language-python">' in html
    assert 'data-value="1"' in html
    assert 'data-value="2"' in html
    assert '<ol class="colist">' in html
    assert "Define function" in html
    assert "Print formatted greeting" in html


def test_render_lists_and_checkboxes():
    adoc_source = """
* [x] Task one
* [ ] Task two
* Standard item

. First item
. Second item
"""
    asg = asciidoctrine.parse(adoc_source)
    html = render_body(asg)
    assert '<ul class="checklist">' in html or "<ul" in html
    assert "Task one" in html
    assert "Task two" in html
    assert "<ol" in html
    assert "First item" in html


def test_render_description_lists():
    adoc_source = """
Term 1:: Definition for term 1
Term 2::
Definition for term 2 with *bold*.
"""
    asg = asciidoctrine.parse(adoc_source)
    html = render_body(asg)
    assert '<dl class="dlist">' in html
    assert "<dt>Term 1</dt>" in html
    assert "Definition for term 1" in html
    assert "<dt>Term 2</dt>" in html
    assert "<strong>bold</strong>" in html


def test_render_tables():
    adoc_source = """
|===
| Header 1 | Header 2

| Row 1 Col 1 | Row 1 Col 2
| Row 2 Col 1 | Row 2 Col 2
|===
"""
    asg = asciidoctrine.parse(adoc_source)
    html = render_body(asg)
    assert '<table class="tableblock"' in html
    assert "<td" in html
    assert "Row 1 Col 1" in html
    assert "Row 2 Col 2" in html


def test_render_tables_scroll_container():
    """B5: wide tables must clip/scroll inside a wrapper instead of overflowing the column.

    The wrapper keeps the table's own box model intact (`display: table`), so
    column widths and border-collapse behave — only the wrapper scrolls.
    """
    adoc_source = """
|===
| Header 1 | Header 2

| Row 1 Col 1 | Row 1 Col 2
| Row 2 Col 1 | Row 2 Col 2
|===
"""
    asg = asciidoctrine.parse(adoc_source)
    html = render_body(asg)
    assert '<div class="table-scroll"><table class="tableblock"' in html, "table must be wrapped in .table-scroll (B5)"
    assert "</table></div>" in html, ".table-scroll must close after the table (B5)"
    # The table itself must remain a table box — no display:block hack.
    assert "display: block" not in html, "table must not be forced into a block box (B5)"


def test_render_stem_math():
    adoc_source = """
This is an equation: stem:[E = mc^2]
"""
    asg = asciidoctrine.parse(adoc_source)
    html = render_body(asg)
    assert '<span class="stem">' in html
    assert '<math xmlns="http://www.w3.org/1998/Math/MathML">' in html
    assert "<mrow><mi>E</mi><mo>=</mo><msup><mi>mc</mi><mn>2</mn></msup></mrow>" in html


def test_render_footnotes():
    adoc_source = """
A statement with a footnote. footnote:[This is footnote content.]
"""
    asg = asciidoctrine.parse(adoc_source)
    html = render_body(asg)
    assert '<sup class="footnote"' in html
    assert '<div id="footnotes">' in html
    assert "This is footnote content." in html


def test_render_body_search_paths_override(tmp_path):
    # Create custom paragraph.html template in search_paths
    custom_tpl = tmp_path / "paragraph.html"
    custom_tpl.write_text(
        '<p class="golem-custom"><tal:block tal:repeat="inline node.inlines" tal:replace="structure renderer.render(inline, ctx)" /></p>',
        encoding="utf-8",
    )

    adoc_source = "Custom template override test."
    asg = asciidoctrine.parse(adoc_source)
    html = render_body(asg, search_paths=[tmp_path])
    assert '<p class="golem-custom">Custom template override test.</p>' in html


def test_render_body_with_ast_node():
    from asciidoctrine.nodes import Paragraph, Text

    node = Paragraph(inlines=[Text("Direct AST node rendering")])
    html = render_body(node)
    assert "<p>Direct AST node rendering</p>" in html


def test_generate_toc_html_from_ast_and_asg():
    from asciidoctrine.nodes import Document, Section, Text

    # From AST Node
    sec1 = Section(level=1, title=[Text("Introduction")])
    sec2 = Section(level=2, title=[Text("Details")])
    doc = Document(blocks=[sec1, sec2])

    toc_html = generate_toc_html(doc)
    assert '<nav class="toc">' in toc_html
    assert '<ul class="toc-list">' in toc_html
    assert '<a href="#_introduction">Introduction</a>' in toc_html
    assert '<ul class="toc-level-2">' in toc_html
    assert '<a href="#_details">Details</a>' in toc_html
    assert "</nav>" in toc_html

    # Empty document returns empty string
    empty_doc = Document(blocks=[])
    assert generate_toc_html(empty_doc) == ""

    # From resolved ASG dict
    adoc = """
= Document Title

== First Section
Some content.

=== Nested Section
More content.

== Second Section
End content.
"""
    asg = asciidoctrine.parse(adoc)
    toc_asg_html = generate_toc_html(asg)
    assert '<nav class="toc">' in toc_asg_html
    assert '<a href="#_first_section">First Section</a>' in toc_asg_html
    assert '<a href="#_nested_section">Nested Section</a>' in toc_asg_html
    assert '<a href="#_second_section">Second Section</a>' in toc_asg_html


def test_collect_node_types():
    from golem.renderer import collect_node_types

    doc = Document(
        blocks=[
            Section(level=1, title=Title(inlines=[Text("Sec 1")])),
            Listing(inlines=[Text("print(1)")], attributes={"language": "python"}),
            Admonition(variant="note", blocks=[Paragraph(inlines=[Text("note text")])]),
        ]
    )
    types = collect_node_types(doc)
    assert "document" in types
    assert "section" in types
    assert "listing" in types
    assert "admonition" in types
    assert "paragraph" in types
    assert "text" in types
    assert types == sorted(list(set(types)))


def test_collect_node_types_with_ast_node():
    from asciidoctrine.nodes import Document, Section, Paragraph, Text, Table, TableRow, TableCell
    from golem.renderer import collect_node_types

    doc = Document(
        blocks=[
            Section(
                level=1,
                title=[Text("Sec 1")],
                blocks=[
                    Paragraph(inlines=[Text("Para 1")]),
                    Table(rows=[TableRow(cells=[TableCell(blocks=[Paragraph(inlines=[Text("Cell 1")])])])]),
                ],
            )
        ]
    )
    types = collect_node_types(doc)
    assert "document" in types
    assert "section" in types
    assert "paragraph" in types
    assert "text" in types
    assert "table" in types
    assert "row" in types
    assert "cell" in types
    assert types == sorted(list(set(types)))


def test_render_body_pygments_highlighting():
    adoc_source = """
[source,toml]
----
[site]
title = "My Site"
count = 42
----
"""
    asg = asciidoctrine.parse(adoc_source)
    html = render_body(asg)
    assert '<pre class="highlight toml"><code class="language-toml">' in html
    assert (
        '<span class="s">' in html or '<span class="s2">' in html or '<span class="mi">' in html or '<span class="m">' in html
    )


def test_render_body_unknown_language_fallback():
    adoc_source = """
[source,unknownlang]
----
raw unhighlighted code
----
"""
    asg = asciidoctrine.parse(adoc_source)
    html = render_body(asg)
    assert "raw unhighlighted code" in html
    assert '<pre class="highlight unknownlang">' in html
    assert "<code" in html


def test_render_body_custom_highlighter():
    adoc_source = """
[source,python]
----
x = 1
----
"""
    asg = asciidoctrine.parse(adoc_source)

    def custom_highlighter(code: str, lang: str):
        return f'<pre class="custom-{lang}">{code.strip()}</pre>'

    html = render_body(asg, highlighter=custom_highlighter)
    assert '<pre class="custom-python">x = 1</pre>' in html


def test_extract_plain_text_no_duplication():
    adoc_source = """= Document Title

== Section Heading

=== Sub Section
"""
    ast = asciidoctrine.parse_ast(adoc_source)
    assert ast.blocks[0].title.plain_text == "Section Heading"
    assert ast.blocks[0].blocks[0].title.plain_text == "Sub Section"


def test_toc_html_no_duplicate_titles():
    adoc_source = """= Changelog

== Unreleased

=== Added

=== Fixed

== 0.1.0a2 - 2026-08-24

=== Added

=== Fixed
"""
    ast = asciidoctrine.parse_ast(adoc_source)
    toc_html = generate_toc_html(ast)
    assert '<li class="toc-item level-1"><a href="#_unreleased">Unreleased</a>' in toc_html
    assert '<li class="toc-item level-2"><a href="#_added">Added</a></li>' in toc_html
    assert '<li class="toc-item level-1"><a href="#_0_1_0a2_2026_08_24">0.1.0a2 - 2026-08-24</a>' in toc_html
    assert "UnreleasedUnreleased" not in toc_html
    assert "AddedAdded" not in toc_html


def test_render_listing_header_structure():
    """Verify listing rendering generates semantic listing-header with title, badges, and copy button."""
    asg = Listing(
        inlines=[Text("print('hello')")],
        attributes={"language": "python", "role": "test shared"},
    )
    asg.title = "sample.py"
    html = render_body(asg)
    assert '<figure class="listingblock"' in html
    assert '<header class="listing-header">' in html
    assert '<span class="listing-title">sample.py</span>' in html
    assert 'class="badge badge-test"' in html
    assert 'class="badge badge-shared"' in html
    assert 'class="badge badge-lang">PYTHON</span>' in html
    assert 'class="listing-copy-btn"' in html


def test_listing_copy_button_markup():
    """Verify listing copy button contains accessible aria-label and icon-copy class."""
    asg = Listing(inlines=[Text("x = 1")], attributes={"language": "python"})
    html = render_body(asg)
    assert 'aria-label="Copy code to clipboard"' in html
    assert 'class="icon-copy"' in html


def test_listing_role_attribute_sanitization():
    """Verify malformed and malicious role attributes are sanitized to safe CSS class tokens."""
    asg = Listing(
        inlines=[Text("x = 1")],
        attributes={
            "language": "python",
            "role": 'valid-role safe_role_1 test" onclick="alert(1)" <script>bad</script>',
        },
    )
    asg.title = "secure.py"
    html = render_body(asg)
    assert 'class="badge badge-valid-role"' in html
    assert 'class="badge badge-safe_role_1"' in html
    assert "<script>" not in html
    assert 'onclick="alert(1)"' not in html
    assert 'test" onclick="alert(1)"' not in html


def test_golem_renderer_get_listing_roles():
    """Verify GolemRenderer.get_listing_roles returns sanitized tokens."""
    from golem.renderer import GolemRenderer

    renderer = GolemRenderer()
    node = Listing(
        inlines=[Text("x = 1")],
        attributes={"role": 'good-badge bad/badge! other$tag" test_1'},
    )
    roles = renderer.get_listing_roles(node)
    assert "good-badge" in roles
    assert "test_1" in roles
    for r in roles:
        assert all(c.isalnum() or c in "-_" for c in r)


def test_listing_template_has_no_dynamic_imports():
    """Verify listing.html template does not use __import__ or eval."""
    template_path = Path("src/golem/templates/default/listing.html")
    content = template_path.read_text()
    assert "__import__" not in content
    assert "eval(" not in content


def test_copy_button_falls_back_to_source_pane():
    """Verify client JS has fallback to source pane for clipboard copy."""
    content = Path("src/golem/templates/default/skeleton.pt").read_text(encoding="utf-8")
    assert 'data-tab="source"' in content  # fallback selector present


def test_role_badge_sanitizes_class_names():
    """Verify role names with special characters do not produce injected class attributes."""
    asg = Listing(
        inlines=[Text("x")],
        attributes={"language": "python", "role": 'evil" class="injected'},
    )
    html = render_body(asg)
    assert 'class="injected"' not in html
    assert "badge-evil" not in html or 'badge-evil" class="injected"' not in html


def test_render_dot_ordered_lists():
    """Verify dot-ordered lists with 2, 3, and 4 items render properly into <ol> tags."""
    # 2 items
    doc2 = """
. First item
. Second item
"""
    asg2 = asciidoctrine.parse(doc2)
    html2 = render_body(asg2)
    assert '<ol class="olist">' in html2
    assert "<li>First item</li>" in html2
    assert "<li>Second item</li>" in html2

    # 3 items
    doc3 = """
. Item 1
. Item 2
. Item 3
"""
    asg3 = asciidoctrine.parse(doc3)
    html3 = render_body(asg3)
    assert '<ol class="olist">' in html3
    assert "<li>Item 1</li>" in html3
    assert "<li>Item 2</li>" in html3
    assert "<li>Item 3</li>" in html3

    # 4 items
    doc4 = """
. Alpha
. Beta
. Gamma
. Delta
"""
    asg4 = asciidoctrine.parse(doc4)
    html4 = render_body(asg4)
    assert '<ol class="olist">' in html4
    assert "<li>Alpha</li>" in html4
    assert "<li>Beta</li>" in html4
    assert "<li>Gamma</li>" in html4
    assert "<li>Delta</li>" in html4


def test_render_dot_ordered_list_with_title():
    """Verify dot-ordered list with title and items renders correctly natively."""
    doc = """
.Shopping List
. Apples
. Oranges
. Bananas
"""
    asg = asciidoctrine.parse(doc)
    html = render_body(asg)
    assert '<ol class="olist">' in html
    # Shopping List title is lost at the parser level due to the grammar quirk
    # The normalization recovers Apples (the misparse title) as a list item
    assert "<li>Apples</li>" in html
    assert "<li>Oranges</li>" in html
    assert "<li>Bananas</li>" in html


def test_render_dot_ordered_list_formatted_items():
    """Verify formatted inlines in dot-ordered list items render properly."""
    doc = """
. *Bold* item
. _Italic_ item
. `code` item
"""
    asg = asciidoctrine.parse(doc)
    html = render_body(asg)
    assert '<ol class="olist">' in html
    assert "<strong>Bold</strong> item" in html
    assert "<em>Italic</em> item" in html
    assert "<code>code</code> item" in html


def test_render_dot_ordered_list_single_item():
    """Verify single-item dot-ordered list renders properly."""
    doc = """
. Only one item
"""
    asg = asciidoctrine.parse(doc)
    html = render_body(asg)
    assert '<ol class="olist">' in html
    assert "<li>Only one item</li>" in html


def test_reattach_block_titles_upstream_compat():
    """Verify block titles are preserved natively on example blocks, listings, and tables."""
    doc = """
.Important Note
====
Example block with title.
====

.Code Sample
[source,python]
----
x = 1
----

.Data Table
|===
| A | B
| 1 | 2
|===
"""
    asg = asciidoctrine.parse(doc)
    html = render_body(asg)
    assert "Important Note" in html
    assert "Code Sample" in html
    assert "Data Table" in html


def test_render_table_column_widths():
    """Verify table with cols proportions generates colgroup with matching width styles."""
    doc = """
[cols="1,2,1"]
|===
| Col 1 | Col 2 | Col 3

| A | B | C
|===
"""
    asg = asciidoctrine.parse(doc)
    html = render_body(asg)
    assert "<colgroup>" in html
    assert '<col style="width: 25%;" />' in html
    assert '<col style="width: 50%;" />' in html
    assert "</colgroup>" in html


def test_render_table_horizontal_alignments():
    """Verify table with column alignments generates halign-left, halign-center, and halign-right classes."""
    doc = """
[cols="<,^,>",options="header"]
|===
| Left Header | Center Header | Right Header

| Left Cell | Center Cell | Right Cell
|===
"""
    asg = asciidoctrine.parse(doc)
    html = render_body(asg)
    assert '<th class="halign-left' in html
    assert '<th class="halign-center' in html
    assert '<th class="halign-right' in html
    assert '<td class="halign-left' in html
    assert '<td class="halign-center' in html
    assert '<td class="halign-right' in html


def test_render_table_vertical_alignments():
    """Verify table with vertical column alignments generates valign-bottom, valign-middle, and valign-top classes."""
    doc = """
[cols="<.>,1.^,1.<"]
|===
| Bottom Cell | Middle Cell | Top Cell
|===
"""
    asg = asciidoctrine.parse(doc)
    html = render_body(asg)
    assert "valign-bottom" in html
    assert "valign-middle" in html
    assert "valign-top" in html


def test_render_table_cell_alignment_override():
    """Verify cell-level alignment overrides table column defaults."""
    from asciidoctrine.nodes import Document, Paragraph, Table, TableCell, TableRow, Text

    cell1 = TableCell(blocks=[Paragraph(inlines=[Text("Overridden")])])
    cell1.halign = "right"
    cell1.valign = "bottom"
    cell2 = TableCell(blocks=[Paragraph(inlines=[Text("Inherited")])])

    doc = Document(
        blocks=[
            Table(
                attributes={"cols": "<.<,<.<"},
                rows=[TableRow(cells=[cell1, cell2])],
            )
        ]
    )
    asg = SemanticResolver().resolve(doc, in_place=True)
    html = render_body(asg)
    assert 'class="halign-right valign-bottom"' in html
    assert 'class="halign-left valign-top"' in html


def test_render_table_caption_title():
    """Verify table block title renders as a semantic caption element."""
    doc = """
.User Roster
|===
| Name | Role

| Alice | Admin
|===
"""
    asg = asciidoctrine.parse(doc)
    html = render_body(asg)
    assert '<caption class="title">User Roster</caption>' in html


def test_skeleton_table_alignment_styles():
    """Verify skeleton template CSS definitions for table colgroup, caption, and alignment classes."""
    css_path = Path("src/golem/templates/default/static/css/golem.css")
    content = css_path.read_text(encoding="utf-8")
    assert ".halign-left" in content
    assert ".halign-center" in content
    assert ".halign-right" in content
    assert ".halign-justify" in content
    assert ".valign-top" in content
    assert ".valign-middle" in content
    assert ".valign-bottom" in content
    assert "colgroup col" in content
    assert "caption.title" in content


def test_render_body_reuses_cached_renderer(monkeypatch):
    """Verify render_body reuses the cached GolemRenderer instance across multiple calls with default settings."""
    import golem.renderer as renderer_mod

    # Ensure cached renderer is initialized
    r1 = renderer_mod._get_default_renderer()
    assert r1 is not None
    assert renderer_mod._get_default_renderer() is r1

    # Track instantiations of GolemRenderer
    init_called = 0
    orig_init = renderer_mod.GolemRenderer.__init__

    def spy_init(self, *args, **kwargs):
        nonlocal init_called
        init_called += 1
        return orig_init(self, *args, **kwargs)

    monkeypatch.setattr(renderer_mod.GolemRenderer, "__init__", spy_init)

    asg = Paragraph(inlines=[Text("test")])
    renderer_mod.render_body(asg)
    renderer_mod.render_body(asg)

    # Since default renderer is cached, GolemRenderer should NOT be re-instantiated
    assert init_called == 0


def test_render_body_with_path_search_paths(tmp_path: Path):
    custom_tpl_dir = tmp_path / "custom_tpls"
    custom_tpl_dir.mkdir()
    (custom_tpl_dir / "paragraph.html").write_text(
        '<p class="custom-p">${structure:node.inlines}</p>',
        encoding="utf-8",
    )

    ast = asciidoctrine.parse_ast("Hello custom templates.")
    html = render_body(ast, search_paths=[custom_tpl_dir])
    assert '<p class="custom-p">' in html

    # Scalar Path and str inputs
    path_scalar_html = render_body(ast, search_paths=custom_tpl_dir)
    assert '<p class="custom-p">' in path_scalar_html

    str_scalar_html = render_body(ast, search_paths=str(custom_tpl_dir))
    assert '<p class="custom-p">' in str_scalar_html

    # Sequence of str/Path (tuple or list) and dot-list preservation
    tuple_html = render_body(ast, search_paths=(str(custom_tpl_dir),))
    assert '<p class="custom-p">' in tuple_html

    dot_list_ast = asciidoctrine.parse_ast(". Item 1\n. Item 2")
    dot_html = render_body(dot_list_ast, search_paths=[custom_tpl_dir])
    assert '<ol class="olist">' in dot_html
    assert "<li>Item 1</li>" in dot_html
    assert "<li>Item 2</li>" in dot_html


def test_listing_counter_resets_between_render_body_calls():
    """Verify that _listing_counter resets to 0 across consecutive render_body calls."""
    doc = """
[source,python]
----
x = 1
----

[source,python]
----
y = 2
----
"""
    asg1 = asciidoctrine.parse(doc)
    html1 = render_body(asg1)
    assert 'id="listing-1"' in html1
    assert 'id="listing-2"' in html1

    asg2 = asciidoctrine.parse(doc)
    html2 = render_body(asg2)
    assert 'id="listing-1"' in html2
    assert 'id="listing-2"' in html2


def test_render_body_rewrites_interdocument_adoc_xrefs():
    """Verify interdocument .adoc xref targets are rewritten to .html."""
    doc = """
* xref:tutorials/index.adoc[Tutorials]
* xref:tutorials/index.adoc#quick-start[Quick Start]
* xref:../explanation/architecture.adoc[Architecture]
* xref:#local-id[Local]
* link:https://example.com/guide.adoc[External]
"""
    asg = asciidoctrine.parse(doc)
    html = render_body(asg)

    assert 'href="tutorials/index.html"' in html
    assert 'href="tutorials/index.html#quick-start"' in html
    assert 'href="../explanation/architecture.html"' in html
    assert 'href="#local-id"' in html
    assert 'href="https://example.com/guide.adoc"' in html
    assert 'href="tutorials/index.adoc"' not in html


def test_golem_renderer_strict_flags_and_context_static_url_prefix(tmp_path: Path):
    """Verify GolemRenderer honors strict_security/strict_nodes and passes static_url_prefix via context."""
    import pytest
    import asciidoctype

    tpl_dir = tmp_path / "tpls"
    tpl_dir.mkdir()
    (tpl_dir / "paragraph.html").write_text(
        "<p data-prefix=\"${ctx.get('static_url_prefix')}\">${node.plain_text}</p>",
        encoding="utf-8",
    )

    doc = asciidoctrine.parse("Hello.")
    html = render_body(
        doc,
        search_paths=[tpl_dir],
        strict_security=True,
        strict_nodes=False,
        context={"static_url_prefix": "/assets/"},
    )
    assert 'data-prefix="/assets/"' in html

    unknown = Paragraph(inlines=[Text("x")])
    unknown.name = "custom_unregistered_node"
    with pytest.raises(asciidoctype.AsciiDoctypeRenderingError):
        render_body(unknown, strict_nodes=True)


def test_wide_table_and_autowidth_colgroup_behavior():
    """Verify [.wide-table] and [%autowidth] omit synthetic colgroups unless explicit cols= is set."""
    from golem.renderer import DEFAULT_TEMPLATES_DIR

    auto_wide = asciidoctrine.parse("[.wide-table]\n|===\n| Key | Value\n\n| `a + b` | 1\n|===\n")
    html_auto = render_body(auto_wide)
    assert 'class="tableblock wide-table"' in html_auto
    assert "<colgroup>" not in html_auto

    explicit_wide = asciidoctrine.parse('[.wide-table,cols="1,3"]\n|===\n| Key | Value\n\n| `a + b` | 1\n|===\n')
    html_explicit = render_body(explicit_wide)
    assert 'class="tableblock wide-table"' in html_explicit
    assert "<colgroup>" in html_explicit
    assert "width: 25%;" in html_explicit
    assert "width: 75%;" in html_explicit

    autowidth_tbl = asciidoctrine.parse("[%autowidth]\n|===\n| A | B\n\n| 1 | 2\n|===\n")
    assert "<colgroup>" not in render_body(autowidth_tbl)

    css = (DEFAULT_TEMPLATES_DIR / "static" / "css" / "golem.css").read_text(encoding="utf-8")
    assert "table.wide-table" in css


def test_render_body_and_toc_do_not_mutate_ast_in_place(tmp_path: Path, monkeypatch):
    """render_body() and generate_toc_html() are pure read passes and honor validate_templates."""
    import asciidoctype
    from asciidoctrine.nodes import Ref

    adoc = """
= Pure Render Test

== First Heading

See xref:guides/intro.adoc#start[Intro].

=== Sub Heading

Body text.
"""
    asg = asciidoctrine.parse(adoc)
    sections = asg.find_all(Section)
    refs = [r for r in asg.find_all(Ref) if r.variant == "xref"]
    assert len(sections) == 2
    original_ids = [sec.id for sec in sections]
    assert all(sec.id is not None for sec in sections)
    assert len(refs) == 1
    assert refs[0].target == "guides/intro.adoc#start"

    html = render_body(asg)
    toc = generate_toc_html(asg)

    assert 'id="_first_heading"' in html
    assert 'id="_sub_heading"' in html
    assert 'href="guides/intro.html#start"' in html
    assert 'href="#_first_heading"' in toc
    assert 'href="#_sub_heading"' in toc

    # The caller's AST/ASG must remain completely untouched
    assert [sec.id for sec in sections] == original_ids
    assert refs[0].target == "guides/intro.adoc#start"

    # Verify validate_templates forwarding on custom search_paths
    custom_dir = tmp_path / "custom_tpls"
    custom_dir.mkdir()
    (custom_dir / "paragraph.html").write_text("<p>${node.plain_text}</p>", encoding="utf-8")

    audit_calls: list[object] = []
    orig_audit = asciidoctype.linter.audit_search_paths

    def _spy_audit(*args: object, **kwargs: object):
        audit_calls.append((args, kwargs))
        return orig_audit(*args, **kwargs)

    monkeypatch.setattr(asciidoctype.renderer, "audit_search_paths", _spy_audit)

    render_body(asg, search_paths=[custom_dir], validate_templates=False)
    assert len(audit_calls) == 0

    # Derived listing views (views="source,preview") must also work cleanly with validate_templates=False
    # both for custom search_paths and when the warm default renderer singleton is reused.
    view_doc = asciidoctrine.parse('[source,asciidoc,views="source,preview"]\n----\n*Bold preview*\n----\n')
    view_html = render_body(view_doc, search_paths=[custom_dir], validate_templates=False)
    assert "<strong>Bold preview</strong>" in view_html
    assert len(audit_calls) == 0

    default_view_html = render_body(view_doc, validate_templates=False)
    assert "<strong>Bold preview</strong>" in default_view_html
    assert len(audit_calls) == 0

    render_body(asg, search_paths=[custom_dir], validate_templates=True)
    assert len(audit_calls) == 1


def test_golem_renderer_eliminates_render_override_and_private_ctx_smuggling(monkeypatch):
    """GolemRenderer delegates render() directly and render_body() never smuggles private ctx keys."""
    import pytest
    import asciidoctype
    from asciidoctrine.nodes import Ref
    import golem.renderer as renderer_mod

    # 1. GolemRenderer does not override AsciiDoctypeRenderer.render
    assert GolemRenderer.render is asciidoctype.AsciiDoctypeRenderer.render

    # 2. Cycle detection works directly through AsciiDoctypeRenderer.render and render_body()
    cyclic_sec = Section(level=1, title=Title(inlines=[Text("Loop")]))
    cyclic_sec.blocks.append(cyclic_sec)
    with pytest.raises(asciidoctype.AsciiDoctypeRenderingError, match="Cycle"):
        GolemRenderer(embedded=True).render(cyclic_sec)
    with pytest.raises(asciidoctype.AsciiDoctypeRenderingError, match="Cycle"):
        render_body(cyclic_sec)

    # 2b. Standalone non-Document Section fragment gets slugged ID without mutating caller node
    standalone_sec = Section(level=1, title=Title(inlines=[Text("Standalone Fragment")]))
    standalone_html = render_body(standalone_sec)
    assert 'id="_standalone_fragment"' in standalone_html
    assert standalone_sec.id is None

    # 3. Unresolved parse_ast() input is normalized once at render_body() entry without mutating caller AST
    raw_doc = asciidoctrine.parse_ast("== Raw Heading\n\nSee xref:guide/start.adoc#intro[Start].\n")
    raw_sec = raw_doc.find_all(Section)[0]
    raw_ref = [r for r in raw_doc.find_all(Ref) if r.variant == "xref"][0]
    assert raw_sec.id is None
    assert raw_ref.target == "guide/start.adoc#intro"

    resolve_calls: list[object] = []
    orig_resolve = asciidoctrine.resolve

    def _spy_resolve(node, *args, **kwargs):
        resolve_calls.append((node, kwargs))
        return orig_resolve(node, *args, **kwargs)

    monkeypatch.setattr(asciidoctrine, "resolve", _spy_resolve)

    captured_contexts: list[dict[str, object] | None] = []
    orig_render = asciidoctype.AsciiDoctypeRenderer.render

    def _spy_render(self, node, context=None):
        if len(captured_contexts) == 0:
            captured_contexts.append(dict(context) if context is not None else None)
        return orig_render(self, node, context=context)

    monkeypatch.setattr(asciidoctype.AsciiDoctypeRenderer, "render", _spy_render)

    html_default = render_body(raw_doc, context={"static_url_prefix": "/static"})
    assert 'id="_raw_heading"' in html_default
    assert 'href="guide/start.html#intro"' in html_default
    assert raw_sec.id is None
    assert raw_ref.target == "guide/start.adoc#intro"
    assert len(resolve_calls) == 1

    # No private _visited / _listing_uid_state / _validate_templates keys smuggled into context
    assert len(captured_contexts) == 1
    root_ctx = captured_contexts[0] or {}
    assert "_visited" not in root_ctx
    assert "_listing_uid_state" not in root_ctx
    assert "_validate_templates" not in root_ctx
    assert root_ctx.get("static_url_prefix") == "/static"

    # 4. preresolved=True skips asciidoctrine.resolve() on the BuildEngine fast path
    resolved_doc = orig_resolve(raw_doc, in_place=False, assign_section_ids=True, xref_ext=".html")
    resolve_calls.clear()
    html_fast = render_body(resolved_doc, preresolved=True)
    assert len(resolve_calls) == 0
    assert 'id="_raw_heading"' in html_fast
    assert 'href="guide/start.html#intro"' in html_fast
    assert not hasattr(renderer_mod, "_rewrite_adoc_xref_target")


def test_generate_toc_html_escapes_adversarial_inputs_and_renders_glyphs(tmp_path: Path):
    """generate_toc_html escapes adversarial titles/IDs/glyphs and renders valid glyph badges."""
    import asciidoctype
    from asciidoctrine.nodes import Document, Section, Text, Title
    from golem.renderer import DEFAULT_TEMPLATES_DIR

    # Strict template security audit on default theme (including toc.html)
    assert (
        asciidoctype.audit_search_paths(
            [DEFAULT_TEMPLATES_DIR],
            strict=True,
            renderer_cls=GolemRenderer,
        )
        == []
    )

    valid_glyph_sec = Section(
        level=1,
        title=Title(inlines=[Text("Engine")]),
        attributes={
            "id": "engine",
            "glyph": {"letter": "C", "css_class": "glyph-class", "label": "Class"},
        },
    )
    evil_sec = Section(
        level=2,
        title=Title(inlines=[Text('Map<K, V> & "quotes" <script>alert(1)</script>')]),
        attributes={
            "id": 'evil" onclick="alert(1)',
            "glyph": {
                "letter": "<img onerror=alert(1)>",
                "css_class": 'glyph-class" onclick="alert(1)',
                "label": 'Class" onmouseover="alert(1)',
            },
        },
    )
    doc = Document(blocks=[valid_glyph_sec, evil_sec])

    toc_html = generate_toc_html(doc)

    # Valid glyph badge renders cleanly
    assert '<span class="symbol-glyph small glyph-class" aria-label="Class">C</span> Engine</a>' in toc_html

    # Adversarial HTML and attributes are completely escaped/sanitized
    assert "<script>" not in toc_html
    assert "<img " not in toc_html
    assert 'onclick="alert(1)"' not in toc_html
    assert 'onmouseover="alert(1)"' not in toc_html
    assert "Map&lt;K, V&gt; &amp;" in toc_html
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in toc_html
    assert "&lt;img onerror=alert(1)&gt;" in toc_html

    # max_depth and custom search_paths override work through generate_toc_html
    shallow_html = generate_toc_html(doc, max_depth=1)
    assert "Engine" in shallow_html
    assert "Map&lt;K, V&gt;" not in shallow_html

    custom_dir = tmp_path / "custom_toc"
    custom_dir.mkdir()
    (custom_dir / "toc.html").write_text(
        '<nav class="custom-golem-toc" tal:condition="entries">'
        '<a tal:repeat="e entries" tal:attributes="href string:#${e.id}" tal:content="e.title" />'
        "</nav>",
        encoding="utf-8",
    )
    custom_html = generate_toc_html(doc, search_paths=[custom_dir], strict_security=True)
    assert '<nav class="custom-golem-toc">' in custom_html

    # Explicit None values inside glyph dict do not serialize as literal "None"
    none_glyph_sec = Section(
        level=1,
        title=Title(inlines=[Text("Nullable")]),
        attributes={"id": "nullable", "glyph": {"letter": None, "css_class": None, "label": None}},
    )
    none_html = generate_toc_html(Document(blocks=[none_glyph_sec]))
    assert 'aria-label=""' in none_html
    assert 'class="symbol-glyph small"' in none_html
    assert ">None<" not in none_html
