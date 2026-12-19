"""Unit tests for Golem CSS Design Token System (Issue #16).

Verifies the three-layer token architecture (primitives -> semantics -> components),
symbol tokens (C, M, F, I, T, X, V), dark mode (data-theme and media query),
reduced motion, contrast ratios (WCAG 2.1 AA), and token adoption.
"""

from __future__ import annotations

from pathlib import Path
import re

CSS_PATH = Path(__file__).resolve().parent.parent / "src" / "golem" / "templates" / "default" / "static" / "css" / "golem.css"
SKELETON_PATH = Path(__file__).resolve().parent.parent / "src" / "golem" / "templates" / "default" / "skeleton.pt"


def _read_css() -> str:
    """Read golem.css file contents."""
    assert CSS_PATH.exists(), f"golem.css not found at {CSS_PATH}"
    return CSS_PATH.read_text(encoding="utf-8")


def _extract_css_rules(css_text: str) -> list[tuple[str, str]]:
    """Simple parser to extract (selector, declarations_block) pairs."""
    clean_css = re.sub(r"/\*.*?\*/", "", css_text, flags=re.DOTALL)
    rules: list[tuple[str, str]] = []

    pos = 0
    while pos < len(clean_css):
        open_brace = clean_css.find("{", pos)
        if open_brace == -1:
            break
        selector = clean_css[pos:open_brace].strip()
        brace_depth = 1
        i = open_brace + 1
        while i < len(clean_css) and brace_depth > 0:
            if clean_css[i] == "{":
                brace_depth += 1
            elif clean_css[i] == "}":
                brace_depth -= 1
            i += 1
        body = clean_css[open_brace + 1 : i - 1].strip()
        rules.append((selector, body))
        pos = i

    return rules


def _parse_custom_properties(block: str) -> dict[str, str]:
    """Extract all --custom-prop: value; pairs from a declarations block."""
    props: dict[str, str] = {}
    lines = block.split(";")
    for line in lines:
        line = line.strip()
        if ":" in line:
            prop, val = line.split(":", 1)
            prop = prop.strip()
            val = val.strip()
            if prop.startswith("--"):
                props[prop] = val
    return props


def _extract_root_tokens(css_text: str) -> dict[str, str]:
    """Extract all CSS variables declared under :root."""
    rules = _extract_css_rules(css_text)
    root_props: dict[str, str] = {}
    for selector, body in rules:
        if selector == ":root" or selector.startswith(":root "):
            root_props.update(_parse_custom_properties(body))
    return root_props


def _extract_dark_tokens(css_text: str) -> dict[str, str]:
    """Extract all CSS variables declared under [data-theme='dark']."""
    rules = _extract_css_rules(css_text)
    dark_props: dict[str, str] = {}
    for selector, body in rules:
        if '[data-theme="dark"]' in selector or "[data-theme='dark']" in selector:
            dark_props.update(_parse_custom_properties(body))
    return dark_props


def _extract_media_dark_tokens(css_text: str) -> dict[str, str]:
    """Extract all CSS variables declared inside @media (prefers-color-scheme: dark)."""
    rules = _extract_css_rules(css_text)
    media_dark_props: dict[str, str] = {}
    for selector, body in rules:
        if "prefers-color-scheme: dark" in selector or "prefers-color-scheme:dark" in selector:
            # Body may contain inner nested rules (e.g. :root { ... })
            inner_rules = _extract_css_rules(body)
            if inner_rules:
                for _, inner_body in inner_rules:
                    media_dark_props.update(_parse_custom_properties(inner_body))
            else:
                media_dark_props.update(_parse_custom_properties(body))
    return media_dark_props


# ---------------------------------------------------------------------------
# Color & WCAG Contrast Utilities
# ---------------------------------------------------------------------------


def _hex_to_rgb(hex_str: str) -> tuple[int, int, int]:
    """Convert hex string (#rgb, #rrggbb, #rrggbbaa) to (r, g, b)."""
    hex_str = hex_str.strip().lstrip("#")
    if len(hex_str) == 3:
        r, g, b = (int(c * 2, 16) for c in hex_str)
        return r, g, b
    elif len(hex_str) == 6 or len(hex_str) == 8:
        r = int(hex_str[0:2], 16)
        g = int(hex_str[2:4], 16)
        b = int(hex_str[4:6], 16)
        return r, g, b
    raise ValueError(f"Unsupported hex format: #{hex_str}")


def _relative_luminance(r: int, g: int, b: int) -> float:
    """Compute relative luminance according to WCAG 2.1 formula."""
    channels = []
    for c in (r, g, b):
        s = c / 255.0
        if s <= 0.03928:
            channels.append(s / 12.92)
        else:
            channels.append(((s + 0.055) / 1.055) ** 2.4)
    return 0.2126 * channels[0] + 0.7152 * channels[1] + 0.0722 * channels[2]


def _contrast_ratio(rgb1: tuple[int, int, int], rgb2: tuple[int, int, int]) -> float:
    """Compute contrast ratio between two RGB colors (1:1 to 21:1)."""
    l1 = _relative_luminance(*rgb1)
    l2 = _relative_luminance(*rgb2)
    lighter = max(l1, l2)
    darker = min(l1, l2)
    return (lighter + 0.05) / (darker + 0.05)


def _resolve_color(val: str, all_props: dict[str, str]) -> tuple[int, int, int]:
    """Resolve a CSS color value or variable to RGB."""
    val = val.strip()
    var_match = re.match(r"var\(\s*(--[\w-]+)\s*\)", val)
    if var_match:
        target_var = var_match.group(1)
        if target_var in all_props:
            return _resolve_color(all_props[target_var], all_props)
    hex_match = re.search(r"#[0-9a-fA-F]{3,8}", val)
    if hex_match:
        return _hex_to_rgb(hex_match.group(0))
    raise ValueError(f"Cannot resolve color: '{val}'")


# ---------------------------------------------------------------------------
# Test Cases
# ---------------------------------------------------------------------------


def test_primitive_spacing_tokens_exist_and_scale():
    """Verify :root defines --space-xs through --space-xl in strictly ascending order."""
    css = _read_css()
    tokens = _extract_root_tokens(css)

    required_spacing = ["--space-xs", "--space-sm", "--space-md", "--space-lg", "--space-xl"]
    for sp in required_spacing:
        assert sp in tokens, f"Missing spacing token: {sp}"

    # Verify monotonic scaling
    def to_rem(val: str) -> float:
        val = val.strip()
        if val.endswith("rem"):
            return float(val.replace("rem", ""))
        elif val.endswith("px"):
            return float(val.replace("px", "")) / 16.0
        raise ValueError(f"Unknown unit for spacing: {val}")

    values = [to_rem(tokens[sp]) for sp in required_spacing]
    assert values == sorted(values), f"Spacing tokens not monotonically increasing: {values}"
    assert len(set(values)) == len(values), f"Spacing tokens contain duplicates: {values}"


def test_primitive_typography_tokens_exist():
    """Verify :root defines typography family and size tokens."""
    css = _read_css()
    tokens = _extract_root_tokens(css)

    required_typography = [
        "--font-mono",
        "--font-sans",
        "--font-size-sig",
        "--font-size-param",
    ]
    for typo in required_typography:
        assert typo in tokens, f"Missing typography token: {typo}"


def test_semantic_surface_and_text_tokens_exist():
    """Verify semantic surface and text tokens exist in :root."""
    css = _read_css()
    tokens = _extract_root_tokens(css)

    required_semantics = [
        "--bg-surface",
        "--bg-surface-subtle",
        "--bg-card",
        "--color-text",
        "--color-text-muted",
        "--border-color",
    ]
    for token in required_semantics:
        assert token in tokens, f"Missing semantic token: {token}"


def test_semantic_left_rail_tokens_exist():
    """Verify left-rail hierarchy tokens exist for Principle 3 structural containment."""
    css = _read_css()
    tokens = _extract_root_tokens(css)

    required_rail = [
        "--border-rail",
        "--border-rail-active",
        "--rail-indent",
    ]
    for rail in required_rail:
        assert rail in tokens, f"Missing left-rail token: {rail}"


def test_component_symbol_tokens_exist():
    """Verify dual-coding symbol kind color pairs for C, M, F, I, T, X, V."""
    css = _read_css()
    tokens = _extract_root_tokens(css)

    symbols = [
        ("c", "class"),
        ("m", "method"),
        ("f", "function"),
        ("i", "interface"),
        ("t", "type"),
        ("x", "exception"),
        ("v", "variable"),
    ]

    for short_name, full_name in symbols:
        # Accept either short form (--color-symbol-c) or full form (--color-symbol-class)
        has_color = (f"--color-symbol-{short_name}" in tokens) or (f"--color-symbol-{full_name}" in tokens)
        has_bg = (
            (f"--bg-symbol-{short_name}" in tokens)
            or (f"--bg-symbol-{full_name}" in tokens)
            or (f"--color-symbol-{short_name}-bg" in tokens)
            or (f"--color-symbol-{full_name}-bg" in tokens)
        )
        assert has_color, f"Missing symbol text color token for {full_name} ({short_name})"
        assert has_bg, f"Missing symbol background token for {full_name} ({short_name})"


