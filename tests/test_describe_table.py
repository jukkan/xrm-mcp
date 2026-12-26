"""describe_table must return what an agent needs to write choice and lookup columns."""

import pytest

ATTRIBUTES = "EntityDefinitions(LogicalName='account')/Attributes"
RELATIONSHIPS = "EntityDefinitions(LogicalName='account')/ManyToOneRelationships"
CHOICE_TYPES = ("Picklist", "State", "Status", "MultiSelectPicklist")


def label(text):
    return {"LocalizedLabels": [{"Label": text}], "UserLocalizedLabel": {"Label": text}}


def option(value, text):
    return {"Value": value, "Label": label(text)}


def column(name, attribute_type):
    return {
        "LogicalName": name,
        "DisplayName": label(name),
        "AttributeType": attribute_type,
        "Description": label(""),
        "RequiredLevel": {"Value": "None"},
    }


def relationship(attribute, target, navigation_property):
    return {
        "ReferencingAttribute": attribute,
        "ReferencedEntity": target,
        "ReferencingEntityNavigationPropertyName": navigation_property,
    }


@pytest.fixture
def account_metadata(dataverse):
    dataverse.route("GET", ATTRIBUTES, {"value": [
        column("name", "String"),
        column("xx_dealstatus", "Picklist"),
        column("xx_region", "Picklist"),
        column("statuscode", "Status"),
        column("xx_tags", "Virtual"),
        column("xx_account", "Lookup"),
        column("parentcustomerid", "Customer"),
        column("ownerid", "Owner"),
    ]})
    choices = {
        "Picklist": [
            {"LogicalName": "xx_dealstatus", "GlobalOptionSet": None,
             "OptionSet": {"Options": [option(100000000, "Open"), option(100000001, "Won")]}},
            {"LogicalName": "xx_region", "OptionSet": None,
             "GlobalOptionSet": {"Options": [option(1, "Nordics")]}},
        ],
        "State": [],
        "Status": [{"LogicalName": "statuscode", "OptionSet": {"Options": [option(1, "Active")]}}],
        "MultiSelectPicklist": [{"LogicalName": "xx_tags", "OptionSet": {"Options": [option(5, "VIP")]}}],
    }
    for choice_type, value in choices.items():
        dataverse.route("GET", f"{ATTRIBUTES}/Microsoft.Dynamics.CRM.{choice_type}AttributeMetadata", {"value": value})
    dataverse.route("GET", RELATIONSHIPS, {"value": [
        relationship("xx_account", "account", "xx_Account"),
        relationship("parentcustomerid", "account", "parentcustomerid_account"),
        relationship("parentcustomerid", "contact", "parentcustomerid_contact"),
        relationship("ownerid", "owner", "ownerid"),
    ]})
    return dataverse


def describe(dataverse, **arguments):
    result = dataverse.call("describe_table", table="account", **arguments)
    return {c["logical_name"]: c for c in result["columns"]}


def test_choice_columns_list_their_options(account_metadata):
    columns = describe(account_metadata)

    assert columns["xx_dealstatus"]["options"] == [
        {"value": 100000000, "label": "Open"},
        {"value": 100000001, "label": "Won"},
    ]
    assert columns["xx_region"]["options"] == [{"value": 1, "label": "Nordics"}]
    assert columns["statuscode"]["options"] == [{"value": 1, "label": "Active"}]
    assert columns["xx_tags"]["options"] == [{"value": 5, "label": "VIP"}]


def test_lookup_columns_list_targets_and_bind_keys(account_metadata):
    columns = describe(account_metadata)

    assert columns["xx_account"]["targets"] == ["account"]
    assert columns["xx_account"]["bind"] == {"account": "xx_Account@odata.bind"}
    assert columns["parentcustomerid"]["bind"] == {
        "account": "parentcustomerid_account@odata.bind",
        "contact": "parentcustomerid_contact@odata.bind",
    }


def test_owner_is_described_as_user_or_team(account_metadata):
    columns = describe(account_metadata)

    assert columns["ownerid"]["targets"] == ["systemuser", "team"]
    assert columns["ownerid"]["bind"] == {"systemuser": "ownerid@odata.bind", "team": "ownerid@odata.bind"}


def test_other_columns_stay_compact(account_metadata):
    assert set(describe(account_metadata)["name"]) == {
        "logical_name", "display_name", "type", "required", "description",
    }


def test_write_metadata_can_be_turned_off(account_metadata):
    columns = describe(account_metadata, include_write_metadata=False)

    assert "options" not in columns["statuscode"]
    assert len(account_metadata.requests) == 1


def test_query_records_does_not_fetch_write_metadata(account_metadata):
    account_metadata.route("GET", "accounts", {"value": []})

    account_metadata.call("query_records", table="account", select="name")

    paths = [r.url.path for r in account_metadata.requests]
    assert not any("ManyToOneRelationships" in p or "AttributeMetadata" in p for p in paths)


def test_columns_are_still_returned_when_write_metadata_fails(account_metadata):
    account_metadata.route("GET", RELATIONSHIPS, {"error": {"code": "", "message": "nope"}}, status=501)

    result = account_metadata.call("describe_table", table="account")
    columns = {c["logical_name"]: c for c in result["columns"]}

    assert columns["statuscode"]["options"] == [{"value": 1, "label": "Active"}]
    assert "bind" not in columns["xx_account"]
    assert result["warnings"] == ["Could not read lookup targets (HTTP 501)."]


def test_expired_login_is_not_hidden_as_a_warning(account_metadata):
    account_metadata.route("GET", RELATIONSHIPS, {}, status=401)

    with pytest.raises(Exception, match="401"):
        account_metadata.call("describe_table", table="account")
