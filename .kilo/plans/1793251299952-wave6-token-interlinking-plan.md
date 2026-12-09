# Wave 6 — #22 Token Interlinking Plan

## Context

Golem is a Python-native static site generator for AsciiDoc documentation. Waves 1–5 are complete:

- Wave 1: typed ASG construction (ASG nodes built directly from Griffe objects)
- Wave 2: layout (content sidebars, sticky TOC, member cards, nav ladder, etc.)
- Wave 3: #16 design tokens
- Wave 4: leaf autodoc features (glyph badges, modifier pills, source drawer, signature block, landmarks, kbd hint, heading hierarchy)
- Wave 5: #21 member cards + #17 tiered parameter disclosure

Wave 6 (interlinking) is not started. Per the reconstruction plan:

> Wave 6: #22 (token interlinking) → #18/#25 (returns/raises, type popovers) → #31 (intersphinx)

**Task selected:** #22 atomic token interlinking.

## What #22 means

Per the design research report (Principle 4: Atomic AST Token Interlinking):

> "Deconstruct every composite signature into individually clickable hyperlink tokens pointing to canonical definitions or external inventory files (`objects.inv`)."

The signature block (from #23) already emits `<span class="ast-token">` spans around each type annotation in the tokenized signature HTML (produced by `_tokenize_signature` in `api.py:662`). Token interlinking wraps those token spans in `<a href="...">` links pointing to the target symbol's documentation page.

## Current state of relevant code

### `src/golem/plugins/apidoc/core/api.py`

- `_tokenize_signature(signature)` (line 662): pure static method that HTML-escapes a signature string, walks it tracking bracket depth, and wraps each type annotation in `<span class="ast-token">TYPE</span>`. No link emission, no symbol resolution, no access to the current module context.
- `_signature_listing(signature, *, aria_label)` (line 644): builds a renamed `Listing` node (`apidoc-signature`), stores `signature_html` (from `_tokenize_signature`) and `aria-label` in node attributes. Called from `_function_node`, `_class_node`, `_attribute_node` — each of which has the Griffe object and thus its `path`.
- `_function_node`, `_class_node`, `_attribute_node`: each builds a `Section` with a signature listing + docstring nodes + optional source drawer. Each has access to the Griffe object (`func.path`, `cls.path`, `attr.path`).

### `src/golem/renderer.py`

- `render_signature_html(node)` (line 241): returns `node.attributes["signature_html"]` as-is for the `apidoc-signature` template. No link processing.

### `src/golem/plugins/apidoc/templates/html5/apidoc-signature.html`

- Renders `<div class="signature-container apidoc-signature" aria-label="..."><code>...</code></code>` with `renderer.render_signature_html(node)`.

### `src/golem/templates/default/static/css/golem.css`

- `.ast-token` styling exists (from #23 signature block work). No `.ast-token-link` or link-specific styling yet.

### `tests/test_plugin_apidoc.py`

- `test_signature_block_aria_label_and_token_spans` (line 507): asserts `<span class="ast-token">` appears in rendered output. No link assertions yet.
- No tests for interlinked tokens.

## Design decisions

1. **Scope:** Link only type annotation tokens (parameter types and return types) that resolve to documented Griffe symbols within the current package being built. External/stdlib types (`str`, `int`, `list`, `dict`, `Optional`, `Union`, etc.) remain plain `<span class="ast-token">` without links.

2. **Link target:** The `href` points to the target symbol's HTML page with a fragment anchor. Since the ASG splicing path renders symbols in-place (not to separate pages), the link target is the symbol's own section `id` on the same page when the symbol is documented on the current page, otherwise a relative path to the symbol's module page. For the initial implementation, resolve to `#<slugified-symbol-name>` on the same page (in-page anchor), which covers the common case of a class referencing its own method/attribute types, plus module-level cross-references.

3. **Resolution context:** `_tokenize_signature` needs access to a symbol-resolution map (type name → anchor/fragment). This map is built from the Griffe object being documented (its members and their paths/names). It is threaded through `_signature_listing` → `_tokenize_signature`.

4. **Backward compatibility:** When no resolution map is provided (or a type name doesn't resolve), emit the existing plain `<span class="ast-token">` without a link — byte-identical to current output for non-linked cases.

5. **CSS:** Add `.ast-token-link` styling (color token, underline on hover) in `golem.css`. Keep `.ast-token` unchanged for non-linked tokens.

## Implementation tasks

### Task 1 — Thread a symbol→anchor resolution map through signature listing

**Files:** `src/golem/plugins/apidoc/core/api.py`

- Add a parameter `link_map: dict[str, str] | None = None` to `_signature_listing` (key = type name as it appears in the signature, value = fragment anchor like `#symbol-name`).
- Pass `link_map` through to `_tokenize_signature(signature, link_map=link_map)`.
- In `_tokenize_signature`, when a type name resolves in `link_map`, wrap the token in `<a href="{anchor}"><span class="ast-token ast-token-link">{type_name}</span></a>`; otherwise emit the existing plain `<span class="ast-token">`.

### Task 2 — Build the link map from each Griffe object

**Files:** `src/golem/plugins/apidoc/core/api.py`

- Add a helper `_build_link_map(obj) -> dict[str, str]` that walks a Griffe object's members (functions, attributes, nested classes) and maps each member's short name to `#<slugified-name>`.
- In `_function_node`, `_class_node`, `_attribute_node`: build the link map from the current object and pass it to `_signature_listing`.

### Task 3 — Add CSS for linked tokens

**Files:** `src/golem/templates/default/static/css/golem.css`

- Add `.ast-token-link` rule using existing design tokens (color, no raw hex). Add hover/focus underline.

### Task 4 — Tests

**Files:** `tests/test_plugin_apidoc.py`

- Red: test that a parameter type token resolving to a documented symbol renders `<a href="#..."><span class="ast-token ast-token-link">...</span></a>`.
- Red: test that an unresolvable/stdlib type renders the existing plain `<span class="ast-token">` (no link).
- Green: implement the above.
- Run full `tests/test_plugin_apidoc.py` + `tests/test_design_tokens.py` to confirm no regressions.

### Task 5 — Lint/typecheck/commit

- `ruff check src tests`, `ruff format --check src tests`, `mypy src tests`.
- Commit on `reconstruction-plan` branch.

## Validation

- `python -m pytest tests/test_plugin_apidoc.py tests/test_design_tokens.py -q` — all green.
- `ruff check src tests` and `ruff format --check src tests` — clean.
- `mypy src tests` — only pre-existing `asciidoctype` missing-stubs errors, no new errors.

## Risks & open questions

- **Link map granularity:** The initial implementation uses same-page fragment anchors (`#name`). Cross-page links (e.g. a type from another module) require knowing the target module's output HTML path and the current page's relative position. Marked out of scope for #22 — deferred to #31 (intersphinx) or a follow-up.
- **Name collisions:** Two members with the same short name in different scopes collide in the link map. Mitigation: map only direct children of the current object; collisions within one scope are unlikely for documented symbols.
- **`ast-token` already rendered:** The signature HTML is pre-computed in `_tokenize_signature` and stored as a string attribute. The link map must be available at tokenization time, not render time.

## Out of scope

- #18 returns/raises popovers (requires #22)
- #25 type popovers (widest fan-in, requires #22)
- #31 intersphinx inventory (requires #22)
- Cross-page hyperlinks to other modules' symbols
- External `objects.inv` intersphinx loading
