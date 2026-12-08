"""Errors the toolkit raises."""

from __future__ import annotations


class IcebergToolkitError(Exception):
    """Base class for every error this plugin raises on purpose."""


class MetadataError(IcebergToolkitError):
    """An Iceberg metadata document is missing something the reader needs."""
