from __future__ import annotations

from pathlib import Path
from collections.abc import Sequence
import click
import importlib

from asciidoctest import ExecutionMode
from golem.plugins import hookimpl
from .runner import (
    run_adoc_file,
    run_all,
    run_docstring_tests,
    run_path,
)

__all__ = [
    "golem_add_subcommands",
    "run_doctests",
    "run_adoc_file",
    "run_docstring_tests",
    "run_path",
    "run_all",
]


def run_doctests(
    paths: Sequence[Path | str] | None = None,
    source: str | None = None,
    mode: ExecutionMode = "explicit",
    verbose: bool = False,
    fail_fast: bool = False,
    split_sections: bool = False,
    verbose_detail: bool = False,
) -> int:
    """Programmatic entry point to run AsciiDoc doctests.

    Parameters:
        paths (Sequence[Path | str] | None): Paths to test files or directories.
        source (str | None): Python package or source file to extract tests from.
        mode (ExecutionMode): DocTest execution mode (``"explicit"`` or ``"eager"``).
        verbose (bool): Whether to print per-path verbose output (default: False;
            the CLI sets this to True unless ``--quiet`` is used).
        fail_fast (bool): Whether to stop on the first failure.
        split_sections (bool): Whether to split tests by section.
        verbose_detail (bool): Whether to print fine-grained per-block progress
            (default: False; the CLI sets this when ``--verbose`` is used).
    Returns:
        int: 0 if all tests passed, 1 if any failure occurred.
    """
    target_paths: list[Path | str] = []
    if paths:
        target_paths.extend(paths)
    elif not source:
        # Fallback to config content_dir or docs directory
        from golem.config import find_default_config_path, load_config

        config = None
        config_path = find_default_config_path()
        if config_path.exists():
            try:
                config = load_config(config_path)
                content_dir = Path(config.content_dir)
                if content_dir.exists():
                    target_paths.append(content_dir)
            except Exception:
                pass
        if not target_paths:
            docs_dir = Path("docs")
            if docs_dir.exists():
                target_paths.append(docs_dir)

        # When no explicit paths/source were given, also scan the Python source tree
        # for docstring doctests when an API build context is configured.
        # Apidoc-published doctests live in source docstrings (they are NOT rendered
        # as >>> blocks in .adoc files), so scanning docs/ alone would miss them.
        # Only do this if api_packages is configured — otherwise skip source directories
        # entirely so Golem can be used as a generic documentation engine for other projects.
        if config is not None and hasattr(config, "api_packages") and config.api_packages:
            for pkg in config.api_packages:
                try:
                    mod = importlib.import_module(pkg)
                    if mod.__file__ is None:
                        continue
                    src_dir = Path(mod.__file__).parent.resolve()
                    if src_dir.exists():
                        target_paths.append(src_dir)
                except Exception:
                    continue

        # Explicitly configured doctest source directories (for non-API use cases
        # like papers or plain documentation sites with Python code examples).
        if config is not None and hasattr(config, "doctest_source_dirs"):
            for configured_src_dir in config.doctest_source_dirs:
                p = Path(configured_src_dir)
                if p.exists():
                    target_paths.append(p)

    if verbose:
        for target_path in target_paths:
            click.echo(f"Per file path: {target_path}")

    return run_all(
        paths=target_paths,
        source=source,
        mode=mode,
        verbose=verbose,
        verbose_detail=verbose_detail,
        fail_fast=fail_fast,
        split_sections=split_sections,
    )


@hookimpl
def golem_add_subcommands(cli: click.Group) -> None:
    """Register the 'doctest' subcommand with Click CLI."""

    @cli.command("doctest")
    @click.argument("paths", nargs=-1, type=click.Path())
    @click.option(
        "-m",
        "--mode",
        type=click.Choice(["explicit", "eager"]),
        default="explicit",
        help="DocTest execution mode (explicit, eager)",
    )
    @click.option(
        "-s",
        "--source",
        default=None,
        help="Python package or source file to extract docstring tests from",
    )
    @click.option(
        "-q",
        "--quiet",
        is_flag=True,
        default=False,
        help="Suppress verbose output (old behavior)",
    )
    @click.option(
        "-v",
        "--verbose",
        is_flag=True,
        default=False,
        help="Show detailed per-block test progress and outputs",
    )
    @click.option(
        "-x",
        "--fail-fast",
        is_flag=True,
        default=False,
        help="Stop immediately on the first test failure",
    )
    @click.option(
        "--split-sections",
        is_flag=True,
        default=False,
        help="Split doctest execution per section rather than per document",
    )
    def doctest_command(
        paths: tuple[str, ...],
        mode: ExecutionMode = "explicit",
        source: str | None = None,
        quiet: bool = False,
        verbose: bool = False,
        fail_fast: bool = False,
        split_sections: bool = False,
    ) -> None:
        """Run interactive AsciiDoc doctests on documentation and source files."""
        if quiet and verbose:
            raise click.exceptions.BadParameter("--quiet and --verbose are mutually exclusive")
        if quiet:
            # Quiet: minimal output (old behavior)
            show_per_path = False
            show_per_block = False
        elif verbose:
            # Verbose: per-path + per-block detail
            show_per_path = True
            show_per_block = True
        else:
            # Informative (default): per-path only
            show_per_path = True
            show_per_block = False

        exit_code = run_doctests(
            paths=list(paths) if paths else None,
            source=source,
            mode=mode,
            verbose=show_per_path,
            verbose_detail=show_per_block,
            fail_fast=fail_fast,
            split_sections=split_sections,
        )
        if exit_code != 0:
            raise click.exceptions.Exit(exit_code)
