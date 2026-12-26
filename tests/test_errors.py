"""Failed requests must tell the agent what Dataverse said, not just the status code."""

import httpx
import pytest

from xrm_mcp import api, identity_cache

from conftest import ORG_URL

RECORD_ID = "11111111-1111-1111-1111-111111111111"
BIND_ERROR = "An undeclared property 'xx_account' which only has property annotations was found."


def error_body(message, code="0x80048d19"):
    return {"error": {"code": code, "message": message}}


def test_create_reports_the_dataverse_error_without_the_payload(dataverse):
    dataverse.route("POST", "accounts", error_body(BIND_ERROR), status=400)

    with pytest.raises(Exception) as error:
        dataverse.call("create_record", table="account", data={"name": "Secret customer"})

    assert "400" in str(error.value)
    assert "0x80048d19" in str(error.value)
    assert BIND_ERROR in str(error.value)
    assert "Secret customer" not in str(error.value)


@pytest.mark.parametrize(
    "method, request_call",
    [
        ("GET", lambda: api.fetch(ORG_URL, "accounts", "token", {"$filter": "name eq 'Secret'"})),
        ("POST", lambda: api.post(ORG_URL, "accounts", "token", {})),
        ("PATCH", lambda: api.patch(ORG_URL, "accounts", "token", {})),
    ],
)
def test_all_request_types_raise_a_status_error_with_details(dataverse, method, request_call):
    dataverse.route(method, "accounts", error_body("Invalid property 'x'"), status=400)

    with pytest.raises(httpx.HTTPStatusError) as error:
        request_call()

    assert error.value.response.status_code == 400
    assert str(error.value) == f"Dataverse returned 400 Bad Request for {method} accounts: 0x80048d19: Invalid property 'x'"


@pytest.mark.parametrize("body", [None, [], {"error": "text"}, {"error": {"message": None}}, {"other": 1}])
def test_unexpected_error_bodies_still_report_the_status(dataverse, body):
    dataverse.route("GET", "accounts", body, status=500)

    with pytest.raises(httpx.HTTPStatusError, match="Dataverse returned 500 Internal Server Error for GET accounts"):
        api.fetch(ORG_URL, "accounts", "token")


def test_long_messages_are_shortened(dataverse):
    dataverse.route("GET", "accounts", error_body("x" * 5000), status=400)

    with pytest.raises(httpx.HTTPStatusError) as error:
        api.fetch(ORG_URL, "accounts", "token")

    assert len(str(error.value)) < 1200


def test_forbidden_reports_the_missing_privilege_and_clears_the_identity(dataverse):
    identity_cache.set(ORG_URL, "test")
    message = "Principal user is missing prvCreateAccount privilege"
    dataverse.route("POST", "accounts", error_body(message, "0x80040220"), status=403)

    with pytest.raises(Exception, match=message):
        dataverse.call("create_record", table="account", data={})

    assert identity_cache.get(ORG_URL) is None
