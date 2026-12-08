#!/usr/bin/env python3
"""Repeatable, apples-to-apples benchmark harness for Golem self-hosted docs builds.

Measures:
  1. Cold Clean Full-Site Build (fresh BuildEngine + wiped temp cache & output dir)
  2. Warm / Incremental In-Process Rebuilds (reusing the same BuildEngine):
     a. No-op ``build_site()``
     b. Template-only rebuild (invalidating master template fingerprint, unchanged sources)
     c. Single-doc edit ``build_site(partial_targets=[...])`` (restoring file after)

Runs offline (``intersphinx_mapping = {}``) with ``max_resolve_depth = 0`` and all
configured plugins active, using temporary output and cache directories so the
repository's ``dist/`` and ``.golem/cache.json`` are never modified.
"""

from __future__ import annotations

import argparse
import ctypes
from dataclasses import replace
from datetime import datetime, timezone
import gc
import json
import os
from pathlib import Path
import platform
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
import tracemalloc
from typing import Any

import asciidoctrine
from golem.config import GolemConfig, load_config
from golem.engine import BuildEngine


REPO_ROOT = Path(__file__).resolve().parents[1]


def _get_peak_rss_mb() -> float:
    """Return process peak resident set size (RSS) in MiB."""
    if sys.platform == "win32":

        class _ProcessMemoryCounters(ctypes.Structure):
            _fields_ = [
                ("cb", ctypes.c_ulong),
                ("PageFaultCount", ctypes.c_ulong),
                ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t),
            ]

        counters = _ProcessMemoryCounters()
        counters.cb = ctypes.sizeof(_ProcessMemoryCounters)
        get_current_process = ctypes.windll.kernel32.GetCurrentProcess
        get_current_process.restype = ctypes.c_void_p
        get_mem_info = ctypes.windll.psapi.GetProcessMemoryInfo
        get_mem_info.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_ulong]
        get_mem_info.restype = ctypes.c_int
        handle = get_current_process()
        if get_mem_info(handle, ctypes.byref(counters), counters.cb):
            return counters.PeakWorkingSetSize / (1024 * 1024)
        return 0.0

    import resource

    usage = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    if sys.platform == "darwin":
        return usage / (1024 * 1024)
    return usage / 1024.0


