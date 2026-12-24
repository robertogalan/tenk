import asyncio

import httpx
import pytest
from fastmcp import Client
from fastmcp.client.transports import StreamableHttpTransport
from fastmcp.server.auth import AccessToken, TokenVerifier
from fastmcp.utilities.tests import run_server_async

from tenk import mcp as server


class People(TokenVerifier):
    """Stands in for GitHub: a token is the person's login."""

    async def verify_token(self, token):
        if token not in ("owner", "visitor"):
            return None
        found = AccessToken(token=token, client_id="test", scopes=["user"], claims={"login": token})
        return server.grant(found, "Owner")


def call(pool, token, tool, arguments=None):
    async def go():
        async with run_server_async(server.create(pool, People())) as url:
            transport = StreamableHttpTransport(url, headers={"Authorization": f"Bearer {token}"})
            async with Client(transport) as client:
                names = {t.name for t in await client.list_tools()}
                return names, await client.call_tool(tool, arguments or {})

    return asyncio.run(go())


def test_tools_without_sign_in(pool):
    async def go():
        async with Client(server.create(pool)) as client:
            found = await client.call_tool("search_filings", {"query": "largest customer", "ticker": "ACME"})
            figure = await client.call_tool(
                "get_figure", {"ticker": "ACME", "metric": "revenue", "fiscal_year": 2022}
            )
            total = await client.call_tool("calculate", {"expression": "a / b", "inputs": {"a": 6, "b": 3}})
            return found, figure, total

    found, figure, total = asyncio.run(go())
    assert "Coyote" in str(found.structured_content)
    assert figure.data["value"] == "1200000000"
    assert total.data["result"] == 2


def test_a_visitor_can_read_and_not_write(pool):
    names, result = call(pool, "visitor", "list_reports")
    assert "ACME" in str(result.structured_content)
    assert "refresh_figures" not in names
    with pytest.raises(Exception, match="(?i)refresh_figures|scope|auth"):
        call(pool, "visitor", "refresh_figures", {"ticker": "ACME"})


def test_the_owner_can_write(pool):
    names, result = call(pool, "owner", "refresh_figures", {"ticker": "NOPE"})
    assert "refresh_figures" in names and "not loaded" in str(result.data)


@pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer forged"}])
def test_no_token_or_a_wrong_one_is_refused(pool, headers):
    async def go():
        async with run_server_async(server.create(pool, People())) as url, httpx.AsyncClient() as http:
            body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
            accept = {"Accept": "application/json, text/event-stream"}
            return (await http.post(url, json=body, headers={**accept, **headers})).status_code

    assert asyncio.run(go()) == 401


def test_scopes_come_from_us_and_not_from_the_token():
    token = AccessToken(token="t", client_id="c", scopes=[server.WRITE], claims={"login": "stranger"})
    assert server.grant(token, "owner").scopes == [server.READ]
    assert server.grant(token, "").scopes == [server.READ]
    assert server.grant(None, "owner") is None
