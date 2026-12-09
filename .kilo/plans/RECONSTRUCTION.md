# Golem — Reconstruction & Execution Plan (post data-loss)

Baseline status at HEAD `b2279b5` (2026-09-26), reconstructed from issue bodies,
issue comments, `git` provenance, and the `asciidoctype`/`asciidoctrine` upstreams.
Execution resumed on `reconstruction-plan` on 2026-10-12; current progress is below.
This document moved from the repo root to `.kilo/plans/` on 2026-10-15 so both
tracking documents live in one place.

---

## Execution status (2026-10-15)

**Waves 1-5 are complete; remaining Waves 6-8 are specified.** Wave 3 and Wave 4
landed on 2026-10-15 on branch `reconstruction-plan`; the running record is
`.kilo/plans/1792047062509-reconstruction-plan.md` and
`.kilo/plans/1792091844188-wave3-wave4-plan.md`.

- **Wave 1:** typed ASG construction from Griffe in `AsciiDocApi.get_asg_nodes()`
  (A1), apidoc Chameleon templates registered at plugin import (A2/A3), staleness
  tracker extension (A3′), class example restored (A4), methods nested in classes
  (A5/A6).
- **Wave 2:** derived example sidebars and the `.split-row` layout (B0a), sticky TOC
  (B1/B2′), uniform class-grid headings (B3), column containment (B4), collapsed
  source drawers (B7), the CSS-only 4-state nav visibility ladder (B8), adjacent-by-
  default nav position with the `flush_right_nav` opt-in (B9/B10), the `.member-card`
  rail (B12/B13), and the `.table-scroll` overflow container for wide tables (B5,
  `d1b4e88`). Session 2 checkpoint `03099f7`; B5 `d1b4e88`.
- **Wave 3 — #16 (`1189335`):** the last token category (`--badge-radius` /
  `-font-size` / `-font-weight`) added to `:root` and consumed by `.symbol-glyph`;
  `--badge-radius: var(--radius-full)` per Decision #4 (glyph badges are pill-shaped).
  All other #16 acceptance criteria verified. Issue closed.