def _git_short_commit(directory: Path, exclude_toplevel: Path | None = None) -> str | None:
    """Return short git HEAD commit for *directory* if it is inside a git repo, else None.

    When *exclude_toplevel* is provided, returns ``None`` if *directory*'s enclosing
    git repository root matches *exclude_toplevel* (prevents non-editable packages
    installed inside a local ``.venv/`` from reporting the host repo's commit).
    """
    try:
        if exclude_toplevel is not None:
            top = subprocess.run(
                ["git", "-C", str(directory), "rev-parse", "--show-toplevel"],
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
            if top.returncode != 0:
                return None
            if Path(top.stdout.strip()).resolve() == exclude_toplevel.resolve():
                return None
        proc = subprocess.run(
            ["git", "-C", str(directory), "rev-parse", "--short", "HEAD"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        if proc.returncode == 0:
            commit = proc.stdout.strip()
            return commit or None
    except Exception:
        pass
    return None


def _summarize(samples: list[float]) -> dict[str, Any]:
    """Compute median, min, max, and IQR for a non-empty list of timing samples (seconds)."""
    ordered = sorted(samples)
    med = statistics.median(ordered)
    lo = ordered[0]
    hi = ordered[-1]
    if len(ordered) >= 4:
        q1, _q2, q3 = statistics.quantiles(ordered, n=4, method="inclusive")
        iqr = q3 - q1
    elif len(ordered) >= 2:
        mid = len(ordered) // 2
        lower = ordered[:mid]
        upper = ordered[mid:] if len(ordered) % 2 == 0 else ordered[mid + 1 :]
        iqr = (statistics.median(upper) - statistics.median(lower)) if (lower and upper) else 0.0
    else:
        iqr = 0.0
    return {
        "samples_s": [round(s, 6) for s in samples],
        "median_s": round(med, 6),
        "min_s": round(lo, 6),
        "max_s": round(hi, 6),
        "iqr_s": round(iqr, 6),
    }


def _make_benchmark_config(output_dir: Path) -> GolemConfig:
    """Load Golem's self-hosted docs config with offline/isolated benchmark overrides."""
    base = load_config(REPO_ROOT / "pyproject.toml")
    return replace(
        base,
        content_dir=str((REPO_ROOT / "docs").resolve()),
        output_dir=str(output_dir.resolve()),
        intersphinx_mapping={},
        max_resolve_depth=0,
        quiet=True,
    )


def run_benchmarks(
    runs: int = 3,
    partial_targets: list[str] | None = None,
    use_tracemalloc: bool = False,
) -> dict[str, Any]:
    """Execute cold and warm Golem build benchmarks and return a structured result dict."""
    if runs < 1:
        raise ValueError("--runs must be >= 1")

    orig_cwd = Path.cwd()
    os.chdir(REPO_ROOT)

    cold_samples: list[float] = []
    cold_pages = 0
    tracemalloc_peaks_mb: list[float] = []

    noop_samples: list[float] = []
    noop_pages = 0

    template_samples: list[float] = []
    template_pages = 0

    single_doc_samples: list[float] = []
    single_doc_pages = 0

    resolved_partials = [Path(p) for p in partial_targets] if partial_targets else None

    try:
        with tempfile.TemporaryDirectory(prefix="golem-bench-") as tmp_str:
            tmp_root = Path(tmp_str)
            out_dir = tmp_root / "dist"
            cache_file = tmp_root / "cache.json"

            # 1. Cold Clean Build (N runs)
            engine: BuildEngine | None = None
            for i in range(1, runs + 1):
                if out_dir.exists():
                    shutil.rmtree(out_dir)
                if cache_file.exists():
                    cache_file.unlink()
                lock_file = cache_file.with_suffix(cache_file.suffix + ".lock")
                if lock_file.exists():
                    lock_file.unlink()

                gc.collect()
                if use_tracemalloc:
                    tracemalloc.start()
                t0 = time.perf_counter()
                cfg = _make_benchmark_config(out_dir)
                engine = BuildEngine(cfg, cache_file=cache_file)
                compiled = engine.build_site(partial_targets=resolved_partials)
                elapsed = time.perf_counter() - t0
                if use_tracemalloc:
                    _curr, peak_bytes = tracemalloc.get_traced_memory()
                    tracemalloc.stop()
                    tracemalloc_peaks_mb.append(peak_bytes / (1024 * 1024))

                cold_samples.append(elapsed)
                cold_pages = len(compiled)
                print(
                    f"  [cold {i}/{runs}] {elapsed:.2f}s ({cold_pages} page(s), peak RSS {_get_peak_rss_mb():.1f} MiB)",
                    flush=True,
                )

            assert engine is not None

            # 2a. Warm No-Op Rebuild (N runs; full-site only since --partial leaves other pages unbuilt)
            if not resolved_partials:
                for i in range(1, runs + 1):
                    t0 = time.perf_counter()
                    compiled = engine.build_site()
                    elapsed = time.perf_counter() - t0
                    noop_samples.append(elapsed)
                    noop_pages = len(compiled)
                    print(f"  [warm-noop {i}/{runs}] {elapsed:.3f}s ({noop_pages} page(s))", flush=True)

            # 2b. Warm Template-Only Rebuild (N runs, unchanged sources, _asg_cache hit)
            for i in range(1, runs + 1):
                templates_meta = engine.cache.data.setdefault("meta", {}).setdefault("theme_templates", {})
                if isinstance(templates_meta, dict):
                    templates_meta["skeleton.pt"] = f"bench-template-invalidation-{i}"
                t0 = time.perf_counter()
                compiled = engine.build_site(partial_targets=resolved_partials)
                elapsed = time.perf_counter() - t0
                template_samples.append(elapsed)
                template_pages = len(compiled)
                print(f"  [warm-template {i}/{runs}] {elapsed:.3f}s ({template_pages} page(s))", flush=True)

            # 2c. Warm Single-Doc Edit Rebuild (N runs, restoring target doc after each)
            if resolved_partials and (REPO_ROOT / resolved_partials[0]).is_file():
                target_doc = (REPO_ROOT / resolved_partials[0]).resolve()
            elif resolved_partials and (REPO_ROOT / "docs" / resolved_partials[0]).is_file():
                target_doc = (REPO_ROOT / "docs" / resolved_partials[0]).resolve()
            else:
                target_doc = (REPO_ROOT / "docs" / "index.adoc").resolve()

            original_bytes = target_doc.read_bytes()
            try:
                for i in range(1, runs + 1):
                    edited = original_bytes + f"\n// golem-bench-edit-{i}\n".encode("utf-8")
                    target_doc.write_bytes(edited)
                    t0 = time.perf_counter()
                    compiled = engine.build_site(partial_targets=[target_doc])
                    elapsed = time.perf_counter() - t0
                    single_doc_samples.append(elapsed)
                    single_doc_pages = len(compiled)
                    print(f"  [warm-edit {i}/{runs}] {elapsed:.3f}s ({single_doc_pages} page(s))", flush=True)
            finally:
                target_doc.write_bytes(original_bytes)
    finally:
        os.chdir(orig_cwd)

    peak_rss_mb = _get_peak_rss_mb()
    ad_file = getattr(asciidoctrine, "__file__", None)
    ad_dir = Path(ad_file).resolve().parent if ad_file else None

    cold_entry: dict[str, Any] = {
        **_summarize(cold_samples),
        "pages": cold_pages,
        "peak_rss_mb": round(peak_rss_mb, 2),
        "tracemalloc_peak_mb": round(max(tracemalloc_peaks_mb), 2) if tracemalloc_peaks_mb else None,
    }

    benchmarks_out: dict[str, Any] = {
        "cold_full_site": cold_entry,
    }
    if noop_samples:
        benchmarks_out["warm_noop"] = {
            **_summarize(noop_samples),
            "pages": noop_pages,
        }
    benchmarks_out["warm_template_only"] = {
        **_summarize(template_samples),
        "pages": template_pages,
    }
    benchmarks_out["warm_single_doc_edit"] = {
        **_summarize(single_doc_samples),
        "pages": single_doc_pages,
    }

    return {
        "metadata": {
            "timestamp_utc": datetime.now(timezone.utc).isoformat(),
            "runs": runs,
            "partial_targets": partial_targets or [],
            "python_version": sys.version.split()[0],
            "platform": platform.platform(),
            "asciidoctrine_version": getattr(asciidoctrine, "__version__", "unknown"),
            "asciidoctrine_git_commit": _git_short_commit(ad_dir, exclude_toplevel=REPO_ROOT) if ad_dir else None,
            "golem_git_commit": _git_short_commit(REPO_ROOT),
            "max_resolve_depth": 0,
            "intersphinx_mapping": {},
        },
        "benchmarks": benchmarks_out,
    }


def _print_summary(result: dict[str, Any]) -> None:
    meta = result["metadata"]
    benches = result["benchmarks"]
    ad_ver = meta["asciidoctrine_version"]
    ad_sha = meta.get("asciidoctrine_git_commit")
    ad_label = f"{ad_ver} ({ad_sha})" if ad_sha else ad_ver
    scope = f"partial={meta['partial_targets']}" if meta.get("partial_targets") else "full-site"

    print()
    print(f"Golem Benchmark ({meta['runs']} run(s), {scope})")
    print(f"  asciidoctrine : {ad_label}")
    print(f"  golem commit  : {meta.get('golem_git_commit') or 'unknown'}")
    print(f"  python        : {meta['python_version']} on {meta['platform']}")
    print()
    header = f"{'Benchmark':<24} {'Median':>9} {'Min':>9} {'Max':>9} {'IQR':>9} {'Pages':>7}"
    print(header)
    print("-" * len(header))
    for key, label in (
        ("cold_full_site", "Cold Full-Site"),
        ("warm_noop", "Warm No-Op"),
        ("warm_template_only", "Warm Template-Only"),
        ("warm_single_doc_edit", "Warm Single-Doc Edit"),
    ):
        if key not in benches:
            continue
        b = benches[key]
        print(
            f"{label:<24} {b['median_s']:>8.3f}s {b['min_s']:>8.3f}s {b['max_s']:>8.3f}s {b['iqr_s']:>8.3f}s {b['pages']:>7d}"
        )
    cold = benches["cold_full_site"]
    print()
    tm_str = (
        f", tracemalloc peak = {cold['tracemalloc_peak_mb']:.2f} MiB" if cold.get("tracemalloc_peak_mb") is not None else ""
    )
    print(f"Memory (Cold): peak RSS = {cold['peak_rss_mb']:.2f} MiB{tm_str}")


def _print_comparison(baseline: dict[str, Any], current: dict[str, Any]) -> None:
    base_meta = baseline.get("metadata", {})
    curr_meta = current.get("metadata", {})
    print()
    print(
        f"Comparison: baseline asciidoctrine={base_meta.get('asciidoctrine_version', '?')} "
        f"vs current asciidoctrine={curr_meta.get('asciidoctrine_version', '?')}"
    )
    header = f"{'Benchmark':<24} {'Baseline':>10} {'Current':>10} {'Delta':>10} {'Speedup':>10}"
    print(header)
    print("-" * len(header))
    base_b = baseline.get("benchmarks", {})
    curr_b = current.get("benchmarks", {})
    for key, label in (
        ("cold_full_site", "Cold Full-Site"),
        ("warm_noop", "Warm No-Op"),
        ("warm_template_only", "Warm Template-Only"),
        ("warm_single_doc_edit", "Warm Single-Doc Edit"),
    ):
        if key not in base_b or key not in curr_b:
            continue
        b_med = float(base_b[key]["median_s"])
        c_med = float(curr_b[key]["median_s"])
        delta = c_med - b_med
        speedup = (b_med / c_med) if c_med > 0 else float("inf")
        pct = ((b_med - c_med) / b_med * 100.0) if b_med > 0 else 0.0
        print(f"{label:<24} {b_med:>9.3f}s {c_med:>9.3f}s {delta:>+9.3f}s {speedup:>5.2f}x ({pct:+.1f}%)")

    if "cold_full_site" in base_b and "cold_full_site" in curr_b:
        b_rss = float(base_b["cold_full_site"].get("peak_rss_mb", 0.0))
        c_rss = float(curr_b["cold_full_site"].get("peak_rss_mb", 0.0))
        print(f"{'Peak RSS (MiB)':<24} {b_rss:>10.2f} {c_rss:>10.2f} {c_rss - b_rss:>+10.2f}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Benchmark Golem self-hosted docs builds.")
    parser.add_argument("--runs", type=int, default=3, help="Number of iterations per benchmark (default: 3).")
    parser.add_argument(
        "--partial",
        action="append",
        default=None,
        help="Optional partial target path(s) to benchmark instead of the full site (repeatable).",
    )
    parser.add_argument(
        "--tracemalloc",
        action="store_true",
        help="Enable tracemalloc peak heap measurement during cold runs (adds runtime overhead).",
    )
    parser.add_argument("--json-out", type=Path, default=None, help="Write benchmark results JSON to this path.")
    parser.add_argument("--compare", type=Path, default=None, help="Compare against a baseline JSON file.")
    args = parser.parse_args(argv)

    result = run_benchmarks(runs=args.runs, partial_targets=args.partial, use_tracemalloc=args.tracemalloc)
    _print_summary(result)

    if args.json_out is not None:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
        print(f"\nWrote JSON results to {args.json_out}")

    if args.compare is not None:
        baseline = json.loads(args.compare.read_text(encoding="utf-8"))
        _print_comparison(baseline, result)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
