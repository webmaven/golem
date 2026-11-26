# Wave 8 — #8 `golem ingest`: Documentation Content Ingestion CLI (Proposal)

Issue: add a first-class `golem ingest` CLI command (#8, OPEN, enhancement).

## Status

- **Investigated:** ✅ (issue read, code checked; implementation still pending)
- **Deliverable:** Implementation proposal for the `golem ingest` subcommand.
- **Implementation:** Not started (plan ledger entry for issue `#8`: new CLI command).

## Background

Wave 8 is the independent / housekeeping wave; `#8` is tracked as a "New CLI command".

The design documentation describes the compiled pipeline in phased terminology:

1. Phase 1: Dependency Scanning
2. Phase 2: DAG Ingestion
3. Phase 3: Cache Evaluation
4. Phase 4: Async Compilation

The phase-2 step appears in the design playground transcript as:
`[golem-dag] Ingested 12 view dependencies in 4.2ms` and `[golem-cache] Cache HIT for 'docs/index.adoc' (sha: 9f8a1b)`.

Today the scan-and-resolve ingestion logic is embedded inside `BuildEngine.build_site()` rather than exposed as a standalone CLI surface.

## Code-level findings (current state)

- `src/golem/cli.py` — the `main` click group registers `init`, `build`, `check`, `serve`, `plugins`, and `themes`, plus the `new` subgroup (`new document`, `new theme`, `new plugin`). Built-in plugins register `apidoc` and `doctest` via the `golem_add_subcommands` hook. No `ingest` command is registered yet.
- `src/golem/engine.py::BuildEngine.build_site()` — documents the full lifecycle (steps 0–10): pre-flight hooks, stale detection, asset synchronization, pre-parse, AST parse, ASG resolution, body/TOC rendering, navigation, template context, disk output & cache update, build-finish hooks. The ingestion-shaped scan/resolve work is delegated to `StalenessTracker`.
- `src/golem/staleness.py::StalenessTracker._build_dependency_graph(files=None)` — unions cached and on-disk `.adoc` keys and derives forward (document → includes) and reverse (include → parents) dependency maps.
- `src/golem/staleness.py::StalenessTracker.update_cache_for_file(path, included_files, node_types)` — records SHA-256 digests, metadata, and include edges into the build cache.

## Proposed plan

1. Register `@main.command("ingest")` on the `main` click group, following the option conventions of `build` and `check` (`--config`, `-C/--directory`, optional `--json`).
2. Run the scan-and-resolve logic via `StalenessTracker` / `BuildCache`: enumerate documents under the configured content directory, resolve include edges, update cache entries, persist the cache.
3. Report a concise summary (documents scanned, dependencies resolved, cache path, elapsed) and, with `--json`, emit a structured summary.
4. Keep ingest standalone: no HTML compilation and no writes to the output directory.

## Acceptance criteria (for the implementation wave)

- `golem ingest` exits successfully and refreshes cache entries for all documents under the configured content directory.
- The persisted cache contains SHA-256 file hashes plus include dependency edges.
- `--json` output is machine-readable.
- Ingest performs no compilation and writes nothing to the output directory.

## Open questions / deferred scope

- Whether `ingest` should refresh cache entries or only inspect/plan.
- Whether an external-content-ingestion mode (docs imported from outside `content_dir`) is a separate future command.

*This file is the proposal deliverable for #8. Implementation remains future work.*