def test_dark_mode_selectors_and_tokens():
    """Verify dark mode support via BOTH [data-theme='dark'] AND @media (prefers-color-scheme: dark)."""
    css = _read_css()

    dark_props = _extract_dark_tokens(css)
    assert dark_props, "golem.css must define [data-theme='dark'] selector with token overrides"

    media_dark_props = _extract_media_dark_tokens(css)
    assert media_dark_props, "golem.css must define @media (prefers-color-scheme: dark) with token overrides"

    # Both must override essential semantic tokens
    essential_dark = ["--bg-surface", "--color-text"]
    for token in essential_dark:
        assert token in dark_props, f"[data-theme='dark'] missing override for {token}"
        assert token in media_dark_props, f"@media (prefers-color-scheme: dark) missing override for {token}"

    # Verify light theme fallback / toggle guard (e.g. :not([data-theme="light"]))
    assert 'data-theme="light"' in css or "data-theme='light'" in css or "data-theme" in css, (
        "golem.css must support explicit theme switching (e.g. data-theme attribute)"
    )


def test_reduced_motion_rule_exists():
    """Verify @media (prefers-reduced-motion: reduce) zeroes transitions and animations."""
    css = _read_css()
    assert "@media (prefers-reduced-motion: reduce)" in css or "@media(prefers-reduced-motion:reduce)" in css

    rules = _extract_css_rules(css)
    reduced_motion_blocks = [
        body
        for selector, body in rules
        if "prefers-reduced-motion: reduce" in selector or "prefers-reduced-motion:reduce" in selector
    ]
    assert reduced_motion_blocks, "Reduced motion block must have non-empty declaration body"
    block = reduced_motion_blocks[0]
    assert "transition" in block or "animation" in block, "Reduced motion rule must target transition or animation properties"


def test_wcag_contrast_ratios():
    """Verify WCAG 2.1 AA contrast ratios for light and dark themes."""
    css = _read_css()
    root_tokens = _extract_root_tokens(css)
    dark_tokens = _extract_dark_tokens(css)

    # 1. Light Mode: text on surface (>= 4.5:1 for normal text)
    if "--color-text" in root_tokens and "--bg-surface" in root_tokens:
        text_rgb = _resolve_color(root_tokens["--color-text"], root_tokens)
        bg_rgb = _resolve_color(root_tokens["--bg-surface"], root_tokens)
        ratio = _contrast_ratio(text_rgb, bg_rgb)
        assert ratio >= 4.5, f"Light mode text contrast ratio {ratio:.2f}:1 is below 4.5:1"

    # 2. Dark Mode: text on surface (>= 4.5:1)
    # Merge root_tokens with dark_tokens for variable resolution
    all_dark = {**root_tokens, **dark_tokens}
    if "--color-text" in all_dark and "--bg-surface" in all_dark:
        dark_text_rgb = _resolve_color(all_dark["--color-text"], all_dark)
        dark_bg_rgb = _resolve_color(all_dark["--bg-surface"], all_dark)
        dark_ratio = _contrast_ratio(dark_text_rgb, dark_bg_rgb)
        assert dark_ratio >= 4.5, f"Dark mode text contrast ratio {dark_ratio:.2f}:1 is below 4.5:1"

    # 3. Symbol badge contrast in light mode (>= 3.0:1 for graphical/badge elements per WCAG AA)
    symbols = [
        ("c", "class"),
        ("m", "method"),
        ("f", "function"),
        ("i", "interface"),
        ("t", "type"),
        ("x", "exception"),
        ("v", "variable"),
    ]
    for short_name, full_name in symbols:
        fg_key = (
            f"--color-symbol-{short_name}" if f"--color-symbol-{short_name}" in root_tokens else f"--color-symbol-{full_name}"
        )
        bg_key = None
        for candidate in [
            f"--bg-symbol-{short_name}",
            f"--bg-symbol-{full_name}",
            f"--color-symbol-{short_name}-bg",
            f"--color-symbol-{full_name}-bg",
        ]:
            if candidate in root_tokens:
                bg_key = candidate
                break
        if fg_key in root_tokens and bg_key:
            fg_rgb = _resolve_color(root_tokens[fg_key], root_tokens)
            bg_rgb = _resolve_color(root_tokens[bg_key], root_tokens)
            sym_ratio = _contrast_ratio(fg_rgb, bg_rgb)
            assert sym_ratio >= 3.0, (
                f"Symbol {full_name} badge contrast {sym_ratio:.2f}:1 between {fg_key} and {bg_key} is below 3.0:1"
            )

    # 4. Dark Mode: visited link on surface (>= 4.5:1)
    if "--color-link-visited" in all_dark and "--bg-surface" in all_dark:
        visited_rgb = _resolve_color(all_dark["--color-link-visited"], all_dark)
        dark_bg_rgb = _resolve_color(all_dark["--bg-surface"], all_dark)
        visited_ratio = _contrast_ratio(visited_rgb, dark_bg_rgb)
        assert visited_ratio >= 4.5, f"Dark mode visited link contrast ratio {visited_ratio:.2f}:1 is below 4.5:1"


def test_skeleton_template_has_no_hardcoded_color_styles():
    """Verify skeleton.pt does not contain hardcoded inline color styles."""
    assert SKELETON_PATH.exists(), f"skeleton.pt not found at {SKELETON_PATH}"
    skeleton_text = SKELETON_PATH.read_text(encoding="utf-8")

    # Match style="...#abc..." or style="...color: ...;..."
    hardcoded_styles = re.findall(r'style="[^"]*#[0-9a-fA-F]{3,6}[^"]*"', skeleton_text)
    assert not hardcoded_styles, f"Found hardcoded inline color styles in skeleton.pt: {hardcoded_styles}"


def test_symbol_glyph_component_classes():
    """Verify CSS classes exist for all dual-coding symbol glyph badges."""
    css = _read_css()
    assert ".symbol-glyph" in css, "Missing .symbol-glyph base class in golem.css"

    for kind in ["c", "m", "f", "i", "t", "x", "v"]:
        assert f".glyph-{kind}" in css, f"Missing .glyph-{kind} class in golem.css"

    # #19: the glyph + heading row wraps glyph, heading, and (with #20) pills.
    assert ".doc-title-row" in css, "Missing .doc-title-row rule in golem.css (#19)"
    rules = _extract_css_rules(css)
    row_rule = dict(rules).get(".doc-title-row")
    assert row_rule and ("display: flex" in row_rule or "display: inline-flex" in row_rule), (
        ".doc-title-row must lay glyph/heading/pills out in a row (#19)"
    )


def test_left_rail_doc_member_styling():
    """Verify .doc-member left-rail styling uses hierarchy tokens."""
    css = _read_css()
    assert ".doc-member" in css, "Missing .doc-member class in golem.css"
    rules = _extract_css_rules(css)
    doc_member_blocks = [body for selector, body in rules if selector == ".doc-member"]
    assert doc_member_blocks, "Missing .doc-member selector rule"
    block = doc_member_blocks[0]
    assert "--border-rail" in block, ".doc-member must use var(--border-rail)"
    assert "--rail-indent" in block, ".doc-member must use var(--rail-indent)"


def test_legacy_golem_token_aliases_preserved():
    """Verify backward compatibility: legacy --golem-* tokens are mapped to design tokens."""
    css = _read_css()
    tokens = _extract_root_tokens(css)
    required_legacy = [
        "--golem-bg",
        "--golem-surface",
        "--golem-code-bg",
        "--golem-text",
        "--golem-text-muted",
        "--golem-primary",
        "--golem-primary-hover",
        "--golem-border",
        "--golem-link",
        "--golem-note",
        "--golem-tip",
        "--golem-important",
        "--golem-warning",
        "--golem-caution",
    ]
    for leg in required_legacy:
        assert leg in tokens, f"Missing legacy token alias: {leg}"


def test_footer_token_adoption():
    """Verify #golem-footer references design tokens instead of hardcoded values."""
    css = _read_css()
    rules = _extract_css_rules(css)
    footer_blocks = [body for selector, body in rules if selector == "#golem-footer"]
    assert footer_blocks, "Missing #golem-footer selector rule"
    block = footer_blocks[0]
    assert "var(--bg-surface)" in block, "#golem-footer must use var(--bg-surface)"
    assert "var(--border-color)" in block, "#golem-footer must use var(--border-color)"
    assert "var(--color-text-muted)" in block, "#golem-footer must use var(--color-text-muted)"


