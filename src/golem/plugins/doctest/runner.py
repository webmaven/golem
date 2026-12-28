from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Any, cast
import click

from asciidoctest import (
    AsciiDoctestFailure,
    ExecutionMode,
    TestSuiteResult,
    extract_blocks,
    run_blocks,
    run_docstrings,
)

__all__ = [
    "run_adoc_file",
    "run_all",
    "run_docstring_tests",
    "run_path",
]


def _normalize_mode(mode: str) -> ExecutionMode:
    if mode == "eager":
        return "eager"
    if mode == "explicit":
        return "explicit"
    raise ValueError(f"Invalid doctest execution mode: {mode!r} (expected 'explicit' or 'eager')")


def run_adoc_file(
    path: Path | str,
    mode: ExecutionMode = "explicit",
    split_sections: bool = False,
    verbose_detail: bool = False,
) -> tuple[int, int, list[str]]:
    """Execute AsciiDoc doctest blocks extracted from a single .adoc file.

    Parameters:
        path (Path | str): Path to the .adoc file.
        mode (ExecutionMode): DocTest execution mode (``"explicit"`` or ``"eager"``).
        split_sections (bool): Whether to split tests by section.
        verbose_detail (bool): Whether to print fine-grained per-block progress.
    Returns:
        tuple[int, int, list[str]]: (passed_count, failed_count, error_messages)
    """
    file_path = Path(path)
    if not file_path.exists() or not file_path.is_file():
        return 0, 1, [f"File not found: {file_path}"]

    try:
        content = file_path.read_text(encoding="utf-8")
    except Exception as e:
        return 0, 1, [f"Failed to read {file_path}: {e}"]

    exec_mode = _normalize_mode(mode)
    try:
        blocks = extract_blocks(content, mode=exec_mode, base_dir=file_path.parent)
    except Exception as e:
        return 0, 1, [f"[{file_path}] AsciiDoc parse error: {e}"]

    if verbose_detail and blocks:
        for block in blocks:
            click.echo(f"  Block: {block}")

    if not blocks:
        return 0, 0, []

    if split_sections:
        sections_map: dict[Any, list[Any]] = {}
        for block in blocks:
            sections_map.setdefault(getattr(block, "section_id", 0), []).append(block)

        total_passed = 0
        total_failed = 0
        errors: list[str] = []

        for sec_blocks in sections_map.values():
            sec_globals: dict[str, Any] = {
                "__file__": str(file_path.resolve()),
                "__name__": "__main__",
            }
            try:
                res: TestSuiteResult = run_blocks(sec_blocks, globs=sec_globals)
                total_passed += res.passed
                total_failed += res.failed
                if not res.ok:
                    for detail in res.failures:
                        errors.append(f"[{file_path}] {detail.message}")
            except AsciiDoctestFailure as e:
                total_failed += 1
                errors.append(f"[{file_path}] {e}")
            except Exception as e:
                total_failed += 1
                errors.append(f"[{file_path}] Unexpected error: {e}")

        return total_passed, total_failed, errors

    shared_globals: dict[str, Any] = {"__file__": str(file_path.resolve()), "__name__": "__main__"}
    try:
        res = run_blocks(blocks, globs=shared_globals)
        errors = [f"[{file_path}] {detail.message}" for detail in res.failures] if not res.ok else []
        return res.passed, res.failed, errors
    except AsciiDoctestFailure as e:
        return 0, 1, [f"[{file_path}] {e}"]
    except Exception as e:
        return 0, 1, [f"[{file_path}] Unexpected error: {e}"]


def run_docstring_tests(
    source_target: Path | str,
    mode: ExecutionMode = "explicit",
    fail_fast: bool = False,
) -> tuple[int, int, list[str]]:
    """Extract and execute AsciiDoc docstring tests from a Python file, directory, or module.

    Parameters:
        source_target (Path | str): Python file, directory, or module to extract tests from.
        mode (ExecutionMode): DocTest execution mode (``"explicit"`` or ``"eager"``).
        fail_fast (bool): Whether to stop on the first failure.
    Returns:
        tuple[int, int, list[str]]: (passed_count, failed_count, error_messages)
    """
    exec_mode = _normalize_mode(mode)
    try:
        res: TestSuiteResult = run_docstrings(cast(Path | str, source_target), mode=exec_mode, fail_fast=fail_fast)
        errors: list[str] = []
        if not res.ok:
            for detail in res.failures:
                if detail.name and detail.name not in detail.message:
                    errors.append(f"{detail.name}: {detail.message}")
                else:
                    errors.append(detail.message)
        return res.passed, res.failed, errors
    except AsciiDoctestFailure as e:
        return 0, 1, [str(e)]
    except Exception as e:
        return 0, 1, [f"Error extracting docstring tests from {source_target}: {e}"]


