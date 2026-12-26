"""FastMCP server implementation for XRM MCP.

Provides 8 MCP tools for reading and writing Dataverse/XRM data.
"""

import re
from contextlib import contextmanager
from typing import Any

import httpx
from fastmcp import FastMCP

from . import identity_cache
from . import schema as schema_module
from .api import fetch, patch, post
from .auth import get_token
from .lookups import bind_lookups

# Initialize FastMCP server
mcp = FastMCP("xrm-mcp")

FORMATTED_VALUE = "@OData.Community.Display.V1.FormattedValue"
LOOKUP_TABLE = "@Microsoft.Dynamics.CRM.lookuplogicalname"
_ISO_DATE = re.compile(r"\d{4}-\d{2}-\d{2}(T|$)")


@contextmanager
def _auth_session(org_url: str):
    """Acquire a token for org_url and record whether the identity used actually worked.

    Prefers the identity that last succeeded for this org_url. On a 401/403
    from Dataverse, clears the cached identity for this org so the next call
    re-discovers a working identity instead of repeating the same failure.
    On success, remembers the identity so subsequent calls to the same org
    skip straight to it.
    """
    token, identity = get_token(org_url)
    try:
        yield token, identity
    except httpx.HTTPStatusError as e:
        if e.response.status_code in (401, 403):
            identity_cache.clear(org_url)
            tenant_note = f" (tenant {identity['tenant_id']})" if identity.get("tenant_id") else ""
            raise RuntimeError(
                f"Got {e.response.status_code} from {org_url} using cached "
                f"{identity['method']} identity{tenant_note}. Cleared the cached "
                "identity for this org — retry the call; if it still fails, run "
                "'az login' for the correct account/tenant and retry again. "
                f"{e}"
            ) from e
        raise
    else:
        identity_cache.set(org_url, identity["method"], identity.get("tenant_id"), identity.get("account_id"))


def _clean_record(record: dict[str, Any]) -> dict[str, Any]:
    """Make a record readable without losing the values needed for a next call.

    - Lookups: "xx_account" is the name, "xx_account_id" the GUID and
      "xx_account_table" the table it points to
    - Dates: ISO 8601, not the user's local format
    - Other formatted columns (choices, yes/no, numbers): "xx_status" is the
      formatted text and "xx_status_value" the raw value

    If an added key would clash with a real column, "_raw" is appended to it.

    Args:
        record: Raw record from the API

    Returns:
        Cleaned record without OData annotations
    """
    columns = {key: value for key, value in record.items() if "@" not in key}
    cleaned: dict[str, Any] = {}

    def add(key: str, value: Any) -> None:
        while key in columns or key in cleaned:
            key += "_raw"
        cleaned[key] = value

    for key, value in columns.items():
        formatted = record.get(key + FORMATTED_VALUE)
        if formatted is None or (isinstance(value, str) and _ISO_DATE.match(value)):
            cleaned[key] = value
        elif key.startswith("_") and key.endswith("_value"):
            # e.g. _na_project_value -> na_project
            name = key[1:-len("_value")]
            add(name, formatted)
            add(f"{name}_id", value)
            if key + LOOKUP_TABLE in record:
                add(f"{name}_table", record[key + LOOKUP_TABLE])
        else:
            cleaned[key] = formatted
            add(f"{key}_value", value)

    return cleaned


@mcp.tool()
def ping(org_url: str) -> dict[str, Any]:
    """Test connectivity to an XRM/Dataverse environment and verify authentication.

    Call this first to verify your setup and connection to the Dataverse environment.

    Args:
        org_url: The Dataverse organization URL (e.g., https://yourorg.crm4.dynamics.com)

    Returns:
        Dictionary with status, org_url, user_id, business_unit_id, org_id,
        auth_method, tenant_id. auth_method/tenant_id identify which identity
        answered the call — use this instead of shelling out to `az account
        show` to check for a tenant mismatch, since that command depends on
        Azure CLI's local log/telemetry writes and can fail in restricted
        sandboxes even when token acquisition itself works fine.
    """
    with _auth_session(org_url) as (token, identity):
        response = fetch(org_url, "WhoAmI", token)

    return {
        "status": "ok",
        "org_url": org_url,
        "user_id": response.get("UserId", ""),
        "business_unit_id": response.get("BusinessUnitId", ""),
        "org_id": response.get("OrganizationId", ""),
        "auth_method": identity["method"],
        "tenant_id": identity.get("tenant_id"),
    }