def test_rules_adopt_semantic_tokens():
    """Verify layout, headers, sidebars, listings, admonitions, and tables use semantic tokens."""
    css = _read_css()
    idx = css.find("*, *::before, *::after")
    assert idx != -1
    rules_text = css[idx:]

    # Assert no legacy var(--golem-*) remains in any rule definition
    legacy_vars = re.findall(r"var\(--golem-[\w-]+\)", rules_text)
    assert not legacy_vars, f"Found active var(--golem-*) references in rule declarations: {legacy_vars}"

    # Verify specific selectors adopt semantic design tokens
    rules = _extract_css_rules(css)
    rules_by_selector = {sel: body for sel, body in rules}

    # body uses --bg-canvas, --color-text, --font-body
    body_rule = rules_by_selector.get("body", "")
    assert "var(--bg-canvas)" in body_rule, "body must use var(--bg-canvas)"
    assert "var(--color-text)" in body_rule, "body must use var(--color-text)"
    assert "var(--font-body)" in body_rule, "body must use var(--font-body)"

    # #golem-header uses --bg-surface, --border-color
    header_rule = rules_by_selector.get("#golem-header", "")
    assert "var(--bg-surface)" in header_rule, "#golem-header must use var(--bg-surface)"
    assert "var(--border-color)" in header_rule, "#golem-header must use var(--border-color)"

    # #golem-sidebar-left uses --bg-surface, --border-color, --font-ui
    sidebar_rule = rules_by_selector.get("#golem-sidebar-left", "")
    assert "var(--bg-surface)" in sidebar_rule, "#golem-sidebar-left must use var(--bg-surface)"
    assert "var(--border-color)" in sidebar_rule, "#golem-sidebar-left must use var(--border-color)"

    # pre uses --bg-code, --border-color, --color-primary
    pre_rule = rules_by_selector.get("pre", "")
    assert "var(--bg-code)" in pre_rule, "pre must use var(--bg-code)"
    assert "var(--border-color)" in pre_rule, "pre must use var(--border-color)"
    assert "var(--color-primary)" in pre_rule, "pre must use var(--color-primary)"


def test_badge_tokens_defined_and_consumed():
    """Wave 3 / #16: badge tokens exist in :root and the glyph badge consumes them.

    Decision #4 of the reconstruction plan pins --badge-radius to var(--radius-full)
    (glyph badges are pill-shaped). Typography/geometry tokens are theme-independent,
    so they live in :root next to the other --radius-* / --font-size-* primitives.
    """
    css = _read_css()
    root_tokens = _extract_root_tokens(css)

    assert "--badge-radius" in root_tokens, "Missing --badge-radius token (#16 category 7)"
    assert "--badge-font-size" in root_tokens, "Missing --badge-font-size token (#16 category 7)"
    assert "--badge-font-weight" in root_tokens, "Missing --badge-font-weight token (#16 category 7)"
    assert root_tokens["--badge-radius"] == "var(--radius-full)", "--badge-radius must be var(--radius-full) (Decision #4)"

    rules = _extract_css_rules(css)
    rules_by_selector = {sel: body for sel, body in rules}

    # The glyph badge component consumes the tokens instead of literals.
    glyph_rule = rules_by_selector.get(".symbol-glyph")
    assert glyph_rule is not None, "Missing .symbol-glyph rule"
    assert "var(--badge-font-size)" in glyph_rule, ".symbol-glyph must use var(--badge-font-size)"
    assert "var(--badge-font-weight)" in glyph_rule, ".symbol-glyph must use var(--badge-font-weight)"
    # Glyphs are square with rounded corners (not pill-shaped): they consume the
    # small radius token rather than the pill-shaped --badge-radius.
    assert "border-radius: var(--radius-sm)" in glyph_rule, ".symbol-glyph must use var(--radius-sm)"
    assert "border-radius: var(--radius-full)" not in glyph_rule, ".symbol-glyph must not be pill-shaped"


def test_table_scroll_container_clips_overflow():
    """B5: .table-scroll is the horizontal scroll container for wide tables.

    The old full-bleed hack forced `display: block; overflow-x: auto` onto the
    table itself; the wrapper supersedes it so the table keeps its box model.
    """
    css = _read_css()
    rules = _extract_css_rules(css)
    rules_by_selector = {sel: body for sel, body in rules}

    assert ".table-scroll" in rules_by_selector, "Missing .table-scroll rule (B5)"
    rule = rules_by_selector[".table-scroll"]
    assert "overflow-x: auto" in rule, ".table-scroll must scroll its overflow (B5)"
    assert "min-width: 0" in rule, ".table-scroll must be allowed to shrink below content width (B5)"

    # The full-bleed breakout is opt-in via the .table-scroll.full-bleed modifier.
    breakout = rules_by_selector.get(".table-scroll.full-bleed")
    assert breakout is not None, "Missing .table-scroll.full-bleed breakout rule (B5/opt-in)"
    assert "margin-inline" in breakout, "full-bleed breakout must survive on the wrapper (B5/opt-in)"

    # The table itself must not carry the display:block/overflow hack anymore.
    for selector, body in rules:
        if selector.startswith("#golem-content table"):
            assert "display: block" not in body, f"{selector} must not force the table into a block box (B5)"
            assert "overflow-x" not in body, f"{selector} must not scroll the table itself (B5)"


def test_table_caption_spacing_uses_design_tokens():
    """Task D (Option A): caption.title rhythm is token-based, not raw values.

    The caption must carry explicit top/bottom separation derived from the design
    token scale so captions do not collide with adjacent content or the table's
    own margin.
    """
    css = _read_css()
    rules = _extract_css_rules(css)

    caption_rule = next((body for sel, body in rules if "caption.title" in sel), None)
    assert caption_rule is not None, "Missing caption.title rule (Task D)"
    assert "margin-top" in caption_rule, "caption.title must set an explicit top margin (Task D)"
    assert "margin-bottom" in caption_rule, "caption.title must set an explicit bottom margin (Task D)"
    assert "var(--space-sm)" in caption_rule, "caption.title must use the --space-sm design token (Task D)"


def test_table_scroll_affordance_option_b():
    """Task E (Option B): wide tables expose a horizontal scroll affordance.

    The scroll container reserves a stable scrollbar gutter and styles the
    scrollbar from design tokens, so overflowing wide tables stay discoverable.
    """
    css = _read_css()
    rules = _extract_css_rules(css)
    rules_by_selector = {sel: body for sel, body in rules}

    scroll = rules_by_selector.get(".table-scroll")
    assert scroll is not None, "Missing .table-scroll rule (Task E)"
    assert "scrollbar-gutter: stable" in scroll, ".table-scroll must reserve a stable scrollbar gutter (Task E)"
    assert "scrollbar-width: thin" in scroll, ".table-scroll must use a thin scrollbar (Task E)"
    assert "scrollbar-color: var(--border-color) transparent" in scroll, (
        ".table-scroll must style the scrollbar from the border token (Task E)"
    )

    webkit = next((b for sel, b in rules if sel == ".table-scroll::-webkit-scrollbar"), None)
    assert webkit is not None, "Missing .table-scroll::-webkit-scrollbar rule (Task E)"
    assert "height: 8px" in webkit, ".table-scroll::-webkit-scrollbar must size the thumb area (Task E)"

    thumb = next((b for sel, b in rules if sel == ".table-scroll::-webkit-scrollbar-thumb"), None)
    assert thumb is not None, "Missing .table-scroll::-webkit-scrollbar-thumb rule (Task E)"
    assert "var(--border-color)" in thumb, ".table-scroll::-webkit-scrollbar-thumb must use a design token (Task E)"
    assert "border-radius: var(--radius-sm)" in thumb, (
        ".table-scroll::-webkit-scrollbar-thumb must use a radius token (Task E)"
    )

    track = next((b for sel, b in rules if sel == ".table-scroll::-webkit-scrollbar-track"), None)
    assert track is not None, "Missing .table-scroll::-webkit-scrollbar-track rule (Task E)"
    assert "background: transparent" in track, ".table-scroll::-webkit-scrollbar-track must be transparent (Task E)"


def test_table_fullbleed_opt_in_modifier():
    """Full-bleed breakout is opt-in via the `.table-scroll.full-bleed` modifier.

    Content-flow tables opt in (e.g. via `role="full-bleed"`); card-nested tables
    (e.g. apidoc parameter tables) never opt in, so they stay contained and simply
    scroll within their card.
    """
    css = _read_css()
    rules = _extract_css_rules(css)
    rules_by_selector = {sel: body for sel, body in rules}

    breakout = rules_by_selector.get(".table-scroll.full-bleed")
    assert breakout is not None, "Missing .table-scroll.full-bleed opt-in breakout rule"
    assert "margin-inline: calc(-1 * var(--content-pad-x))" in breakout, "full-bleed breakout must derive from --content-pad-x"

    card_scoped = rules_by_selector.get("#golem-content .doc-card .table-scroll")
    assert card_scoped is None, "doc-card tables must not opt into full-bleed (no card opt-out)"


