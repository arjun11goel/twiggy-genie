"""Create the tables and load the dataset. Safe to run repeatedly: python -m app.seed"""

import json

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import models
from .config import get_settings
from .db import Base, SessionLocal, engine
from .geo import CITY_CENTRES
from .security import hash_password


def _read(name: str) -> list[dict]:
    return json.loads((get_settings().data_dir / name).read_text(encoding="utf-8"))


def seed(db: Session) -> tuple[int, int]:
    if not db.scalar(select(func.count()).select_from(models.Restaurant)):
        db.add_all(models.Restaurant(raw_description=r.pop("description"), **r) for r in _read("restaurants.json"))
        db.flush()
        db.add_all(models.Dish(**d) for d in _read("dishes.json"))
        db.commit()
    return (
        db.scalar(select(func.count()).select_from(models.Restaurant)),
        db.scalar(select(func.count()).select_from(models.Dish)),
    )


# Public logins listed in the README, one per kind of diet.
DEMO_PASSWORD = "twiggy-demo-2026"
DEMO_USERS = [
    ("Asha", "demo.veg@example.com", "Bengaluru", "42 Church Street, Bengaluru", "veg", ["peanut"], 500),
    ("Imran", "demo.nonveg@example.com", "Hyderabad", "8 Banjara Hills Road, Hyderabad", "nonveg", ["shellfish"], 800),
    ("Mahavir", "demo.jain@example.com", "Mumbai", "15 Marine Drive, Mumbai", "jain", [], 600),
]


def seed_demo_users(db: Session) -> None:
    for name, email, city, address, diet, allergens, budget in DEMO_USERS:
        if db.scalar(select(models.User.id).where(models.User.email == email)):
            continue
        lat, lng = CITY_CENTRES[city]
        db.add(
            models.User(
                name=name,
                email=email,
                password_hash=hash_password(DEMO_PASSWORD),
                profile=models.Profile(
                    city=city, address=address, diet=diet, allergens=allergens, budget=budget, lat=lat, lng=lng
                ),
            )
        )
    db.commit()


def init_database() -> tuple[int, int]:
    Base.metadata.create_all(engine)
    with SessionLocal() as db:
        counts = seed(db)
        seed_demo_users(db)
        return counts


if __name__ == "__main__":
    restaurants, dishes = init_database()
    print(f"Database ready: {restaurants} restaurants, {dishes} dishes")
