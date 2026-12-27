"""Diet and allergen rules. Every path that can put a dish in a cart or an order goes through here."""

import re
from dataclasses import dataclass, field

DIETS = ("veg", "jain", "eggetarian", "nonveg")

TRACKED_ALLERGENS = {"dairy", "gluten", "soy", "peanut", "tree_nut", "egg", "shellfish", "fish"}

_ALLERGEN_ALIASES: dict[str, set[str]] = {
    "dairy": {"dairy"},
    "milk": {"dairy"},
    "lactose": {"dairy"},
    "doodh": {"dairy"},
    "cheese": {"dairy"},
    "gluten": {"gluten"},
    "wheat": {"gluten"},
    "maida": {"gluten"},
    "soy": {"soy"},
    "soya": {"soy"},
    "soybean": {"soy"},
    "peanut": {"peanut"},
    "groundnut": {"peanut"},
    "moongphali": {"peanut"},
    "mungfali": {"peanut"},
    "tree nut": {"tree_nut"},
    "treenut": {"tree_nut"},
    "cashew": {"tree_nut"},
    "kaju": {"tree_nut"},
    "almond": {"tree_nut"},
    "badam": {"tree_nut"},
    "walnut": {"tree_nut"},
    "pistachio": {"tree_nut"},
    "nut": {"peanut", "tree_nut"},
    "egg": {"egg"},
    "anda": {"egg"},
    "shellfish": {"shellfish"},
    "prawn": {"shellfish"},
    "shrimp": {"shellfish"},
    "crab": {"shellfish"},
    "fish": {"fish"},
    "seafood": {"shellfish", "fish"},
}


def normalise_allergen(value: str) -> set[str]:
    """Map everyday words to catalogue tags. Unknown words are kept so they can be reported, not dropped."""
    key = re.sub(r"[\s_-]+", " ", value.strip().lower())
    for candidate in (key, key.removesuffix("s"), key.removesuffix("es")):
        if candidate in _ALLERGEN_ALIASES:
            return set(_ALLERGEN_ALIASES[candidate])
    return {key.replace(" ", "_")} if key else set()


def normalise_allergens(values: list[str]) -> list[str]:
    result: set[str] = set()
    for value in values:
        result |= normalise_allergen(value)
    return sorted(result)


ALLERGEN_WORDS = tuple(sorted(_ALLERGEN_ALIASES, key=len, reverse=True))


@dataclass(frozen=True)
class DietaryRules:
    diet: str
    allergens: frozenset[str] = field(default_factory=frozenset)

    @property
    def untracked_allergens(self) -> list[str]:
        return sorted(self.allergens - TRACKED_ALLERGENS)


def diet_violation(diet: str, veg_type: str, jain_friendly: bool) -> str | None:
    if diet == "nonveg":
        return None
    if diet == "eggetarian":
        return "contains meat or seafood" if veg_type == "nonveg" else None
    if veg_type != "veg":
        return "contains egg" if veg_type == "egg" else "is non-vegetarian"
    if diet == "jain" and not jain_friendly:
        return "is not Jain-friendly"
    return None


def allergen_hits(allergens: frozenset[str], dish_allergens: frozenset[str], dish_name: str) -> list[str]:
    hits = set(allergens & dish_allergens)
    # An allergen the catalogue does not tag can still be caught when the dish is named after it.
    name = dish_name.lower()
    hits |= {a for a in allergens - TRACKED_ALLERGENS if re.search(rf"\b{re.escape(a.replace('_', ' '))}", name)}
    return sorted(hits)


def violations(rules: DietaryRules, dish) -> list[str]:
    """Reasons this dish must not be served to this user. An empty list means it is safe to order."""
    reasons = []
    if reason := diet_violation(rules.diet, dish.veg_type, dish.jain_friendly):
        reasons.append(f"{reason}, but the diet is {rules.diet}")
    for allergen in allergen_hits(rules.allergens, dish.allergens, dish.name):
        reasons.append(f"contains {allergen.replace('_', ' ')}, a listed allergen")
    return reasons