def test_signature_container_and_source_drawer_rules():
    """Verify .signature-container and details.source-drawer rules exist and use design tokens."""
    css = _read_css()
    rules = _extract_css_rules(css)
    rules_by_selector = {sel: body for sel, body in rules}

    assert ".signature-container" in rules_by_selector, "Missing .signature-container rule"
    sig_rule = rules_by_selector[".signature-container"]
    assert "var(--bg-code)" in sig_rule or "var(--bg-surface" in sig_rule, ".signature-container must use background token"
    assert "var(--border-color)" in sig_rule, ".signature-container must use var(--border-color)"
    assert "var(--font-mono)" in sig_rule, ".signature-container must use var(--font-mono)"
    # The heavy left accent is dropped inside cards: the card rail is the only
    # left border in the hierarchy, so the signature carries no color-primary edge.
    assert "var(--color-primary)" not in sig_rule, (
        ".signature-container must not draw a color-primary left accent inside cards"
    )

    assert "details.source-drawer" in rules_by_selector, "Missing details.source-drawer rule"
    drawer_rule = rules_by_selector["details.source-drawer"]
    assert "var(--border-color)" in drawer_rule, "details.source-drawer must use var(--border-color)"
    assert "var(--bg-surface)" in drawer_rule, "details.source-drawer must use var(--bg-surface)"

    drawer_pre_rule = rules_by_selector.get("details.source-drawer pre")
    assert drawer_pre_rule is not None, "Missing details.source-drawer pre rule"
    assert "padding: 0 var(--space-md)" in drawer_pre_rule, (
        "Source fragments must drop vertical padding to read as one contiguous listing"
    )

    open_drawer_rule = rules_by_selector.get("details.source-drawer[open]")
    assert open_drawer_rule is not None, "Missing details.source-drawer[open] rule"
    assert "max-height: 400px" in open_drawer_rule, "details.source-drawer[open] must cap its height (B7)"
    assert "overflow-y: auto" in open_drawer_rule, "details.source-drawer[open] must scroll its overflow (B7)"
    assert "overflow-x: auto" in open_drawer_rule, (
        "details.source-drawer[open] must allow horizontal scrolling of source overflow (B7 follow-up)"
    )
    drawer_open_header = rules_by_selector.get("details.source-drawer[open] .listing-header")
    assert drawer_open_header is not None, "Expanded source drawer must pin its listing header (#24 follow-up)"
    assert "position: sticky" in drawer_open_header, (
        "Expanded source drawer header must stay pinned while content scrolls (#24 follow-up)"
    )
    fold_source_pre_rule = rules_by_selector.get("details.source-drawer:has(details.docstring-fold) pre")
    assert fold_source_pre_rule is not None, (
        "Source drawers with a docstring fold must keep source horizontal scrolling enabled"
    )
    assert "overflow: visible" in fold_source_pre_rule, (
        "Source drawers with a docstring fold must let the drawer scroll horizontally as one contiguous listing (B7 follow-up)"
    )
    source_overflow_rules = [
        body
        for selector, body in rules
        if "source-drawer" in selector and ("listingblock" in selector or "source-content" in selector)
    ]
    assert source_overflow_rules, "Source drawers must not clip source overflow at intermediate containers"
    assert any("overflow: visible" in body for body in source_overflow_rules), (
        "Source drawers must let the open drawer scroll source overflow as one contiguous listing"
    )

    collapsed_doc_rule = rules_by_selector.get("details.source-drawer details.docstring-fold")
    assert collapsed_doc_rule is not None, "Missing collapsed-docstring fold rule (#24 follow-up)"
    assert "min-height: 1.5em" in collapsed_doc_rule, "Collapsed docstring box must be a single line tall (#24 follow-up)"
    assert "background: var(--bg-surface-subtle)" in collapsed_doc_rule, (
        "Collapsed docstring box must use the subtle docstring background (#24 follow-up)"
    )
    assert "var(--border-subtle)" in collapsed_doc_rule, "Collapsed docstring box must use the hairline border (#24 follow-up)"

    open_doc_rule = rules_by_selector.get("details.source-drawer details.docstring-fold[open]")
    assert open_doc_rule is not None, "Missing expanded-docstring fold rule (#24 follow-up)"
    assert "background: var(--bg-surface-subtle)" in open_doc_rule, (
        "Expanded docstring must use the subtle docstring background (#24 follow-up)"
    )
    assert "var(--border-subtle)" in open_doc_rule, "Expanded docstring must use the hairline border (#24 follow-up)"

    assert ".theme-toggle" in rules_by_selector, "Missing .theme-toggle rule"
    toggle_rule = rules_by_selector[".theme-toggle"]
    assert "var(--border-color)" in toggle_rule, ".theme-toggle must use var(--border-color)"


def test_source_drawer_horizontal_scroll_spans_full_source_width() -> None:
    """Source drawers must scroll horizontally as one contiguous source listing.

    The open source drawer owns the horizontal scroll of source overflow; every
    intermediate source container must let overflow through instead of becoming its
    own scroll box. The listing template nests the source ``<pre>`` inside
    ``<figure class="listingblock"> > <div class="listing-content">``, so the
    drawer-scoped overflow reset has to reach that nested ``pre`` through
    descendant selectors. A child-combinator selector would miss the nested source
    and leave the bare ``pre`` scrolling independently, so the listing would never
    extend to the full source-code width while scrolling.
    """
    css = _read_css()
    rules = _extract_css_rules(css)
    by_selector = _rules_by_selector(css)

    open_drawer = by_selector.get("details.source-drawer[open]")
    assert open_drawer is not None, "Missing details.source-drawer[open] rule"
    assert "overflow-x: auto" in open_drawer, "details.source-drawer[open] must scroll source overflow horizontally"

    source_overflow = [
        (selector, body)
        for selector, body in rules
        if "source-drawer" in selector and ("listingblock" in selector or "source-content" in selector or "pre" in selector)
    ]
    assert source_overflow, "Source drawers must not clip source overflow at intermediate containers"
    assert any("overflow: visible" in body for _, body in source_overflow), (
        "Source drawers must let the open drawer scroll source overflow as one contiguous listing"
    )

    nested_source_overflow = [
        (selector, body)
        for selector, body in source_overflow
        if any(part.strip() == "details.source-drawer pre" for part in selector.split(","))
    ]
    assert nested_source_overflow, (
        "Source drawers must reset overflow on the descendant source <pre> so the open drawer is the scroll surface"
    )
    assert any("overflow: visible" in body for _, body in nested_source_overflow), (
        "Source drawers must let the open drawer scroll source overflow as one contiguous listing"
    )


def test_source_drawer_listing_header_is_drawer_scoped() -> None:
    """Source drawers must hide the listing header uniformly, not per docstring fold.

    The listing header row (title, language badge, copy) is source-drawer chrome, so its
    suppression must be scoped to the source drawer itself. Keying it off
    ``details.docstring-fold`` tied rendering to whether the source docstring collapsed,
    which made source drawers render differently depending on member docstring length.
    """
    css = _read_css()
    rules = _extract_css_rules(css)
    by_selector = _rules_by_selector(css)

    header_rule = by_selector.get("details.source-drawer .listing-header")
    assert header_rule is not None, "Source drawers must own their listing-header visibility"
    assert "display: none" in header_rule, "Source drawer listing header must be hidden"

    fold_scoped_header_rules = [
        selector for selector, _ in rules if ":has(details.docstring-fold)" in selector and ".listing-header" in selector
    ]
    assert not fold_scoped_header_rules, "Source drawer listing header must not be conditional on a docstring fold"


def test_right_toc_sidebar_is_sticky():
    """B1: the right-hand TOC must stay in view while the page scrolls."""
    css = _read_css()
    rules = _extract_css_rules(css)
    rules_by_selector = {sel: body for sel, body in rules}

    assert "#golem-sidebar-right" in rules_by_selector, "Missing #golem-sidebar-right rule"
    rule = rules_by_selector["#golem-sidebar-right"]
    assert "position: sticky" in rule, "#golem-sidebar-right must be sticky (B1)"
    assert "overflow-y: auto" in rule, "#golem-sidebar-right must scroll its own TOC overflow (B1)"
    assert "max-height" in rule or "height: 100vh" in rule, "#golem-sidebar-right must be height-bounded (B1)"

    # Sticky only takes effect once the flex item stops stretching; without this
    # the TOC still scrolls away.
    assert "align-self: flex-start" in rule, "#golem-sidebar-right needs align-self to allow sticky (B1)"

    sidebars = {sel: body for sel, body in rules if sel.startswith("#golem-sidebar-")}
    assert any("position: sticky" in body for body in sidebars.values()), "no golem sidebar is sticky"


