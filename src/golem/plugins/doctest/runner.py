from __future__ import annotations

from collections.abc import Sequence
import importlib.util
from pathlib import Path
import sys
from typing import Any
import click

from asciidoctest import AsciiDocTestFailure, extract_and_run_docstring_tests
from asciidoctest.parser import parse_adoc_tests
from asciidoctest.runner import run_test_blocks


def _patch_asciidocstring_callout_bug() -> None:
    """Work around asciidocstring crashing when a listing contains callout nodes.

    Upstream issue: https://github.com/webmaven/asciidocstring/issues/12

    ``asciidoctrine`` represents listing callouts (e.g. ``<1>``) as inline nodes
    whose ``.value`` attribute is an ``int``. ``TestBlockExtractorVisitor.visit_listing``
    joins ``inline.value`` for every inline with ``hasattr(inline, "value")``,
    raising ``TypeError: sequence item ...: expected str instance, int found``.
    """
    from asciidocstring.visitors import TestBlockExtractorVisitor

    if getattr(TestBlockExtractorVisitor.visit_listing, "_golem_callout_patched", False):
        return

    orig_visit_listing = TestBlockExtractorVisitor.visit_listing

    def _safe_visit_listing(self: Any, node: Any) -> None:
        inlines = getattr(node, "inlines", None)
        if inlines and any(hasattr(i, "value") and not isinstance(i.value, str) for i in inlines):
            orig_inlines = node.inlines
            node.inlines = [i for i in orig_inlines if not hasattr(i, "value") or isinstance(i.value, str)]
            try:
                orig_visit_listing(self, node)
            finally:
                node.inlines = orig_inlines
            return
        orig_visit_listing(self, node)

    _safe_visit_listing._golem_callout_patched = True  # type: ignore[attr-defined]
    _safe_visit_listing._golem_orig_visit_listing = orig_visit_listing  # type: ignore[attr-defined]
    TestBlockExtractorVisitor.visit_listing = _safe_visit_listing  # type: ignore[method-assign]


def _patch_asciidoctest_docstring_fastpath() -> None:
    """Skip full AsciiDoc parsing for docstrings that cannot contain a listing block.

    Upstream issue: https://github.com/webmaven/asciidoctest/issues/19

    ``asciidoctest._run_tests_on_module`` walks every class member (including
    inherited stdlib/builtin methods) and invokes ``extract_docstring_tests``
    on each docstring. Guarding against docstrings without listing delimiters
    avoids thousands of redundant Lark parses.
    """
    import asciidoctest.docstring_extractor as _de
    import asciidoctest.parser as _parser

    orig_extract = _parser.extract_docstring_tests
    if getattr(orig_extract, "_golem_fastpath_patched", False):
        return

    def _fast_extract_docstring_tests(docstring: str, mode: str = "explicit") -> list[Any]:
        if "----" not in docstring and "[source" not in docstring and "[listing" not in docstring:
            return []
        return orig_extract(docstring, mode=mode)

    _fast_extract_docstring_tests._golem_fastpath_patched = True  # type: ignore[attr-defined]
    _fast_extract_docstring_tests._golem_orig_extract = orig_extract  # type: ignore[attr-defined]
    _parser.extract_docstring_tests = _fast_extract_docstring_tests  # type: ignore[assignment]
    _de.extract_docstring_tests = _fast_extract_docstring_tests  # type: ignore[assignment]


def _resolve_package_module(path: Path) -> tuple[str | None, Path | None]:
    """Resolve a ``.py`` file inside a Python package to ``(module_name, pkg_root)``.

    Workaround for https://github.com/webmaven/asciidoctest/issues/22.

    Returns ``(None, None)`` if *path* is not inside a package (no ``__init__.py``
    in its directory).
    """
    resolved = path.resolve()
    if resolved.suffix != ".py" or not resolved.is_file():
        return None, None

    if not (resolved.parent / "__init__.py").exists():
        return None, None

    parts: list[str] = []
    if resolved.name != "__init__.py":
        parts.append(resolved.stem)

    curr = resolved.parent
    while (curr / "__init__.py").exists():
        parts.append(curr.name)
        curr = curr.parent

    if not parts:
        return None, None

    parts.reverse()
    return ".".join(parts), curr


