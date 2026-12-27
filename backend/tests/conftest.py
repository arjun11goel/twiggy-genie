import json
import os
import socket
import threading
import time
from pathlib import Path

import pytest

# Settings are read at import time, so the test environment is prepared first.
_PORT = 0
with socket.socket() as s:
    s.bind(("127.0.0.1", 0))
    _PORT = s.getsockname()[1]
_DB = Path(__file__).parent / f".test-{os.getpid()}.db"
os.environ.update(
    DATABASE_URL=os.environ.get("TEST_DATABASE_URL") or f"sqlite:///{_DB.as_posix()}",
    PORT=str(_PORT),
    GEMINI_API_KEY="",
    GROQ_API_KEY="",
    MCP_INTERNAL_URL="",
)

from app.config import Settings  # noqa: E402

# A developer's own .env must not reach the tests, or they would spend real model quota.
Settings.model_config["env_file"] = None

import httpx  # noqa: E402
import uvicorn  # noqa: E402

from app.main import app  # noqa: E402


@pytest.fixture(scope="session")
def base_url():
    """The real app on a real port, so MCP is exercised over HTTP."""
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=_PORT, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.time() + 30
    while not server.started and time.time() < deadline:
        time.sleep(0.05)
    yield f"http://127.0.0.1:{_PORT}"
    server.should_exit = True
    thread.join(timeout=10)
    for file in _DB.parent.glob(f"{_DB.name}*"):
        file.unlink(missing_ok=True)


@pytest.fixture(scope="session")
def dataset():
    root = Path(__file__).resolve().parents[2] / "data"
    return {name: json.loads((root / f"{name}.json").read_text(encoding="utf-8")) for name in ("restaurants", "dishes")}


class Api:
    """A user of the API, authenticated with a bearer token."""

    def __init__(self, base_url: str, token: str):
        self.token = token
        self.http = httpx.Client(
            base_url=base_url, headers={"Authorization": f"Bearer {token}"}, timeout=30, trust_env=False
        )

    def add(self, dish_id: str, quantity: int = 1, **extra):
        return self.http.post("/api/cart/items", json={"dish_id": dish_id, "quantity": quantity, **extra})

    def preview(self) -> dict:
        response = self.http.post("/api/orders/preview")
        assert response.status_code == 200, response.text
        return response.json()

    def place(self, confirmation_id: str):
        return self.http.post("/api/orders", json={"confirmation_id": confirmation_id})

    def chat(self, message: str) -> dict:
        response = self.http.post("/api/chat", json={"message": message})
        assert response.status_code == 200, response.text
        events = [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]
        assert events[-1]["type"] == "done", events
        return {
            "text": "".join(e["text"] for e in events if e["type"] == "token"),
            "events": events,
            "tools": [e["name"] for e in events if e["type"] == "tool_start"],
            "stats": events[-1]["stats"],
        }

    def cart(self) -> dict:
        return self.http.get("/api/cart").json()

    def orders(self) -> list:
        return self.http.get("/api/orders").json()


@pytest.fixture
def new_user(base_url):
    def create(diet="nonveg", allergens=(), city="Bengaluru", budget=None) -> Api:
        body = {"diet": diet, "allergens": list(allergens), "city": city, "budget": budget}
        response = httpx.post(f"{base_url}/api/eval/token", json=body, trust_env=False)
        assert response.status_code == 200, response.text
        assert list(response.json()) == ["token"]
        return Api(base_url, response.json()["token"])

    return create


@pytest.fixture(scope="session")
def pick(dataset):
    """Find a dish in the raw dataset, independently of the application's own filters."""
    restaurants = {r["id"]: r for r in dataset["restaurants"]}

    def find(city="Bengaluru", is_open=True, **wanted):
        for dish in dataset["dishes"]:
            r = restaurants[dish["restaurant_id"]]
            if r["city"] == city and r["is_open"] == is_open and all(check(dish) for check in wanted.values()):
                return dish
        raise AssertionError("no such dish in the dataset")

    return find
