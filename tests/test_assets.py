"""Tests for golem.assets static asset layering including golem_static_dirs."""

from __future__ import annotations

from pathlib import Path

from golem.assets import sync_static_assets
from golem.config import GolemConfig
from golem.plugins import get_plugin_manager, hookimpl


def test_sync_static_assets_plugin_layering(tmp_path: Path, monkeypatch) -> None:
    """golem_static_dirs sits above default theme static assets and below workspace/user static_dir."""
    monkeypatch.chdir(tmp_path)
    content = tmp_path / "content"
    content.mkdir()
    output = tmp_path / "dist"

    plugin_static = tmp_path / "plugin_static"
    plugin_static.mkdir()
    (plugin_static / "plugin.css").write_text("/* plugin */", encoding="utf-8")
    (plugin_static / "override.css").write_text("/* from-plugin */", encoding="utf-8")

    user_static = tmp_path / "user_static"
    user_static.mkdir()
    (user_static / "override.css").write_text("/* from-user */", encoding="utf-8")

    class _StaticPlugin:
        @hookimpl
        def golem_static_dirs(self, config):
            return [plugin_static]

    config = GolemConfig(
        content_dir=str(content),
        output_dir=str(output),
        static_dir=str(user_static),
    )
    pm = get_plugin_manager(config)
    pm.register(_StaticPlugin())

    sync_static_assets(config, content, output, plugin_manager=pm)

    assert (output / "static" / "plugin.css").read_text(encoding="utf-8") == "/* plugin */"
    assert (output / "static" / "override.css").read_text(encoding="utf-8") == "/* from-user */"
