from __future__ import annotations

import logging
from pathlib import Path
import sys
from typing import TYPE_CHECKING, Any, Sequence

from asciidoctrine.nodes import Admonition, Paragraph, Text
import click

from golem.model import AsgTransformer, Node
from golem.plugins import hookimpl
import asciidoctype
import griffe
from .core import ApiGenOptions, AsciiDocApi
from golem.diagnostics import Diagnostic, format_diagnostic


def _invsphinx_hint(url: str, error: str | None) -> str:
    """Return a helpful suggestion for resolving an intersphinx inventory load failure."""
    if error is None:
        return "Check that the URL serves a valid Sphinx objects.inv file."
    error_lower = error.lower()
    if "http 404" in error_lower:
        return (
            f"The URL '{url}/objects.inv' returned 404. "
            "Check the inventory URL in [api.intersphinx], or try appending '/objects.inv' manually "
            "to confirm the path. You can also use a local path: [api.intersphinx] name = ['https://...', 'local/objects.inv']"
        )
    if "http 403" in error_lower:
        return (
            f"The URL '{url}/objects.inv' returned 403 (forbidden). "
            "The site may block automated fetching. Try downloading objects.inv manually and "
            "referencing it locally: [api.intersphinx] name = ['https://...', '/path/to/objects.inv']"
        )
    if "cannot reach" in error_lower or "connection" in error_lower or "dns" in error_lower:
        return (
            f"Cannot reach '{url}'. Check your network connection or the inventory URL. "
            "Alternatively, download objects.inv and reference it locally: "
            "[api.intersphinx] name = ['https://...', '/path/to/objects.inv']"
        )
    if "parse" in error_lower:
        return (
            f"The inventory at '{url}/objects.inv' could not be parsed. "
            "It may not be a valid Sphinx objects.inv file. "
            "Try a different URL or provide a local file: "
            "[api.intersphinx] name = ['https://...', '/path/to/objects.inv']"
        )
    return (
        f"Failed to load '{url}/objects.inv': {error}. "
        "Check the inventory URL in [api.intersphinx], or use a local path: "
        "[api.intersphinx] name = ['https://...', '/path/to/objects.inv']"
    )


_TEMPLATES_DIR: Path = Path(__file__).parent / "templates" / "html5"
if _TEMPLATES_DIR.exists():
    asciidoctype.AsciiDoctypeRenderer.register_template_directory(_TEMPLATES_DIR)

if TYPE_CHECKING:
    from golem.config import GolemConfig

__all__ = [
    "AsciiDocApi",
    "ApiGenOptions",
    "ApidocMacroTransformer",
    "on_asg_created",
    "on_build_start",
    "golem_add_subcommands",
    "generate_api_docs",
]

logger = logging.getLogger("golem.plugins.apidoc")


