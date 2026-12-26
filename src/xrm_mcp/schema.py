"""Schema discovery module for XRM MCP.

Provides table and column metadata from Dataverse.
"""

from typing import Any

import httpx

from .api import fetch

# Column types that carry options. The Web API can only expand options after
# casting to one concrete type, so each type needs its own request.
CHOICE_TYPES = ("Picklist", "State", "Status", "MultiSelectPicklist")


def _label(label: dict[str, Any] | None) -> str:
    """Return the label in the user's language, or the first available one."""
    label = label or {}
    localized = label.get("UserLocalizedLabel") or next(iter(label.get("LocalizedLabels") or []), {})
    return localized.get("Label") or ""


def get_choice_options(org_url: str, token: str, table: str, choice_type: str) -> dict[str, list[dict[str, Any]]]:
    """Return {column: [{value, label}]} for all columns of one choice type."""
    response = fetch(
        org_url,
        f"EntityDefinitions(LogicalName='{table}')/Attributes/Microsoft.Dynamics.CRM.{choice_type}AttributeMetadata",
        token,
        {"$select": "LogicalName", "$expand": "OptionSet($select=Options),GlobalOptionSet($select=Options)"},
    )
    options = {}
    for attr in response.get("value", []):
        option_set = attr.get("OptionSet") or attr.get("GlobalOptionSet") or {}
        options[attr["LogicalName"]] = [
            {"value": option["Value"], "label": _label(option.get("Label"))}
            for option in option_set.get("Options") or []
        ]
    return options


def get_lookup_navigation(org_url: str, token: str, table: str) -> dict[str, dict[str, str]]:
    """Return {lookup column: {target table: navigation property}} for a table.

    Navigation property names are case-sensitive and can differ from the column name.
    """
    response = fetch(
        org_url,
        f"EntityDefinitions(LogicalName='{table}')/ManyToOneRelationships",
        token,
        {"$select": "ReferencingAttribute,ReferencedEntity,ReferencingEntityNavigationPropertyName"},
    )
    lookups: dict[str, dict[str, str]] = {}
    for relationship in response.get("value", []):
        navigation_property = relationship.get("ReferencingEntityNavigationPropertyName")
        if not navigation_property:
            continue
        target = relationship["ReferencedEntity"]
        # "owner" is an abstract table: a record is owned by a user or a team.
        for name in ("systemuser", "team") if target == "owner" else (target,):
            lookups.setdefault(relationship["ReferencingAttribute"], {}).setdefault(name, navigation_property)
    return lookups


def _add_write_metadata(org_url: str, token: str, table: str, columns: list[dict[str, Any]]) -> list[str]:
    """Add options, targets and bind keys to the columns that need them.

    Returns warnings for metadata that could not be read, so that a failure here
    does not hide the columns themselves.
    """
    by_name = {column["logical_name"]: column for column in columns}
    warnings = []

    def read(what, function, *args):
        try:
            return function(org_url, token, table, *args)
        except httpx.HTTPStatusError as e:
            if e.response.status_code in (401, 403):
                raise
            warnings.append(f"Could not read {what} (HTTP {e.response.status_code}).")
            return {}

    for choice_type in CHOICE_TYPES:
        for name, options in read(f"{choice_type} options", get_choice_options, choice_type).items():
            if name in by_name:
                by_name[name]["options"] = options

    for name, targets in read("lookup targets", get_lookup_navigation).items():
        if name in by_name:
            by_name[name]["targets"] = list(targets)
            by_name[name]["bind"] = {target: f"{nav}@odata.bind" for target, nav in targets.items()}

    return warnings


