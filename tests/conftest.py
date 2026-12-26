"""Shared fixtures: a fake Dataverse Web API, so no environment or credentials are needed."""

import asyncio
import json
from urllib.parse import unquote

import httpx
import pytest
from fastmcp import Client

from xrm_mcp import identity_cache, server

ORG_URL = "https://example.crm4.dynamics.com"
API_ROOT = "/api/data/v9.2/"


class FakeDataverse:
    """Answers httpx requests from registered routes and records what was sent."""

    def __init__(self):
        self.routes = {}
        self.requests = []
        self.entity_sets = {"account": "accounts", "contact": "contacts"}

    def route(self, method, path, body=None, status=200):
        self.routes[(method, path)] = (status, body)

    def sent(self, method):
        return [r for r in self.requests if r.method == method]

    def sent_json(self, method):
        return [json.loads(r.content) for r in self.sent(method)]

    def handle(self, request):
        self.requests.append(request)
        path = unquote(request.url.path).removeprefix(API_ROOT)
        if (request.method, path) in self.routes:
            status, body = self.routes[(request.method, path)]
            return httpx.Response(status) if body is None else httpx.Response(status, json=body)
        if (request.method, path) == ("GET", "EntityDefinitions"):
            table = request.url.params["$filter"].split("'")[1]
            return httpx.Response(200, json={"value": [{"EntitySetName": self.entity_sets[table]}]})
        raise AssertionError(f"Unexpected request: {request.method} {path}")

    def call(self, tool, **arguments):
        """Call a tool through the MCP layer, including output schema validation."""

        async def run():
            async with Client(server.mcp) as client:
                return await client.call_tool(tool, {"org_url": ORG_URL, **arguments})

        return asyncio.run(run()).structured_content


@pytest.fixture
def dataverse(monkeypatch, tmp_path):
    fake = FakeDataverse()
    real_client = httpx.Client
    monkeypatch.setattr(
        httpx, "Client", lambda **kwargs: real_client(transport=httpx.MockTransport(fake.handle), **kwargs)
    )
    monkeypatch.setattr(
        server, "get_token", lambda org_url: ("token", {"method": "test", "tenant_id": None, "account_id": None})
    )
    monkeypatch.setattr(identity_cache, "_CACHE_FILE", tmp_path / "identity_cache.json")
    return fake
