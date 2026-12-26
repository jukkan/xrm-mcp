"""query_records must return values that can be used in the next call, not only read."""

from xrm_mcp.server import _clean_record

FORMATTED = "@OData.Community.Display.V1.FormattedValue"
TABLE = "@Microsoft.Dynamics.CRM.lookuplogicalname"
GUID = "fa63c0de-1111-2222-3333-444444444444"


def test_lookup_keeps_the_name_and_adds_id_and_table():
    record = {"_xx_account_value": GUID, f"_xx_account_value{FORMATTED}": "Contoso", f"_xx_account_value{TABLE}": "account"}

    assert _clean_record(record) == {"xx_account": "Contoso", "xx_account_id": GUID, "xx_account_table": "account"}


def test_lookup_without_a_table_annotation_still_returns_the_id():
    record = {"_xx_account_value": GUID, f"_xx_account_value{FORMATTED}": "Contoso"}

    assert _clean_record(record) == {"xx_account": "Contoso", "xx_account_id": GUID}


def test_lookup_without_a_name_keeps_the_original_key():
    assert _clean_record({"_xx_account_value": GUID, "_xx_other_value": None}) == {
        "_xx_account_value": GUID,
        "_xx_other_value": None,
    }


def test_column_names_containing_value_are_not_mangled():
    record = {"_xx_value_stream_value": GUID, f"_xx_value_stream_value{FORMATTED}": "Retail"}

    assert _clean_record(record) == {"xx_value_stream": "Retail", "xx_value_stream_id": GUID}


def test_choices_booleans_and_numbers_add_the_raw_value():
    record = {
        "xx_dealstatus": 100000000, f"xx_dealstatus{FORMATTED}": "Open",
        "xx_tags": "1,2", f"xx_tags{FORMATTED}": "VIP; Partner",
        "xx_active": False, f"xx_active{FORMATTED}": "No",
        "xx_amount": 1234.5, f"xx_amount{FORMATTED}": "1 234,50 €",
    }

    assert _clean_record(record) == {
        "xx_dealstatus": "Open", "xx_dealstatus_value": 100000000,
        "xx_tags": "VIP; Partner", "xx_tags_value": "1,2",
        "xx_active": "No", "xx_active_value": False,
        "xx_amount": "1 234,50 €", "xx_amount_value": 1234.5,
    }


def test_dates_are_iso_8601():
    record = {
        "createdon": "2026-10-07T16:57:00Z", f"createdon{FORMATTED}": "7.10.2026 19.57",
        "xx_date": "2026-10-07", f"xx_date{FORMATTED}": "7.10.2026",
    }

    assert _clean_record(record) == {"createdon": "2026-10-07T16:57:00Z", "xx_date": "2026-10-07"}


def test_added_keys_never_replace_a_real_column():
    record = {
        "xx_account_id": "legacy-42",
        "_xx_account_value": GUID, f"_xx_account_value{FORMATTED}": "Contoso",
    }

    assert _clean_record(record) == {"xx_account_id": "legacy-42", "xx_account": "Contoso", "xx_account_id_raw": GUID}


def test_query_requests_both_annotations_and_returns_clean_records(dataverse):
    dataverse.route("GET", "EntityDefinitions(LogicalName='account')/Attributes", {"value": []})
    dataverse.route("GET", "accounts", {"value": [
        {"@odata.etag": 'W/"1"', "name": "Contoso", "statuscode": 1, f"statuscode{FORMATTED}": "Active"},
    ]})

    result = dataverse.call("query_records", table="account")

    assert result == {"count": 1, "records": [{"name": "Contoso", "statuscode": "Active", "statuscode_value": 1}]}
    prefer = dataverse.requests[-1].headers["Prefer"]
    assert prefer == (
        'odata.include-annotations="OData.Community.Display.V1.FormattedValue,Microsoft.Dynamics.CRM.lookuplogicalname"'
    )
