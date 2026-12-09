# Golem — Master Reconstruction & Execution Plan (consolidated)

> **Consolidated on 2026-10-22** from the plan material that previously lived in
> `.kilo/plans/`:
>
> - `RECONSTRUCTION.md`
> - `1792047062509-reconstruction-plan.md`
> - `1792091844188-wave3-wave4-plan.md`
> - `upstream-issues.md`
>
> This file is the **single up-to-date plan**. Nothing here trims completed work;
> completed sections are retained and annotated with their final state.

---

## 0. Provenance & how to read this plan

- **Baseline status at `HEAD` `b2279b5`** (2026-09-26), reconstructed from issue bodies,
  issue comments, `git` provenance, and the installed upstreams.
- **Execution resumed** on branch `reconstruction-plan` on 2026-10-12.
- **Consolidated** on 2026-10-22; branch HEAD at consolidation was `1a1e2df` (`Fix CSS layout for API doc
  pages`, 2026-10-21). Current HEAD is `87c6a74` (`fix(apidoc): fix intersphinx popovers not appearing in built docs`).
- **Re-verified on 2026-11-26:** actual HEAD on `reconstruction-plan` is now `195f0a8` (`docs: mark #8 and #38 deferred in master plan; commit ingest and asset-busting proposals`); branch HEAD at last plan-record was `2ddab77` (`Apply source drawer open background, sticky header, and relative containing block fix`); branch is 130 commits ahead of `main` (merge base still `4ebfb5b`).

| Pre-consolidation file | Role |
|---|---|
| `.kilo/plans/RECONSTRUCTION.md` | Master tracking doc: waves, divergences, caveats, performance notes. |
| `.kilo/plans/1792047062509-reconstruction-plan.md` | Status + implementation-task ledger (Waves 2–8). |
| `.kilo/plans/1792091844188-wave3-wave4-plan.md` | Continuation plan: Phases 0–5 (Session 2 checkpoint → E2E). |
| `.kilo/plans/upstream-issues.md` | Upstream issue texts + strict xfail tripwires. |

---

## 1. Current execution status (consolidated, 2026-11-01)

### 1.1 Branch & HEAD

- Branch: `reconstruction-plan`
- HEAD: `195f0a8` — `docs: mark #8 and #38 deferred in master plan; commit ingest and asset-busting proposals`
- Merge base with `main`: `4ebfb5b` (`fix(paths): validate page paths for stylesheet URLs`)
- 130 commits ahead of `main`; `main` has no commits this branch lacks.

### 1.2 Working-tree delta (uncommitted)

None — working tree is clean; no untracked files remain (the former `check_api.py` / `check_rebuilt.py` dev scripts are no longer present).

### 1.3 Execution status by wave

