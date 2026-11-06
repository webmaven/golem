from __future__ import annotations

import zlib
from pathlib import Path


def parse_objects_inv(data: bytes) -> dict[str, dict[str, str]]:
    """Parse a Sphinx ``objects.inv`` inventory file into a symbol → info map.

    The ``objects.inv`` format (Sphinx inventory version 2) consists of a
    human-readable header followed by zlib-compressed entry data:

    .. code-block:: text

        # Sphinx inventory version 2
        # Project: <name>
        # Version: <version>
        # The remainder of this file is zlib-compressed.
        <zlib compressed entries>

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

        # Sphinx uses $name as a placeholder in URIs
        if "$name" in uri:
            uri = uri.replace("$name", name)

        result_map[name] = {
            "domain": domain,
            "type": type_,
            "priority": priority,
            "uri": uri,
            "display": display if display != "-" else name,
        }

    return result_map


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


def fetch_objects_inv(url: str, timeout: int = 30) -> tuple[dict[str, dict[str, str]], str | None]:
    """Download and parse an ``objects.inv`` inventory from a URL.

    Appends ``/objects.inv`` to *url* if it does not already end with it.

    [parameters]
    `url` (str):: Base URL of the documentation (e.g. ``https://docs.python.org/3``).
    `timeout` (int):: HTTP request timeout in seconds.

    [returns]
    `tuple[dict[str, dict[str, str]], str | None]`:: A tuple of (symbol → info mapping, error message).
        On success, the error message is None. On failure, the mapping is empty
        and the error message describes what went wrong (HTTP status, connection
        error, parse failure, etc.).
    """
    import urllib.request
    import urllib.error

    inventory_url = url.rstrip("/")
    if not inventory_url.endswith("/objects.inv"):
        inventory_url = inventory_url.rstrip("/") + "/objects.inv"

    try:
        req = urllib.request.Request(
            inventory_url,
            headers={"User-Agent": "Golem/1.0"},
        )
        with urllib.request.urlopen(req, timeout=timeout) as response:
            data = response.read()
    except urllib.error.HTTPError as e:
        return {}, f"HTTP {e.code} {e.reason} fetching {inventory_url}"
    except urllib.error.URLError as e:
        return {}, f"cannot reach {inventory_url}: {e.reason}"
    except (OSError, ValueError, TimeoutError) as e:
        return {}, f"{type(e).__name__}: {e}"

    try:
        return parse_objects_inv(data), None
    except Exception as e:
        return {}, f"failed to parse inventory from {inventory_url}: {e}"