- **Wave 4:** #27 landmark aria-labels (`2f8470a`); #30 `<kbd class="kbd-shortcut">t</kbd>`
  hint + guarded keydown theme shortcut (`d8b596f`); #23 `aria-label="Method signature"`
  on the signature container (`2fd0886`); #19 glyph badges C/M/F/I/T/X/V in a
  `.doc-title-row` (`d4381d4`); #20 semantic modifier pills — Async / Constructor /
  classmethod / staticmethod / abstract plus Stable vN+ / Deprecated / Experimental
  (`7d09334`); #24 collapsed source drawers under every function/method (`79fe020`);
  #28 heading hierarchy verified and closed. Implementation notes worth knowing:
  Griffe's `.labels`/`.decorators` raise for decorators imported from outside the
  loaded collection (e.g. `@dataclass`), so glyph/pill classification is alias-safe
  (bases + decorator names with a source-text fallback); `@property` members are
  modeled as Attributes by Griffe and render as attribute-list rows, so the property
  pill is intentionally not emitted (noted on #20); pills share the single
  `asciidocstring.parse()` result with the docstring block builder.
- **Suite:** 628 passed, 2 xfailed, full `tests/`; `ruff check`/`format` clean;
  `mypy src tests` reports only the pre-existing repo-wide `asciidoctype`
  missing-stubs errors. Fixed one pre-existing test-isolation defect: tests that mock
  `importlib.metadata.entry_points` now also invalidate `golem.plugins`
  `_CACHED_ENTRY_POINTS` (order-dependent failure of
  `test_source_links_registered_via_plugin_manager`).
- **E2E:** `golem build --clean` — 62 pages, zero failures. Clean-build time
  **measured 2026-10-15 at ~1150s, down from ~1000s**; this direct measurement
  supersedes the earlier ~5-minute attribution in §2.1/§5.9 below (attribution was
  never preserved; the parse-cost diagnosis still stands).

**Methodology:** All upcoming implementation tasks across the waves use strict
**Red/Green TDD** (author failing tests first, observe red failure against
baseline/specs, implement minimal slice to turn green, then refactor and commit).

---

## 0. Provenance & how to trust this

- **Verified facts** come from: source at `HEAD`, `git log`/`merge-base` ancestry,
  issue bodies, issue *comments* (which often override the issue body — see §5),
  and the installed upstream packages.
- **Recoverable-but-unpushed** work (the lost week) is **not in this clone** by
  construction: the only history is `main` + `origin/main` and the reflog has a
  single `clone:` entry. Where a decision "isn't in the code," it may still have
  existed only in the working tree — treat absence-of-trace ≠ never-done.
- **Re-derive-from-scratch** items (marked 🎚) were real decisions whose exact
  values/choices were lost; the *behavior* is specified, the *constants* are not.

---

## 1. Confirmed-complete foundation — do not re-implement

All verified present at `HEAD`. Several carry documented divergences from the
original issue text (see §5); treat the comments as the spec of record.

| Issue | State | Note |
|---|---|---|
| #12 METAL template slots | ✅ | Six `define-slot`s; CSS extracted to `golem.css` |
| #13 `on_template_context` hook | ✅ | Hookspec + invocation; `PageContext`/`TemplateContext` |
| #14 typed ASG | ✅ | **Via thin shim**, not the original dataclasses — see §5.4 |
| #10 AST `NodeTransformer` macro splicing | ✅ | As `golem.apidoc::target[]` — see §5.3 |
| #9 init profiles | ✅ | `library`/`cli`/`paper`/`blog`, `--profile` |
| #11 build lifecycle hooks | ✅ | `on_build_start`/`on_build_finish`, `BuildResult` |
| #1 fine-grained cache invalidation | ✅ | `node_types`, `theme_templates`, `golem_mark_stale` |
| #3 source links | ✅ | Providers, SSH normalization, format templates |
| #4 nav helpers | ⚠️ | Breadcrumbs + `nav_tree_flat` only; **graph nav deferred** (§5.1) |
| #5 index & glossary | ⚠️ | Compilation done; **in-body hover popovers deferred** (§5.2) |
| #7 pure-CSS radio tabs | ✅ | `:checked` + `:has()` |

`#16` (CSS design tokens) is effectively present (`--color-primary`,
`--bg-surface*`, `--font-mono`, `--border-color`, `.glyph-*` all exist) yet the
issue is still OPEN and every dependent marks it "(resolved)." Finalize remaining
tokens (e.g. `--badge-radius`), tick acceptance criteria, and **close it** — a
bookkeeping gap, not real work.

---

## 2. In-flight architectural decisions (recovered)

These were made during the lost week and are the reason Detours A/B exist.

### 2.1 Apidoc rendering = ASG → template (not AsciiDoc → reparse)
The pipeline was being moved from "emit AsciiDoc, reparse to nodes" to
"**take ASG and render it with Chameleon templates**," keeping only lightweight
AsciiDoc *skeleton stubs* where rendered HTML is included. This was a real (if
modest) perf win.

**Confirmed bottleneck (2026-10-12):** the biggest cost is AsciiDoctrine
itself. Earley parsing degrades nonlinearly on large built pages, so removing
generated pages was mostly a win because the largest built pages stopped being
parsed — building those pages was not the expensive part. Snippet parsing and
Griffe extraction remain fast. Exact before/after attribution was not
preserved, but total clean-build time fell from just under 10 minutes to about
5 minutes for 60+ pages. Final profiling and exact hotspot attribution resume
after Wave 7 (§4.1).

### 2.2 Plugin template discovery → `register_template_directory()` (upstream)
Golem does **not** need its own registration protocol or a
`golem_template_directories()` hook. `asciidoctype 0.1.0a7` ships:

```
AsciiDoctypeRenderer.register_template_directory(path)      # classmethod
AsciiDoctypeRenderer.get_registered_template_directories()  # classmethod → list[Path]
_PLUGIN_TEMPLATE_DIRS                                        # class-level registry
```

and `__init__` already merges the registry **ahead of** custom paths and core
(`registry → custom → core`). So: **plugins call `register_template_directory()`
at import; the renderer resolves automatically.** The only Golem-side gap is the
staleness tracker (`staleness.py::_get_template_search_paths`, ~L216-258), which
must extend with `get_registered_template_directories()` — one line, closes the
incremental-rebuild half of #37.

> ⚠ `asciidoctype 0.1.0a7` is on PyPI (2026-09-12) but has **no GitHub Release**
> (releases stop at `v0.1.0a6`) and neither repo has release automation. PyPI is
> the release of record; tags/releases drift by one. Don't audit upstream via
> `gh release view` — you'll get the wrong version.

### 2.3 Table widths are already fixed upstream
`[cols="1,3,1"]` handling shipped in `asciidoctype 0.1.0a7` via `colgroup` +
`renderer.extract_col_widths()` (asciidoctype#3, closed). **Do not redo column
widths.** The Golem-side remainder is only clipping/overflow (§Detour B-B5).

---

## 3. Current-state evidence (why the detours exist)

- `src/golem/plugins/apidoc/core/formatter.py` (346 lines) still emits
  **AsciiDoc strings** and is the **sole content path**; imported at `api.py:13`.
- `api.py::get_asg_nodes()` does `render_symbol() → AsciiDoc str →
  ASGResolver().resolve_to_ast() → nodes` — the residual reparse to remove.
- `api.py` already imports `Admonition/Node/Paragraph/Text` and defines
  `ensure_absolute_levels(nodes, base_level=2)` — direct-ASG scaffolding exists
  but is only used for heading levels.
- `src/golem/plugins/apidoc/templates/` is **empty**; `register_template_directory`
  has **zero** call sites in `src/`.
- Exactly **one** `position: sticky` in all of `src/` (`#golem-sidebar-left`,
  `golem.css:659`). Absent: `.class-multi-grid`, `.member-card`, `.class-grid-row`,
  `.sidebar-column`, `.doc-rail`, `.ast-token`, sticky TOC column, `:has(`.
- `.glyph-*` badges exist in CSS (`.golem.css:1233+`) but **nothing emits them**
  (formatter emits AsciiDoc, not badge markup) — the "features not showing up"
  symptom.
- Breakpoints in use: `1100px` (hide right sidebar) and `800px` (stack, unstick).
  Right nav is currently **monotonic**: visible >1100px, hidden below.
---

## 4. The Plan — waves, in dependency order

Ordering follows the explicit `Requires`/`Prerequisites` blocks in the issue
bodies plus the two in-flight detours. **Do not start Wave 4+ until A and B are
done** — every downstream feature renders through the path they fix.

### Wave 1 — Detour A: finish the decommissioning ✅ COMPLETE

| # | Task | Status | Commit |
|---|---|---|---|
| **A1** | Delete `formatter.py`'s AsciiDoc-string emission. Build typed ASG nodes directly in `api.py` from the Griffe object. Remove the `render_symbol() -> str` path; keep only AsciiDoc *skeleton stubs* where rendered HTML is included. Target: `Griffe → ASG → template` | ✅ Green | `a9b258f` |
| **A2** | Create `src/golem/plugins/apidoc/templates/html5/` — the Chameleon templates (`apidoc-signature.html`, role-aware `section.html`) | ✅ Green | `1b4c4e8` |
| **A3** | Register them via `AsciiDoctypeRenderer.register_template_directory()` at plugin import | ✅ Green | `1b4c4e8` |
| **A3′** | `staleness.py::_get_template_search_paths()` must extend with `AsciiDoctypeRenderer.get_registered_template_directories()` | ✅ Green | `8b17e0c` |
| **A4** | Restore the **Class** example — absent in `main` and in the reference HTML | ✅ Green | `7620215` |
| **A5** | Nest **Methods inside Classes** (`.doc-card` / `.member-card` roles on section nodes, `ast-token` spans in signatures) | ✅ Green | `1b4c4e8` |
| **A6** | **Acceptance test:** `test_apidoc_renders_member_card_and_doc_card` — rendered HTML contains `doc-card`, `member-card`, `ast-token` | ✅ Green | `1b4c4e8` |

> **A4/A5 note:** `docs/examples/autodoc_reference.html` and
> `design-docs/autodoc_reference.html` are byte-identical duplicates of a
> **hand-written mock** (no `.adoc` source; nothing generates it). It is **not the
> design target** — we borrowed from it. Whatever regenerated it is lost work.

### Wave 2 — Detour B: layout *(in flight)*

> **Terminology hazard — "sidebar" means two different things.**
> Every one of the ~28 `sidebar` matches in `src/` at HEAD refers to **page chrome**:
> `#golem-sidebar-left` (site navigation) and `#golem-sidebar-right` (in-page TOC).
> Neither is a *content* sidebar. **Content sidebars — the illustrative/interactive
> column — do not exist in any form.** See B0.

#### What content sidebars are for

**Primary motivating target: <https://webmaven.github.io/wgsl-primer>** (long-form
prose). Sidebars exist to hold **illustrative code examples and interactive content
related to the surrounding prose**. That is the requirement to design against.

In apidoc pages they are emitted **most commonly for example code** — eventually
including interactive examples — but **anything illustrative** may go in a sidebar.

> The wgsl-primer layout is **not** a design target. It was whatever could be
> implemented with the existing templates without breaking them. Take the *content
> requirement* from it, not any layout value. Equally, the `420-480px` sidebar
> width in `#26`'s comment is a *proposal*, not a measurement.

| # | Task |
|---|---|
| **B0** | **Content sidebars have no emission path at all** — this is the real gate on B6-B10. Splits into **B0a** (apidoc: examples *derived* from docstrings, no authoring syntax) and **B0b** (prose: syntax undecided). See §4.0 / §4.0.1 |
| **B1** | Sticky right sidebar (TOC) — mirror `#golem-sidebar-left` (`golem.css:659`). Currently the only `sticky` in `src/` |
| **B2′** | **API pages:** sticky sidebars align with the **top of the header in the left column** (reference uses `top: 3.5rem` global-nav / `top: 4.5rem` sidebar-card) |
| **B3** | **Uniform heading sizes on API pages** — nesting already conveys hierarchy, so per-level size is redundant. **Prose pages keep variable sizes** (`golem.css:752-790`, four distinct `h1..h4` rules — do not touch) |
| **B4** | **Column containment** — classes/API objects and their headers stay inside their column (`min-width: 0` on `.prose-column`/`.doc-content-stream`) |
| **B5** | **Tables:** clipping/overflow only (`overflow-x: auto` wrapper + `min-width: 0`). **Column widths are already fixed upstream** (§2.3) — do not redo |
| **B6** | **Sidebars return to the main column when narrow** — `position: static` below ~1180px |
| **B7** | Collapsed-by-default source listings: reasonable **`max-height` + `overflow-y: auto` when expanded** |
| **B8** | **In-page nav visibility — 4-state non-monotonic ladder** (see §4.1) |
| **B9** | **Position default:** when the nav is visible and there are **no sidebars**, sit it **adjacent to the main column** (width permitting) rather than flush right, so the blank expanse is not wasted |
| **B10** | **New `nav_helpers` config flag to force flush-right** *whenever the nav is visible* — the escape hatch for mixed-layout sites where the adjacent↔flush-right flip is distracting. **Affects position only; never visibility** |
| **B11** | `.display: contents` on `.doc-card .adoc-section` / `.section-blocks` — pre-approved subgrid fix from #26's review comment |
| **B12** | **Strip non-rail left borders** to reduce visual clutter; keep only `.doc-rail` |
| **B13** | **Do not re-introduce unnecessary padding** (avoid, not fix) |

#### 4.0 B0 — sidebars cannot currently be emitted (verified)

B6-B10 all presuppose a sidebar that renders. **None can.** Verified against
`asciidoctrine 0.2.0a8` and Golem `HEAD`:

| Probe | Parses to | Golem renderer handles? |
|---|---|---|
| `[sidebar]` `====` … `====` | `Example` `{style: 'sidebar'}` | ❌ no dispatch |
| `[.sidebar]` `****` … `****` | **`Sidebar`** `{role: 'sidebar'}` | ❌ no dispatch |
| `[.aside-col]` `--` … `--` | `Open` `{role: 'aside-col'}` | ❌ no dispatch |
| `[source,python,role=sidebar]` | `Listing` `{role: 'sidebar'}` | ❌ role never inspected for layout |

`.split-row`, `.prose-column`, `.sidebar-column`, `.doc-rail`, `.member-card`,
`.sticky-sidebar-card` are **all absent from `src/`** — they exist only in the
borrowed-from mock (`docs/examples/autodoc_reference.html`), which is not a target.

So B0 is four coupled pieces, all missing: **(1)** an authoring syntax, **(2)**
renderer dispatch for `Sidebar`/`Example`/`Open` (and a role→layout check),
**(3)** the `.split-row` layout template, **(4)** the CSS. Until B0 lands there is
nothing for B6-B10 to position.

#### 4.0.1 B0a — apidoc is the common case, and it needs no authoring syntax

> **This supersedes part of B0.** The four-piece framing above assumes an authoring
> syntax is required. For the **most common apidoc case it is not** — the sidebar is
> *derived*, not written.

**Any source listing extracted from within a docstring becomes an example tied to
its object** (class, method, or function) **on that page.** No AsciiDoc author
decides; the association is a consequence of where the listing was written. So for
apidoc, B0's piece (1) **disappears** — the trigger is Griffe's docstring
structure, not markup.

The dependency already models this. `asciidocstring.DocstringExample` (in
`0.1.0a11`) carries exactly the fields needed:

```python
content: str
language: str = "python"
line_number: int = 1
is_interactive: bool = False   # >>> prompts present
attributes: dict[str, Any]
```

**But Golem consumes none of it.** Verified: `asciidocstring` appears in exactly
**one** place in `src/` — `formatter.py`, and only at lines 6, 159, 162, 190 — via
`asciidocstring.griffe_bridge.to_asciidoc(sections)`. The string
`example`/`DocstringExample` has **zero** matches across
`src/golem/plugins/apidoc/` **and** `src/golem/plugins/doctest/`.

That is the crux: `format_docstring()` flattens the whole docstring to an
AsciiDoc **string**, so examples are no longer addressable objects by the time the
pipeline holds them. They cannot be moved to a sidebar because nothing knows which
block was an example, or which object it belonged to. **This is a second,
independent reason Detour A matters** — it is not only a performance win; the
docstring→AsciiDoc→reparse round-trip is what destroys the object/example
association the sidebar layout depends on.

**Examples do render today — just in the wrong column.** `griffe_bridge.to_asciidoc`
handles `kind_value == "examples"` and emits a `[source,python]` fence inline with the
rest of the docstring. So the content is not lost; only its *column placement* and its
*typed identity* are. B0a is a relocation, not a rebuild.

**The enclosing object is already in hand — no association mechanism to invent.**
`formatter.py` threads it and then drops it: `format_class(cls)` → `format_docstring(cls.docstring, …)`, `format_function(func)` → `format_docstring(func.docstring, …)`, likewise `format_attribute(attr)` and `format_module(module)`. Each caller holds the Griffe object, so `func.path` / `cls.path` is available at the exact point the docstring is turned into a string. The association is discarded, not absent. That makes B0a narrower than §4.0 implies: keep the `DocstringExample` list out of the flattening, pass the already-held `.path` alongside it, and emit into the sidebar column. `is_interactive` is the hook for future interactive examples.

**Prose trigger: undecided.** For long-form pages the in-prose trigger was never
settled; presumed similar. Note this makes B0's pieces (1)-(4) apply to prose only —
so B0 splits into **B0a** (apidoc: derived, needs no syntax) and **B0b** (prose:
needs the syntax decision above).
**Note — caching was investigated during the lost week** (see §2.1 and §5.9).
Do not resurrect those sidequests from the issue list alone: no approach or
result survived. Where these issues have a caching dimension (#34 aggregation,
#36 DAG deps, #38 asset fingerprints — marginal; #35 none), treat them as
unmeasured until the post–Wave 7 benchmark (§5.9) says otherwise.


> **Two independent axes — do not couple them.**
> - **Visibility (B8)** — pure CSS in `golem.css`: breakpoint × sidebar-presence.
>   **Not flag-dependent, in any state.**
> - **Position (B9/B10)** — adjacent-by-default vs. forced flush-right. The **only**
>   flag-dependent axis and the **only** Python-side change (`nav_helpers.py` exposes
>   only `home_title`/`home_url` today); the flag must reach the template as a class
>   or attribute on the nav element so CSS can act on it.
>
> They share selectors, but the flag must **never** gate visibility, and no
> visibility change may reposition the nav.

#### 4.1 The B8 visibility ladder 🎚

Non-monotonic — appears, dips, reappears. Replaces today's monotonic rule
(`display:none` at 1100px):

```
State 1  — narrowest                          : HIDDEN
State 2  — ≥ BP_nav                           : APPEARS (position per B9/B10)
State 3  — ≥ BP_sticky, only IF sidebars exist: HIDDEN
State 4  — ≥ BP_wide                          : APPEARS, even with sidebars
```

- **CSS-only**, via `:has(.sidebar-column)`-style conditions — the nav stays in
  the DOM; visibility is breakpoint **and** sidebar-presence driven.
  **This ladder is entirely flag-independent.**
- **State 3 is conditional on sidebars.** A page with no sidebars goes straight
  State 2 → State 4 — no dip, since nothing competes for the right-hand space.
- **Position is a separate axis** (B9/B10). Appearing in State 2/4 means *visible*, not *adjacent* — where it sits is decided independently of whether it shows.
- **Breakpoint px values are lost** — re-derive against existing `1100px`/`800px`.
- **State 4 must be checked against four columns, not three.** At the widest
  breakpoint with sidebars present the layout carries: (1) left site nav,
  (2) main content, (3) in-page/API sidebar, (4) in-page nav. Verify the prose
  column still measures ~65–75ch. If it does not, dropping the left site nav to
  a drawer at that breakpoint is the honest trade — do not narrow the text
  column to keep all four.



### Wave 3 — #16 design tokens
Effectively complete. Tick acceptance criteria, add any missing token
(`--badge-radius`), **close it**. 12+ issues already cite it as "(resolved)."

### Wave 4 — leaf autodoc features (unblocked once A + B land)
`#19` glyph badges · `#23` signature block · `#27` landmarks *(narrowed — §5.5)* ·
`#30` kbd hint *(extended — §5.6)* · `#20` modifier pills · `#24` source drawer ·
`#28` heading hierarchy

### Wave 5 — #21 → #17 ✅ DONE

`#21` structural containment (member cards, left rail) and `#17` tiered
parameter disclosure are both implemented and verified by tests. `#21`:
`doc-card`/`member-card` roles on class/method/attribute sections, CSS rails
(`--border-rail`, `--rail-indent`), containment (`.doc-card > .doc-card`),
no box padding on `.member-card`. `#17`: required-first tables (tier 1),
optional collapsible tier (tier 2) via `Collapsible` node,
all-required/all-optional single-table handling.

### Wave 6 — interlinking — NOT STARTED
`#22` atomic token interlinking → then `#18` Returns/Raises and `#25` type
popovers (widest fan-in), then `#31` Intersphinx inventory.

### Wave 7 — composites
`#26` split-screen (needs `#21` + B1/B6) · `#29` member index (needs `#19`+`#20`).

### Wave 8 — independent / housekeeping
`#2` new theme/plugin scaffolding · `#15` plugin ordering · `#35` `TemplateContext`
TypedDict · `#34` aggregator page invalidation · `#36` Python-module DAG deps ·
`#6` i18n/RTL (RFC) · `#8` `golem ingest` · `#38` asset cache-busting

**Also:** add a `release.yml` (tag → PyPI **and** GitHub Release) so tags/releases/
PyPI cannot drift again (§2.2 note). `deploy-docs.yml` is the pattern to copy.

---

## 5. Documented divergences — comments override issue bodies

Where an issue comment states the implementation differed from the original
request, **the comment is the spec of record.**

**5.1 #4 — graph navigation deferred.** Breadcrumbs + `nav_tree_flat` shipped;
"topic and dependency graph visualization" was intentionally omitted to keep nav
helpers lightweight. Docs cover only breadcrumbs/flat trees.

**5.2 #5 — in-body hover popovers deferred.** Index/glossary *compilation* done;
"live hover definitions / popover tooltips in body text" decoupled and deferred to
later frontend autodoc/popover work.

**5.3 #10 — macro syntax changed.** Planned `golem:apidoc[symbol]`; shipped
`golem.apidoc::target[...]` because AsciiDoctrine forbids `:` in macro names
(asciidoctrine#132). **Zero legacy shim** — `on_pre_parse` text-substitution was
removed outright, no deprecation period, per alpha DX policy.

**5.4 #14 — typed domain models rejected for a thin shim.** Original plan
(`GolemDocument`/`GolemSection`/`GolemBlock` + bespoke visitors) was implemented in
`f671826`, **reverted** by `321e6de` (~2,510 lines deleted), then re-landed as a
thin `golem.model` shim re-exporting asciidoctrine's `Node`/`NodeVisitor`/
`NodeTransformer` in `020b841`. Rationale: avoid duplicating ~2,000 lines upstream
already owns. The reverted work is recoverable via
`git show f671826:src/golem/model/asg.py`.

**5.5 #27 — scope narrowed.** Do **not** add explicit `role=` to
`<header>/<main>/<aside>/<footer>` — implicit ARIA roles are correct. Only: skip
link (`#golem-content`, class `.skip-link`) + `aria-label`s (e.g.
`aria-label="Table of contents"`).

**5.6 #30 — scope extended.** Add a `keydown` handler in `skeleton.pt`'s existing
inline `<script>` so the `<kbd class="kbd-shortcut">t</kbd>` hint actually fires
the theme toggle — guarded against `INPUT`/`TEXTAREA`/`SELECT`/`contentEditable`.

**5.7 #26 — two pre-approved CSS resolutions.**
- *Subgrid:* `.doc-card .adoc-section { display: contents }` and
  `.doc-card .section-blocks { display: contents }` (AsciiDoctype's
  `section.html` injects `.section-blocks`, breaking column inheritance). Option B
  (monolithic passthrough) was rejected — it would hide content from the ASG.
- *Conditional columns:* `.class-grid-row { grid-template-columns: minmax(0,1fr) }`
  by default, with `:has(.sidebar-column)` activating the two-column variant —
  so no blank reserved column when there are no examples.

**5.9 Performance — biggest cost is the parser, and caching notes are pointers only.**
Total clean-build wall time fell from just under 10 min to ~5 min for 60+
pages when the parse of large generated AsciiDoc blobs was removed — because
*parsing* those built pages was the cost, not building them. Earley parse cost
degrades nonlinearly with page size; snippet parsing and Griffe extraction stay
fast. The lost week included several caching sidequests whose approaches and
results did **not** survive. Treat every caching mention in this document (§2.1
note, §4 table note) as "was investigated here," never as "was tried and
failed" — re-measure from the post–Wave 7 benchmark before resurrecting any
of it. The one surviving outcome is the §2.1 apidoc ASG path itself.


---

## 6. Caveats

1. **All verification is static**, at `HEAD` `b2279b5`. The test suite was never
   run (missing deps at the time of first investigation; a venv now exists).
2. The earlier `golem build --clean` producing **zero HTML** is very likely
   Detour A's symptom — it is corroborating evidence, not a diagnosis.
3. **Absence-of-trace ≠ never-done** for anything unpushed. This clone has only
   `main` + `origin/main`; the reflog has a single `clone:` entry.
4. 🎚 items: behavior specified, **constants lost** and must be re-derived.
5. ~half-a-dozen small in-flight architectural decisions left no trace at all;
   the ones recovered are in §2. Add an ADR when you land the next one.
