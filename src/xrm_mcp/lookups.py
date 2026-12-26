"""Lookup value handling for XRM MCP.

Translates simple lookup values into the "<NavigationProperty>@odata.bind" form
that the Dataverse Web API requires.
"""

import re
import time
from typing import Any

from .api import fetch
from .schema import get_lookup_navigation

_GUID = re.compile(r"\{?([0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12})\}?")

# Schema can change while the server runs, so cached metadata expires.
CACHE_SECONDS = 300
_cache: dict[tuple[str, str, str], tuple[float, Any]] = {}


def clear_cache() -> None:
    """Forget all cached metadata."""
    _cache.clear()


def _cached(kind: str, org_url: str, table: str, load) -> Any:
    key = (kind, org_url.rstrip("/").lower(), table)
    entry = _cache.get(key)
    if entry and time.monotonic() - entry[0] < CACHE_SECONDS:
        return entry[1]
    value = load()
    _cache[key] = (time.monotonic(), value)
    return value


def _entity_set_name(org_url: str, token: str, table: str) -> str:
    response = fetch(
        org_url,
        "EntityDefinitions",
        token,
        {"$select": "EntitySetName", "$filter": f"LogicalName eq '{table}'"},
    )
    return response["value"][0]["EntitySetName"]


def _guid(value: Any) -> str | None:
    match = _GUID.fullmatch(value.strip()) if isinstance(value, str) else None
    return match.group(1) if match else None


def _is_reference(value: Any) -> bool:
    return isinstance(value, dict) and set(value) == {"table", "id"}


def bind_lookups(org_url: str, token: str, table: str, data: dict[str, Any]) -> dict[str, Any]:
    """Return a copy of data where simple lookup values are replaced by bind keys.

    Accepts {"column": {"table": "account", "id": "<guid>"}}, or just
    {"column": "<guid>"} when the lookup has a single target table. Everything
    else, including keys that already contain "@odata.bind", is passed through.

    Raises:
        ValueError: If a lookup value is ambiguous or cannot be resolved
    """
    candidates = {
        key for key, value in data.items() if "@" not in key and (_is_reference(value) or _guid(value))
    }
    if not candidates:
        return data

    lookups = _cached(
        "lookups", org_url, table, lambda: get_lookup_navigation(org_url, token, table)
    )

    result: dict[str, Any] = {}
    for key, value in data.items():
        new_key, new_value = key, value
        if key in candidates:
            targets = lookups.get(key.lower())
            if targets:
                new_key, new_value = _bind(org_url, token, table, key, value, targets)
            elif _is_reference(value):
                raise ValueError(
                    f"'{key}' is not a lookup column on '{table}'. "
                    f"Call describe_table(org_url, '{table}') to see its lookup columns."
                )
        if new_key in result:
            raise ValueError(f"'{new_key}' is set more than once.")
        result[new_key] = new_value
    return result


def _bind(
    org_url: str, token: str, table: str, column: str, value: Any, targets: dict[str, str]
) -> tuple[str, str]:
    choices = ", ".join(targets)
    if _is_reference(value):
        target, record_id = value["table"], _guid(value["id"])
        if record_id is None:
            raise ValueError(f"'{value['id']}' is not a valid record id for '{column}': expected a GUID.")
        if target not in targets:
            raise ValueError(f"'{column}' on '{table}' can point to {choices}, not '{target}'.")
    else:
        record_id = _guid(value)
        if len(targets) > 1:
            raise ValueError(
                f"'{column}' on '{table}' can point to {choices}. "
                f'Say which one: {{"table": "<table>", "id": "{record_id}"}}.'
            )
        target = next(iter(targets))

    entity_set = _cached("entity_set", org_url, target, lambda: _entity_set_name(org_url, token, target))
    return f"{targets[target]}@odata.bind", f"/{entity_set}({record_id})"
