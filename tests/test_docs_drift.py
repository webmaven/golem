# tests/test_docs_drift.py
"""Tripwire tests for developer documentation drift.

While known drift exists between the checked-in documentation files
(``README.adoc``, ``CONTRIBUTING.adoc``, ``AGENTS.adoc``, ``ARCHITECTURE.adoc``)
and the authoritative values in ``pyproject.toml`` / the enforced tool scope,
the tests in this module FAIL. They act as red-phase tripwires: correct the
documentation text (not these assertions) to make the suite green again.
"""

from __future__ import annotations

import tomllib
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]

DOCS_WITH_VERSION_REFERENCES = ("README.adoc", "AGENTS.adoc", "ARCHITECTURE.adoc", "docs/index.adoc")


def _pyproject_data() -> dict[str, Any]:
    """Load and return the ``[project]`` table from the repository ``pyproject.toml``."""
    with (REPO_ROOT / "pyproject.toml").open("rb") as pyproject_file:
        return tomllib.load(pyproject_file)["project"]


def _version_token() -> str:
    """Return the ``v<version>`` token used by documentation headers and badges."""
    version = str(_pyproject_data().get("version") or "")
    return f"v{version}"


def _requires_python_minor() -> str:
    """Return the minor-version segment of ``requires-python`` (for example ``3.12``)."""
    requires_python = str(_pyproject_data().get("requires-python") or ">=3.12")
    return requires_python.strip().lstrip(">=").strip()


def _read_doc(name: str) -> str:
    """Read a documentation source file from the repository root."""
    return (REPO_ROOT / name).read_text(encoding="utf-8")


def test_documented_versions_track_pyproject() -> None:
    """Documentation version tokens should track the version declared in ``pyproject.toml``."""
    token = _version_token()
    for name in DOCS_WITH_VERSION_REFERENCES:
        content = _read_doc(name)
        assert token in content, f"{name} is missing the current version token {token!r}"


def test_readme_python_version_tracks_requires_python() -> None:
    """README Python version badges and install notes should track ``requires-python``."""
    minor = _requires_python_minor()
    readme = _read_doc("README.adoc")
    assert f"Python {minor}+" in readme
    assert f"Python >= {minor}" in readme
    assert f"python-{minor}+" in readme


def test_agents_typing_section_python_version() -> None:
    """The agent standards typing section should reference the supported Python version."""
    agents = _read_doc("AGENTS.adoc")
    minor = _requires_python_minor()
    assert f"Python {minor}+" in agents, f"AGENTS.adoc should reference Python {minor}+"


def test_contributing_quality_commands_match_enforced_scope() -> None:
    """Contributing quality-gate commands should cover both the source and tests trees."""
    contributing = _read_doc("CONTRIBUTING.adoc")
    assert "ruff check src tests" in contributing
    assert "ruff format --check src tests" in contributing
    assert "mypy src tests" in contributing
