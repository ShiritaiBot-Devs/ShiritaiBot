"""A local check can confirm a specific field, never the user's whole task."""

from __future__ import annotations


def target(view: dict, action: str, name: str) -> dict | None:
    matches = [row for row in view["rows"] if row.get("action") == action and row["name"] == name]
    return matches[0] if len(matches) == 1 and not view.get("truncated") else None


def receipt(request: dict, before: dict, after: dict) -> str:
    """Accept only an independent read of the same object, including its full value."""
    if after.get("window") != before["window"] or after.get("truncated"):
        return "outcome_unknown"
    if request["action"] == "click":
        return "click_dispatched" if before["rows"] != after["rows"] else "outcome_unknown"
    original = target(before, "fill", request["name"])
    if original and original.get("value") == "":
        matches = [row for row in after["rows"] if row["key"] == original["key"]]
        if len(matches) == 1:
            row = matches[0]
            if (
                row["name"] == original["name"]
                and row["role"] == original["role"]
                and not row.get("clipped")
                and row.get("value") == request["text"]
            ):
                return "field_matched"
    return "outcome_unknown"
