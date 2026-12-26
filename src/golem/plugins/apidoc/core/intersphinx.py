from __future__ import annotations

import zlib
from collections.abc import Iterable
from pathlib import Path

__all__ = [
    "KIND_TO_SPHINX_ROLE",
    "fetch_objects_inv",
    "load_objects_inv",
    "parse_objects_inv",
    "parse_objects_inv_file",
    "write_objects_inv",
]


def parse_objects_inv(data: bytes) -> dict[str, dict[str, str]]:
    """Parse a Sphinx ``objects.inv`` inventory file into a symbol → info map.

    The ``objects.inv`` format (Sphinx inventory version 2) consists of a
    human-readable header followed by zlib-compressed entry data.

    .. list-table::
        :header-rows: 1

        * - Sphinx inventory version 2
          - ``# Sphinx inventory version 2``
        * - Project
          - ``# Project: <name>``
        * - Version
          - ``# Version: <version>``
        * - Remainder
          - ``# The remainder of this file is zlib-compressed.``

    Each entry line in the decompressed data has the form::

        name domain:type priority uri display_name

    [parameters]
    `data` (bytes):: Raw bytes of the ``objects.inv`` file.

    [returns]
    `dict[str, dict[str, str]]`:: Mapping of symbol name → info dict with keys
    ``domain``, ``type``, ``priority``, ``uri``, ``display``.
    Returns an empty dict if the data is not a valid inventory.
    """
    # Verify header
    if not data.startswith(b"# Sphinx inventory version 2"):
        return {}

    # Find the end of the header: the first line that does NOT start with "#".
    # All header lines are comments starting with "#"; everything from the
    # first non-comment line onward is zlib-compressed entry data.
    lines = data.split(b"\n")
    header_end_idx = 0
    for i, line in enumerate(lines):
        if line.startswith(b"#"):
            header_end_idx = i + 1
        else:
            break
    compressed_data = b"\n".join(lines[header_end_idx:])

    decompressed_bytes = b""
    decompressed = ""
    try:
        decompressed_bytes = zlib.decompress(compressed_data)
        decompressed = decompressed_bytes.decode("utf-8", errors="replace")
    except zlib.error:
        # Some inventories use raw deflate without zlib wrapper
        try:
            decompressed_bytes = zlib.decompress(compressed_data, -15)
            decompressed = decompressed_bytes.decode("utf-8", errors="replace")
        except zlib.error:
            return {}

    result_map: dict[str, dict[str, str]] = {}
    decoded_text = str(decompressed)  # type: ignore
    for line in decoded_text.split("\n"):  # type: ignore
        line = str(line).strip()  # type: ignore
        if not line:
            continue
        parts = str(line).split(" ")
        if len(parts) < 5:
            continue
        name = str(parts[0])
        domain_type = str(parts[1])
        priority = str(parts[2])
        uri = str(parts[3])
        # Display name is everything after the URI (can contain spaces).
        display = " ".join(str(p) for p in parts[4:]) if len(parts) > 4 else name

        domain, _, type_ = domain_type.partition(":")

        # Sphinx uses $name or $ as a placeholder in URIs.
        # Replace both forms so that e.g. "library/typing.html#$" becomes
        # "library/typing.html#TypedDict".
        if "$name" in uri:
            uri = uri.replace("$name", name)
        elif "$" in uri:
            uri = uri.replace("$", name)

        result_map[name] = {
            "domain": domain,
            "type": type_,
            "priority": priority,
            "uri": uri,
            "display": display if display != "-" else name,
        }

    return result_map


def _absolutize_inventory_uris(inventory: dict[str, dict[str, str]], url: str) -> None:
    """Resolve relative inventory URIs in *inventory* against *url* in-place."""
    if not inventory:
        return
    base_url = url.rstrip("/")
    if base_url.endswith("/objects.inv"):
        base_url = base_url[: -len("/objects.inv")]
    for info in inventory.values():
        uri = info.get("uri", "")
        if not uri or uri.startswith(("http://", "https://")):
            continue
        if uri.startswith("/"):
            from urllib.parse import urlparse

            parsed = urlparse(base_url)
            info["uri"] = f"{parsed.scheme}://{parsed.netloc}{uri}"
        else:
            info["uri"] = base_url + "/" + uri


def load_objects_inv(
    url: str,
    local_path: str | Path | None,
    cache_dir: Path | str,
    *,
    base_dir: Path | None = None,
    timeout: int = 30,
    cache_ttl: int = 86400,
) -> tuple[dict[str, dict[str, str]], str | None]:
    """Load an ``objects.inv`` inventory from *local_path* if present, else fetch *url*."""
    if local_path:
        candidate = Path(local_path)
        if not candidate.is_absolute() and base_dir is not None:
            candidate = (base_dir / candidate).resolve()
        if candidate.is_file():
            inventory = parse_objects_inv_file(candidate)
            if inventory:
                _absolutize_inventory_uris(inventory, url)
                return inventory, None
    return fetch_objects_inv(url, cache_dir=cache_dir, timeout=timeout, cache_ttl=cache_ttl)


def parse_objects_inv_file(path: str | Path) -> dict[str, dict[str, str]]:
    """Parse an ``objects.inv`` file from disk.

    [parameters]
    `path` (str | Path):: Path to the ``objects.inv`` file.

    [returns]
    `tuple[dict[str, dict[str, str]], str | None]`:: A tuple of (symbol → info mapping, error message).
        On success, the error message is None. On failure, the mapping is empty
        and the error message describes what went wrong (HTTP status, connection
        error, parse failure, etc.).
    """
    try:
        data = Path(path).read_bytes()
    except OSError:
        return {}
    return parse_objects_inv(data)