def test_content_sidebar_and_right_toc_share_sticky_offset():
    """B0a/B1: both sticky panels must pin to the same offset.

    `#golem-header` is not sticky, so both pin to the viewport top; a mismatch
    would visibly separate the TOC from a content sidebar.
    """
    css = _read_css()
    rules = _extract_css_rules(css)
    rules_by_selector = {sel: body for sel, body in rules}

    toc_rule = rules_by_selector.get("#golem-sidebar-right")
    content_rule = rules_by_selector.get(".sidebar-content")
    assert toc_rule is not None, "Missing #golem-sidebar-right rule"
    assert content_rule is not None, "Missing .sidebar-content rule"

    def _offset(rule: str) -> str | None:
        for prop in rule.split(";"):
            name, _, value = prop.partition(":")
            if name.strip() == "top":
                return value.strip()
        return None

    assert _offset(toc_rule) == _offset(content_rule), (
        f"#golem-sidebar-right and .sidebar-content must share a sticky 'top' offset, "
        f"got {_offset(toc_rule)!r} and {_offset(content_rule)!r}"
    )


def _nested_media_rules(css_text: str, media_fragment: str) -> list[tuple[str, str]]:
    """Return the rules nested inside @media blocks whose query contains *media_fragment*."""
    nested: list[tuple[str, str]] = []
    for selector, body in _extract_css_rules(css_text):
        if selector.startswith("@media") and media_fragment in selector:
            nested.extend(_extract_css_rules(body))
    return nested


def _rules_by_selector(css_text: str) -> dict[str, str]:
    """Map every individual selector (comma lists split) to its declaration block."""
    by_selector: dict[str, str] = {}
    for selector, body in _extract_css_rules(css_text):
        for part in selector.split(","):
            part = part.strip()
            if part:
                by_selector[part] = body
    return by_selector


def test_class_multi_grid_subgrid_display_contents():
    """B11: doc-grid is a normal block at narrow viewports, a two-column grid at 1400px+.

    Below 1400px the doc-card is a contained block (not a grid container), so
    .doc-grid flows as an ordinary block. At 1400px+ .doc-grid becomes a CSS grid
    with prose-column and sidebar-track as direct grid items.
    """
    css = _read_css()

    base: dict[str, str] = {}
    wide: dict[str, str] = {}
    for selector, body in _extract_css_rules(css):
        for part in selector.split(","):
            part = part.strip()
            if part == ".doc-grid":
                base[part] = body
    for selector, body in _nested_media_rules(css, "min-width: 1400"):
        for part in selector.split(","):
            part = part.strip()
            if part == ".doc-grid":
                wide[part] = body

    assert ".doc-grid" in base, "Missing base .doc-grid rule (B11)"
    assert "display: block" in base[".doc-grid"], ".doc-grid must flow as a normal block at narrow viewports (B11)"
    assert ".doc-grid" in wide, "Missing 1400px+ .doc-grid rule (B11)"
    assert "display: grid" in wide[".doc-grid"], ".doc-grid must become a CSS grid at 1400px+ (B11)"


def test_doc_card_uniform_heading_sizes():
    """B3: API pages convey hierarchy by nesting, so headings must share one size.

    The uniform rule must out-specify the per-level prose rules (`#golem-content
    h2`), which are id-scoped; a plain class selector would lose the cascade.
    """
    css = _read_css()
    rules = _extract_css_rules(css)
    rules_by_selector = {sel: body for sel, body in rules}

    heading_rules = {sel: body for sel, body in rules if ".doc-card" in sel and re.search(r"\bh[234]\b", sel)}
    assert heading_rules, "Missing heading rules scoped to .doc-card (B3)"

    sizes: set[str] = set()
    for selector, body in heading_rules.items():
        assert "#golem-content" in selector, (
            f"{selector} lacks id scoping, so #golem-content h2/h3/h4 would win the cascade (B3)"
        )
        for prop in body.split(";"):
            name, _, value = prop.partition(":")
            if name.strip() == "font-size":
                sizes.add(value.strip())
    assert len(sizes) == 1, f"headings inside .doc-card must be uniformly sized, got {sorted(sizes)} (B3)"

    # Prose pages keep their variable per-level sizes.
    for level in ("h1", "h2", "h3", "h4"):
        assert f"#golem-content {level}" in rules_by_selector, f"prose {level} rule must survive"


def test_content_column_containment():
    """B4: grid/flex children need min-width:0 or they overflow their column."""
    css = _read_css()
    rules_by_selector = {sel: body for sel, body in _extract_css_rules(css)}

    assert "#golem-content" in rules_by_selector, "Missing #golem-content rule"
    assert "min-width: 0" in rules_by_selector["#golem-content"], "#golem-content must set min-width: 0 (B4)"

    for selector in (".prose-column", ".doc-content-stream"):
        if selector in rules_by_selector:
            assert "min-width: 0" in rules_by_selector[selector], f"{selector} must set min-width: 0 (B4)"


def test_sidebar_returns_to_main_column_when_narrow():
    """B6: content sidebars fall back into the main column on narrow viewports."""
    css = _read_css()
    sidebar_rules = {sel: body for sel, body in _nested_media_rules(css, "max-width") if ".sidebar-track" in sel}
    assert sidebar_rules, "Missing a max-width media rule repositioning .sidebar-track (B6)"
    for selector, body in sidebar_rules.items():
        assert "position: static" in body, f"{selector} must return the sidebar to the main column (B6)"


def test_member_card_keeps_only_rail_border():
    """B12: a member card wears a single left rail; nothing inside it stacks a second.

    `.member-card` is emitted by the apidoc plugin for class methods, but the
    `.signature-container` inside it also drew a `--color-primary` left accent,
    so a card showed two left borders competing with the `.doc-member` rail.
    """
    css = _read_css()
    rules = _extract_css_rules(css)
    by_selector = _rules_by_selector(css)

    assert ".member-card" in by_selector, "Missing .member-card rule (B12)"
    rail = by_selector[".member-card"]
    assert "var(--border-rail)" in rail, ".member-card rail must use var(--border-rail) (B12)"

    inner = {sel: body for sel, body in rules if ".member-card .signature-container" in sel}
    assert inner, "Missing .member-card .signature-container rule (B12)"
    for selector, body in inner.items():
        assert "var(--color-primary)" not in body, (
            f"{selector} must not draw a second left accent; the card rail is the only one (B12)"
        )


def test_member_card_adds_no_box_padding():
    """B13: hierarchy comes from the rail indent, never from stacked box padding."""
    css = _read_css()
    by_selector = _rules_by_selector(css)
    rule = by_selector.get(".member-card", "")
    assert rule, "Missing .member-card rule (B13)"
    assert "padding:" not in rule, ".member-card must not add box padding (B13)"
    assert "var(--rail-indent)" in rule, ".member-card must indent by the shared rail indent (B13)"


def test_class_multi_grid_children_add_no_padding():
    """B13: grid children are aligned by the grid gap, not per-child padding.

    The base .doc-grid and .prose-column rules must not add padding at narrow
    viewports; padding is only added inside the 1400px+ media rule.
    """
    css = _read_css()
    by_selector = _rules_by_selector(css)
    for selector in (".doc-grid", ".prose-column"):
        rule = by_selector.get(selector)
        assert rule is not None, f"Missing {selector} rule (B13)"
        assert "padding" not in rule, f"{selector} must not add padding at base (B13)"


def test_split_row_grid_makes_columns_the_grid_items():
    """B0: sidebar-content must be sticky and prose-column must contain its width."""
    css = _read_css()
    by_selector = _rules_by_selector(css)

    # .split-row > .content is kept for backwards compat but the real layout uses
    # .doc-card / .doc-grid / .sidebar-track / .sidebar-content
    assert ".split-row > .content" in by_selector, "Missing .split-row > .content rule (B0)"
    assert "display: contents" in by_selector[".split-row > .content"], (
        ".split-row > .content must be transparent so the columns are the grid items (B0)"
    )

    # .prose-column carries min-width: 0 so it can shrink inside the grid column
    assert ".prose-column" in by_selector, "Missing .prose-column rule (B0/B4)"
    assert "min-width: 0" in by_selector[".prose-column"], ".prose-column must set min-width: 0 (B4)"

    # .sidebar-content is the sticky inner panel
    assert ".sidebar-content" in by_selector, "Missing .sidebar-content rule (B0)"
    assert "top: var(--sticky-top)" in by_selector[".sidebar-content"], ".sidebar-content must pin to --sticky-top (B0)"


