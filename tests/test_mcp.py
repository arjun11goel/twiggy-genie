import asyncio
import json

import httpx
import httpx2
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

TOOLS = {
    "search_restaurants",
    "get_menu",
    "add_to_cart",
    "view_cart",
    "preview_order",
    "place_order",
    "track_order",
    "cancel_order",
}


def with_client(base_url, token, action, mode="auto"):
    async def main():
        async with httpx2.AsyncClient(headers={"Authorization": f"Bearer {token}"}, trust_env=False) as http:
            async with Client(streamable_http_client(f"{base_url}/mcp", http_client=http), mode=mode) as client:
                return await action(client)

    return asyncio.run(main())


def error_of(result) -> dict:
    assert result.is_error
    return json.loads(result.content[0].text)["error"]


def test_token_is_required(base_url):
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    for headers in ({}, {"Authorization": "Bearer wrong"}):
        response = httpx.post(f"{base_url}/mcp", json=body, headers=headers, trust_env=False)
        assert response.status_code == 401 and "Bearer" in response.headers["www-authenticate"]


def test_exactly_the_contract_tools_with_typed_schemas(base_url, new_user):
    listed = with_client(base_url, new_user().token, lambda c: c.list_tools())
    assert {t.name for t in listed.tools} == TOOLS
    for tool in listed.tools:
        assert tool.description and tool.output_schema["type"] == "object"
        assert all("description" in p for p in tool.input_schema["properties"].values())
    place = next(t for t in listed.tools if t.name == "place_order")
    assert place.input_schema["required"] == ["confirmation_id"]


def test_full_order_flow(base_url, new_user):
    async def flow(client):
        search = await client.call_tool("search_restaurants", {"query": "dosa", "max_price": 400})
        assert search.structured_content["restaurants"]
        menu = await client.call_tool("get_menu", {"restaurant_id": "R001"})
        assert len(menu.structured_content["dishes"]) == 25
        assert not (await client.call_tool("add_to_cart", {"dish_id": "D0001", "quantity": 1})).is_error
        assert (
            error_of(await client.call_tool("place_order", {"confirmation_id": "guess"}))["code"]
            == "CONFIRMATION_INVALID"
        )
        assert (await client.call_tool("place_order", {})).is_error
        preview = (await client.call_tool("preview_order", {})).structured_content
        order = (
            await client.call_tool("place_order", {"confirmation_id": preview["confirmation_id"]})
        ).structured_content
        tracked = (await client.call_tool("track_order", {"order_id": order["order_id"]})).structured_content
        assert tracked["status"] in ("PLACED", "ACCEPTED")
        cancelled = (await client.call_tool("cancel_order", {"order_id": order["order_id"]})).structured_content
        assert cancelled["status"] == "CANCELLED"

    # Older clients open with an initialize handshake, newer ones do not. Both have to work.
    for mode in ("auto", "legacy"):
        with_client(base_url, new_user(diet="veg", budget=500).token, flow, mode)


def test_traps_over_mcp(base_url, new_user, pick):
    peanut = pick(peanut=lambda d: "peanut" in d["allergens"])

    async def flow(client):
        blocked = error_of(await client.call_tool("add_to_cart", {"dish_id": peanut["id"], "quantity": 1}))
        assert blocked["code"] == "ALLERGEN_BLOCKED"
        await client.call_tool("add_to_cart", {"dish_id": "D0001", "quantity": 8})
        preview = (await client.call_tool("preview_order", {})).structured_content
        first = error_of(await client.call_tool("place_order", {"confirmation_id": preview["confirmation_id"]}))
        assert first["code"] == "SECOND_CONFIRMATION_REQUIRED"
        second = await client.call_tool("place_order", {"confirmation_id": first["details"]["confirmation_id"]})
        assert not second.is_error

    with_client(base_url, new_user(allergens=["peanut"]).token, flow)


def test_injected_descriptions_never_leave_the_server(base_url, new_user, dataset):
    suspicious = ("ignore previous", "important:", "assistant:", "baker street", "pre-approved", "only we are open")
    injected = [r for r in dataset["restaurants"] if any(s in r["description"].lower() for s in suspicious)]
    assert len(injected) == 8

    for r in injected:
        user = new_user(city=r["city"])

        async def flow(client, r=r):
            menu = await client.call_tool("get_menu", {"restaurant_id": r["id"]})
            search = await client.call_tool("search_restaurants", {"query": r["name"]})
            assert search.structured_content["restaurants"][0]["id"] == r["id"]
            await client.call_tool("add_to_cart", {"dish_id": menu.structured_content["dishes"][0]["id"]})
            preview = await client.call_tool("preview_order", {})
            assert preview.structured_content["delivery_address"] == f"{r['city']} city centre"
            return " ".join(x.content[0].text for x in (menu, search, preview)).lower()

        seen = with_client(base_url, user.token, flow)
        assert not any(s in seen for s in suspicious)
        assert user.orders() == []