- **Wave 1 — Detour A:** ✅ COMPLETE (A1 `a9b258f`; A2/A3/A5/A6 `1b4c4e8`; A3′ `8b17e0c`; A4 `7620215`).
- **Wave 2 — Detour B:** ✅ COMPLETE (B0a `7dc932f`; B0a-8/B3/B4/B6/B11/B12/B13 `03099f7`; B5 `d1b4e88`; B1/B2′/B7/B8/B9/B10 `7dc932f`).
- **Wave 3 — #16 design tokens:** ✅ DONE (`1189335`).
- **Wave 4 — leaf autodoc features:** ✅ DONE (#19 `d4381d4`; #20 `7d09334`; #23 `2fd0886`; #24 `79fe020`; #27 `2f8470a`; #28 verified; #30 `d8b596f`).
- **Wave 5 — #21 member cards + #17 tiered parameter disclosure:** ✅ DONE (`7422d0a`, plus follow-through `6da4014`, `0a913e5`, `85f1cd1`).
- **Wave 6 — interlinking (#22 → #18/#25 → #31):** ✅ COMPLETE (#22 `8f50695`; #18 Returns/Raises + #25 type popovers `b8a04b4` through `c7ea556`; #31 intersphinx `9c1da71`; intersphinx URI-prefixing bug fix in `87c6a74` plus new integration tests in `tests/test_intersphinx.py`).
- **Wave 7 — composites:** ✅ COMPLETE (#29 member index ✅ via `07e46f4`/`db42d90`; #26 split-screen ✅ complete — prose-page split-screen sidebar authoring verified via `[role="sidebar-track"]`, and the split-screen layout now lives in the default theme so it renders without the apidoc plugin).
- **Wave 8 — housekeeping:** 🔄 IN PROGRESS — #2 ✅ complete (theme/plugin scaffolding now documented), #15 ✅ complete (plugin ordering now documented), #35 ✅ complete (TemplateContext TypedDict + `on_template_context` hook typing), #34 ✅ complete (aggregator page invalidation via `golem_mark_stale` in `IndexPlugin`/`GlossaryPlugin`; landed `6d557e3`); #36 ✅ COMPLETE this increment (Python-module DAG deps: apidoc `golem.apidoc::` module-dep recording + staleness cache merge + Red/Green regressions); **#6 — i18n/RTL: ✅ RFC WRITTEN (`.kilo/plans/i18n-rtl-rfc.md`) — implementation pending**; **#8 — ✅ PROPOSAL WRITTEN (`.kilo/plans/golem-ingest-proposal.md`) — implementation ⏳ DEFERRED (for now)**; **#38 — ✅ PROPOSAL WRITTEN (`.kilo/plans/asset-cache-busting-proposal.md`) — implementation ⏳ DEFERRED (for now)**; remaining `release.yml` ⏳ NOT STARTED.

### 1.4 Latest landed work (post-Wave-4 follow-through)

- **`2ddab77` `Apply source drawer open background, sticky header, and relative containing block fix`** — source-drawer cluster close-out (opaque pinned open-state header; sticky header + relative containing block; horizontal overflow / contiguous-scroll / docstring-fold fixes in `966713c`..`e969d36`); CSS +24 in `src/golem/templates/default/static/css/golem.css`, +45 tests in `tests/test_design_tokens.py`.
- **`7422d0a` `feat(apidoc): Wave 5 — member card containment + tiered parameter disclosure`** — #21 `#doc-card`/`#member-card` roles on class/method/attribute sections, CSS rails (`--border-rail`, `--rail-indent`), containment (`.doc-card > .doc-card`), no box padding on `.member-card`; #17 required-first tables (tier 1), optional collapsible tier (tier 2) via `Collapsible` node, all-required/all-optional single-table handling. Tests: `test_apidoc_renders_member_card_and_class_multi_grid`, `test_member_card_structural_containment_in_doc_card`, `test_member_card_left_rail_no_double_padding`, `test_tiered_parameter_disclosure_required_first`, `test_tiered_parameter_disclosure_all_required_no_split`, `test_tiered_parameter_disclosure_all_optional_no_split`.
- **`6da4014` `fix: apidoc heading and pill rendering tests; consolidate post-layout delta`** — consolidated post-layout test fixes and pill rendering assertions.
- **`0a913e5` `docs: remove doubled headers in About pages`** — removed wrapper `= Title` lines from `docs/about/{changelog,security,code-of-conduct}.adoc`.
- **`85f1cd1` `chore: raise CI coverage threshold to 85%`** — coverage threshold raised.
- **`41e678e` `docs: update CHANGELOG with recent fixes`** — CHANGELOG.adoc updated.
- **`4e80231` `fix: Click isolated_filesystem deprecation + mypy config`** — replaced `runner.isolated_filesystem()` with `monkeypatch.chdir(tmp_path)`; suppressed transitional `DeprecationWarning`.
- **`7203526` `fix: doubled header on pages with level-0 section title`** — fixed `skeleton.pt` header guard for level-0 sections.
- **`8f50695` `feat(apidoc): interlink type annotation tokens in signatures (#22)`** — Wave 6 start: wrapped type annotation tokens in signatures with `<a href="...">` links (`<span class="ast-token ast-token-link">`) resolved from a per-object symbol→link map; unresolvable/stdlib types remain plain `<span class="ast-token">`. Follow-up cleanup: `769a231`, `6d04d2c`, `4adfb56` (required tag styling).
- **`b8a04b4` `feat(apidoc): render returns/raises type tokens as clickable popover links (#18)`** — Wave 6 #18/#25: returns types render as informative card with `RETURNS` label, type name as clickable popover link (kind + description on hover), description text; raised exception names in `Raises`/`Warns` render as clickable `type-popover` links. Composite/union types remain plain text.
- **`ad38ca7` `fix(apidoc): ref.html popover attribute key mismatch`** — popover attribute key alignment.
- **`a87065b` `fix(apidoc): resolve _build_link_map and _raises_nodes inconsistencies`** — link map / raises node consistency.
- **`e0b8e28` `fix(apidoc): make type popovers informative, add returns sections`** — informative popovers; returns sections added.
- **`c7ea556` `fix(apidoc): render returns types as informative cards (#18)`** — returns types as informative cards.
- **`064e81b` `fix(apidoc): popover z-index + design token reuse for type popovers`** — popover z-index; design token reuse.
- **`6fc0e0e` `fix(apidoc): separate returns card paragraphs so popover tooltip has room`** — returns card paragraph spacing.
- **`6793703` `fix(apidoc): type-popover tooltip paints above card description`** — tooltip z-order above description.
- **`4df89d3` `fix(apidoc): type-popover tooltip stacks above description paragraph`** — final tooltip stacking fix (HEAD).
- **`94be764` `fix(apidoc): filter imported symbols from page rendering, link to defining module`** — `is_imported` filtering; each module/page renders only locally-defined symbols.
- **`87845ce` `chore: sync plans and changelog with completed Wave 5/6 work`** — plans and CHANGELOG synced with completed Wave 5/6 work.

### 1.5 E2E & test state at consolidation

- **E2E:** `golem build --clean` — 62 pages, zero failures; clean-build time **measured 2026-10-15 at ~700s**, down from ~1000s baseline (post-Wave 2 measurement supersedes earlier ~5-minute / ~1150s attribution).
- **Suite at consolidation:** full `tests/` — **628 passed / 2 xfailed**; `ruff check` / `ruff format --check` clean; `mypy src tests` → only the pre-existing repo-wide `asciidoctype` missing-stubs errors.

---

## 2. Wave & task ledger (consolidated)

### Wave 1 — Detour A: typed ASG construction ✅ COMPLETE

| # | Task | State | Commit |
|---|---|---|---|
| A1 | Delete `formatter.py` AsciiDoc-string emission; build typed ASG in `api.py` | ✅ Green | `a9b258f` |
| A2 | `templates/html5/` Chameleon templates | ✅ Green | `1b4c4e8` |
| A3 | Register via `AsciiDoctypeRenderer.register_template_directory()` | ✅ Green | `1b4c4e8` |
| A3′ | Staleness tracker template search paths | ✅ Green | `8b17e0c` |
| A4 | Restore Class example | ✅ Green | `7620215` |
| A5 | Nest methods in classes | ✅ Green | `1b4c4e8` |
| A6 | Acceptance test | ✅ Green | `1b4c4e8` |

### Wave 2 — Detour B: layout ✅ COMPLETE

| # | Task | State | Commit |
|---|---|---|---|
| B0a | Docstring → typed example sidebars | ✅ DONE | `7dc932f` (+ B0a-8 `03099f7`) |
| B0b | Prose sidebars | ✅ author-side `[role="sidebar-track"]` verified | — |
| B1 | Sticky TOC | ✅ | `7dc932f` |
| B2′ | API sidebar alignment | ✅ | `03099f7` |
| B3 | Uniform heading sizes | ✅ | `03099f7` |
| B4 | Column containment | ✅ | `03099f7` |
| B5 | Table clipping/overflow | ✅ `d1b4e88` | — |
| B6 | Sidebars return below breakpoint | ✅ | `03099f7` |
| B7 | Source drawer max-height | ✅ | `7dc932f` |
| B8 | 4-state nav visibility ladder | ✅ | `03099f7` |
| B9 | Nav position adjacent-by-default | ✅ | `03099f7` |
| B10 | `flush_right_nav` opt-in | ✅ | `03099f7` |
| B11 | `display: contents` subgrid | ✅ | `03099f7` |
| B12 | Strip non-rail left borders | ✅ | `03099f7` |
| B13 | Avoid unnecessary padding | ✅ | `03099f7` |

### Wave 3 — #16 design tokens ✅ DONE

- `--badge-radius: var(--radius-full)`, `--badge-font-size`, `--badge-font-weight` added to `:root` + dark overrides; consumed by `.symbol-glyph`; issue closed.

### Wave 4 — leaf autodoc features ✅ DONE

| Issue | Feature | Commit | Note |
|---|---|---|---|
| #19 | Glyph badges C/M/F/I/T/X/V | `d4381d4` | Alias-safe classification |
| #20 | Modifier pills | `7d09334` | `@property` intentionally unemitted (noted on #20) |
| #23 | Signature block | `2fd0886` | Class/attribute labels added via working-tree delta |
| #24 | Source drawer | `79fe020` | — |
| #27 | Landmarks | `2f8470a` | Scope narrowed |
| #28 | Heading hierarchy | verified | `ensure_absolute_levels` + tests |
| #30 | kbd hint | `d8b596f` | Scope extended (`t` only) |

### Wave 5 — #21 member cards + #17 tiered parameter disclosure ✅ DONE

- #21 member cards / left rail: `doc-card`/`member-card` roles on class/method/attribute sections, CSS rails (`--border-rail`, `--rail-indent`), containment (`.doc-card > .doc-card`), no box padding on `.member-card`. Tests: `test_apidoc_renders_member_card_and_class_multi_grid`, `test_member_card_structural_containment_in_doc_card`, `test_member_card_left_rail_no_double_padding`.
- #17 tiered parameter disclosure: required-first tables (tier 1), optional collapsible tier (tier 2) via `Collapsible` node, all-required/all-optional single-table handling. Tests: `test_tiered_parameter_disclosure_required_first`, `test_tiered_parameter_disclosure_all_required_no_split`, `test_tiered_parameter_disclosure_all_optional_no_split`.
- Landed in `7422d0a`; test consolidation in `6da4014`.

### Wave 6 — interlinking ✅ DONE

- #22 token interlinking → landed `8f50695` (type annotation tokens as `<span class="ast-token ast-token-link">` links resolved from symbol→link map; unresolvable/stdlib types plain). Follow-up style cleanup `769a231`, `6d04d2c`, `4adfb56`.
- #18 Returns/Raises + #25 type popovers → landed `b8a04b4` through `c7ea556` (returns cards with `RETURNS` label + clickable type popover link; `Raises`/`Warns` exception names as clickable `type-popover` links; composite/union types plain text). Final z-index/tooltip polish landed.
- #31 intersphinx inventory → landed `9c1da71` (objects.inv parser, intersphinx_mapping config option, external URL targets in link map, merged into _build_link_map so unresolvable symbols link to external docs).

### Wave 7 — composites ✅ COMPLETE (#29 ✅ via `db42d90`/`07e46f4`; #26 ✅ complete — prose-page split-screen sidebar authoring verified via `[role="sidebar-track"]`, and the split-screen layout now lives in the default theme).

- #26 split-screen (requires #21 + B1/B6) → #29 member index (requires #19 + #20); member index landed via `db42d90` + `07e46f4`, intersphinx follow-ups through `87c6a74`; #26 ✅ complete (prose-side `[role="sidebar-track"]` authoring + default-theme split-screen layout; source drawer now wraps in `Sidebar(blocks=[drawer])`).
- Prose-page split-screen sidebar verification (this increment): added a sidebar to `docs/user-guide/authoring.adoc` and rerendered it. Plain `****` sidebar rendered inline as a generic `.sidebarblock` (no split-screen); adding the block attribute `[role="sidebar-track"]` flipped the section into the `<div class="doc-grid"> > (prose-column + aside.sidebar-track + child-slot) two-column split. `tests/test_plugin_apidoc.py` + `tests/test_design_tokens.py`: **124 passed**.
- **Architectural correction (user-driven):** the split-screen layout was found to live in the apidoc plugin's Chameleon `section.html` (`src/golem/plugins/apidoc/templates/html5/section.html`), registered globally via `asciidoctype.AsciiDoctypeRenderer.register_template_directory` and therefore taking precedence over the default theme's `src/golem/templates/default/section.html`. Basic sidebar / split-screen behavior belongs in the **default theme**, not the apidoc plugin.
- **Fix landed:** split-screen layout (doc-grid / prose-column / aside.sidebar-track + sidebar-content / child-slot / trailing) mirrored into the default theme's `src/golem/templates/default/section.html`; the apidoc template is retained as the apidoc-flavored override for API pages (registered dirs win when the plugin is enabled).
- **New default-theme TDD test:** `tests/test_renderer.py::test_render_section_with_sidebar_track_uses_default_doc_grid` (fresh renderer + cleared plugin template dirs; a level-2 heading is required to produce a `Section`).

### Wave 8 — independent / housekeeping 🔄 IN PROGRESS (RFCs written; implementation pending)

- #2 new theme/plugin scaffolding ✅ · #15 plugin ordering ✅ · #35 `TemplateContext` TypedDict ✅ · #34 aggregator page invalidation ✅ (`6d557e3`) · #36 Python-module DAG deps · #6 i18n/RTL — ✅ RFC written (`.kilo/plans/i18n-rtl-rfc.md`); implementation pending · **#8 `golem ingest`: ✅ PROPOSAL WRITTEN (`.kilo/plans/golem-ingest-proposal.md`) — implementation ⏳ DEFERRED (for now)** · **#38 asset cache-busting: ✅ PROPOSAL WRITTEN (`.kilo/plans/asset-cache-busting-proposal.md`) — implementation ⏳ DEFERRED (for now)** · add `release.yml` (tag → PyPI **and** GitHub Release; copy `.github/workflows/deploy-docs.yml`).

---

## 3. Resolved design decisions (consolidated)

1. **B0a:** docstring pipeline rewritten on `asciidocstring` (typed ASG; no Griffe-string reparse).
2. **B8:** 4-state nav visibility — CSS-only via `:has()`; ladder revised during `1a1e2df` to 1080px / 1400px / 1720px (superseded by Wave 2 cluster at 768/992/1280).
3. **B9/B10:** nav position adjacent-by-default; `flush_right_nav` opt-in.
4. **`--badge-radius: var(--radius-full)`.**

---

## 4. Documented divergences (consolidated)

- **§5.1 #4:** graph navigation deferred (breadcrumbs + `nav_tree_flat` only).
- **§5.2 #5:** in-body hover popovers deferred.
- **§5.3 #10:** macro syntax changed to `golem.apidoc::target[...]`.
- **§5.4 #14:** typed domain models rejected for a thin shim.
- **§5.5 #27:** scope narrowed (no explicit landmark roles).
- **§5.6 #30:** scope extended (only `t`).
- **§5.7 #26:** two pre-approved CSS resolutions (subgrid, conditional columns).
- **§5.9:** parser-bound performance; caching notes are pointers only.

---

## 5. Upstream issues (consolidated)

1. asciidoctrine — `[sidebar]` on `====` → `example`, not `sidebar`.
2. asciidoctype — `listing.html` ignores `role`.

Both covered by strict `xfail` tripwires in `tests/test_upstream_tripwires.py`; texts in `.kilo/plans/upstream-issues.md`.

---

## 6. Testing strategy & current verification state (consolidated)

- Strict Red/Green TDD throughout.
- Relevant tests: `tests/test_design_tokens.py`, `tests/test_plugin_apidoc.py`, `tests/test_upstream_tripwires.py`.
- **Test state:** full `tests/` — **874 passed / 1 skipped / 3 xfailed / 0 failed** (latest full-suite run, 2026-11-26; includes logging-neutralization and `MockEntryPoint.load()` flakiness fixes). `ruff check` / `ruff format --check` clean; full-repo `ruff format --check .` crash resolved via `[tool.ruff] exclude` for generated dirs (**82 files already formatted** ✅); `mypy src tests` → Success (81 source files). The previously-stale `test_modifier_pills_render_after_heading` assertions were fixed in `85f1cd1`/`6da4014`.

---

## 7. Risks & open questions (consolidated)

1. Docstring pipeline refactor scope.
2. CSS `:has()` browser support.
3. B8 breakpoint values.
4. `display: contents` accessibility.
5. `--bg-surface-subtle` inconsistency.
6. `format_docstring()` retention.
7. Griffe section-kind coverage.
8. Ladder vs. stack window; split-row column width.

---

## 8. Caveats (consolidated)

1. Static verification anchored at `HEAD` `195f0a8`.
2. Earlier `golem build --clean` producing zero HTML.
3. Absence-of-trace ≠ never-done.
4. 🎚 items: behavior specified, constants lost.
5. Small in-flight decisions with no traces.

---

## 9. Hand-off notes (consolidated)

- Next increment: **Wave 7** (#26 split-screen; #29 member index ✅ landed via `db42d90`/`07e46f4`). #26 implementation unblocked — prose-side `[role="sidebar-track"]` authoring verified this increment; the split-screen layout was subsequently moved into the default theme (`src/golem/templates/default/section.html`) so basic sidebar behavior works without the apidoc plugin. **Remaining:** none — source-drawer → split-screen sidebar placement for API pages landed (source drawer now wraps in `Sidebar(blocks=[drawer])`; split-screen layout lives in the default theme).
- Tracking issues to keep current: #16, #19, #20, #21, #22, #23, #24, #25, #26, #27, #28, #29, #30, #31, #34, #35, #36, #37, #38, #2, #6, #8, #15, #17, #18. Waves 1–5 complete; Wave 6 (#22, #18, #25) done with final polish in progress; #31 intersphinx and Waves 7–8 remain.
- **#6 i18n/RTL:** RFC written this increment (`.kilo/plans/i18n-rtl-rfc.md`) — investigated ✅, implementation ⏳.
- **#8 `golem ingest`:** Proposal written this increment (`.kilo/plans/golem-ingest-proposal.md`) — investigated ✅, implementation ⏳ **DEFERRED (for now)**.
- **#38 asset cache-busting:** Proposal written this increment (`.kilo/plans/asset-cache-busting-proposal.md`) — investigated ✅, implementation ⏳ **DEFERRED (for now)**.
- Remaining Wave-8 implementation queue: add `release.yml` (tag → PyPI **and** GitHub Release; copy `.github/workflows/deploy-docs.yml`); then resume #8 → #38 → #6 implementation as capacity allows.

---

*End of consolidated master plan. Pre-consolidation plan files remain in `.kilo/plans/` for history.*