@mcp.tool()
def list_tables(org_url: str, search: str = "", custom_only: bool = True, prefix: str = "", exclude_ms_prefixes: bool = True) -> list[dict[str, Any]]:
    """Lists Dataverse tables. Defaults to custom tables only, excluding Microsoft-prefixed solution tables (msdyn_, msfp_, adx_ etc).

    Use prefix='na_' to filter to a specific publisher. Use exclude_ms_prefixes=False to see all custom tables.

    Args:
        org_url: The Dataverse organization URL (e.g., https://yourorg.crm4.dynamics.com)
        search: Optional search term to filter tables
        custom_only: If True, only return custom entities (default: True)
        prefix: Optional prefix to filter logical names (e.g., "cr123_")
        exclude_ms_prefixes: If True, exclude Microsoft-prefixed solution tables (default: True)

    Returns:
        List of tables with logical_name, display_name, entity_set_name, is_custom, description
    """
    with _auth_session(org_url) as (token, _identity):
        return schema_module.list_tables(org_url, token, search, custom_only, prefix, exclude_ms_prefixes)


@mcp.tool()
def describe_table(org_url: str, table: str, include_write_metadata: bool = True) -> dict[str, Any]:
    """Get columns, types and descriptions for an XRM table.

    Call this before querying when you need to know column names for $select or $filter,
    and before writing to choice or lookup columns.

    Args:
        org_url: The Dataverse organization URL
        table: The logical name of the table (e.g., account, cr123_hourentry)
        include_write_metadata: Set to False for a smaller, faster answer when you
            only need column names

    Returns:
        Dictionary with table_name and columns list containing metadata for each column.
        Choice columns also have options ([{value, label}]): write the value, not the label.
        Lookup columns also have targets and bind. To set a lookup, use the bind key for
        the target table with the value "/<entity set name>(<record id>)".
    """
    with _auth_session(org_url) as (token, _identity):
        return schema_module.describe_table(org_url, token, table, include_write_metadata)


@mcp.tool()
def find_table(org_url: str, name: str) -> list[dict[str, Any]]:
    """Search for a table by display name or partial logical name.

    Use this when the user gives a friendly name like 'hour entry' or 'hours'
    and you don't know the exact logical name. Returns all candidate matches
    from this specific environment — do not use workspace files or project
    notes to infer table names.

    Args:
        org_url: The Dataverse organization URL
        name: The search term (display name or partial logical name)

    Returns:
        List of matching tables, sorted by exact display name match first, then partial matches
    """
    with _auth_session(org_url) as (token, _identity):
        return schema_module.find_table(org_url, token, name)


@mcp.tool()
def query_records(
    org_url: str,
    table: str,
    select: str = "",
    filter: str = "",
    top: int = 100,
    orderby: str = "",
) -> dict[str, Any]:
    """Query records from an XRM/Dataverse table.

    Args:
        org_url: The Dataverse organization URL
        table: The logical name (e.g., account, cr123_hourentry)
        select: Comma-separated column names to retrieve
        filter: OData $filter expression
        top: Maximum records to return (hard cap 5000)
        orderby: OData $orderby expression

    Returns:
        Dictionary with count and records list. In each record:
        - a lookup column "xx_account" holds the name, "xx_account_id" the GUID and
          "xx_account_table" the table it points to
        - a choice, yes/no or number column "xx_status" holds the formatted text and
          "xx_status_value" the raw value: use the raw value in filters and writes
        - dates are ISO 8601

    Raises:
        ValueError: If select names one or more columns not found on the table
    """
    with _auth_session(org_url) as (token, _identity):
        # Get entity set name and column list from table metadata
        table_info = schema_module.describe_table(org_url, token, table)

        # Need to fetch entity set name separately
        entity_params = {
            "$select": "EntitySetName",
            "$filter": f"LogicalName eq '{table}'",
        }
        entity_response = fetch(org_url, "EntityDefinitions", token, entity_params)
        entity_set_name = entity_response.get("value", [{}])[0].get("EntitySetName", table + "s")

        # Validate $select against real column names before querying, so a typo
        # produces a clear error instead of a silent fallback to every column.
        if select:
            valid_columns = {col["logical_name"].lower() for col in table_info["columns"]}
            requested = [c.strip() for c in select.split(",") if c.strip()]
            invalid = []
            for column in requested:
                # Allow lookup nav-property forms, e.g. _na_project_value
                bare = column.lower()
                if bare.startswith("_") and bare.endswith("_value"):
                    bare = bare[1:-6]
                if bare not in valid_columns:
                    invalid.append(column)
            if invalid:
                raise ValueError(
                    f"select contains column(s) not found on '{table}': {', '.join(invalid)}. "
                    f"Call describe_table(org_url, '{table}') to see valid column names."
                )

        # Build query parameters
        params: dict[str, Any] = {}

        if select:
            params["$select"] = select
        if filter:
            params["$filter"] = filter
        if top:
            # Enforce hard cap of 5000
            params["$top"] = min(top, 5000)
        if orderby:
            params["$orderby"] = orderby

        # Query the records
        try:
            response = fetch(org_url, entity_set_name, token, params)
            records = response.get("value", [])
            # Clean up records: add readable values and strip OData annotations
            cleaned_records = [_clean_record(record) for record in records]
            return {
                "count": len(cleaned_records),
                "records": cleaned_records,
            }
        except httpx.HTTPStatusError as e:
            # Validation above catches typos; this is a last-resort safety net for
            # cases it doesn't cover (e.g. a valid but non-selectable system column).
            if e.response.status_code == 400 and select:
                params_no_select = {k: v for k, v in params.items() if k != "$select"}
                response = fetch(org_url, entity_set_name, token, params_no_select)
                records = response.get("value", [])
                cleaned_records = [_clean_record(record) for record in records]
                return {
                    "count": len(cleaned_records),
                    "records": cleaned_records,
                    "note": "select rejected by the server — returning all columns",
                }
            # Re-raise if not a 400 with $select
            raise