def list_tables(org_url: str, token: str, search: str = "", custom_only: bool = True, prefix: str = "", exclude_ms_prefixes: bool = True) -> list[dict[str, Any]]:
    """List tables (entity definitions) in the Dataverse environment.

    Args:
        org_url: The organization URL
        token: The access token
        search: Optional search term to filter by logical name or display name
        custom_only: If True, only return custom entities (default: True)
        prefix: Optional prefix to filter logical names (e.g., "cr123_")
        exclude_ms_prefixes: If True, exclude Microsoft-prefixed solution tables (default: True)

    Returns:
        List of table metadata dictionaries with keys:
        - logical_name: The logical name (e.g., account, cr123_hourentry)
        - display_name: The display name
        - entity_set_name: The entity set name for Web API
        - is_custom: Whether this is a custom entity
        - description: The description (may be empty)
    """
    params = {
        "$select": "LogicalName,DisplayName,Description,EntitySetName,IsCustomEntity",
    }

    # Build server-side filter
    # Note: Dataverse EntityDefinitions endpoint returns 501 with startswith() or contains()
    # Only use IsCustomEntity filter server-side; do other filtering client-side
    filters = []

    if custom_only:
        filters.append("IsCustomEntity eq true")

    if filters:
        params["$filter"] = " and ".join(filters)

    response = fetch(org_url, "EntityDefinitions", token, params)
    tables = []

    # Microsoft-prefixed solution tables to exclude
    ms_prefixes = (
        "msdyn_", "msdynmkt_", "msdyncrm_", "msfp_", "adx_", "mspp_", "bot",
        "botcomponent_", "flowmachine", "flowsession", "desktopflow",
        "workqueue", "gitbranch", "gitorganization", "gitrepository",
        "aiplugin", "aicopilot", "aibuildertable", "aicontact", "ai",
        "flowrun", "flowlog", "flowaggregation", "flowcapacity", "flow",
        "powerpage", "synapse", "sourcecontrol", "sa_",
        "catalog", "credential", "datalake", "elasticfileattachment",
        "environmentvariabledefinition", "expiredprocess",
        "federatedknowledge", "goal", "kbarticle", "keyvaultreference",
        "languagelocale", "mailbox", "metric", "mobileofflineprofile",
        "package", "pluginassembly", "plugintype", "principalobjecttableaccess",
        "privilegesremovedsetting", "processstageparameter",
        "publisher", "queue", "reconciliationentitystepcomplextype",
        "retentionconfig", "rollupfield", "routingrule",
        "serviceplan", "sharepointdocument", "sla",
        "systemuser", "task", "team", "template", "territory",
        "theme", "tracelog", "transactioncurrency",
        "userform", "usermapping", "userquery",
        "webresource", "workflowbinary"
    )

    for entity in response.get("value", []):
        # Extract display name label
        display_name_labels = entity.get("DisplayName", {}).get("LocalizedLabels", [])
        display_name = display_name_labels[0].get("Label", "") if display_name_labels else ""

        # Extract description
        description_labels = entity.get("Description", {}).get("LocalizedLabels", [])
        description = description_labels[0].get("Label", "") if description_labels else ""

        logical_name = entity.get("LogicalName", "")

        # Filter out Microsoft-prefixed solution tables if requested
        # Note: prefix parameter overrides exclude_ms_prefixes
        if exclude_ms_prefixes and not prefix:
            if any(logical_name.startswith(p) for p in ms_prefixes):
                continue

        # Client-side filtering for prefix
        if prefix:
            if not logical_name.startswith(prefix):
                continue

        # Client-side filtering for search term
        if search:
            search_lower = search.lower()
            if search_lower not in logical_name.lower() and search_lower not in display_name.lower():
                continue

        tables.append({
            "logical_name": logical_name,
            "display_name": display_name,
            "entity_set_name": entity.get("EntitySetName", ""),
            "is_custom": entity.get("IsCustomEntity", False),
            "description": description,
        })

    # Sort: custom entities first, then by logical name length (shorter first), then alphabetical
    # When no prefix filter is active, shorter/simpler logical names (usually core business tables) appear first
    if prefix:
        # With prefix filter: custom entities first, then alphabetical by logical name
        tables.sort(key=lambda t: (not t["is_custom"], t["logical_name"]))
    else:
        # Without prefix filter: custom entities first, shorter names first, then alphabetical
        tables.sort(key=lambda t: (not t["is_custom"], len(t["logical_name"]), t["logical_name"]))

    return tables


