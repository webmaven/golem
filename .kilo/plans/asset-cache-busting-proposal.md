# Wave 8 — #38 Asset cache-busting: Content-Hashed Static Assets (Proposal)

Issue: content-hash based cache busting for generated static assets (#38, OPEN, enhancement).

## Status

- **Investigated:** ✅ (issue read, code checked; implementation still pending)
- **Deliverable:** Implementation proposal for content-hashed asset URLs via the staleness fingerprint mechanism.
- **Implementation:** Not started (plan ledger: `#38 | Asset cache-busting | staleness.py fingerprint`).

## Background

- Static assets are synchronized into `<output_dir>/static` by `sync_static_assets()` and referenced from rendered HTML via stable paths (for example `/static/css/...`, `../static/css/...`) plus the `custom_css` / `custom_js` template-context asset lists.
- Because asset URLs stay stable while content changes, browsers can keep serving stale cached bytes after an asset edit.

## Code-level findings (current state)

- `src/golem/assets.py::sync_static_assets(config, content_dir, output_dir)` — layered copy (package default theme, package theme, workspace theme, templates-dir static, user static dir) plus content-dir media; higher-precedence layers overwrite lower ones; copies to disk and returns `None`.
- `src/golem/templates.py::PageCompiler` and `src/golem/model/__init__.py` — template context exposes `custom_css`, `custom_js`, and `pygments_css` for injected assets.
- `src/golem/staleness.py` — `StalenessTracker._get_template_fingerprints()` maps template relative paths to SHA-256 digests; `_detect_global_changes()` and `_detect_changed_files()` compare cached vs current hashes; `static` directories are excluded from template fingerprinting.

## Proposed plan

1. Discover managed assets (theme CSS/JS, user static assets, content-dir media) during asset synchronization and compute SHA-256 fingerprints, reusing the staleness digest path.
2. Emit content-hash-based asset URLs (for example `<asset-stem>-<sha256>.<ext>`) through the template context consumed by `PageCompiler`.
3. Pair asset digests with staleness invalidation so changed assets yield new URLs and mark dependent documents stale.
4. Prune superseded hashed copies from the output directory.

## Acceptance criteria (for the implementation wave)

- Built HTML references content-hashed asset URLs.
- Unchanged assets keep stable URLs (cache-friendly).
- Changed assets produce new hashes/URLs; superseded copies are pruned.

## Risks / open questions

- External CSS/JS URLs supplied through `custom_css` / `custom_js` cannot be content-hashed client-side; a policy is needed.
- Relative (`../static/...`) versus absolute (`/static/...`) URL bases must be preserved.

## Deliverable note

*This file is the proposal deliverable for #38. Implementation remains future work.*
