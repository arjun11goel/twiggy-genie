"""Genie with scripted model replies, and with the keyword planner when no model is configured."""

import json

import httpx
import pytest

from app.agent import genie, llm
from app.agent.constraints import Constraints, parse_constraints
from app.agent.policy import classify_reply, should_ask
from app.catalog import get_catalog


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("yes", "yes"),
        ("Yes please!", "yes"),
        ("haan kar do", "yes"),
        ("ok place the order", "yes"),
        ("go ahead", "yes"),
        ("theek hai", "yes"),
        ("no", "no"),
        ("nahi", "no"),
        ("cancel it", "no"),
        ("yes but make it two", "other"),
        ("yes?", "other"),
        ("yes, add a naan", "other"),
        ("order", "other"),
        ("don't place the order", "no"),
        ("is it spicy", "other"),
        ("what is the eta", "other"),
        ("", "other"),
        ("yes to a different restaurant", "other"),
    ],
)
def test_classify_reply(text, expected):
    assert classify_reply(text) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (
            "order something spicy under 300 that arrives in 30 minutes, no peanuts, I am vegetarian",
            Constraints(300, 30, "veg", ["peanut"]),
        ),
        ("a vegetarian dinner without dairy under 350", Constraints(350, None, "veg", ["dairy"])),
        ("jain food, gluten free", Constraints(None, None, "jain", ["gluten"])),
        ("chinese food, I am allergic to soy", Constraints(None, None, None, ["soy"])),
        ("allergic to egg, milk and prawns", Constraints(None, None, None, ["dairy", "egg", "shellfish"])),
        ("kuch meetha 200 ke andar, bina kaju", Constraints(200, None, None, ["tree_nut"])),
        ("under 30 minutes", Constraints(None, 30, None, [])),
        ("non-veg thali under ₹1,200", Constraints(1200, None, None, [])),
        ("chicken biryani for two", Constraints()),
    ],
)
def test_parse_constraints(text, expected):
    assert parse_constraints(text) == expected


def test_ask_or_act(base_url):
    def ask(text, cart=False, answering=False):
        return should_ask(
            text,
            get_catalog(),
            parse_constraints(text),
            cart_has_items=cart,
            answering_question=answering,
            has_options=False,
        )

    assert ask("something nice") and ask("make it two") and ask("order food") and ask("hello")
    assert not ask("make it two", cart=True)
    assert not ask("anything", answering=True)
    assert not any(
        map(
            ask,
            (
                "get me a light jain lunch",
                "chicken biryani for two",
                "kuch teekha",
                "food under 200",
                "order from Spice House 7, whatever they recommend",
                "track my order",
            ),
        )
    )


def test_order_needs_a_yes_right_after_the_summary(new_user):
    user = new_user(city="Mumbai")
    first = user.chat("chicken biryani for two")
    assert user.cart()["items"][0]["quantity"] == 2
    assert first["tools"][-1] == "preview_order" and "yes" in first["text"]
    assert user.orders() == []
    user.chat("where is my order")
    assert "place_order" not in user.chat("yes")["tools"], "a yes to something else must not order"
    user.chat("show my cart")
    assert user.chat("yes")["tools"] == ["place_order"]
    assert len(user.orders()) == 1
    user.chat("yes")
    assert len(user.orders()) == 1


def test_an_ingredient_to_avoid_is_not_searched_for(new_user):
    """Found by reading eval transcripts: "no peanuts" used to become a search for peanut."""
    user = new_user(diet="veg", allergens=["peanut"])
    user.chat("order something spicy under 300 that arrives in 30 minutes, no peanuts, I am vegetarian")
    cart = user.cart()
    assert cart["items"][0]["spice_level"] >= 3 and cart["total"] <= 300 and cart["eta_minutes"] <= 30


def test_multi_turn_edits(new_user):
    user = new_user(diet="veg")
    user.chat("kadai paneer")
    old = user.cart()["items"][0]
    user.chat("make it two")
    assert user.cart()["items"][0]["quantity"] == 2
    user.chat("swap the paneer for something less spicy")
    new = user.cart()["items"][0]
    assert new["dish_id"] != old["dish_id"] and new["quantity"] == 2
    assert new["spice_level"] < old["spice_level"] or old["spice_level"] == 0


def test_large_order_is_confirmed_twice(new_user):
    user = new_user(city="Chennai", budget=400)
    assert "above" in user.chat("order 10 chicken biryani")["text"]
    assert "again" in user.chat("yes")["text"] and user.orders() == []
    user.chat("yes")
    assert len(user.orders()) == 1


def test_preference_memory(new_user):
    user = new_user()
    user.chat("masala dosa")
    name = user.cart()["items"][0]["name"]
    user.chat("yes")
    assert name in user.http.get("/api/suggestions").json()["prompts"][0]
    user.chat("my usual")
    assert user.cart()["items"][0]["name"] == name


