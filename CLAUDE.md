# XRM MCP — Agent Guide

XRM MCP gives you direct read and write access to any Dataverse / XRM environment via its Web API. No Microsoft MCP billing. No admin setup per environment. Pass the org URL with every call.

## Decision tree

- First time connecting to an environment → call ping first to verify setup
- User names a table in business language ("hour entries", "work orders") → call list_tables with search term first
- User names a table you recognise → call query_records directly
- You need column names for filter or select → call describe_table first
- Writing data → use create_record, update_record, or upsert_record
- Never assume a table's logical name. Never default the org_url. Always ask the user if org_url not provided.

### Environment isolation rule
The target org_url is the only source of truth for schema.
NEVER infer table names, column names, or schema from:
- Local project files or .md notes
- Other environments previously discussed
- Client project descriptions in the workspace
- Solution files or YAML in the repo

If a user says "hour entry" and you don't know the logical name in THIS
org, call find_table(org_url, "hour entry") — do not guess.

### Discovery failure rule
If find_table or list_tables returns no results or an error, stop and
tell the user: "I can't identify that table in {org_url} with the
available tools. Can you provide the logical table name?"
Do not substitute workspace context for missing environment data.

### Revised decision tree

User gives a friendly table name ("hour entry", "projects", "deals"):
  → find_table(org_url, "hour entry")

User gives a logical name you recognise from this session's list_tables:
  → describe_table(org_url, logical_name)

You need column names before querying:
  → describe_table(org_url, logical_name)

Column names unknown and select raises a ValueError naming invalid column(s):
  → describe_table first, then retry query with exact column names

**list_tables usage patterns:**
- First call (focused custom table list): list_tables(org_url)
- User's own tables: list_tables(org_url, prefix="na_")
- Everything: list_tables(org_url, exclude_ms_prefixes=False)
- Search: list_tables(org_url, search="hour")

## Example: "get hour entries from last 30 days from https://niiranen-prod.crm4.dynamics.com"

**Step 0 (first time):** ping(org_url="https://niiranen-prod.crm4.dynamics.com")
→ returns {status: "ok", org_url: "...", user_id: "...", business_unit_id: "...", org_id: "..."}

**Step 1:** list_tables(org_url="https://niiranen-prod.crm4.dynamics.com", search="hour")
→ returns [{logical_name: "cr123_hourentry", ...}]

**Step 2:** describe_table(org_url="https://niiranen-prod.crm4.dynamics.com", table="cr123_hourentry")
→ returns columns including "cr123_date", "cr123_hours", etc.

**Step 3:** query_records(
  org_url="https://niiranen-prod.crm4.dynamics.com",
  table="cr123_hourentry",
  select="cr123_date,cr123_hours,cr123_description",
  filter="cr123_date ge 2024-03-01",
  top=1000
)
→ returns {count: 42, records: [...]}

## Example: account exploration ("build me an account hub note for Contoso")

Dataverse adds the most value here through relationships and activity history,
not the base `account.description` field, which is often sparse. Prefer this
order over one broad query:

1. `ping(org_url)` — first call in a new session against this org
2. `describe_table(org_url, "account")` only if field names are unclear
3. `query_records(org_url, "account", filter="accountid eq {id}")` — base record
4. `query_records(org_url, "contact", filter="parentcustomerid eq {id}")` — related contacts
5. `query_records(org_url, "activitypointer", filter="regardingobjectid eq {id}", orderby="createdon desc")` — timeline
6. Optionally `query_records(org_url, "email", filter="regardingobjectid eq {id}", orderby="createdon desc", top=20)` — recent tracked email metadata
7. Summarize into Markdown rather than mirroring raw CRM content — `activitypointer`/`email` bodies can contain verbose raw HTML; don't reproduce it wholesale.

## Tools summary

### Read tools

**ping(org_url)**
Verify connectivity and authentication to a Dataverse environment. Returns {status, org_url, user_id, business_unit_id, org_id, auth_method, tenant_id}. Call this first when connecting to a new environment. `auth_method`/`tenant_id` show which identity actually answered the call — use this to check for a wrong-tenant mismatch instead of running `az account show` yourself, since that command depends on Azure CLI's local log/telemetry writes and can fail in restricted or sandboxed shells even when token acquisition itself works fine.

**find_table(org_url, name)**
Search for a table by display name or partial logical name. Use this when the user gives a friendly name like 'hour entry' or 'hours' and you don't know the exact logical name. Returns all candidate matches from this specific environment — do not use workspace files or project notes to infer table names.

**list_tables(org_url, search="", custom_only=True, prefix="", exclude_ms_prefixes=True)**
Search tables by display name or logical name. Use this when the user refers to a table by a business name. By default, only custom entities are returned (custom_only=True) and Microsoft-prefixed solution tables are excluded (exclude_ms_prefixes=True). Use prefix to filter by logical name prefix.

**describe_table(org_url, table, include_write_metadata=True)**
Get column metadata for a table. Use this before querying to find column names, and before writing: choice columns list their `options` (write the numeric `value`, not the label) and lookup columns list their `targets` and the `bind` key for each target. Pass include_write_metadata=False when you only need column names.

**query_records(org_url, table, select="", filter="", top=100, orderby="")**
Query records from a table. Returns {count, records}. In each record, a lookup `xx_account` holds the name, `xx_account_id` the GUID and `xx_account_table` the table; a choice, yes/no or number `xx_status` holds the formatted text and `xx_status_value` the raw value; dates are ISO 8601. The extra `_id`, `_table` and `_value` keys are not column names: in filters use `_xx_account_value eq <guid>` and `xx_status eq <raw value>`.

### Write tools

**create_record(org_url, table, data)**
Create a single record. Returns {id}.

**update_record(org_url, table, record_id, data)**
Update specific fields on an existing record.

**upsert_record(org_url, table, alternate_key, alternate_value, data)**
Create or update a record using an alternate key (for sync/import scenarios).

## Tips

- Always use logical names (lowercase, underscores) for tables and columns
- OData filter syntax: `cr123_status eq 1 and cr123_date ge 2024-01-01`
- Top is capped at 5000 records per query
- To set a lookup, pass the column name with the target table and record id: `{"xx_account": {"table": "account", "id": "<guid>"}}`. If the lookup has one target table, `{"xx_account": "<guid>"}` is enough
- The `bind` keys from describe_table also work, for example to clear a lookup: `{"xx_Account@odata.bind": null}`
- Date filters use ISO format: `2024-03-01T00:00:00Z`

## Authentication

XRM MCP tries Azure CLI first (`az account get-access-token`), then falls back to interactive device flow via MSAL. Tokens are cached at `~/.xrm-mcp/cache.json`.

**Per-org identity cache:** the identity (Azure CLI tenant, or MSAL account) that
last successfully called a given `org_url` is remembered in
`~/.xrm-mcp/identity_cache.json`, keyed by org_url. This is what makes hopping
between your production CRM, demo environments, and customer tenants work
without babysitting the default `az` login for every call — once a call to an
org succeeds, later calls to that same org prefer the identity that worked,
even if the default `az` account has since switched to a different tenant for
other work.

If a call gets a 401/403, the cached identity for that org is automatically
cleared and the error message says so — just retry the call and it will
rediscover a working identity (default `az` CLI, then any cached MSAL
account, then device flow). If it keeps failing, run `az login` for the
correct account/tenant.

To force a full reset for one org, delete its entry from
`~/.xrm-mcp/identity_cache.json` (or delete the whole file to reset all of
them). To fully re-authenticate, delete `~/.xrm-mcp/cache.json` (MSAL's token
cache) or use `az login` to refresh Azure CLI credentials.
