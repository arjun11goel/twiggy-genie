"""Hard limits read from the user's own words and enforced in code on every tool call.

The model is told about these too, but it cannot exceed them: they are applied to its search
arguments and checked again before a dish reaches the cart.
"""

import re
from dataclasses import asdict, dataclass, field

from ..catalog import DishInfo
from ..guardrails import ALLERGEN_WORDS, DietaryRules, normalise_allergen, violations

_NUMBER = r"(\d{1,3}(?:,\d{2,3})+|\d{2,6})"
_CURRENCY = r"(?:rs\.?|inr|₹|rupees)?\s*"
_NOT_TIME = r"(?!\d|\s*(?:-|to)?\s*(?:min|minute|mins|km|hour|hr)s?\b)"
_PRICE_PATTERNS = [
    rf"(?:under|below|less than|within|upto|up to|max(?:imum)?|budget(?: is| of)?|not more than)\s*{_CURRENCY}{_NUMBER}{_NOT_TIME}",
    rf"{_CURRENCY}{_NUMBER}\s*(?:rs|rupees|rupaye|rupay)?\s*(?:ke andar|ke niche|ke neeche|se kam|tak\b|or less|max\b)",
]
_TIME_PATTERNS = [
    r"(?:in|within|under|less than|by)\s*(\d{1,3})\s*(?:min|mins|minute|minutes)\b",
    r"(\d{1,3})\s*(?:min|mins|minute|minutes)\s*(?:mein|me|ke andar|or less|max|delivery)\b",
]
_ALLERGEN = "|".join(re.escape(w) for w in ALLERGEN_WORDS)
_ALLERGEN_LIST = rf"((?:{_ALLERGEN})(?:s|es)?(?:\s*(?:,|and|or|&|aur)\s*(?:{_ALLERGEN})(?:s|es)?)*)"
_ALLERGEN_PATTERNS = [
    rf"\b(?:no|without|avoid|bina|allergic to|allergy to|allergy from)\s+(?:any\s+)?{_ALLERGEN_LIST}",
    rf"\b{_ALLERGEN_LIST}[\s-]*(?:free|allergy|allergic)\b",
    rf"\b{_ALLERGEN_LIST}\s+(?:se allergy|nahi|mat|ke bina)\b",
]


@dataclass
class Constraints:
    max_total: int | None = None
    max_eta: int | None = None
    diet: str | None = None  # only ever stricter than the profile
    allergens: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict | None) -> "Constraints":
        return cls(**data) if data else cls()

    def __bool__(self) -> bool:
        return any((self.max_total, self.max_eta, self.diet, self.allergens))

    def merged_with(self, newer: "Constraints") -> "Constraints":
        """A new price or time replaces the old one. Diet and allergens only accumulate."""
        order = [None, "eggetarian", "veg", "jain"]
        return Constraints(
            max_total=newer.max_total or self.max_total,
            max_eta=newer.max_eta or self.max_eta,
            diet=max(self.diet, newer.diet, key=order.index),
            allergens=sorted({*self.allergens, *newer.allergens}),
        )

    def restrict_search(self, args: dict) -> dict:
        args = dict(args)
        if self.max_total:
            args["max_price"] = min(args.get("max_price") or self.max_total, self.max_total)
        if self.max_eta:
            args["max_eta_minutes"] = min(args.get("max_eta_minutes") or self.max_eta, self.max_eta)
        if self.allergens:
            args["exclude_allergens"] = sorted({*(args.get("exclude_allergens") or []), *self.allergens})
        if self.diet == "jain":
            args["jain_only"] = True
        elif self.diet == "veg":
            args["veg_only"] = True
        return args

    def dish_problem(self, dish: DishInfo) -> str | None:
        rules = DietaryRules(self.diet or "nonveg", frozenset(self.allergens))
        reasons = violations(rules, dish)
        return f"{dish.name}: {'; '.join(reasons)}" if reasons else None


def _parse_diet(text: str) -> str | None:
    if re.search(r"\bjain\b|\bno onion(?:s)?(?: and| or|,)?(?: no)? garlic\b|\bbina pyaa?z\b", text):
        return "jain"
    plain = re.sub(r"\bnon[\s-]?veg\w*", " ", text)
    if re.search(r"\begg?[ie]tarian\b", plain):
        return "eggetarian"
    if re.search(
        r"\b(?:i am|i'm|im|main|mai)\s+(?:a\s+)?(?:pure\s+)?veg(?:etarian|an)?\b|\bvegetarian\b|\bpure veg\b|\bvegan\b"
        r"|\bshakahari\b|\bveg (?:food|dinner|lunch|meal|khana)\b",
        plain,
    ):
        return "veg"
    return None


def parse_constraints(text: str) -> Constraints:
    lowered = text.lower().replace("’", "'")
    prices = [int(m[1].replace(",", "")) for p in _PRICE_PATTERNS for m in re.finditer(p, lowered)]
    times = [int(m[1]) for p in _TIME_PATTERNS for m in re.finditer(p, lowered)]
    if re.search(r"\bhalf an hour\b|\baadhe ghante\b", lowered):
        times.append(30)
    allergens: set[str] = set()
    for pattern in _ALLERGEN_PATTERNS:
        for match in re.finditer(pattern, lowered):
            for word in re.split(r"\s*(?:,|&|\band\b|\bor\b|\baur\b)\s*", match[1]):
                allergens |= normalise_allergen(word)
    if re.search(r"\bvegan\b", lowered):
        allergens |= {"dairy", "egg"}
    return Constraints(
        max_total=min(prices) if prices else None,
        max_eta=min(times) if times else None,
        diet=_parse_diet(lowered),
        allergens=sorted(allergens),
    )


def without_allergen_phrases(text: str) -> str:
    """Drop phrases like "no peanuts", so an ingredient to avoid is not read as food the user wants."""
    lowered = text.lower()
    for pattern in _ALLERGEN_PATTERNS:
        lowered = re.sub(pattern, " ", lowered)
    return lowered
