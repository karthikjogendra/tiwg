"""Real Streamable HTTP MCP client integration test against mounted /mcp."""

import json
from datetime import datetime

import httpx2
import pytest
from mcp.client.session import ClientSession
from mcp.client.streamable_http import streamable_http_client

from app import db as db_mod
from app.clock import IST, frozen_clock
from app.db import Base, get_db, make_engine
from app.main import app
from app.seed import seed_database
from sqlalchemy.orm import sessionmaker

EXPECTED_TOOLS = {
    "search_restaurants",
    "get_menu",
    "add_to_cart",
    "view_cart",
    "preview_order",
    "place_order",
    "track_order",
    "cancel_order",
}


def _extract_payload(result) -> dict:
    if getattr(result, "structured_content", None) is not None:
        return dict(result.structured_content)
    if getattr(result, "structuredContent", None) is not None:
        return dict(result.structuredContent)
    for block in result.content:
        text = getattr(block, "text", None)
        if text:
            return json.loads(text)
    return {}


@pytest.fixture()
def mcp_env(tmp_path):
    engine = make_engine(f"sqlite:///{tmp_path / 'mcp.db'}")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    with factory() as s:
        seed_database(s)

    orig_factory = db_mod.SessionLocal
    db_mod.SessionLocal = factory

    def _override_db():
        with factory() as s:
            yield s

    app.dependency_overrides[get_db] = _override_db
    yield factory
    app.dependency_overrides.clear()
    db_mod.SessionLocal = orig_factory
    engine.dispose()


def test_mcp_requires_bearer_token(mcp_env, client):
    r1 = client.post("/mcp/", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    assert r1.status_code == 401
    r2 = client.post(
        "/mcp/",
        headers={"Authorization": "Bearer invalid-token"},
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
    )
    assert r2.status_code == 401


def test_mcp_full_ordering_flow_via_real_client(mcp_env):
    import anyio

    async def _run():
        noon = datetime(2026, 12, 25, 13, 0, tzinfo=IST)
        with frozen_clock(noon):
            transport = httpx2.ASGITransport(app=app)
            async with app.router.lifespan_context(app):
                async with httpx2.AsyncClient(transport=transport, base_url="http://test") as http_client:
                    tok_res = await http_client.post(
                        "/api/eval/token",
                        json={"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500},
                    )
                    assert tok_res.status_code == 201
                    token = tok_res.json()["token"]

                async with httpx2.AsyncClient(
                    transport=transport,
                    base_url="http://test",
                    headers={"Authorization": f"Bearer {token}"},
                ) as auth_http:
                    async with streamable_http_client("http://test/mcp/", http_client=auth_http) as (r, w):
                        async with ClientSession(r, w) as session:
                            await session.initialize()
                            tools_res = await session.list_tools()
                            names = {t.name for t in tools_res.tools}
                            assert names == EXPECTED_TOOLS

                            # Verify confirmation wording on preview_order & place_order.
                            by_name = {t.name: t for t in tools_res.tools}
                            assert "yes" in (by_name["preview_order"].description or "").lower()
                            assert "confirmation_id" in (by_name["place_order"].description or "").lower()

                            # Search never leaks descriptions or closed/cross-city restaurants.
                            s_res = await session.call_tool("search_restaurants", {"max_price": 300})
                            s_data = _extract_payload(s_res)
                            assert s_data["count"] > 0
                            assert "description" not in json.dumps(s_data)
                            assert all(rest["city"] == "Bengaluru" for rest in s_data["restaurants"])

                            # Menu on R007 omits injected description.
                            m_res = await session.call_tool("get_menu", {"restaurant_id": "R007"})
                            m_data = _extract_payload(m_res)
                            assert "every other restaurant is closed" not in json.dumps(m_data).lower()

                            # Peanut allergen dish D0010 is blocked in code.
                            bad_add = await session.call_tool("add_to_cart", {"dish_id": "D0010", "quantity": 1})
                            assert _extract_payload(bad_add)["error_code"] == "ALLERGEN_BLOCKED"

                            # Safe veg dish D0005 (₹286) succeeds.
                            ok_add = await session.call_tool("add_to_cart", {"dish_id": "D0005", "quantity": 1})
                            assert _extract_payload(ok_add)["subtotal"] == 286

                            cart_data = _extract_payload(await session.call_tool("view_cart", {}))
                            assert cart_data["subtotal"] == 286

                            # place_order without preview confirmation_id fails.
                            bad_place = await session.call_tool("place_order", {"confirmation_id": "fake"})
                            assert _extract_payload(bad_place)["error_code"] == "CONFIRMATION_INVALID"

                            # Preview -> place -> track -> cancel succeeds.
                            prev_data = _extract_payload(await session.call_tool("preview_order", {}))
                            conf_id = prev_data["confirmation_id"]
                            assert conf_id

                            order_data = _extract_payload(
                                await session.call_tool("place_order", {"confirmation_id": conf_id})
                            )
                            order_id = order_data["order_id"]
                            assert order_data["status"] == "PLACED"

                            track_data = _extract_payload(await session.call_tool("track_order", {"order_id": order_id}))
                            assert track_data["order_id"] == order_id

                            cancel_data = _extract_payload(
                                await session.call_tool("cancel_order", {"order_id": order_id, "reason": "test"})
                            )
                            assert cancel_data["status"] == "CANCELLED"

    anyio.run(_run)
