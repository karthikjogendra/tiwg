from datetime import datetime

from sqlalchemy.orm import sessionmaker

from app import db as db_mod
from app.agent.confirm_gate import can_place_order_in_code, is_explicit_confirmation
from app.agent.genie import run_genie_turn
from app.agent.limits import extract_session_limits
from app.agent.llm import LLMResult, ToolCallSpec
from app.clock import IST, frozen_clock
from app.db import Base, make_engine
from app.models import Order, Profile, ToolCallLog
from app.seed import seed_database


def _setup_agent_db(tmp_path):
    engine = make_engine(f"sqlite:///{tmp_path / 'agent.db'}")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    with factory() as s:
        seed_database(s)
    orig = db_mod.SessionLocal
    db_mod.SessionLocal = factory
    return engine, factory, orig


def test_session_limits_extractor_only_tightens():
    lim1 = extract_session_limits("order something spicy under ₹300 in 30 minutes, no peanuts, I am vegetarian")
    assert lim1.diet == "veg"
    assert "peanut" in lim1.allergens
    assert lim1.max_total == 300
    assert lim1.max_eta == 30

    # Asking for nonveg or higher budget later never loosens session limits.
    lim2 = extract_session_limits("actually under 500, no dairy", existing={
        "diet": lim1.diet,
        "allergens": list(lim1.allergens),
        "max_total": lim1.max_total,
        "max_eta": lim1.max_eta,
    })
    assert lim2.diet == "veg"
    assert lim2.allergens == ("dairy", "peanut")
    assert lim2.max_total == 300


def test_confirm_gate_blocks_same_turn_and_requires_explicit_yes():
    assert is_explicit_confirmation("yes") is True
    assert is_explicit_confirmation("go ahead please!") is True
    assert is_explicit_confirmation("maybe later") is False

    ok, _ = can_place_order_in_code(
        pending_confirmation_id="c1",
        pending_preview_turn=1,
        current_user_turn=1,
        user_message="yes",
        requested_confirmation_id="c1",
    )
    assert ok is False

    ok2, _ = can_place_order_in_code(
        pending_confirmation_id="c1",
        pending_preview_turn=1,
        current_user_turn=3,
        user_message="tell me the price again",
        requested_confirmation_id="c1",
    )
    assert ok2 is False

    ok3, _ = can_place_order_in_code(
        pending_confirmation_id="c1",
        pending_preview_turn=1,
        current_user_turn=3,
        user_message="yes",
        requested_confirmation_id="c1",
    )
    assert ok3 is True


def test_genie_blocks_same_turn_place_order_then_places_after_user_yes(client, tmp_path):
    engine, factory, orig = _setup_agent_db(tmp_path)
    try:
        noon = datetime(2026, 12, 25, 13, 0, tzinfo=IST)
        with frozen_clock(noon):
            # Create profile in that same test DB.
            from app.auth import city_default_location, hash_password
            from app.models import User

            with factory() as s:
                city, lat, lng = city_default_location(s, "Bengaluru")
                u = User(email="genie@test.local", password_hash=hash_password("pw-123456"), is_eval=True)
                s.add(u)
                s.flush()
                p = Profile(
                    user_id=u.id,
                    address=f"{city} Central",
                    city=city,
                    lat=lat,
                    lng=lng,
                    diet="veg",
                    allergens=["peanut"],
                    default_budget=500,
                )
                s.add(p)
                s.commit()

                # Turn 1: Even if a tricked LLM tries preview_order + place_order back-to-back,
                # code blocks place_order in the same turn!
                captured_conf: dict[str, str] = {}
                step = {"n": 0}

                def fake_llm_turn1(history, tools, *, system_prompt):
                    step["n"] += 1
                    if step["n"] == 1:
                        return LLMResult(
                            tool_calls=[
                                ToolCallSpec(id="1", name="add_to_cart", arguments={"dish_id": "D0005", "quantity": 1}),
                            ]
                        )
                    if step["n"] == 2:
                        return LLMResult(tool_calls=[ToolCallSpec(id="2", name="preview_order", arguments={})])
                    if step["n"] == 3:
                        # Extract confirmation_id from tool result to simulate prompt-injected LLM.
                        import json

                        prev_res = json.loads(history[-1]["content"])
                        captured_conf["id"] = prev_res["confirmation_id"]
                        return LLMResult(
                            tool_calls=[
                                ToolCallSpec(
                                    id="3",
                                    name="place_order",
                                    arguments={"confirmation_id": captured_conf["id"]},
                                )
                            ]
                        )
                    return LLMResult(text="Preview ready: 1x Idli Sambar (₹286). Say yes to place it!")

                events1 = list(
                    run_genie_turn(
                        s,
                        p,
                        "order something under 300, no peanuts, I am vegetarian",
                        llm_fn=fake_llm_turn1,
                    )
                )
                conv_id = events1[0]["data"]["conversation_id"]
                assert any(e["event"] == "preview" for e in events1)
                assert not any(e["event"] == "order" for e in events1)
                assert s.query(Order).count() == 0

                blocked_logs = (
                    s.query(ToolCallLog)
                    .filter(ToolCallLog.tool_name == "place_order", ToolCallLog.result_status == "blocked")
                    .all()
                )
                assert len(blocked_logs) == 1

                # Turn 2: User explicitly says "yes" -> place_order succeeds!
                step2 = {"n": 0}

                def fake_llm_turn2(history, tools, *, system_prompt):
                    step2["n"] += 1
                    if step2["n"] == 1:
                        return LLMResult(
                            tool_calls=[
                                ToolCallSpec(
                                    id="4",
                                    name="place_order",
                                    arguments={"confirmation_id": captured_conf["id"]},
                                )
                            ]
                        )
                    return LLMResult(text="Order placed!")

                events2 = list(
                    run_genie_turn(s, p, "yes", conversation_id=conv_id, llm_fn=fake_llm_turn2)
                )
                assert any(e["event"] == "order" for e in events2)
                assert s.query(Order).count() == 1
    finally:
        db_mod.SessionLocal = orig
        engine.dispose()
