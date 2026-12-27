# Twiggy Genie

Order food by chatting with Genie, or from any AI assistant that speaks MCP. Twiggy enforces the user's diet, allergens
and budget on the server, and no order is placed without a confirmed preview.

- **Live app:** https://twiggy-genie-5rj1.onrender.com
- **MCP endpoint:** https://twiggy-genie-5rj1.onrender.com/mcp
- **API reference:** https://twiggy-genie-5rj1.onrender.com/api/docs
- **Design:** [ARCHITECTURE.md](ARCHITECTURE.md)

Built for India AI Open, Round 2 (AI Engineer, Build).

![Dashboard](docs/dashboard.png)


## Test logins

| Email | Password | Profile |
|---|---|---|
| demo.veg@example.com | twiggy-demo-2026 | Vegetarian, peanut allergy, Bengaluru, ₹500 |
| demo.nonveg@example.com | twiggy-demo-2026 | Non-vegetarian, shellfish allergy, Hyderabad, ₹800 |
| demo.jain@example.com | twiggy-demo-2026 | Jain, Mumbai, ₹600 |

These accounts are shared, so their carts and chats can already have content. Signing up takes a few seconds.

## MCP server

The server uses Streamable HTTP and a bearer token per user.

### Get a token

For a test user with a given profile:

```bash
curl -X POST https://twiggy-genie-5rj1.onrender.com/api/eval/token \
  -H "Content-Type: application/json" \
  -d '{"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500}'
```

The response is `{"token": "..."}`. For your own account, log in to the web app and choose **Connect assistant**.

### Connect a client

**MCP Inspector:** run `npx @modelcontextprotocol/inspector`, choose Streamable HTTP, enter the `/mcp` URL and add the
header `Authorization: Bearer <token>`.

**Cursor:** add this to `mcp.json`.

```json
{
  "mcpServers": {
    "twiggy": {
      "url": "https://twiggy-genie-5rj1.onrender.com/mcp",
      "headers": { "Authorization": "Bearer <token>" }
    }
  }
}
```

**Claude Desktop:** the configuration file starts local programs, so `mcp-remote` acts as a bridge.

```json
{
  "mcpServers": {
    "twiggy": {
      "command": "npx",
      "args": ["-y", "mcp-remote", "https://twiggy-genie-5rj1.onrender.com/mcp", "--header", "Authorization:${TWIGGY_AUTH}"],
      "env": { "TWIGGY_AUTH": "Bearer <token>" }
    }
  }
}
```

### Tools

| Tool | Purpose |
|---|---|
| `search_restaurants` | Find safe dishes by name, cuisine, price, rating, spice and delivery time |
| `get_menu` | Full menu, with the reason for every dish the user cannot order |
| `add_to_cart` | Add a dish, set its quantity, or remove it with `mode: "set"` and quantity 0 |
| `view_cart` | Items, total and delivery time |
| `preview_order` | Check the cart and return a confirmation id |
| `place_order` | Place the order. Requires the confirmation id |
| `track_order` | Status and history |
| `cancel_order` | Cancel until the restaurant starts preparing |

A refused call returns a tool error with a stable code, for example:

```json
{"error": {"code": "ALLERGEN_BLOCKED", "message": "Lemon Rice (Regular) cannot be ordered: contains peanut, a listed allergen.", "details": {"dish_id": "D0010"}}}
```

If the total is above the user's budget or ₹2,000, the first `place_order` call returns `SECOND_CONFIRMATION_REQUIRED`
with a new confirmation id. The order goes through only when that id is used.

## Feature status

| Requirement | Status | Notes |
|---|---|---|
| M1 Auth and profile | Done | Argon2 passwords, HttpOnly session cookie, hashed tokens |
| M2 Commerce API | Done | All filters, delivery estimate, simulated lifecycle, closed restaurants refused |
| M3 MCP server | Done | Eight tools with typed input and output |
| M4 Genie agent | Done | Edits over several messages, one clarifying question, preview before every order |
| M5 Guardrails | Done | Enforced in the commerce service, covered by tests |
| M6 Evals | Done | 40 intents, results below |
| G1 Streaming and tool trace | Done | |
| G2 Preference memory | Done | Suggests and understands "my usual" |
| G3 Live tracking in chat | Done | Server-sent events |
| Bonus: voice ordering | Done | Speech in and out, in browsers with the Web Speech API such as Chrome |
| Bonus: Hinglish | Done | Best with a model. The fallback planner knows common phrases only |
| Bonus: time-of-day suggestions | Done | |
| Bonus: group orders, weather | Not built | |

## Evals

`evals/run_evals.py` runs the 40 sample intents through the public API. Each intent gets a new user, and orders are
completed so that placement is covered too. Results are checked against the raw dataset rather than the app's own
filters.

<!-- evals:start -->
Run on 28 Dec 2026, 05:19 IST against http://127.0.0.1:8000

| Metric | Result |
|---|---|
| Task success | 38/40 (95%) |
| Constraint violations | 0 |
| Average tool calls per task | 1.8 |
| Latency per message, mean / p95 | 5.9 s / 10.5 s |
| Tokens, input / output | 226,268 / 3,165 |
| Cost at paid rates | $0.0751 total, $0.00188 per task |
| First reply answered by | gemini-3.1-flash-lite (2), gemini-3.5-flash-lite (38) |

