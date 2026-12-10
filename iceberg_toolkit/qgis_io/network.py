"""Read JSON documents, from the network or from disk.

Fetching goes through QgsNetworkAccessManager, which keeps the user's
proxy, SSL, and authentication settings working. Adapted from
portolan-registry-qgis (Apache-2.0), reduced to what this plugin needs.

A catalog that is a tree of files reads the same documents off disk, so
both ways in live here and raise the same error.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

from ..core.errors import IcebergToolkitError

if TYPE_CHECKING:
    from pathlib import Path


class FetchError(IcebergToolkitError):
    """A document could not be read or was not JSON."""


def read_json_file(path: Path) -> dict[str, Any]:
    """Read ``path`` and parse it as a JSON object.

    Raises:
        FetchError: The file is missing or unreadable, or its contents
            are not a JSON object - the same failure, from the caller's
            side, as a fetch that did not land.
    """
    try:
        body = path.read_text(encoding="utf-8")
    except OSError as error:
        raise FetchError(f"could not read {path}: {error}") from error
    try:
        document = json.loads(body)
    except ValueError as parse_error:
        raise FetchError(f"{path} is not JSON: {parse_error}") from parse_error
    if not isinstance(document, dict):
        raise FetchError(f"{path} is not a JSON object")
    return document


def fetch_json(url: str, bearer_token: str = "") -> dict[str, Any]:  # nosec B107 - empty default, not a password
    """Fetch ``url`` and parse it as a JSON object.

    Blocking; call it off the GUI thread, or only for small documents.

    Args:
        url: What to fetch.
        bearer_token: When set, sent as ``Authorization: Bearer ...``
            (Iceberg REST catalogs).

    Raises:
        FetchError: The fetch failed or the body was not a JSON object.
    """
    from qgis.core import QgsBlockingNetworkRequest
    from qgis.PyQt.QtCore import QUrl
    from qgis.PyQt.QtNetwork import QNetworkRequest

    request = QNetworkRequest(QUrl(url))
    if bearer_token:
        request.setRawHeader(b"Authorization", f"Bearer {bearer_token}".encode())
    blocking = QgsBlockingNetworkRequest()
    error = blocking.get(request)
    if error != QgsBlockingNetworkRequest.ErrorCode.NoError:
        raise FetchError(blocking.errorMessage() or f"could not fetch {url}")
    body = bytes(blocking.reply().content())
    try:
        document = json.loads(body)
    except ValueError as parse_error:
        raise FetchError(f"{url} is not JSON: {parse_error}") from parse_error
    if not isinstance(document, dict):
        raise FetchError(f"{url} is not a JSON object")
    return document
