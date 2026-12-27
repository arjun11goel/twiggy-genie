"""Read-only catalogue, loaded once from the database and queried in memory."""

import difflib
import re
from collections import defaultdict
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import models


@dataclass(frozen=True)
class RestaurantInfo:
    id: str
    name: str
    city: str
    cuisine: str
    lat: float
    lng: float
    rating: float
    open_hours: str
    is_open: bool
    price_band: int

    @property
    def description(self) -> str:
        # Rebuilt from structured fields. The seller's own text can carry prompt injections.
        return f"{self.cuisine} restaurant in {self.city}"


@dataclass(frozen=True)
class DishInfo:
    id: str
    restaurant_id: str
    name: str
    veg_type: str
    jain_friendly: bool
    spice_level: int
    allergens: frozenset[str]
    price: int
    prep_minutes: int
    rating: float


SYNONYMS = {
    "biriyani": "biryani",
    "biriani": "biryani",
    "dessert": "desserts",
    "sweet": "desserts",
    "meetha": "desserts",
    "mithai": "desserts",
    "light": "healthy",
    "murgh": "chicken",
    "murg": "chicken",
    "anda": "egg",
    "machli": "fish",
    "jhinga": "prawn",
    "shrimp": "prawn",
    "noodle": "noodles",
    "chowmein": "noodles",
    "chawal": "rice",
    "coastal": "seafood",
    "panipuri": "puri",
    "golgappa": "puri",
    "salads": "salad",
}
# Words that say how someone is asking, not what they want to eat.
STOPWORDS = set(
    "a an and the for of in with without me my i am want get order some something food dish dishes meal please "
    "nice good best veg vegetarian nonveg non jain eggetarian spicy mild less more hot cheap under below free no "
    "restaurant place kuch khana mujhe chahiye do ek lunch dinner breakfast snack from any whatever "
    "regular large combo special".split()
)


def tokenize(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", text.lower())


def _canonical(word: str) -> str:
    word = SYNONYMS.get(word, word)
    if len(word) > 4 and word.endswith("s") and word not in ("desserts", "noodles"):
        word = word[:-1]
    return SYNONYMS.get(word, word)


class Catalog:
    def __init__(self, restaurants: list[RestaurantInfo], dishes: list[DishInfo]):
        self.restaurants = {r.id: r for r in restaurants}
        self.dishes = {d.id: d for d in dishes}
        self.menus: dict[str, list[DishInfo]] = defaultdict(list)
        self.by_city: dict[str, list[RestaurantInfo]] = defaultdict(list)
        for r in restaurants:
            self.by_city[r.city].append(r)
        self._dish_tokens: dict[str, frozenset[str]] = {}
        for d in dishes:
            self.menus[d.restaurant_id].append(d)
            words = tokenize(d.name) + tokenize(self.restaurants[d.restaurant_id].cuisine)
            self._dish_tokens[d.id] = frozenset(_canonical(w) for w in words)
        self.food_words = frozenset().union(*self._dish_tokens.values()) - STOPWORDS
        self.cuisines = sorted({r.cuisine for r in restaurants})
        self._name_words = {w for r in restaurants for w in tokenize(r.name)}

    @classmethod
    def load(cls, db: Session) -> "Catalog":
        restaurants = [
            RestaurantInfo(
                r.id, r.name, r.city, r.cuisine, r.lat, r.lng, r.rating, r.open_hours, r.is_open, r.price_band
            )
            for r in db.scalars(select(models.Restaurant).order_by(models.Restaurant.id))
        ]
        dishes = []
        for d in db.scalars(select(models.Dish).order_by(models.Dish.id)):
            allergens = set(d.allergens)
            # The dataset has no fish tag, so a fish allergy would otherwise go unnoticed.
            if re.search(r"\bfish\b", d.name, re.I):
                allergens.add("fish")
            dishes.append(
                DishInfo(
                    d.id,
                    d.restaurant_id,
                    d.name,
                    d.veg_type,
                    d.jain_friendly,
                    d.spice_level,
                    frozenset(allergens),
                    d.price,
                    d.prep_minutes,
                    d.rating,
                )
            )
        return cls(restaurants, dishes)

    def query_terms(self, query: str) -> list[str]:
        """Meaningful food words in a query, with near-miss spellings corrected."""
        terms = []
        for word in tokenize(query):
            if word in STOPWORDS:
                continue
            word = _canonical(word)
            if word not in self.food_words and len(word) > 3:
                close = difflib.get_close_matches(word, self.food_words, n=1, cutoff=0.82)
                word = close[0] if close else word
            if word not in terms:
                terms.append(word)
        return terms

    def known_food_terms(self, text: str) -> list[str]:
        return [t for t in self.query_terms(text) if t in self.food_words]

    def match_score(self, dish: DishInfo, terms: list[str]) -> int:
        return sum(t in self._dish_tokens[dish.id] for t in terms)

    def find_restaurant(self, city: str, text: str) -> RestaurantInfo | None:
        words = " ".join(tokenize(text))
        for r in self.by_city[city]:
            if re.search(rf"\b{re.escape(' '.join(tokenize(r.name)))}\b", words):
                return r
        return None

    def named_restaurant(self, text: str) -> str | None:
        """Text shaped like one of our restaurant names ("Spice House 7"), whether or not it exists."""
        for match in re.finditer(r"\b([a-z]+) ([a-z]+) (\d{1,3})\b", " ".join(tokenize(text))):
            if match[1] in self._name_words and match[2] in self._name_words:
                return match[0].title()
        return None


_catalog: Catalog | None = None


def init_catalog(db: Session) -> Catalog:
    global _catalog
    _catalog = Catalog.load(db)
    return _catalog


def get_catalog() -> Catalog:
    if _catalog is None:
        raise RuntimeError("Catalogue is not loaded; the application has not started")
    return _catalog