class ApidocMacroTransformer(AsgTransformer):
    """AST transformer that splices `golem.apidoc::target[...]` block macros into document ASG."""

    def __init__(self, search_paths: Sequence[str | Path] | None = None) -> None:
        super().__init__()
        self.search_paths: list[str | Path] = list(search_paths) if search_paths is not None else list(sys.path)

    def transform(self, asg: Node) -> Node:
        """Visit the ASG tree, expanding any ``golem.apidoc`` macro nodes.

        Returns the transformed node, or the original if the result is not a Node.
        """
        result = self.visit(asg)
        return result if isinstance(result, Node) else asg

    def generic_visit(self, node: Node, **kwargs: Any) -> Any:
        """Dispatch to macro expansion for ``golem.apidoc`` nodes, else default traversal.

        Escaped macro nodes (``\\golem.apidoc``) are unescaped back to literal text.
        """
        if getattr(node, "name", None) == "golem.apidoc":
            return self._expand_macro_node(node)
        if getattr(node, "name", None) in (r"\golem.apidoc", "\\golem.apidoc"):
            return self._unescape_macro_node(node)
        return super().generic_visit(node, **kwargs)

    def visit_text(self, node: Node, **kwargs: Any) -> Any:
        """Unescape escaped ``\\golem.apidoc::`` sequences inside text nodes."""
        if isinstance(node, Text) and r"\golem.apidoc::" in node.value:
            node.value = node.value.replace(r"\golem.apidoc::", "golem.apidoc::")
        return node

    def _unescape_macro_node(self, node: Node) -> list[Node]:
        attrs = getattr(node, "attributes", {}) or {}
        target = attrs.get("target", "")
        other_attrs = [f"{k}={v}" for k, v in attrs.items() if k != "target"]
        attr_str = f"[{','.join(other_attrs)}]" if other_attrs else "[]"
        return [Paragraph(inlines=[Text(f"golem.apidoc::{target}{attr_str}")])]

    def _expand_macro_node(self, node: Node) -> list[Node]:
        attrs = getattr(node, "attributes", {}) or {}
        target = attrs.get("target")
        if not target:
            return []
        target = str(target).strip("'\"")

        depth = attrs.get("depth", "all")
        style = attrs.get("style", "auto")
        offset_str = attrs.get("heading_level_offset") or attrs.get("heading_offset") or attrs.get("offset") or "0"
        try:
            heading_offset = int(offset_str)
        except (ValueError, TypeError):
            heading_offset = 0

        options = ApiGenOptions(docstring_style=style, depth=depth)
        api = AsciiDocApi(search_paths=self.search_paths, options=options)
        try:
            nodes = api.get_asg_nodes(target, depth=depth, heading_level_offset=heading_offset)
            AsciiDocApi.ensure_absolute_levels(nodes, base_level=2 + heading_offset)
            return nodes
        except Exception as e:
            logger.warning("Golem ApiDoc macro error for target '%s': %s", target, e)
            return [
                Admonition(
                    variant="warning",
                    blocks=[Paragraph(inlines=[Text(f"Golem ApiDoc: Could not resolve target '{target}': {e}")])],
                )
            ]


@hookimpl
def on_asg_created(asg: Node, doc_path: Path | None = None) -> Node:
    """ASG transform hook: splices golem.apidoc block macros into the document ASG."""
    if not isinstance(asg, Node):
        return asg
    return ApidocMacroTransformer().transform(asg)


def generate_api_docs(
    packages: list[str],
    output_dir: str | Path,
    search_paths: Sequence[str | Path] | None = None,
    docstring_style: str | griffe.DocstringStyle | griffe.Parser = "auto",
    format: str = "macro",
    intersphinx_mapping: dict[str, tuple[str, str]] | None = None,
) -> dict[str, str]:
    """Generate API documentation files on disk for specified packages.

    [parameters]
    `packages` (list[str]):: List of Python package or module names to document.
    `output_dir` (str | Path):: Output directory for generated .adoc files.
    `search_paths` (list[str | Path] | None):: Python import search paths.
    `docstring_style` (str):: Docstring parser style. Defaults to ``"auto"``.
    `format` (str):: Output format (``"macro"``). Defaults to ``"macro"``.
    `intersphinx_mapping` (dict[str, tuple[str, str]] | None):: Intersphinx
        inventory mappings: inventory name → (inventory URL, local path).
        Defaults to ``None`` (no intersphinx links).

    [returns]
    `dict[str, str]`:: Mapping of generated file paths to their content.
    """
    out_path = Path(output_dir)
    out_path.mkdir(parents=True, exist_ok=True)

    # Load intersphinx inventories
    intersphinx_inventory: dict[str, dict[str, str]] = {}
    if intersphinx_mapping:
        from .core.intersphinx import fetch_objects_inv

        loaded = 0
        for name, (url, _local_path) in intersphinx_mapping.items():
            inventory, error = fetch_objects_inv(url)
            if inventory:
                logger.info("Loaded intersphinx inventory '%s' from %s (%d symbols)", name, url, len(inventory))
                intersphinx_inventory.update(inventory)
                loaded += 1
            else:
                diag = Diagnostic(
                    file="golem.plugins.apidoc",
                    message=f"Intersphinx inventory '{name}' from {url} could not be loaded: {error or 'unknown error'}",
                    error_type=error or "unknown",
                    context=_invsphinx_hint(url, error),
                    severity="warning",
                )
                logger.warning(format_diagnostic(diag))
        if loaded:
            logger.info("Loaded %d/%d intersphinx inventories", loaded, len(intersphinx_mapping))

    options = ApiGenOptions(docstring_style=docstring_style)
    api = AsciiDocApi(search_paths=search_paths or sys.path, options=options, intersphinx_inventory=intersphinx_inventory)

    all_generated: dict[str, str] = {}
    for pkg in packages:
        pkg_docs = api.generate_package_docs(pkg, format=format)
        for rel_file, content in pkg_docs.items():
            dest = out_path / rel_file
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(content, encoding="utf-8")
            all_generated[str(dest)] = content

    return all_generated