@mcp.tool()
def create_record(org_url: str, table: str, data: dict[str, Any]) -> dict[str, Any]:
    """Create a single record in an XRM table.

    Args:
        org_url: The Dataverse organization URL
        table: The logical name of the table
        data: Dictionary of logical column names to values.
            To set a lookup, pass {"table": "<target table>", "id": "<guid>"}, or just the
            GUID if the lookup has one target table. "@odata.bind" keys also work.

    Returns:
        Dictionary with the created record id
    """
    with _auth_session(org_url) as (token, _identity):
        # Get entity set name
        entity_params = {
            "$select": "EntitySetName",
            "$filter": f"LogicalName eq '{table}'",
        }
        entity_response = fetch(org_url, "EntityDefinitions", token, entity_params)
        entity_set_name = entity_response.get("value", [{}])[0].get("EntitySetName", table + "s")

        # Create the record
        data = bind_lookups(org_url, token, table, data)
        response = post(org_url, entity_set_name, token, data)

    # Extract the ID from the response
    if "id" in response:
        return {"id": response["id"]}

    # Try to extract from the primary key field (usually {table}id)
    primary_key = f"{table}id"
    if primary_key in response:
        return {"id": response[primary_key]}

    # Return the full response if we can't find the ID
    return response


@mcp.tool()
def update_record(org_url: str, table: str, record_id: str, data: dict[str, Any]) -> dict[str, Any]:
    """Update fields on a single existing XRM record.

    Fails if the record does not exist; it never creates one.

    Args:
        org_url: The Dataverse organization URL
        table: The logical name of the table
        record_id: The GUID of the record to update
        data: Dictionary of fields to change (only the fields to update).
            To set a lookup, pass {"table": "<target table>", "id": "<guid>"}, or just the
            GUID if the lookup has one target table. "@odata.bind" keys also work.

    Returns:
        Success confirmation
    """
    with _auth_session(org_url) as (token, _identity):
        # Get entity set name
        entity_params = {
            "$select": "EntitySetName",
            "$filter": f"LogicalName eq '{table}'",
        }
        entity_response = fetch(org_url, "EntityDefinitions", token, entity_params)
        entity_set_name = entity_response.get("value", [{}])[0].get("EntitySetName", table + "s")

        # Update the record
        data = bind_lookups(org_url, token, table, data)
        path = f"{entity_set_name}({record_id})"
        # If-Match makes an unknown id fail with a 404 instead of creating a new record.
        patch(org_url, path, token, data, if_match="*")

    return {"success": True, "id": record_id}


@mcp.tool()
def upsert_record(
    org_url: str,
    table: str,
    alternate_key: str,
    alternate_value: str,
    data: dict[str, Any],
) -> dict[str, Any]:
    """Create or update a record matched by an alternate key column.

    Use this for sync/import scenarios where you don't have the record GUID.

    Args:
        org_url: The Dataverse organization URL
        table: The logical name of the table
        alternate_key: The logical name of the alternate key column
        alternate_value: The value to match
        data: Dictionary of fields to set.
            To set a lookup, pass {"table": "<target table>", "id": "<guid>"}, or just the
            GUID if the lookup has one target table. "@odata.bind" keys also work.

    Returns:
        Success confirmation
    """
    with _auth_session(org_url) as (token, _identity):
        # Get entity set name
        entity_params = {
            "$select": "EntitySetName",
            "$filter": f"LogicalName eq '{table}'",
        }
        entity_response = fetch(org_url, "EntityDefinitions", token, entity_params)
        entity_set_name = entity_response.get("value", [{}])[0].get("EntitySetName", table + "s")

        # Upsert using alternate key
        data = bind_lookups(org_url, token, table, data)
        path = f"{entity_set_name}({alternate_key}='{alternate_value}')"
        # No If-Match or If-None-Match: each of them blocks half of the upsert.
        patch(org_url, path, token, data)

    return {"success": True, "alternate_key": alternate_key, "alternate_value": alternate_value}


def main():
    """Entry point for the xrm-mcp command."""
    mcp.run()


if __name__ == "__main__":
    main()