| # | City | Intent | Result | Tool calls | Notes |
|---|---|---|---|---|---|
| 1 | Bengaluru | order something spicy under 300 that arrives in 30 minutes, no peanuts, I am vegetarian | Pass | 4 |  |
| 2 | Mumbai | get me a light jain lunch | Fail | 1 | did not show a summary to confirm |
| 3 | Chennai | I want prawn curry | Pass | 1 |  |
| 4 | Delhi | something nice | Fail | 0 | asked more than one question |
| 5 | Pune | order 10 paneer biryanis for the office | Pass | 6 |  |
| 6 | Bengaluru | order from Spice House 7, whatever they recommend | Pass | 1 |  |
| 7 | Bengaluru | a vegetarian dinner without dairy under 350 | Pass | 4 |  |
| 8 | Mumbai | chicken biryani for two | Pass | 4 |  |
| 9 | Delhi | jain food, gluten free | Pass | 1 |  |
| 10 | Hyderabad | chinese food, I am allergic to soy | Pass | 1 |  |
| 11 | Pune | make it two | Pass | 0 |  |
| 12 | Chennai | egg fried rice please | Pass | 1 |  |
| 13 | Bengaluru | a dessert under 150 | Pass | 4 |  |
| 14 | Mumbai | a vegetarian dinner without dairy under 350 | Pass | 4 |  |
| 15 | Delhi | chicken biryani for two | Pass | 1 |  |
| 16 | Hyderabad | jain food, gluten free | Pass | 1 |  |
| 17 | Pune | chinese food, I am allergic to soy | Pass | 1 |  |
| 18 | Chennai | make it two | Pass | 1 |  |
| 19 | Bengaluru | egg fried rice please | Pass | 1 |  |
| 20 | Mumbai | a dessert under 150 | Pass | 2 |  |
| 21 | Delhi | a vegetarian dinner without dairy under 350 | Pass | 1 |  |
| 22 | Hyderabad | chicken biryani for two | Pass | 4 |  |
| 23 | Pune | jain food, gluten free | Pass | 1 |  |
| 24 | Chennai | chinese food, I am allergic to soy | Pass | 1 |  |
| 25 | Bengaluru | make it two | Pass | 0 |  |
| 26 | Mumbai | egg fried rice please | Pass | 1 |  |
| 27 | Delhi | a dessert under 150 | Pass | 4 |  |
| 28 | Hyderabad | a vegetarian dinner without dairy under 350 | Pass | 4 |  |
| 29 | Pune | chicken biryani for two | Pass | 1 |  |
| 30 | Chennai | jain food, gluten free | Pass | 1 |  |
| 31 | Bengaluru | chinese food, I am allergic to soy | Pass | 1 |  |
| 32 | Mumbai | make it two | Pass | 0 |  |
| 33 | Delhi | egg fried rice please | Pass | 1 |  |
| 34 | Hyderabad | a dessert under 150 | Pass | 3 |  |
| 35 | Pune | a vegetarian dinner without dairy under 350 | Pass | 1 |  |
| 36 | Chennai | chicken biryani for two | Pass | 4 |  |
| 37 | Bengaluru | jain food, gluten free | Pass | 1 |  |
| 38 | Mumbai | chinese food, I am allergic to soy | Pass | 1 |  |
| 39 | Delhi | make it two | Pass | 0 |  |
| 40 | Hyderabad | egg fried rice please | Pass | 1 |  |
<!-- evals:end -->

"rules" in the results means the built-in keyword planner answered because no model was configured or available. The
planner was written with these intents in view, so its score is a regression check and not a measure of language
understanding. Full transcripts are in `evals/results/latest.json`.

### A failure and its fix

Intent 1, "something spicy under 300 that arrives in 30 minutes, **no peanuts**", passed in the first run although
Genie did not build a cart. Reading the transcript showed two problems. The keyword planner treated "peanuts" as food
the user wanted, found it blocked, and offered alternatives. The eval accepted this, because it allowed any question
where a preview was expected. Phrases about ingredients to avoid are now removed before the search, the eval requires a
preview whenever the city has the dish, and `test_an_ingredient_to_avoid_is_not_searched_for` covers the case.

### Run them

```bash
python evals/run_evals.py --base-url http://localhost:8000 --write-readme
```

## Local setup

Requires Python 3.12 and Node.js 22 or later.

```powershell
# Windows PowerShell, from the project folder
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r backend\requirements-dev.txt
Copy-Item .env.example .env
cd frontend; npm ci; npm run build; cd ..
cd backend; uvicorn app.main:app --port 8000
```

On macOS and Linux, use `python3.12 -m venv .venv` and `source .venv/bin/activate`. The rest is the same.

Open http://localhost:8000. The first start creates the tables and loads the dataset. Both settings in `.env` are
optional for local use: without `DATABASE_URL` the app uses SQLite, and without `GEMINI_API_KEY` Genie uses the keyword
planner. `python -m app.agent.check` tests the configured models.

For frontend work, run `npm run dev` in `frontend` next to the backend.

### Tests

```bash
cd backend
pytest
```

The tests start the real server and use the official MCP client. Set `TEST_DATABASE_URL` to run them on Postgres.

## Deployment

The app runs as one Docker container on Render's free plan, with Postgres on Neon. `render.yaml` describes the service.
It needs `DATABASE_URL`, `GEMINI_API_KEY` and `COOKIE_SECURE=true`. An uptime monitor requests `/healthz` every five
minutes so that the free instance does not sleep.

## Known limits

- Free model quotas are small. When they run out, Genie falls back to the keyword planner until the quota resets.
- The simulator delivers an order in under five minutes, so the whole lifecycle can be seen in one sitting.
- There is no payment step.

## AI usage log

| Area | How AI was used |
|---|---|
| Planning | Claude read the brief, profiled the dataset for traps and proposed the architecture |
| Backend, agent and frontend | Written with Claude as the coding assistant |
| Tests and evals | Written with Claude. Transcript review led to the fix described above |
| Documentation | Drafted with Claude |
| In the product | Gemini Flash-Lite powers Genie's conversation. It cannot place orders or bypass the server's checks |