@hookimpl
def on_build_start(config: GolemConfig) -> None:
    """Generate API documentation before compilation begins.

    Runs when `config.api_packages` is set.
    Writes AsciiDoc source files into `config.content_dir / config.api_output_dir`
    (defaults to `content_dir/api`) using the `generate_api_docs` core pipeline.
    When `config.api_packages` is empty or `None`, this hook is a no-op.

    On failure, logs a warning and continues unless `config.strict` is `True`,
    in which case the original exception propagates and the build is halted.

    [parameters]
    `config` (GolemConfig):: The active site configuration for this build.

    [raises]
    `Exception`:: Re-raised verbatim when `config.strict` is `True` and API
        doc generation fails. Swallowed with a warning when `config.strict` is `False`.
    """
    if getattr(config, "api_packages", None):
        try:
            dest_dir = Path(config.content_dir) / getattr(config, "api_output_dir", "api")
            generate_api_docs(
                packages=config.api_packages,
                output_dir=dest_dir,
                search_paths=[Path.cwd(), Path("src")] + [Path(p) for p in sys.path if p],
                docstring_style=getattr(config, "api_docstring_style", "auto"),
                intersphinx_mapping=getattr(config, "intersphinx_mapping", None),
            )
        except Exception as e:
            logger.warning("Failed to generate API documentation during build: %s", e)
            if getattr(config, "strict", False):
                raise


@hookimpl
def golem_add_subcommands(cli: click.Group) -> None:
    """Register the 'apidoc' subcommand with the Golem CLI."""

    @cli.command("apidoc")
    @click.argument("package", required=False)
    @click.option("--output", "-o", default=None, help="Output directory for generated .adoc files")
    @click.option("--docstring-style", "-s", default="auto", help="Docstring style (google, numpy, sphinx, auto)")
    def apidoc_command(
        package: str | None = None,
        output: str | None = None,
        docstring_style: str = "auto",
    ) -> None:
        """Generate AsciiDoc API reference documentation for Python packages."""
        from golem.config import find_default_config_path, load_config

        config = load_config(find_default_config_path())
        packages_to_build: list[str] = []
        if package:
            packages_to_build.append(package)
        elif config.api_packages:
            packages_to_build.extend(config.api_packages)

        if not packages_to_build:
            click.echo("No package specified and no api_packages configured in golem.toml/pyproject.toml.")
            return

        dest_dir = Path(output) if output else Path(config.content_dir) / config.api_output_dir

        click.echo(f"Generating API documentation for: {', '.join(packages_to_build)} -> {dest_dir}")
        generated = generate_api_docs(
            packages=packages_to_build,
            output_dir=dest_dir,
            search_paths=[Path.cwd(), Path("src")] + [Path(p) for p in sys.path if p],
            docstring_style=docstring_style or config.api_docstring_style,
            intersphinx_mapping=getattr(config, "intersphinx_mapping", None),
        )
        click.echo(f"Successfully generated {len(generated)} API documentation file(s).")
