# Wave 8 — #6 i18n/RTL: Multi-lingual + Right-to-Left Language Support (RFC)

Issue: `feat(i18n): investigate multi-lingual and RTL language support` (#6, OPEN, enhancement).

## Status

- **Investigated:** ✅ (issue read, code checked; implementation still pending)
- **Deliverable:** Architecture proposal / RFC detailing configuration, pipeline integration, and theme updates.
- **Implementation:** Not started (matches plan ledger: `#6 | i18n/RTL | RFC (no implementation)`).

## Code-level findings (current state)

- Default theme skeleton hardcodes the document language:

  - `src/golem/templates/default/skeleton.pt:75`: `<html lang="en" metal:define-macro="layout">`

- No i18n hooks exist in the plugin contract (`GolemSpecs` in `src/golem/plugins/__init__.py`) beyond the
  `on_*` lifecycle hooks already typed (`on_build_start`, `golem_mark_stale`, `on_pre_parse`,
  `on_ast_created`, `on_asg_created`, `on_template_context`, `on_post_render`, `on_build_finish`).
- No locale / language configuration surface in `GolemConfig` (content_dir, output_dir, site_title, plugins, cache).
- No language-switcher template helper or nav slot.
- No RTL handling: no `dir="rtl"` anywhere in templates; CSS logical properties not yet used.
- Chameleon itself provides i18n primitives (`chameleon.i18n`, message catalogs) that could back template
  translations, but Golem has no catalog wiring yet.

## Proposed plan (RFC)

1. **Content architecture**
   - Locale-prefixed source layout (e.g. `content/en/...`, `content/ar/...`) and/or locale-suffixed AsciiDoc
     filenames (e.g. `index.ar.adoc`) with a locale config matrix.
   - Default-locale fallback when a translation is missing.
2. **Configuration**
   - Add locale metadata to `GolemConfig` (default locale + supported locales).
3. **Pipeline integration**
   - Resolve per-document locale during ASG/template-context enrichment (`on_template_context`).
   - Optional Chameleon message catalogs / translation keys.
4. **Theme updates**
   - `<html lang="..." dir="...">` driven by resolved locale.
   - CSS logical properties for RTL (`margin-inline-start`, `inset-inline`, …).
5. **Language switcher**
   - Template helper / nav entry to switch locale for the current page.

## Acceptance criteria (for implementation wave)

- Default build renders `lang="en"`.
- Multilingual content builds with per-locale routing/fallback.
- RTL content renders with `dir="rtl"` and logical CSS properties.
- Language switcher present when >1 locale is configured.

---

*This file is the RFC deliverable for #6. Implementation remains future work.*
