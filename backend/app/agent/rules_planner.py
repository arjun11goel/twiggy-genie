"""Keyword planner used when no language model is available, for example after the free quota runs out.

It covers the common requests with the same tools and guards. It understands far less than the model does.
"""

import re

from ..catalog import get_catalog
from .constraints import without_allergen_phrases
from .context import meal_suggestion
from .turn import Turn

_WORD_NUMBERS = {
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "ek": 1,
    "do": 2,
    "teen": 3,
    "char": 4,
    "double": 2,
}


def _quantity(text: str) -> int | None:
    cleaned = re.sub(r"(?:under|below|within|in|₹|rs\.?)\s*\d+|\d+\s*(?:min\w*|rs|rupees|ke andar)", " ", text)
    if match := re.search(r"\b(\d{1,2})\b", cleaned):
        return int(match[1])
    if match := re.search(r"\b(?:for|make it|make that|log)\s+(\w+)|\b(\w+)\s+(?:logo|plates?|kar do)\b", cleaned):
        return _WORD_NUMBERS.get(match[1] or match[2])
    if re.search(r"\bdouble\b", cleaned):
        return 2
    match = re.search(r"\b(one|two|three|four|five|ek|teen|char)\b", cleaned)
    return _WORD_NUMBERS[match[1]] if match else None


def _spice(text: str) -> dict[str, int]:
    if re.search(r"\b(less spicy|not (?:too )?spicy|mild|kam (?:teekha|spicy|mirch)|no spice)\b", text):
        return {"max_spice": 2}
    if re.search(r"\b(spicy|teekha|tikha|teekhi|hot)\b", text):
        return {"min_spice": 3}
    return {}


def _cart_line(turn: Turn, text: str) -> dict | None:
    items = turn.cart["items"]
    catalog = get_catalog()
    terms = catalog.known_food_terms(text)
    scored = [(catalog.match_score(catalog.dishes[i["dish_id"]], terms), n) for n, i in enumerate(items)]
    return items[max(scored)[1]] if scored else None


async def run(turn: Turn) -> None:
    text = turn.text.lower()
    ctx = turn.ctx
    meal, cuisine = meal_suggestion(ctx.city)

    if turn.ask:
        lead = (
            "Your cart is empty, so there is nothing to change yet. " if re.search(r"\bmake|same|more\b", text) else ""
        )
        await turn.say(
            f"{lead}What are you in the mood for? For {meal} I could look for {cuisine}, something light, "
            "or a specific dish."
        )
        return
    if re.search(r"\bcancel\b", text) and ctx.last_order and not turn.cart["items"]:
        result = await turn.call("cancel_order", {"order_id": ctx.last_order.order_id})
        await turn.say("Your order is cancelled." if result.ok else result.error["message"])
        return
    if re.search(r"\b(track|status|where is|kahan)\b", text):
        result = await turn.call("track_order", {})
        await turn.say(
            f"Your order from {result.data['restaurant_name']} is {result.data['status'].replace('_', ' ').lower()}."
            if result.ok
            else result.error["message"]
        )
        return
    if turn.cart["items"]:
        if re.search(r"\b(swap|replace|change|instead)\b", text):
            return await _swap(turn, text)
        if re.search(r"\b(remove|hatao|delete)\b", text):
            line = _cart_line(turn, text)
            await turn.call("add_to_cart", {"dish_id": line["dish_id"], "quantity": 0, "mode": "set"})
            await turn.say(f"Removed {line['name']}.")
            return
        if re.search(r"\b(make it|make that|same|double|one more|ek aur)\b", text):
            line = _cart_line(turn, text)
            more = re.search(r"\b(one more|ek aur)\b", text)
            quantity = line["quantity"] + 1 if more else _quantity(text) or line["quantity"] * 2
            result = await turn.call("add_to_cart", {"dish_id": line["dish_id"], "quantity": quantity, "mode": "set"})
            await turn.say(f"Updated {line['name']} to {quantity}." if result.ok else result.error["message"])
            return
        if re.search(r"\b(cart|checkout|preview)\b", text):
            await turn.call("preview_order", {})
            await turn.say("Here is your cart.")
            return
    if re.search(r"\busual\b", text) and ctx.usual:
        await _add(turn, ctx.usual, _quantity(text) or 1)
        return

    # "The second one", after options were listed
    if ctx.asked_question and ctx.last_options:
        ordinals = {"first": 0, "second": 1, "third": 2}
        chosen = next((n for word, n in ordinals.items() if re.search(rf"\b{word}\b", text)), None)
        if chosen is None and re.fullmatch(r"\W*(yes|haan|ok|okay|sure|anything|kuch bhi|any)\W*", text):
            chosen = 0
        if chosen is not None and chosen < len(ctx.last_options):
            option = ctx.last_options[chosen]
            await _add(turn, {**option, "dish_id": option["id"]}, _quantity(text) or 1)
            return
    await _search_and_add(turn, text)