def test_nav_visibility_4state_ladder():
    """B8: the in-page nav appears, dips, then reappears — CSS-only.

    The ladder must never reference a config-driven class: visibility is decided
    purely by breakpoint and the presence of a content sidebar.
    """
    css = _read_css()
    rules = _extract_css_rules(css)
    by_selector = _rules_by_selector(css)

    # State 1 — narrowest viewports: hidden.
    base = by_selector.get("#golem-sidebar-right", "")
    assert "display: none" in base, "#golem-sidebar-right must be hidden by default (B8)"

    # State 2 — at Tier 3 (1080px) it appears regardless of sidebars.
    state2 = {sel: body for sel, body in _nested_media_rules(css, "min-width: 1080") if "golem-sidebar-right" in sel}
    assert state2, "Missing a min-width:1080 media rule showing the nav (B8)"
    for selector, body in state2.items():
        assert "display: block" in body or "display: flex" in body, f"{selector} must show the nav (B8)"

    # State 3 — Tier 4 (1400px): only when a content sidebar competes for the space.
    state3 = {sel: body for sel, body in _nested_media_rules(css, "min-width: 1400") if "golem-sidebar-right" in sel}
    assert state3, "Missing a min-width:1400 media rule for the sidebar-present dip (B8)"
    for selector, body in state3.items():
        assert ":has(.sidebar-track)" in selector, f"{selector} must be conditional on a content sidebar (B8)"
        assert "display: none" in body, f"{selector} must hide the nav when a sidebar is present (B8)"

    # State 4 — Tier 5 (1720px): widest viewport: it returns even with sidebars present.
    state4 = {sel: body for sel, body in _nested_media_rules(css, "min-width: 1720") if "golem-sidebar-right" in sel}
    assert state4, "Missing a min-width:1720 media rule restoring the nav (B8)"
    for selector, body in state4.items():
        assert ":has(.sidebar-track)" in selector, f"{selector} must out-specify the State 3 rule (B8)"
        assert "display: block" in body or "display: flex" in body, f"{selector} must show the nav (B8)"

    # Flag-independence: no visibility rule may key off the B10 position class.
    # (The position rule itself is covered by the B9/B10 test.)
    visibility_rules = [
        (selector, body)
        for selector, body in rules
        if "golem-sidebar-right" in selector and (selector.startswith("@media") or "display" in body)
    ]
    for selector, body in visibility_rules:
        assert "nav-flush-right" not in selector, "visibility must never depend on the position flag (B8/B10)"


def test_nav_position_adjacent_by_default_with_flush_right_opt_in():
    """B9/B10: the nav hugs the main column by default; flush-right is opt-in.

    The escape hatch may only move the nav — it must never touch its visibility.
    """
    css = _read_css()
    rules = _extract_css_rules(css)

    for selector, body in rules:
        if selector.strip() == "#golem-sidebar-right" and selector.startswith("#golem-sidebar-right"):
            assert "margin-left: auto" not in body, "the default nav position must be adjacent (B9)"

    flush = {sel: body for sel, body in rules if "nav-flush-right" in sel}
    assert flush, "Missing a .nav-flush-right rule (B10)"
    for selector, body in flush.items():
        assert "margin-left: auto" in body, f"{selector} must push the nav flush right (B10)"
        assert "display" not in body, f"{selector} must never affect visibility (B10)"


def test_source_drawer_rotating_chevron_css():
    """#24: the drawer chevron rotates when open (CSS exists and is reversible)."""
    css = _read_css()
    rules = _extract_css_rules(css)
    rules_by_selector = {sel: body for sel, body in rules}
    assert "details.source-drawer" in rules_by_selector, "Missing details.source-drawer rule (#24)"
    open_rule = rules_by_selector.get("details.source-drawer[open] > summary::before")
    assert open_rule is not None, "Missing chevron rotation rule for the open drawer (#24)"
    assert "rotate(45deg)" in open_rule, "Open-drawer chevron must rotate 90 degrees (#24)"
    closed_rule = rules_by_selector.get("details.source-drawer > summary::before")
    assert closed_rule is not None and "rotate(-45deg)" in closed_rule, "Closed-drawer chevron must exist (#24)"
    drawer_summary_marker_standard = rules_by_selector.get("details.source-drawer > summary::marker")
    assert drawer_summary_marker_standard is not None and "display: none" in drawer_summary_marker_standard, (
        "Standard details disclosure markers must be hidden for the source drawer (#24)"
    )


def test_source_drawer_open_state_header_pinned() -> None:
    """#24 follow-up: an open source drawer pins its header while content scrolls.

    The expanded drawer scrolls its content (``max-height`` + ``overflow-y``); the
    source drawer's open-state header ("View source") must stay pinned so it does not
    scroll out of sight.
    """
    css = _read_css()
    rules = _extract_css_rules(css)
    rules_by_selector = {sel: body for sel, body in rules}

    open_summary = rules_by_selector.get("details.source-drawer[open] > summary")
    assert open_summary is not None, "Expanded source drawer must pin its 'View source' header while scrolling"
    assert "position: sticky" in open_summary, "Expanded source drawer header must stay pinned while content scrolls"
    assert "left: 0" in open_summary, "Expanded source drawer header must pin horizontally while source scrolls"
    assert "background: var(--bg-surface)" in open_summary, (
        "Expanded source drawer header must carry an opaque background so scrolled source cannot overlap the pinned label"
    )

    open_listing_header = rules_by_selector.get("details.source-drawer[open] .listing-header")
    assert open_listing_header is not None, "Expanded source drawer must pin its listing header (#24 follow-up)"
    assert "position: sticky" in open_listing_header, "Expanded source drawer listing header must stay pinned (#24 follow-up)"
    assert "left: 0" in open_listing_header, (
        "Expanded source drawer listing header must pin horizontally while content scrolls (#24 follow-up)"
    )


def test_source_docstring_fold_toggle_css() -> None:
    """#24 follow-up: the in-place docstring fold is a native nested details element."""
    css = _read_css()
    rules = _extract_css_rules(css)
    rules_by_selector = {sel: body for sel, body in rules}

    collapsed_fold = rules_by_selector.get("details.source-drawer details.docstring-fold")
    assert collapsed_fold is not None, "Missing collapsed-docstring fold rule (#24 follow-up)"
    assert "min-height: 1.5em" in collapsed_fold, "Collapsed docstring box must be a single line tall (#24 follow-up)"
    assert "background: var(--bg-surface-subtle)" in collapsed_fold, (
        "Collapsed docstring box must use the subtle docstring background (#24 follow-up)"
    )
    assert "var(--border-subtle)" in collapsed_fold, "Collapsed docstring box must use the hairline border (#24 follow-up)"

    collapsed_summary = rules_by_selector.get("details.source-drawer details.docstring-fold > summary")
    assert collapsed_summary is not None, "Missing collapsed-docstring fold summary rule (#24 follow-up)"
    assert "cursor: pointer" in collapsed_summary, "Collapsed docstring summary must be a pointer affordance"

    collapsed_summary_marker = rules_by_selector.get(
        "details.source-drawer details.docstring-fold > summary::-webkit-details-marker"
    )
    assert collapsed_summary_marker is not None and "display: none" in collapsed_summary_marker, (
        "Native details disclosure markers must be hidden for the docstring fold (#24 follow-up)"
    )
    assert "list-style: none" in collapsed_summary, (
        "Docstring fold summary must suppress list markers so only the state-driven chevron renders"
    )
    assert "padding-left: var(--space-md)" in collapsed_summary, (
        "Docstring fold summary must indent to align with the listing first line (#24 follow-up)"
    )
    assert "position: sticky" in collapsed_summary, "Docstring fold summary must pin within the source drawer scroll surface"
    assert "left: 0" in collapsed_summary, "Docstring fold summary must pin horizontally while source scrolls"

    collapsed_summary_marker_standard = rules_by_selector.get("details.source-drawer details.docstring-fold > summary::marker")
    assert collapsed_summary_marker_standard is not None and "display: none" in collapsed_summary_marker_standard, (
        "Standard details disclosure markers must be hidden for the docstring fold (#24 follow-up)"
    )

    collapsed_summary_chevron = rules_by_selector.get("details.source-drawer details.docstring-fold > summary::before")
    assert collapsed_summary_chevron is not None and "rotate(-45deg)" in collapsed_summary_chevron, (
        "Collapsed docstring fold must use the state-driven chevron (#24 follow-up)"
    )

    open_fold_summary_chevron = rules_by_selector.get("details.source-drawer details.docstring-fold[open] > summary::before")
    assert open_fold_summary_chevron is not None and "rotate(45deg)" in open_fold_summary_chevron, (
        "Expanded docstring fold chevron must rotate 90 degrees (#24 follow-up)"
    )

    fold_summary_hover = rules_by_selector.get("details.source-drawer details.docstring-fold > summary:hover")
    assert fold_summary_hover is not None, "Missing docstring fold summary hover rule (#24 follow-up)"
    assert "var(--bg-surface-subtle)" in fold_summary_hover, (
        "Docstring fold summary hover must use the docstring background (#24 follow-up)"
    )
    assert "color-mix" in fold_summary_hover, (
        "Docstring fold summary hover must mix the primary token for emphasis (#24 follow-up)"
    )

    open_fold = rules_by_selector.get("details.source-drawer details.docstring-fold[open]")
    assert open_fold is not None, "Missing expanded-docstring fold rule (#24 follow-up)"
    assert "background: var(--bg-surface-subtle)" in open_fold, (
        "Expanded docstring fold must use the subtle docstring background (#24 follow-up)"
    )