def describe_table(org_url: str, token: str, table: str, include_write_metadata: bool = False) -> dict[str, Any]:
    """Get column metadata for a specific table.

    Args:
        org_url: The organization URL
        token: The access token
        table: The logical name of the table
        include_write_metadata: If True, also return choice options and lookup
            targets. This costs five more requests.

    Returns:
        Dictionary with keys:
        - table_name: The table logical name
        - columns: List of column metadata dictionaries with keys:
            - logical_name: The column logical name
            - display_name: The column display name
            - type: The attribute type
            - required: The required level (e.g., None, SystemRequired, ApplicationRequired)
            - description: The description (may be empty)
            - options: Choice columns only, list of {value, label}
            - targets: Lookup columns only, list of table names
            - bind: Lookup columns only, {target table: key to use when writing}
        - warnings: Only present if some write metadata could not be read
    """
    # Fetch attributes for the table
    path = f"EntityDefinitions(LogicalName='{table}')/Attributes"
    params = {
        "$select": "LogicalName,DisplayName,AttributeType,Description,RequiredLevel",
    }

    try:
        response = fetch(org_url, path, token, params)
    except httpx.HTTPStatusError as e:
        if e.response.status_code == 404:
            raise ValueError(
                f"Table '{table}' not found in {org_url}. "
                f"Call find_table(org_url, '{table}') to search by display name, "
                f"or list_tables(org_url) to browse."
            ) from e
        raise

    # Columns to exclude
    excluded_columns = {
        "versionnumber",
        "timezoneruleversionnumber",
        "utcconversiontimezonecode",
        "importsequencenumber",
        "overriddencreatedon",
    }

    columns = []
    for attr in response.get("value", []):
        logical_name = attr.get("LogicalName", "")

        # Skip excluded columns
        if logical_name in excluded_columns:
            continue

        # Extract display name label
        display_name_labels = attr.get("DisplayName", {}).get("LocalizedLabels", [])
        display_name = display_name_labels[0].get("Label", "") if display_name_labels else ""

        # Extract description
        description_labels = attr.get("Description", {}).get("LocalizedLabels", [])
        description = description_labels[0].get("Label", "") if description_labels else ""

        # Extract required level
        required_level = attr.get("RequiredLevel", {}).get("Value", "None")

        columns.append({
            "logical_name": logical_name,
            "display_name": display_name,
            "type": attr.get("AttributeType", ""),
            "required": required_level,
            "description": description,
        })

    result: dict[str, Any] = {
        "table_name": table,
        "columns": columns,
    }
    if include_write_metadata:
        warnings = _add_write_metadata(org_url, token, table, columns)
        if warnings:
            result["warnings"] = warnings
    return result


def find_table(org_url: str, token: str, name: str) -> list[dict[str, Any]]:
    """Search for a table by display name or partial logical name.

    Use this when the user gives a friendly name like 'hour entry' or 'hours'
    and you don't know the exact logical name. Returns all candidate matches
    from this specific environment — do not use workspace files or project
    notes to infer table names.

    Args:
        org_url: The organization URL
        token: The access token
        name: The search term (display name or partial logical name)

    Returns:
        List of matching tables, sorted by exact display name match first,
        then partial matches. Empty list with error message if no matches.
    """
    # Get all custom tables
    custom_tables = list_tables(org_url, token, search="", custom_only=True, prefix="", exclude_ms_prefixes=False)

    # Get all standard tables
    standard_tables = list_tables(org_url, token, search="", custom_only=False, prefix="", exclude_ms_prefixes=False)

    # Combine and deduplicate by logical_name
    all_tables_dict = {t["logical_name"]: t for t in custom_tables}
    for t in standard_tables:
        if t["logical_name"] not in all_tables_dict:
            all_tables_dict[t["logical_name"]] = t

    all_tables = list(all_tables_dict.values())

    # Filter by name
    name_lower = name.lower()
    matches = []

    for table in all_tables:
        logical_name = table["logical_name"].lower()
        display_name = table["display_name"].lower()

        if name_lower in logical_name or name_lower in display_name:
            # Track if this is an exact display name match
            exact_match = display_name == name_lower
            matches.append({
                **table,
                "_exact_match": exact_match,
            })

    # Sort: exact display name matches first, then partial matches
    matches.sort(key=lambda t: (not t.pop("_exact_match", False), t["logical_name"]))

    if not matches:
        return [{
            "matches": [],
            "message": f"No table found matching '{name}' in {org_url}. Call list_tables() to browse available tables.",
        }]

    return matches