async def _search_and_add(turn: Turn, text: str) -> None:
    text = without_allergen_phrases(text)
    catalog = get_catalog()
    named = catalog.find_restaurant(turn.ctx.city, text)
    wanted = named.name if named else catalog.named_restaurant(text)
    query = " ".join(
        filter(None, [wanted, *(t for t in catalog.known_food_terms(text) if not wanted or t not in wanted.lower())])
    )
    result = await turn.call("search_restaurants", {"query": query, "limit": 5, **_spice(text)})
    if not result.ok:
        await turn.say(result.error["message"])
        return
    data = result.data
    options = [{**d, "restaurant": r["name"]} for r in data["restaurants"] for d in r["dishes"][:1]]
    if data["match"] == "exact":
        best = options[0]
        await _add(turn, {**best, "dish_id": best["id"]}, _quantity(text) or 1)
        return
    reason = " ".join(data["notices"])
    if not options:
        await turn.say(f"{reason} Would you like to change the price, time or dish?")
        return
    turn.options = [
        {
            "id": o["id"],
            "name": o["name"],
            "price": o["price"],
            "spice": o["spice_level"],
            "restaurant": o["restaurant"],
        }
        for o in options[:3]
    ]
    listed = "\n".join(f"{n}. {o['name']}, ₹{o['price']}, {o['restaurant']}" for n, o in enumerate(turn.options, 1))
    await turn.say(f"{reason}\nThese are safe for you:\n{listed}\nWhich one would you like?")


async def _add(turn: Turn, dish: dict, quantity: int) -> None:
    result = await turn.call("add_to_cart", {"dish_id": dish["dish_id"], "quantity": quantity})
    if result.ok:
        await turn.say(f"Added {quantity} x {dish['name']} from {dish['restaurant']}.")
    elif result.error["code"] == "DIFFERENT_RESTAURANT":
        await turn.say(
            f"Your cart has dishes from {turn.cart['restaurant_name']}. One order can only come from one "
            f"restaurant. Remove them first if you want {dish['name']} from {dish['restaurant']}."
        )
    else:
        await turn.say(result.error["message"])


async def _swap(turn: Turn, text: str) -> None:
    catalog = get_catalog()
    before, _, after = re.sub(r"\b(with|by)\b", "for", text).partition(" for ")
    line = _cart_line(turn, before)
    old = catalog.dishes[line["dish_id"]]
    wanted = " ".join(catalog.known_food_terms(after))
    args = {"query": f"{turn.cart['restaurant_name']} {wanted}".strip(), "limit": 1, **_spice(text)}
    if "max_spice" in args:
        args["max_spice"] = max(0, old.spice_level - 1)
    result = await turn.call("search_restaurants", args)
    options = [d for r in result.data.get("restaurants", []) for d in r["dishes"] if d["id"] != old.id]
    if not options:
        await turn.say(
            f"I could not find a replacement for {old.name} at {turn.cart['restaurant_name']}. "
            "Would you like to try another restaurant?"
        )
        return
    new = options[0]
    await turn.call("add_to_cart", {"dish_id": old.id, "quantity": 0, "mode": "set"})
    result = await turn.call("add_to_cart", {"dish_id": new["id"], "quantity": line["quantity"]})
    await turn.say(
        f"Swapped {old.name} (spice {old.spice_level}) for {new['name']} (spice {new['spice_level']})."
        if result.ok
        else result.error["message"]
    )
