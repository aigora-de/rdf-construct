"""Size labels for bounded lists in human-readable descriptions."""

from typing import TypeVar

_T = TypeVar("_T")


def preview(items: list[_T], limit: int) -> tuple[list[_T], str]:
    """Return the displayed entries and a heading suffix only when some were omitted."""
    if len(items) <= limit:
        return items, ""
    return items[:limit], f" {len(items)} (showing {limit})"