def fetch_objects_inv(
    url: str,
    cache_dir: Path | str,
    timeout: int = 30,
    cache_ttl: int = 86400,
) -> tuple[dict[str, dict[str, str]], str | None]:
    """Download and parse an ``objects.inv`` inventory from a URL.

    Appends ``/objects.inv`` to *url* if it does not already end with it.

    When *cache_dir* is provided, the parsed inventory is cached to disk
    (as JSON) and reused on subsequent builds without a network round‑trip.
    The cache entry is considered valid for *cache_ttl* seconds (default
    24 hours).  If the network fetch fails but a stale cache entry exists,
    the stale entry is returned as a fallback so that a flaky connection
    does not break the build.

    [parameters]
    `url` (str):: Base URL of the documentation (e.g. ``https://docs.python.org/3``).
    `cache_dir` (str | Path):: Directory for on‑disk inventory cache.
    `timeout` (int):: HTTP request timeout in seconds.
    `cache_ttl` (int):: Cache time‑to‑live in seconds. Defaults to 86400 (24 h).

    [returns]
    `tuple[dict[str, dict[str, str]], str | None]`:: A tuple of (symbol → info mapping, error message).
        On success, the error message is None. On failure, the mapping is empty
        and the error message describes what went wrong (HTTP status, connection
        error, parse failure, etc.).
    """
    import hashlib
    import json
    import time
    import urllib.request
    import urllib.error

    inventory_url = url.rstrip("/")
    if not inventory_url.endswith("/objects.inv"):
        inventory_url = inventory_url.rstrip("/") + "/objects.inv"

    # ------------------------------------------------------------------
    # Disk cache lookup
    # ------------------------------------------------------------------
    cache_key = hashlib.sha256(inventory_url.encode("utf-8")).hexdigest()[:16]
    cache_file = Path(cache_dir) / f"{cache_key}.json"

    def _read_cache(path: Path) -> dict[str, dict[str, str]] | None:
        try:
            with open(path, "r", encoding="utf-8") as cf:
                return json.load(cf)
        except Exception:
            return None

    # Fresh cache hit?
    if cache_file.exists():
        try:
            age = time.time() - cache_file.stat().st_mtime
            if age < cache_ttl:
                cached = _read_cache(cache_file)
                if cached is not None:
                    return cached, None
        except Exception:
            pass  # corrupt cache — fall through to network

    # ------------------------------------------------------------------
    # Network fetch
    # ------------------------------------------------------------------
    try:
        req = urllib.request.Request(
            inventory_url,
            headers={"User-Agent": "Golem/1.0"},
        )
        with urllib.request.urlopen(req, timeout=timeout) as response:
            data = response.read()
    except urllib.error.HTTPError as e:
        stale = _read_cache(cache_file) if cache_file.exists() else None
        return (stale or {}, f"HTTP {e.code} {e.reason} fetching {inventory_url}")
    except urllib.error.URLError as e:
        stale = _read_cache(cache_file) if cache_file.exists() else None
        return (stale or {}, f"cannot reach {inventory_url}: {e.reason}")
    except (OSError, ValueError, TimeoutError) as e:
        stale = _read_cache(cache_file) if cache_file.exists() else None
        return (stale or {}, f"{type(e).__name__}: {e}")

    try:
        inventory = parse_objects_inv(data)
    except Exception:
        return {}, f"failed to parse inventory from {inventory_url}"

    # Prefix relative URIs with the base URL so they become absolute URLs
    # that can be used directly as link targets in generated HTML.
    _absolutize_inventory_uris(inventory, url)

    # ------------------------------------------------------------------
    # Persist to disk cache
    # ------------------------------------------------------------------
    if inventory:
        try:
            cache_file.parent.mkdir(parents=True, exist_ok=True)
            with open(cache_file, "w", encoding="utf-8") as cf:
                json.dump(inventory, cf)
        except Exception:
            pass  # cache write failure is non‑fatal

    return inventory, None


KIND_TO_SPHINX_ROLE: dict[str, str] = {
    "module": "py:module",
    "class": "py:class",
    "exception": "py:exception",
    "function": "py:function",
    "method": "py:method",
    "attribute": "py:attribute",
    "property": "py:attribute",
    "data": "py:data",
}


def write_objects_inv(
    entries: Iterable[tuple[str, str, str, str]],
    *,
    project: str,
    version: str,
    output_path: str | Path,
) -> Path:
    """Write a Sphinx ``objects.inv`` (version 2) inventory file.

    [parameters]
    `entries` (Iterable[tuple[str, str, str, str]]):: Iterable of ``(name, role, uri, dispname)`` tuples.
    `project` (str):: Project name for the inventory header.
    `version` (str):: Project version for the inventory header.
    `output_path` (str | Path):: Destination path for ``objects.inv``.

    [returns]
    `Path`:: Resolved path to the written ``objects.inv`` file.
    """
    header = (
        "# Sphinx inventory version 2\n"
        f"# Project: {project}\n"
        f"# Version: {version}\n"
        "# The remainder of this file is compressed using zlib.\n"
    ).encode("utf-8")

    lines: list[str] = []
    for name, role, uri, dispname in sorted(set(entries), key=lambda e: (e[0], e[1])):
        priority = "0" if role == "py:module" else "1"
        lines.append(f"{name} {role} {priority} {uri} {dispname or '-'}\n")

    compressed = zlib.compress("".join(lines).encode("utf-8"), level=9)
    dest = Path(output_path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(header + compressed)
    return dest
