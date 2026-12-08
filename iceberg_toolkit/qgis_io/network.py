"""Fetch JSON documents through QGIS's own network stack.

Going through QgsNetworkAccessManager keeps the user's proxy, SSL, and
authentication settings working. Adapted from portolan-registry-qgis
(Apache-2.0), reduced to what this plugin needs.
"""

from __future__ import annotations

import json
from typing import Any

from ..core.errors import IcebergToolkitError


class FetchError(IcebergToolkitError):
    """A document could not be fetched or was not JSON."""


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
