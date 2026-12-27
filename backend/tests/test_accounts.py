import httpx

SIGNUP = {
    "name": "Asha",
    "email": "asha@example.com",
    "password": "correct horse",
    "diet": "veg",
    "allergens": ["peanuts", "milk"],
    "city": "Bangalore",
    "address": "12 MG Road",
    "budget": 400,
}


def client(base_url):
    return httpx.Client(base_url=base_url, trust_env=False, timeout=30)


def test_signup_login_logout(base_url):
    with client(base_url) as http:
        created = http.post("/api/auth/signup", json=SIGNUP)
        assert created.status_code == 201
        assert created.json()["profile"]["allergens"] == ["dairy", "peanut"]
        assert created.json()["profile"]["city"] == "Bengaluru"
        cookie = created.headers["set-cookie"].lower()
        assert "httponly" in cookie and "samesite=lax" in cookie
        assert "password" not in created.text
        assert http.get("/api/me").status_code == 200
        token = http.cookies["twiggy_session"]
        assert http.post("/api/auth/logout").status_code == 204
        # The token itself is revoked, not just forgotten by the browser.
        assert http.get("/api/me", headers={"Authorization": f"Bearer {token}"}).status_code == 401
        assert http.post("/api/auth/signup", json=SIGNUP).status_code == 409
        login = {"email": "ASHA@example.com", "password": "correct horse"}
        assert http.post("/api/auth/login", json={**login, "password": "wrong"}).status_code == 401
        assert http.post("/api/auth/login", json=login).status_code == 200


def test_new_mcp_token_replaces_the_old_one(base_url):
    with client(base_url) as http:
        http.post("/api/auth/signup", json={**SIGNUP, "email": "tokens@example.com"})
        first, second = (http.post("/api/tokens").json()["token"] for _ in range(2))
    for token, status in ((first, 401), (second, 200)):
        response = httpx.get(f"{base_url}/api/me", headers={"Authorization": f"Bearer {token}"}, trust_env=False)
        assert response.status_code == status


def test_profile_validation(new_user):
    http = new_user().http
    assert http.put("/api/profile", json={"diet": "carnivore"}).status_code == 422
    assert http.put("/api/profile", json={"city": "Kolkata"}).status_code == 422
    assert http.put("/api/profile", json={"city": "Pune", "lat": 28.6, "lng": 77.2}).status_code == 422


def test_users_cannot_see_each_other(new_user, pick):
    alice, bob = new_user(), new_user()
    dish = pick(cheap=lambda d: d["price"] < 400)
    alice.add(dish["id"])
    confirmation = alice.preview()["confirmation_id"]
    assert bob.cart()["items"] == []
    assert bob.place(confirmation).json()["error"]["code"] == "CONFIRMATION_INVALID"
    order = alice.place(confirmation).json()
    assert bob.http.get(f"/api/orders/{order['order_id']}").status_code == 404
    assert bob.http.post(f"/api/orders/{order['order_id']}/cancel").status_code == 404
    assert bob.orders() == []


def test_requests_without_a_token_are_refused(base_url):
    for path in ("/api/me", "/api/cart", "/api/orders", "/api/restaurants"):
        assert httpx.get(base_url + path, trust_env=False).status_code == 401