def run_adoc_file(
    path: Path | str,
    mode: str = "explicit",
    split_sections: bool = False,
    verbose_detail: bool = False,
) -> tuple[int, int, list[str]]:
    """Execute AsciiDoc doctest blocks extracted from a single .adoc file.

    Parameters:
        path (Path | str): Path to the .adoc file.
        mode (str): DocTest execution mode (``"explicit"``, ``"eager"``, ``"auto"``).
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

    _patch_asciidocstring_callout_bug()

    try:
        blocks = parse_adoc_tests(content, mode=mode)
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
            sec_id = (getattr(block, "attributes", None) or {}).get("__section_id__")
            sections_map.setdefault(sec_id, []).append(block)

        total_passed = 0
        total_failed = 0
        errors: list[str] = []

        for sec_blocks in sections_map.values():
            sec_globals: dict[str, Any] = {
                "__file__": str(file_path.resolve()),
                "__name__": "__main__",
            }
            try:
                run_test_blocks(sec_blocks, sec_globals)
                total_passed += len(sec_blocks)
            except AsciiDocTestFailure as e:
                total_failed += 1
                errors.append(f"[{file_path}] {e}")
            except Exception as e:
                total_failed += 1
                errors.append(f"[{file_path}] Unexpected error: {e}")

        return total_passed, total_failed, errors

    shared_globals: dict[str, Any] = {"__file__": str(file_path.resolve()), "__name__": "__main__"}
    try:
        run_test_blocks(blocks, shared_globals)
        return len(blocks), 0, []
    except AsciiDocTestFailure as e:
        return 0, 1, [f"[{file_path}] {e}"]
    except Exception as e:
        return 0, 1, [f"[{file_path}] Unexpected error: {e}"]


def run_docstring_tests(source_target: Path | str, mode: str = "explicit") -> tuple[int, int, list[str]]:
    """Extract and execute AsciiDoc docstring tests from a Python file, directory, or module.

    Parameters:
        source_target (Path | str): Python file, directory, or module to extract tests from.
        mode (str): DocTest execution mode (``"explicit"``, ``"eager"``, ``"auto"``).
    Returns:
        tuple[int, int, list[str]]: (passed_count, failed_count, error_messages)
    """
    _patch_asciidocstring_callout_bug()
    _patch_asciidoctest_docstring_fastpath()

    target: Path | str = source_target
    added_sys_path: str | None = None
    preexisting_top_pkg = True
    top_pkg: str | None = None

    if isinstance(source_target, Path) or (isinstance(source_target, str) and Path(source_target).is_file()):
        file_path = Path(source_target).resolve()
        module_name, pkg_root = _resolve_package_module(file_path)
        if module_name is not None and pkg_root is not None:
            # Prefer passing the dotted module name so Python executes relative
            # imports within the proper package context.
            if module_name in sys.modules:
                existing_file = getattr(sys.modules[module_name], "__file__", None)
                if existing_file and Path(existing_file).resolve() == file_path:
                    target = module_name
            else:
                spec = None
                try:
                    spec = importlib.util.find_spec(module_name)
                except (ImportError, ValueError, ModuleNotFoundError):
                    spec = None

                if spec is not None and spec.origin and Path(spec.origin).resolve() == file_path:
                    target = module_name
                else:
                    pkg_root_str = str(pkg_root)
                    top_pkg = module_name.split(".", 1)[0]
                    preexisting_top_pkg = top_pkg in sys.modules
                    if not preexisting_top_pkg and pkg_root_str not in sys.path:
                        sys.path.insert(0, pkg_root_str)
                        added_sys_path = pkg_root_str
                        target = module_name

    try:
        stats = extract_and_run_docstring_tests(target, mode=mode)
        passed = stats.get("passed", 0)
        failed = stats.get("failed", 0)
        return passed, failed, []
    except AsciiDocTestFailure as e:
        return 0, 1, [str(e)]
    except Exception as e:
        return 0, 1, [f"Error extracting docstring tests from {source_target}: {e}"]
    finally:
        if added_sys_path is not None:
            if sys.path and sys.path[0] == added_sys_path:
                sys.path.pop(0)
            elif added_sys_path in sys.path:
                sys.path.remove(added_sys_path)
            if top_pkg is not None and not preexisting_top_pkg:
                prefix = f"{top_pkg}."
                for mod_key in [k for k in sys.modules if k == top_pkg or k.startswith(prefix)]:
                    sys.modules.pop(mod_key, None)


def run_path(
    path: Path | str,
    mode: str = "explicit",
    fail_fast: bool = False,
    split_sections: bool = False,
    verbose_detail: bool = False,
) -> tuple[int, int, list[str]]:
    """Execute AsciiDoc doctests for a single file or recursively for a directory.

    Parameters:
        path (Path | str): Path to a file or directory.
        mode (str): DocTest execution mode (``"explicit"``, ``"eager"``, ``"auto"``).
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
            return run_docstring_tests(target, mode=mode)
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
            passed, failed, errors = run_docstring_tests(py_file, mode=mode)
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
    mode: str = "explicit",
    verbose: bool = False,
    verbose_detail: bool = False,
    fail_fast: bool = False,
    split_sections: bool = False,
) -> int:
    """Run all specified test paths and/or Python source targets.

    Parameters:
        paths (Sequence[Path | str] | None): Paths to test files or directories.
        source (str | None): Python package or source file to extract tests from.
        mode (str): DocTest execution mode (``"explicit"``, ``"eager"``, ``"auto"``).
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
        passed, failed, errors = run_docstring_tests(source, mode=mode)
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
                    passed, failed, errors = run_docstring_tests(p_path, mode=mode)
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