def test_source_docstring_fold_script() -> None:
    """#24 follow-up: the in-place docstring fold relies on native details toggling."""
    content = SKELETON_PATH.read_text(encoding="utf-8")
    assert "docstring" not in content, "Skeleton must not toggle the docstring state via JS"
    assert "docstring-marker" not in content, "Skeleton must not toggle the removed docstring marker listing via JS"


def test_semantic_modifier_pill_rules():
    """#20: pill styling is fully token-driven (no raw hex in variant rules)."""
    css = _read_css()
    rules = _extract_css_rules(css)
    rules_by_selector = {sel: body for sel, body in rules}

    assert ".pill" in rules_by_selector, "Missing .pill base rule (#20)"
    base = rules_by_selector[".pill"]
    for token in ("var(--font-mono)", "var(--badge-font-size)", "var(--badge-font-weight)", "var(--badge-radius)"):
        assert token in base, f".pill must use {token} (#20)"
    assert "text-transform: uppercase" in base, ".pill must uppercase its label (#20)"

    for variant in ("runtime", "async", "baseline", "deprecated", "experimental"):
        selector = f".pill-{variant}"
        assert selector in rules_by_selector, f"Missing {selector} rule (#20)"
        rule = rules_by_selector[selector]
        assert "var(--pill-" in rule, f"{selector} must consume --pill-* tokens (#20)"
        assert "#" not in rule, f"{selector} must not use raw hex values (#20)"

    assert "cursor: help" in rules_by_selector[".pill-deprecated"], "Deprecated pill must be marked as a tooltip (#20)"


def test_semantic_modifier_pill_contrast_aa():
    """#20: every pill keeps WCAG AA 4.5:1 contrast in light and dark themes."""
    css = _read_css()
    root_tokens = _extract_root_tokens(css)
    dark_tokens = _extract_dark_tokens(css)
    media_dark_tokens = _extract_media_dark_tokens(css)

    variants = ("runtime", "async", "baseline", "deprecated", "experimental")
    token_maps = {
        "light": root_tokens,
        "data-theme=dark": dark_tokens,
        "prefers-color-scheme": media_dark_tokens,
    }
    for variant in variants:
        for theme_name, token_map in token_maps.items():
            bg_token = token_map.get(f"--pill-{variant}-bg")
            color_token = token_map.get(f"--pill-{variant}-color")
            if not bg_token or not color_token:
                continue
            bg = _resolve_color(bg_token, token_map)
            fg = _resolve_color(color_token, token_map)
            ratio = _contrast_ratio(bg, fg)
            assert ratio >= 4.5, f".pill-{variant} {theme_name} contrast {ratio:.2f}:1 is below 4.5:1 (#20)"


def test_kbd_shortcut_hint_in_theme_toggle():
    """#30: the theme toggle carries a <kbd> hint, and the keydown handler is guarded.

    Per §5.6 the scope is the `t` shortcut only — `/`, `s`, `?`, `e` have no
    target UI in golem yet.
    """
    skeleton_text = SKELETON_PATH.read_text(encoding="utf-8")

    kbd_hint = '<kbd class="kbd-shortcut" aria-hidden="true">t</kbd>'
    assert kbd_hint in skeleton_text, "Missing kbd hint in skeleton.pt (#30)"
    assert 'aria-keyshortcuts="t"' in skeleton_text, "theme toggle must expose the shortcut via aria-keyshortcuts (#30)"
    toggle_idx = skeleton_text.find('id="golem-theme-toggle"')
    kbd_idx = skeleton_text.find(kbd_hint)
    button_end = skeleton_text.find("</button>", toggle_idx)
    assert toggle_idx != -1 and button_end != -1, "Missing theme toggle button in skeleton.pt (#30)"
    assert toggle_idx < kbd_idx < button_end, "the kbd hint must live inside the theme toggle button (#30)"

    # The handler must ignore keystrokes aimed at form fields.
    assert "keydown" in skeleton_text, "Missing keydown handler in skeleton.pt (#30)"
    for guard in ("INPUT", "TEXTAREA", "SELECT", "isContentEditable"):
        assert guard in skeleton_text, f"keydown handler must guard against {guard} (#30)"


def test_kbd_shortcut_raised_key_styling():
    """#30: kbd.kbd-shortcut is a raised key built from design tokens."""
    css = _read_css()
    rules = _extract_css_rules(css)
    rules_by_selector = {sel: body for sel, body in rules}

    assert "kbd.kbd-shortcut" in rules_by_selector, "Missing kbd.kbd-shortcut rule (#30)"
    rule = rules_by_selector["kbd.kbd-shortcut"]
    for token in ("var(--font-mono)", "var(--bg-surface-subtle)", "var(--border-subtle)", "var(--radius-sm)"):
        assert token in rule, f"kbd.kbd-shortcut must use {token} (#30)"
    assert "var(--color-text-muted)" in rule, "kbd.kbd-shortcut must use var(--color-text-muted) (#30)"
    assert "box-shadow" in rule, "kbd.kbd-shortcut must have raised-key box-shadow (#30)"
    assert "min-width" in rule, "kbd.kbd-shortcut must have a min-width (#30)"


def test_kbd_shortcut_contrast_aa():
    """#30: the kbd hint keeps WCAG AA text contrast in both themes."""
    css = _read_css()
    root_tokens = _extract_root_tokens(css)
    dark_tokens = _extract_dark_tokens(css)
    media_dark_tokens = _extract_media_dark_tokens(css)

    assert "--color-text-muted" in root_tokens and "--bg-surface-subtle" in root_tokens
    light_fg = _resolve_color(root_tokens["--color-text-muted"], root_tokens)
    light_bg = _resolve_color(root_tokens["--bg-surface-subtle"], root_tokens)
    light_ratio = _contrast_ratio(light_fg, light_bg)
    assert light_ratio >= 4.5, f"kbd hint light-mode contrast {light_ratio:.2f}:1 is below 4.5:1"

    for label, dark_source in (("data-theme", dark_tokens), ("prefers-color-scheme", media_dark_tokens)):
        if "--color-text-muted" in dark_source and "--bg-surface-subtle" in dark_source:
            dark_fg = _resolve_color(dark_source["--color-text-muted"], dark_source)
            dark_bg = _resolve_color(dark_source["--bg-surface-subtle"], dark_source)
            dark_ratio = _contrast_ratio(dark_fg, dark_bg)
            assert dark_ratio >= 4.5, f"kbd hint {label} dark contrast {dark_ratio:.2f}:1 is below 4.5:1"


def test_skeleton_landmarks_have_aria_labels():
    """#27 (narrowed per §5.5): landmark asides carry aria-labels for screen readers.

    Scope is aria-labels only — no explicit role= attributes are added.
    """
    skeleton_text = SKELETON_PATH.read_text(encoding="utf-8")

    assert 'aria-label="Table of contents"' in skeleton_text, "#golem-sidebar-right needs aria-label='Table of contents' (#27)"
    assert 'aria-label="Site Navigation"' in skeleton_text, "#golem-sidebar-left keeps its aria-label (#27)"

    # The skip link must be the first focusable element on the page.
    skip_idx = skeleton_text.find("golem-skip-link")
    header_idx = skeleton_text.find("golem-header")
    assert skip_idx != -1, "Missing skip link in skeleton.pt (#27)"
    assert skip_idx < header_idx, "skip link must precede the header (#27)"

    # No explicit role attributes on landmarks (implicit roles are used).
    assert 'role="complementary"' not in skeleton_text, "asides must not carry explicit role= (#27 narrowing)"
    assert 'role="navigation"' not in skeleton_text, "navs must not carry explicit role= (#27 narrowing)"