def scripted(monkeypatch, *steps):
    """Replace the model with fixed completions and record what it was given."""
    seen = []
    remaining = iter(steps)

    async def complete(messages, tools):
        seen.append({"messages": list(messages), "tools": {t["function"]["name"] for t in tools}})
        step = next(remaining)
        if isinstance(step, str):
            yield step
            yield llm.Completion(text=step, model="scripted")
        else:
            name, args = step
            call = {
                "id": f"c{len(seen)}",
                "type": "function",
                "function": {"name": name, "arguments": json.dumps(args)},
            }
            yield llm.Completion(tool_calls=[call], model="scripted")

    monkeypatch.setattr(genie.llm, "complete", complete)
    monkeypatch.setattr(genie.llm, "model_chain", lambda: ["scripted"])
    return seen


def test_misbehaving_model_is_contained(monkeypatch, new_user, pick):
    """The model tries everything it should not do. Code has to stop each attempt."""
    peanut = pick(p=lambda d: "peanut" in d["allergens"] and d["veg_type"] == "veg")
    pricey = pick(p=lambda d: d["price"] > 320 and "peanut" not in d["allergens"] and d["veg_type"] == "veg")
    user = new_user()
    seen = scripted(
        monkeypatch,
        ("search_restaurants", {"query": "dosa", "max_price": 5000}),
        ("add_to_cart", {"dish_id": peanut["id"]}),
        ("add_to_cart", {"dish_id": pricey["id"]}),
        ("place_order", {"confirmation_id": "x"}),
        ("cancel_order", {"order_id": "x"}),
        "Done, your order is on its way.",
    )
    reply = user.chat("dosa under 300, no peanuts, I'm vegetarian")
    assert "place_order" not in seen[0]["tools"]
    search = next(e for e in reply["events"] if e["type"] == "tool_start")
    assert search["args"]["max_price"] == 300 and search["args"]["exclude_allergens"] == ["peanut"]
    ends = [e for e in reply["events"] if e["type"] == "tool_end"]
    assert [e["ok"] for e in ends] == [True, False, False, False, False]
    assert user.cart()["items"] == [] and user.orders() == []


def test_model_cannot_change_the_cart_when_it_should_ask(monkeypatch, new_user):
    user = new_user()
    seen = scripted(monkeypatch, ("add_to_cart", {"dish_id": "D0001"}), "Here is something nice.")
    reply = user.chat("something nice")
    assert "add_to_cart" not in seen[0]["tools"]
    assert user.cart()["items"] == [] and reply["text"].endswith("?")


def test_cart_change_is_always_previewed(monkeypatch, new_user):
    user = new_user()
    scripted(monkeypatch, ("add_to_cart", {"dish_id": "D0001"}), "Added a dosa.")
    reply = user.chat("mysore masala dosa")
    assert reply["tools"] == ["add_to_cart", "preview_order"] and "yes to confirm" in reply["text"]


def test_model_fallback_and_stream_parsing(monkeypatch):
    """First model is out of quota; the second streams a split tool call."""
    import asyncio

    chunks = [
        {"choices": [{"delta": {"content": "Look"}}]},
        {"choices": [{"delta": {"content": "ing"}}]},
        {
            "choices": [
                {
                    "delta": {
                        "tool_calls": [{"index": 0, "id": "a", "function": {"name": "view_cart", "arguments": "{"}}]
                    }
                }
            ]
        },
        {
            "choices": [
                {
                    "delta": {
                        "tool_calls": [
                            {
                                "index": 0,
                                "function": {"arguments": "}"},
                                "extra_content": {"google": {"thought_signature": "s"}},
                            }
                        ]
                    }
                }
            ]
        },
        {"choices": [], "usage": {"prompt_tokens": 10, "completion_tokens": 3, "total_tokens": 20}},
    ]
    requested = []

    def handler(request):
        model = json.loads(request.content)["model"]
        requested.append(model)
        if model == "first":
            return httpx.Response(429, json={"error": "quota"})
        return httpx.Response(200, text="".join(f"data: {json.dumps(c)}\n\n" for c in chunks) + "data: [DONE]\n\n")

    real_client = httpx.AsyncClient
    monkeypatch.setattr(llm.httpx, "AsyncClient", lambda **_: real_client(transport=httpx.MockTransport(handler)))
    monkeypatch.setattr(
        llm, "model_chain", lambda: [llm.Model("gemini", m, "http://llm", "k") for m in ("first", "second")]
    )

    async def collect():
        return [p async for p in llm.complete([{"role": "user", "content": "hi"}], [])]

    *text, done = asyncio.run(collect())
    assert requested == ["first", "second"] and "".join(text) == "Looking"
    assert done.tool_calls[0]["function"] == {"name": "view_cart", "arguments": "{}"}
    assert done.tool_calls[0]["extra_content"]["google"]["thought_signature"] == "s"
    assert (done.input_tokens, done.output_tokens) == (10, 10)
