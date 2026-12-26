"""Write tools accept simple lookup values and build the @odata.bind key themselves."""

import pytest

from xrm_mcp import lookups

GUID = "fa63c0de-1111-2222-3333-444444444444"
RECORD_ID = "11111111-1111-1111-1111-111111111111"
RELATIONSHIPS = "EntityDefinitions(LogicalName='xx_deal')/ManyToOneRelationships"


def relationship(attribute, target, navigation_property):
    return {
        "ReferencingAttribute": attribute,
        "ReferencedEntity": target,
        "ReferencingEntityNavigationPropertyName": navigation_property,
    }


@pytest.fixture
def deal(dataverse):
    lookups.clear_cache()
    dataverse.entity_sets.update({"xx_deal": "xx_deals", "systemuser": "systemusers", "team": "teams"})
    dataverse.route("GET", RELATIONSHIPS, {"value": [
        relationship("xx_account", "account", "xx_Account"),
        relationship("xx_customer", "account", "xx_Customer_account"),
        relationship("xx_customer", "contact", "xx_Customer_contact"),
        relationship("ownerid", "owner", "ownerid"),
    ]})
    dataverse.route("POST", "xx_deals", {"xx_dealid": RECORD_ID}, status=201)
    yield dataverse
    lookups.clear_cache()


def created(deal, data):
    deal.call("create_record", table="xx_deal", data=data)
    return deal.sent_json("POST")[-1]


@pytest.mark.parametrize("value", [GUID, GUID.upper(), f"{{{GUID}}}", {"table": "account", "id": GUID}])
def test_single_target_lookup(deal, value):
    sent = created(deal, {"xx_name": "Deal", "xx_account": value})

    assert set(sent) == {"xx_name", "xx_Account@odata.bind"}
    assert sent["xx_Account@odata.bind"].lower() == f"/accounts({GUID})"


def test_polymorphic_lookup_uses_the_property_for_the_given_table(deal):
    assert created(deal, {"xx_customer": {"table": "contact", "id": GUID}}) == {
        "xx_Customer_contact@odata.bind": f"/contacts({GUID})"
    }


def test_owner_can_be_a_user_or_a_team(deal):
    assert created(deal, {"ownerid": {"table": "systemuser", "id": GUID}}) == {
        "ownerid@odata.bind": f"/systemusers({GUID})"
    }
    assert created(deal, {"ownerid": {"table": "team", "id": GUID}}) == {"ownerid@odata.bind": f"/teams({GUID})"}


def test_update_and_upsert_convert_lookups_too(deal):
    deal.route("PATCH", f"xx_deals({RECORD_ID})", status=204)
    deal.route("PATCH", "xx_deals(xx_number='1')", status=204)
    # Call the functions directly: the MCP output schema is a separate fix (#16).
    from conftest import ORG_URL
    from xrm_mcp import server

    server.update_record(ORG_URL, "xx_deal", RECORD_ID, {"xx_account": GUID})
    server.upsert_record(ORG_URL, "xx_deal", "xx_number", "1", {"xx_account": GUID})

    assert deal.sent_json("PATCH") == [{"xx_Account@odata.bind": f"/accounts({GUID})"}] * 2


def test_existing_bind_keys_pass_through_without_metadata_requests(deal):
    data = {"xx_Account@odata.bind": f"/accounts({GUID})", "xx_amount": 5, "xx_note": None}

    assert created(deal, data) == data
    assert not any("ManyToOne" in r.url.path for r in deal.requests)


def test_a_guid_in_a_column_that_is_not_a_lookup_is_left_alone(deal):
    assert created(deal, {"xx_externalid": GUID}) == {"xx_externalid": GUID}


def test_callers_data_is_not_modified(deal):
    data = {"xx_account": GUID}
    lookups.bind_lookups("https://example.crm4.dynamics.com", "token", "xx_deal", data)

    assert data == {"xx_account": GUID}


def test_metadata_is_cached(deal):
    created(deal, {"xx_account": GUID})
    created(deal, {"xx_account": GUID})

    assert sum("ManyToOne" in r.url.path for r in deal.requests) == 1


@pytest.mark.parametrize(
    "data, message",
    [
        ({"xx_customer": GUID}, "can point to account, contact"),
        ({"ownerid": GUID}, "can point to systemuser, team"),
        ({"xx_account": {"table": "contact", "id": GUID}}, "can point to account"),
        ({"xx_name": {"table": "account", "id": GUID}}, "not a lookup column"),
        ({"xx_account": {"table": "account", "id": "Contoso"}}, "not a valid record id"),
        ({"xx_account": GUID, "xx_Account@odata.bind": f"/accounts({GUID})"}, "more than once"),
    ],
)
def test_ambiguous_or_wrong_values_fail_before_writing(deal, data, message):
    with pytest.raises(Exception, match=message):
        deal.call("create_record", table="xx_deal", data=data)

    assert deal.sent("POST") == []
