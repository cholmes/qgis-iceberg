"""Decide what a working copy will hold, and say so in one sentence.

Adding an Iceberg table to a project does not open the table: it copies
rows out of it into a GeoPackage on the user's disk, which is what they
then edit. That copy is the working copy, and everything here exists so
that its contents are never a surprise.

A row limit is a safety net, not a selection: DuckDB's ``LIMIT`` with no
``ORDER BY`` keeps whichever row groups the parallel scan finished first,
so on a spatially sorted table it returns complete blocks scattered over
the whole extent rather than a clipped region. That is defensible as a
guard against a 58-million-row table and indefensible as a silent
default, so every copy states its outcome before it runs.

The numbers come free: a table's row count is arithmetic over its current
snapshot's summary (:attr:`~.metadata.Snapshot.live_records`), no scan
needed. Only the count inside a map view costs a real read, so it stays
optional and the plan says plainly when it is unknown.

Pure: no Qt, no network, no DuckDB.
"""

from __future__ import annotations

from dataclasses import dataclass

from .i18n import _

#: The limit offered when a user asks for one. Nothing applies it
#: unasked: a whole table is the default, however large.
DEFAULT_LIMIT = 500_000

#: Above this many rows, copying the whole table is worth a word first.
#: Not a cap - the user may still take the lot - but at this size the
#: download is minutes rather than seconds, and the map view is usually
#: what they actually wanted.
WARN_ROWS = 1_000_000


@dataclass(frozen=True)
class Plan:
    """What one load would read, given what is known about the table.

    Args:
        total_rows: Rows the whole table holds; None when unstated.
        view_rows: Rows inside the chosen map view, when counted; None
            means nobody has counted and the plan says so.
        use_view: Whether the load filters to the map view.
        limit: The row cap the user set; None means no cap.
    """

    total_rows: int | None = None
    view_rows: int | None = None
    use_view: bool = False
    limit: int | None = None

    @property
    def available_rows(self) -> int | None:
        """Rows the chosen extent holds, before any cap; None when unknown."""
        return self.view_rows if self.use_view else self.total_rows

    @property
    def fits(self) -> bool | None:
        """Whether every row in the chosen extent survives the cap.

        None when the row count is unknown, so callers can say "unknown"
        instead of guessing either way.
        """
        rows = self.available_rows
        if rows is None:
            return None
        return self.limit is None or rows <= self.limit

    @property
    def effective_limit(self) -> int | None:
        """The limit to put in the SQL: dropped when everything fits.

        Loading a table that fits with no LIMIT at all keeps the scan
        honest and makes "did the cap bite?" answerable afterwards.
        """
        return None if self.fits else self.limit

    @property
    def expected_rows(self) -> int | None:
        """How many rows the load should produce; None when unknown."""
        rows = self.available_rows
        if rows is None:
            return None
        return rows if self.fits else self.limit

    @property
    def truncates(self) -> bool | None:
        """Whether the cap will drop rows; None when the count is unknown."""
        fits = self.fits
        return None if fits is None else not fits


def choose(total_rows: int | None, has_view: bool, limit: int | None) -> Plan:  # noqa: FBT001
    """The plan a one-click load should use: whole when it fits, else the view.

    The whole-table count is free, so "does it fit?" is answerable before
    reading anything. A table that fits is loaded entire, extent and all,
    because filtering it would only lose rows for no gain. One that does
    not is scoped to the map view, with the limit left on as a net.
    """
    whole = Plan(total_rows=total_rows, limit=limit)
    if whole.fits or not has_view:
        return whole
    return Plan(total_rows=total_rows, use_view=True, limit=limit)


def _n(count: int) -> str:
    return f"{count:,}"


def describe(plan: Plan) -> str:
    """One sentence naming what the load will read and what it will miss."""
    return _describe_view(plan) if plan.use_view else _describe_whole(plan)


def _describe_view(plan: Plan) -> str:
    rows, limit = plan.view_rows, plan.limit
    if rows is None:
        if limit is None:
            return _("Copies everything in the current map view.")
        return _(
            "Copies what is in the current map view, up to {limit} rows. "
            "Count rows in view to see whether that is all of them."
        ).format(limit=_n(limit))
    if plan.fits:
        return _("Copies all {rows} rows in the current map view.").format(rows=_n(rows))
    return _(
        "The current map view holds {rows} rows, over the {limit} row limit. "
        "Zoom in, or raise the limit: a limit alone keeps scattered blocks, "
        "not what you see."
    ).format(rows=_n(rows), limit=_n(limit or 0))


def _describe_whole(plan: Plan) -> str:
    rows, limit = plan.total_rows, plan.limit
    if rows is None:
        if limit is None:
            return _("Copies the whole table.")
        return _("Copies the whole table, up to {limit} rows.").format(limit=_n(limit))
    if plan.fits:
        return _("Copies the whole table: all {rows} rows.").format(rows=_n(rows))
    return _(
        "The table holds {rows} rows and the limit is {limit}. "
        "Those {limit} rows are blocks scattered across the whole table, not a "
        "region: use the current map view, or raise the limit, to choose what you get."
    ).format(rows=_n(rows), limit=_n(limit or 0))


def outcome(plan: Plan, loaded: int) -> str:
    """What to say once ``loaded`` rows have landed in the project."""
    if plan.truncates or (plan.expected_rows is None and loaded == plan.limit):
        total = plan.available_rows
        if total is None:
            return _(
                "Copied {loaded} rows — the row limit was reached, so this is part of "
                "the table, in blocks scattered across it."
            ).format(loaded=_n(loaded))
        return _(
            "Copied {loaded} of {total} rows — the row limit was reached, so this is "
            "part of the table, in blocks scattered across it."
        ).format(loaded=_n(loaded), total=_n(total))
    if plan.use_view:
        return _("Copied {loaded} rows: everything in the map view.").format(loaded=_n(loaded))
    return _("Copied {loaded} rows: the whole table.").format(loaded=_n(loaded))


def should_warn(total_rows: int | None, *, use_view: bool = False) -> bool:
    """Whether copying this table whole deserves a word of warning first.

    An unknown row count never warns: guessing would train users to
    dismiss the warning, which is worse than not showing it.
    """
    if use_view or total_rows is None:
        return False
    return total_rows > WARN_ROWS


def warning(total_rows: int) -> str:
    """Why a table this size is worth a moment's thought."""
    return _(
        "{rows} rows is a large working copy: expect a long download and a "
        "GeoPackage to match. The current map view is usually what you want; "
        "the whole table is still one click away."
    ).format(rows=_n(total_rows))