def test_skeleton_template_includes_theme_toggle():
    """Verify skeleton.pt contains the theme toggle button and anti-flicker script."""
    skeleton_text = SKELETON_PATH.read_text(encoding="utf-8")
    assert 'id="golem-theme-toggle"' in skeleton_text, "Missing id='golem-theme-toggle' in skeleton.pt"
    assert "theme-toggle" in skeleton_text, "Missing .theme-toggle class in skeleton.pt"
    assert "icon-sun" in skeleton_text, "Missing sun icon in skeleton.pt"
    assert "icon-moon" in skeleton_text, "Missing moon icon in skeleton.pt"
    assert "localStorage.getItem('golem-theme')" in skeleton_text or 'localStorage.getItem("golem-theme")' in skeleton_text, (
        "Missing localStorage theme retrieval in skeleton.pt"
    )
    assert "data-theme" in skeleton_text, "Missing data-theme attribute manipulation in skeleton.pt"


def test_showcase_page_source_and_build(tmp_path):
    """Verify showcase.adoc exists, has correct frontmatter, and compiles cleanly into HTML."""
    repo_root = Path(__file__).resolve().parent.parent
    showcase_adoc = repo_root / "docs" / "about" / "showcase.adoc"
    assert showcase_adoc.exists(), f"showcase.adoc not found at {showcase_adoc}"

    content = showcase_adoc.read_text(encoding="utf-8")
    assert "= Design System & Component Showcase" in content
    assert ":nav_order: 12" in content
    assert "glyph-c" in content
    assert "glyph-m" in content
    assert "glyph-f" in content
    assert "glyph-i" in content
    assert "glyph-t" in content
    assert "glyph-x" in content
    assert "glyph-v" in content
    assert "doc-member" in content
    assert "signature-container" in content
    assert "source-drawer" in content

    # Verify building via PageCompiler produces valid output with expected components
    from golem.config import GolemConfig
    from golem.templates import PageCompiler

    config = GolemConfig(output_dir=str(tmp_path / "dist"))
    compiler = PageCompiler(config)
    compiled_html = compiler.compile_page(
        title="Design System & Component Showcase",
        body_html='<div class="doc-member"><span class="symbol-glyph glyph-c">C</span></div>',
    )
    assert "golem-theme-toggle" in compiled_html
    assert "symbol-glyph glyph-c" in compiled_html


def test_pygments_css_manual_dark_mode():
    """Verify get_pygments_css includes explicit [data-theme='dark'] rules."""
    from golem.highlighting import get_pygments_css

    css = get_pygments_css()
    assert '[data-theme="dark"]' in css
    assert ':root:not([data-theme="light"])' in css
    assert "@media (prefers-color-scheme: dark)" in css


def test_extract_listing_views_uses_declared_language():
    """Verify extract_listing_views highlights source using the block's declared language."""
    from asciidoctrine.nodes import Listing, Text
    from golem.views import extract_listing_views

    called_languages: list[str] = []

    def mock_highlighter(code: str, lang: str) -> str:
        called_languages.append(lang)
        return f'<pre class="highlight {lang}"><code>{code}</code></pre>'

    # 1. Attribute dict 'language' key
    node_attr = Listing(
        inlines=[Text("print('hello')")],
        attributes={"views": "source", "language": "python"},
    )
    views = extract_listing_views(node_attr, highlighter=mock_highlighter)
    assert len(views) == 1
    assert views[0].id == "source"
    assert views[0].language == "python"
    assert "python" in called_languages

    # 2. Positional attribute 1 (AsciiDoc [source,python])
    called_languages.clear()
    node_pos = Listing(
        inlines=[Text("fn main() {}")],
        attributes={"views": "source", 1: "rust"},
    )
    views = extract_listing_views(node_pos, highlighter=mock_highlighter)
    assert len(views) == 1
    assert views[0].id == "source"
    assert views[0].language == "rust"
    assert "rust" in called_languages

    # 3. Positional/string attribute '1' key
    called_languages.clear()
    node_key = Listing(
        inlines=[Text('{"key": "value"}')],
        attributes={"views": "source", "1": "json"},
    )
    views = extract_listing_views(node_key, highlighter=mock_highlighter)
    assert len(views) == 1
    assert views[0].id == "source"
    assert views[0].language == "json"
    assert "json" in called_languages


def test_semantic_code_tokens_defined_in_root_and_dark():
    """Verify semantic code tokens (--code-*) are defined across :root and dark mode themes."""
    css = _read_css()
    root_tokens = _extract_root_tokens(css)
    dark_tokens = _extract_dark_tokens(css)
    media_dark_tokens = _extract_media_dark_tokens(css)

    expected_code_tokens = [
        "--code-keyword",
        "--code-function",
        "--code-type",
        "--code-class",
        "--code-string",
        "--code-number",
        "--code-comment",
        "--code-builtin",
        "--code-operator",
    ]

    for token in expected_code_tokens:
        assert token in root_tokens, f":root missing code token: {token}"
        assert token in dark_tokens, f"[data-theme='dark'] missing code token: {token}"
        assert token in media_dark_tokens, f"@media (prefers-color-scheme: dark) missing code token: {token}"

    # Verify light theme primitive mappings
    assert root_tokens["--code-keyword"] == "var(--palette-clay-700)"
    assert root_tokens["--code-function"] == "var(--palette-clay-700)"
    assert root_tokens["--code-type"] == "var(--color-symbol-t)"
    assert root_tokens["--code-class"] == "var(--color-symbol-c)"
    assert root_tokens["--code-string"] == "var(--color-note)"
    assert root_tokens["--code-number"] == "var(--color-tip)"
    assert root_tokens["--code-comment"] == "var(--color-text-muted)"
    assert root_tokens["--code-builtin"] == "var(--palette-clay-800)"
    assert root_tokens["--code-operator"] == "var(--palette-clay-700)"

    # Verify dark theme hex and token overrides
    assert dark_tokens["--code-keyword"] == "#e07a3a"
    assert dark_tokens["--code-function"] == "#d4692a"
    assert dark_tokens["--code-type"] == "var(--color-symbol-t)"
    assert dark_tokens["--code-class"] == "var(--color-symbol-c)"
    assert dark_tokens["--code-string"] == "#4a9a8a"
    assert dark_tokens["--code-number"] == "#7aaa3a"
    assert dark_tokens["--code-comment"] == "#7a5a48"
    assert dark_tokens["--code-builtin"] == "#c8a882"
    assert dark_tokens["--code-operator"] == "#e07a3a"


def test_signature_container_uses_semantic_code_tokens():
    """Verify .signature-container token classes adopt unified --code-* tokens."""
    css = _read_css()
    rules = _extract_css_rules(css)
    rules_by_selector = {sel: body for sel, body in rules}

    assert ".signature-container .sig-keyword" in rules_by_selector
    assert "var(--code-keyword)" in rules_by_selector[".signature-container .sig-keyword"]

    assert ".signature-container .sig-name" in rules_by_selector
    assert "var(--code-function)" in rules_by_selector[".signature-container .sig-name"]

    assert ".signature-container .sig-type" in rules_by_selector
    assert "var(--code-type)" in rules_by_selector[".signature-container .sig-type"]

    assert ".signature-container .sig-return" in rules_by_selector
    assert "var(--code-type)" in rules_by_selector[".signature-container .sig-return"]

    assert ".signature-container .sig-default" in rules_by_selector
    assert "var(--code-number)" in rules_by_selector[".signature-container .sig-default"]

    assert ".signature-container .sig-param" in rules_by_selector
    assert "var(--color-text)" in rules_by_selector[".signature-container .sig-param"]


def test_pygments_css_uses_semantic_code_tokens():
    """Verify Pygments highlighting CSS rules reference unified --code-* tokens."""
    from golem.highlighting import get_pygments_css

    pygments_css = get_pygments_css()
    golem_css = _read_css()

    for css_src in (pygments_css, golem_css):
        assert "var(--code-keyword)" in css_src
        assert "var(--code-function)" in css_src
        assert "var(--code-class)" in css_src
        assert "var(--code-type)" in css_src
        assert "var(--code-string)" in css_src
        assert "var(--code-number)" in css_src
        assert "var(--code-comment)" in css_src
        assert "var(--code-builtin)" in css_src
        assert "var(--code-operator)" in css_src


def test_code_blocks_preserve_indentation():
    """Verify pre and code rules preserve whitespace and indentation with tab-size 4."""
    css = _read_css()
    rules = _extract_css_rules(css)
    rules_by_selector = {sel: body for sel, body in rules}

    assert "pre" in rules_by_selector
    assert "white-space: pre" in rules_by_selector["pre"]
    assert "tab-size: 4" in rules_by_selector["pre"]

    assert "pre code" in rules_by_selector
    assert "white-space: pre" in rules_by_selector["pre code"]
    assert "tab-size: 4" in rules_by_selector["pre code"]