def run_path(
    path: Path | str,
    mode: ExecutionMode = "explicit",
    fail_fast: bool = False,
    split_sections: bool = False,
    verbose_detail: bool = False,
) -> tuple[int, int, list[str]]:
    """Execute AsciiDoc doctests for a single file or recursively for a directory.

    Parameters:
        path (Path | str): Path to a file or directory.
        mode (ExecutionMode): DocTest execution mode (``"explicit"`` or ``"eager"``).
        fail_fast (bool): Whether to stop on the first failure.
        split_sections (bool): Whether to split tests by section.
    Returns:
        tuple[int, int, list[str]]: (passed_count, failed_count, error_messages)
    """
    target = Path(path)
    if not target.exists():
        return 0, 1, [f"Path not found: {target}"]

    if target.is_file():
        if target.suffix == ".py":
            return run_docstring_tests(target, mode=mode, fail_fast=fail_fast)
        return run_adoc_file(
            target,
            mode=mode,
            split_sections=split_sections,
            verbose_detail=verbose_detail,
        )

    if target.is_dir():
        adoc_files = sorted(set(list(target.rglob("*.adoc")) + list(target.rglob("*.asciidoc"))))
        py_files = sorted(target.rglob("*.py"))
        total_passed = 0
        total_failed = 0
        all_errors: list[str] = []

        for adoc_file in adoc_files:
            passed, failed, errors = run_adoc_file(
                adoc_file,
                mode=mode,
                split_sections=split_sections,
                verbose_detail=verbose_detail,
            )
            total_passed += passed
            total_failed += failed
            all_errors.extend(errors)
            if fail_fast and failed > 0:
                break

        for py_file in py_files:
            passed, failed, errors = run_docstring_tests(py_file, mode=mode, fail_fast=fail_fast)
            total_passed += passed
            total_failed += failed
            all_errors.extend(errors)
            if fail_fast and failed > 0:
                break

        return total_passed, total_failed, all_errors

    return 0, 0, []


def run_all(
    paths: Sequence[Path | str] | None = None,
    source: str | None = None,
    mode: ExecutionMode = "explicit",
    verbose: bool = False,
    verbose_detail: bool = False,
    fail_fast: bool = False,
    split_sections: bool = False,
) -> int:
    """Run all specified test paths and/or Python source targets.

    Parameters:
        paths (Sequence[Path | str] | None): Paths to test files or directories.
        source (str | None): Python package or source file to extract tests from.
        mode (ExecutionMode): DocTest execution mode (``"explicit"`` or ``"eager"``).
        verbose (bool): Whether to print per-path verbose output.
        verbose_detail (bool): Whether to print fine-grained per-file progress.
        fail_fast (bool): Whether to stop on the first failure.
        split_sections (bool): Whether to split tests by section.
    Returns:
        int: 0 if all tests passed, 1 if any failure occurred.
    """
    total_passed = 0
    total_failed = 0
    all_errors: list[str] = []

    if source:
        passed, failed, errors = run_docstring_tests(source, mode=mode, fail_fast=fail_fast)
        total_passed += passed
        total_failed += failed
        all_errors.extend(errors)
        if verbose:
            if failed == 0:
                click.echo(f"PASS: Docstring tests for '{source}' ({passed} test(s))")
            else:
                click.echo(f"FAIL: Docstring tests for '{source}'")
        if fail_fast and failed > 0:
            for err in all_errors:
                click.echo(err, err=True)
            click.echo(f"Doctest Summary: {total_passed} passed, {total_failed} failed")
            return 1

    if paths:
        for path in paths:
            p_path = Path(path)
            if p_path.is_file():
                if p_path.suffix == ".py":
                    passed, failed, errors = run_docstring_tests(p_path, mode=mode, fail_fast=fail_fast)
                else:
                    passed, failed, errors = run_adoc_file(
                        p_path,
                        mode=mode,
                        split_sections=split_sections,
                        verbose_detail=verbose_detail,
                    )
            else:
                passed, failed, errors = run_path(
                    p_path,
                    mode=mode,
                    fail_fast=fail_fast,
                    split_sections=split_sections,
                )

            total_passed += passed
            total_failed += failed
            all_errors.extend(errors)

            if verbose:
                if failed == 0:
                    if passed > 0:
                        click.echo(f"PASS: {p_path} ({passed} test(s))")
                    else:
                        click.echo(f"SKIP: {p_path} (0 tests)")
                else:
                    click.echo(f"FAIL: {p_path}")

            if verbose_detail:
                detail_kind = "directory" if p_path.is_dir() else p_path.suffix or "file"
                click.echo(f"  [{detail_kind}] {p_path}: {passed} passed, {failed} failed")

            if fail_fast and failed > 0:
                break

    for err in all_errors:
        click.echo(err, err=True)

    if verbose or total_passed > 0 or total_failed > 0:
        click.echo(f"Doctest Summary: {total_passed} passed, {total_failed} failed")

    return 0 if total_failed == 0 else 1
