"""Write tools must return output that matches their own MCP schema."""

import pytest

RECORD_ID = "11111111-1111-1111-1111-111111111111"


def test_update_record_reports_success(dataverse):
    dataverse.route("PATCH", f"accounts({RECORD_ID})", status=204)

    result = dataverse.call("update_record", table="account", record_id=RECORD_ID, data={"name": "Contoso"})

    assert result == {"success": True, "id": RECORD_ID}
    assert dataverse.sent_json("PATCH") == [{"name": "Contoso"}]


def test_update_record_never_creates_a_record(dataverse):
    # Without If-Match, Dataverse treats a PATCH to an unknown id as a create.
    dataverse.route("PATCH", f"accounts({RECORD_ID})", status=204)

    dataverse.call("update_record", table="account", record_id=RECORD_ID, data={"name": "Contoso"})

    headers = dataverse.sent("PATCH")[0].headers
    assert headers["If-Match"] == "*"
    assert "If-None-Match" not in headers


def test_update_record_reports_an_unknown_id(dataverse):
    message = f"account With Id = {RECORD_ID} Does Not Exist"
    dataverse.route("PATCH", f"accounts({RECORD_ID})", {"error": {"code": "", "message": message}}, status=404)

    with pytest.raises(Exception, match="Does Not Exist"):
        dataverse.call("update_record", table="account", record_id=RECORD_ID, data={"name": "Contoso"})


def test_upsert_record_reports_success(dataverse):
    dataverse.route("PATCH", "accounts(accountnumber='A-1')", status=204)

    result = dataverse.call(
        "upsert_record",
        table="account",
        alternate_key="accountnumber",
        alternate_value="A-1",
        data={"name": "Contoso"},
    )

    assert result == {"success": True, "alternate_key": "accountnumber", "alternate_value": "A-1"}
    # If-Match would block the create and If-None-Match the update.
    headers = dataverse.sent("PATCH")[0].headers
    assert "If-Match" not in headers
    assert "If-None-Match" not in headers


def test_create_record_returns_the_new_id(dataverse):
    dataverse.route("POST", "accounts", {"accountid": RECORD_ID, "name": "Contoso"}, status=201)

    assert dataverse.call("create_record", table="account", data={"name": "Contoso"}) == {"id": RECORD_ID}


def test_create_record_returns_the_record_when_the_id_column_is_not_table_plus_id(dataverse):
    # Activities use "activityid", so create_record falls back to the whole response.
    dataverse.entity_sets["phonecall"] = "phonecalls"
    record = {"activityid": RECORD_ID, "directioncode": True, "prioritycode": 1}
    dataverse.route("POST", "phonecalls", record, status=201)

    assert dataverse.call("create_record", table="phonecall", data={"subject": "Hi"}) == record
