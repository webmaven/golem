"""Theme discovery and status inspection utilities for Golem."""

from __future__ import annotations

import importlib.metadata
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from golem.config import GolemConfig

__all__ = ["list_themes_status"]


def list_themes_status(config: GolemConfig, *, themes_dir: Path | None = None) -> dict[str, Any]:
    """Discover built-in, local, and entry-point themes and report the active theme.

    [parameters]
    `config` (GolemConfig):: Site configuration carrying the active ``theme`` setting.
    `themes_dir` (Path | None, optional):: Override directory for local theme discovery.
        Defaults to ``Path("themes")``.

    [returns]
    `dict[str, Any]`:: Dictionary with ``active``, ``active_source``, and ``themes`` keys.
    """
    active_theme = getattr(config, "theme", "default") or "default"
    themes_list: list[dict[str, Any]] = []
    seen_names: set[str] = set()

    # 1. Built-in default theme
    themes_list.append(
        {
            "name": "default",
            "source": "built-in",
            "description": "(built-in)",
            "active": active_theme == "default",
        }
    )
    seen_names.add("default")

    # 2. Local themes directory
    local_dir = themes_dir if themes_dir is not None else Path("themes")
    if local_dir.exists() and local_dir.is_dir():
        for sub_dir in sorted(local_dir.iterdir()):
            if sub_dir.is_dir() and not sub_dir.name.startswith("."):
                name = sub_dir.name
                if name not in seen_names:
                    themes_list.append(
                        {
                            "name": name,
                            "source": "local",
                            "description": f"(local: {local_dir.as_posix()}/{name})",
                            "active": active_theme == name,
                        }
                    )
                    seen_names.add(name)

    # 3. Entry points for golem.themes
    eps: list[Any]
    try:
        eps = list(importlib.metadata.entry_points(group="golem.themes"))
    except Exception:
        eps = []

    for ep in eps:
        ep_name = getattr(ep, "name", str(ep))
        if ep_name not in seen_names:
            dist = getattr(ep, "dist", None)
            if dist:
                dist_name = getattr(dist, "name", ep_name)
                dist_version = getattr(dist, "version", "")
                dist_desc = f"{dist_name} {dist_version}".strip() if dist_version else f"{dist_name}"
            else:
                dist_desc = ep_name
            themes_list.append(
                {
                    "name": ep_name,
                    "source": "entry_point",
                    "description": f"(entry_point: {dist_desc})",
                    "active": active_theme == ep_name,
                }
            )
            seen_names.add(ep_name)

    # Determine active theme description
    active_entry = next((t for t in themes_list if t["name"] == active_theme), None)
    if active_entry:
        active_source = active_entry["description"]
    else:
        active_source = f"(custom: {active_theme})"
        themes_list.append(
            {
                "name": active_theme,
                "source": "custom",
                "description": active_source,
                "active": True,
            }
        )

    return {
        "active": active_theme,
        "active_source": active_source,
        "themes": themes_list,
    }
