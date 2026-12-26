"""

This module handles loading and compiling physical Chameleon `.pt` templates
from disk or the built-in package skeleton template.
"""

from pathlib import Path
from typing import Any
from chameleon import PageTemplate
from golem.config import GolemConfig
from golem.highlighting import PYGMENTS_CSS

__all__ = [
    "BUILTIN_SKELETON_PATH",
    "PageCompiler",
]

BUILTIN_SKELETON_PATH: Path = Path(__file__).parent / "templates" / "default" / "skeleton.pt"
_CACHED_SKELETON_TEMPLATE: PageTemplate | None = None


def _get_builtin_skeleton_template() -> PageTemplate:
    """Load and cache default package skeleton template from src/golem/templates/default/skeleton.pt."""
    global _CACHED_SKELETON_TEMPLATE
    if _CACHED_SKELETON_TEMPLATE is None:
        with open(BUILTIN_SKELETON_PATH, "r", encoding="utf-8") as f:
            _CACHED_SKELETON_TEMPLATE = PageTemplate(f.read())
    return _CACHED_SKELETON_TEMPLATE


class PageCompiler:
    """

    Compiles body fragments into complete HTML pages using Chameleon templates.

    === Examples

    [source,python]
    ----
    >>> from golem.config import GolemConfig
    >>> from golem.templates import PageCompiler
    >>> config = GolemConfig(output_dir="dist")
    >>> compiler = PageCompiler(config)
    >>> html = compiler.compile_page("Sample Page", "<p>Paragraph content</p>", "")
    >>> "<title>Sample Page</title>" in html or "Sample Page" in html
    True
    >>> "<p>Paragraph content</p>" in html
    True

    ----
    """

    def __init__(self, config: GolemConfig):
        """

        Initialize the compiler with a Golem configuration.
        """
        self.config = config
        self._disk_template_cache: dict[Path, tuple[float, PageTemplate]] = {}
        self._pkg_default_template = self._load_builtin_template()
        self.default_template = self._load_builtin_template()

    def _get_disk_template(self, template_path: Path) -> PageTemplate:
        """Load and cache a PageTemplate from disk with mtime invalidation.

        [parameters]
        `template_path` (Path):: Path to the template file on disk.

        [returns]
        `PageTemplate`:: Compiled Chameleon PageTemplate instance.
        """
        template_path = Path(template_path)
        mtime = template_path.stat().st_mtime
        if template_path in self._disk_template_cache:
            cached_mtime, cached_template = self._disk_template_cache[template_path]
            if cached_mtime == mtime:
                return cached_template

        with open(template_path, "r", encoding="utf-8") as f:
            template_content = f.read()
        template = PageTemplate(template_content)
        self._disk_template_cache[template_path] = (mtime, template)
        return template

    def _load_builtin_template(self) -> PageTemplate:
        """Load default package skeleton template from src/golem/templates/default/skeleton.pt."""
        return _get_builtin_skeleton_template()

    def compile_page(
        self,
        title: str = "",
        body_html: str = "",
        toc_html: str = "",
        template_path: Path | None = None,
        nav_html: str = "",
        nav_tree: list[dict] | None = None,
        current_path: str = "",
        custom_css: list[str] | None = None,
        custom_js: list[str] | None = None,
        prev_page: dict[str, str] | None = None,
        next_page: dict[str, str] | None = None,
        body_class: str = "",
        content_class: str = "",
        pygments_css: str | None = None,
        **extra_context: Any,
    ) -> str:
        """

        Compile a full static page.

        [parameters]
        `title` (str, optional):: Document title.
        `body_html` (str, optional):: Processed HTML body text.
        `toc_html` (str, optional):: Rendered Table of Contents HTML.
        `template_path` (Path | None, optional):: Optional layout override path.
        `nav_html` (str, optional):: Rendered left navigation HTML.
        `nav_tree` (list[str] | None, optional):: Hierarchical site map navigation tree.
        `current_path` (str, optional):: Optional document path relative to content dir, using normalized POSIX separators (e.g. ``"guide/x.adoc"``). The empty string is accepted when no page-relative path is available.
        `custom_css` (list[str] | None, optional):: Custom CSS stylesheet links to inject.
        `custom_js` (list[str] | None, optional):: Custom JS script links to inject.
        `prev_page` (dict[str, str] | None, optional):: Previous document metadata for pagination.
        `next_page` (dict[str, str] | None, optional):: Next document metadata for pagination.
        `body_class` (str, optional):: CSS classes applied to the `<body>` element.
        `content_class` (str, optional):: Additional CSS classes applied to `<main id="golem-content">`.
        `pygments_css` (str | None, optional):: Optional custom Pygments CSS string to inject into the template.
        `**extra_context` (Any):: Additional context variables injected by plugins or custom callers.

        [returns]
        `str`:: The complete rendered HTML page.
        """
        for forbidden in ("body_content", "page_title", "page_class"):
            if forbidden in extra_context:
                raise TypeError(f"compile_page() got an unexpected keyword argument '{forbidden}'")

        if current_path:
            from pathlib import PurePosixPath

            path = PurePosixPath(current_path)
            if (
                "\\" in current_path
                or path.is_absolute()
                or (len(current_path) >= 2 and current_path[1] == ":")
                or any(part in ("", ".", "..") for part in current_path.split("/"))
                or path.as_posix() != current_path
            ):
                raise ValueError(
                    "compile_page() expected current_path to be a normalized, relative POSIX path "
                    "using forward slashes (for example 'guide/x.adoc'); "
                    f"got {current_path!r}. Pass an empty string if no relative page path is available."
                )

        effective_body_class = (body_class or "").strip()
        effective_content_class = (content_class or "").strip()
        effective_pygments_css = pygments_css if pygments_css is not None else PYGMENTS_CSS

        # Compute a depth-relative path back to the site root so the header
        # home-link works at any deployment base path (e.g. /golem/ on GitHub
        # Pages), without requiring a site_url to be configured.
        from pathlib import PurePosixPath

        _depth = len(PurePosixPath(current_path).parent.parts) if current_path else 0
        root_path = ("../" * _depth) if _depth else "./"

        import golem

        generator_version = getattr(golem, "__version__", "0.2.0a1")

        if template_path is not None:
            template = self._get_disk_template(template_path)
        else:
            # Check for user's scaffolded custom templates directory first
            user_pt = Path(self.config.templates_dir) / "page.pt" if getattr(self.config, "templates_dir", None) else None
            if user_pt and user_pt.exists():
                template = self._get_disk_template(user_pt)
            else:
                # Fallback to configured themes folder override if exists
                theme_dir = Path("themes") / self.config.theme
                skeleton_pt = theme_dir / "skeleton.pt"
                if not skeleton_pt.exists():
                    skeleton_pt = theme_dir / "templates" / "skeleton.pt"
                if skeleton_pt.exists():
                    template = self._get_disk_template(skeleton_pt)
                else:
                    template = self.default_template

        try:
            default_layout = self.default_template.macros["layout"]
        except (KeyError, AttributeError):
            try:
                default_layout = self._pkg_default_template.macros["layout"]
            except (KeyError, AttributeError):
                default_layout = None

        template_kwargs: dict[str, Any] = {
            "title": title,
            "body_html": body_html,
            "toc_html": toc_html,
            "nav_html": nav_html,
            "nav_tree": nav_tree or [],
            "current_path": current_path,
            "prev_page": prev_page,
            "next_page": next_page,
            "site_title": getattr(self.config, "site_title", "Golem Docs"),
            "site_author": getattr(self.config, "site_author", "Anonymous"),
            "site_url": getattr(self.config, "site_url", None),
            "root_path": root_path,
            "generator_version": generator_version,
            "custom_css": custom_css or [],
            "custom_js": custom_js or [],
            "body_class": effective_body_class,
            "content_class": effective_content_class,
            "pygments_css": effective_pygments_css,
            "default_layout": default_layout,
            "source_repo_url": None,
            "source_edit_url": None,
            "source_view_url": None,
            "source_url": None,
            "source_provider": None,
            "nav_position": None,
        }
        template_kwargs.update(extra_context)

        return template(**template_kwargs)
