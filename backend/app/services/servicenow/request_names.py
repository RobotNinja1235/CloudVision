"""The request name is the catalogue item's name, also for already mirrored records."""

from __future__ import annotations

from typing import Any

from sqlalchemy import case

from app.models.servicenow import RequestItem


def request_name(row: Any) -> str | None:
    """Prefer the existing catalogue snapshot without waiting for another source sync.

    A returned empty catalogue name stays empty. The compatible title column is used only for
    old mirrors that have never carried the catalogue snapshot; new imports fill it from the
    same ``cat_item.name`` source.
    """
    attributes = getattr(row, "attributes", None) or {}
    if "catalog_item_name" in attributes:
        return attributes["catalog_item_name"]
    return row.short_description


def request_name_expression() -> Any:
    """The same name rule in PostgreSQL, for table and chart record lists."""
    return case(
        (
            RequestItem.attributes.has_key("catalog_item_name"),
            RequestItem.attributes["catalog_item_name"].astext,
        ),
        else_=RequestItem.short_description,
    )
