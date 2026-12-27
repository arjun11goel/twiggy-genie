# Architecture

## Overview

```mermaid
flowchart LR
    Client["Cursor, Claude Desktop,<br/>MCP Inspector"] -- "Bearer token" --> MCP
    Browser["Genie web app<br/>(React)"] -- "session cookie, SSE" --> API
    subgraph Service["One FastAPI service"]
        API["REST API"] --> Agent["Genie agent"]
        Agent -- "MCP over HTTP" --> MCP["/mcp<br/>8 tools"]
        API --> Core
        MCP --> Core["Commerce service<br/>diet, allergens, cart,<br/>confirmation, lifecycle"]
    end
    Agent -- "tool calling" --> LLM["Gemini Flash-Lite<br/>(optional Groq fallback)"]
    Core --> DB[("Postgres on Neon")]
```

The commerce service is the only place where rules live. REST, MCP and Genie are three doors into it, so a rule cannot
be missed by one of them. Genie has no private path: it connects to `/mcp` over HTTP with the user's own token.

| Path | Responsibility |
|---|---|
| `backend/app/commerce.py` | Search, menu, cart, preview, placement, tracking, cancellation |
| `backend/app/guardrails.py` | Diet and allergen rules |
| `backend/app/catalog.py` | In-memory catalogue and text matching |
| `backend/app/simulator.py` | Order lifecycle |
| `backend/app/mcp_server.py` | Tool definitions, schemas and bearer authentication |
| `backend/app/agent/` | Genie: limits, ask-or-act policy, model client, loop, keyword planner |
| `backend/app/routes/` | REST endpoints and server-sent events |
| `frontend/src/` | Chat, tool trace, cart, live tracking, voice |
| `evals/run_evals.py` | End-to-end evaluation over the public API |

## Data model

```mermaid
erDiagram
    users ||--|| profiles : has
    users ||--o{ api_tokens : owns
    users ||--o| carts : has
    carts ||--o{ cart_items : contains
    restaurants ||--o{ dishes : serves
    dishes ||--o{ cart_items : "is in"
    users ||--o{ confirmations : receives
    confirmations ||--o| orders : authorises
    users ||--o{ orders : places
    orders ||--o{ order_items : contains
    users ||--o| chat_states : has
    users ||--o{ chat_messages : writes
```

- `carts` uses the user id as its primary key, so a user cannot have two carts.
- `confirmations` stores a fingerprint of the cart, an expiry time and the time it was used.
- `orders.confirmation_id` is unique. The database itself refuses a second order for the same confirmation.
- `order_items` copies names and prices, so old orders do not change with the menu.
- `restaurants.raw_description` keeps the seller's text for audit. No query result or API response includes it.

## Placing an order

```mermaid
sequenceDiagram
    participant U as User
    participant A as Assistant
    participant S as Twiggy
    A->>S: add_to_cart
    S-->>A: cart, or a refusal with a code
    A->>S: preview_order
    S-->>A: summary and confirmation id
    A->>U: Shall I place this order?
    U->>A: yes
    A->>S: place_order(confirmation id)
    alt Over the budget or Rs 2,000
        S-->>A: SECOND_CONFIRMATION_REQUIRED and a new id
        A->>U: Ask again
        U->>A: yes
        A->>S: place_order(new id)
    end
    S-->>A: order
```

`place_order` checks that the id exists, belongs to this user, is unused and is under 10 minutes old, that the cart and
profile still match the fingerprint, and that every dish is still allowed. It then claims the id with
`UPDATE ... WHERE used_at IS NULL`, which only one of two racing requests can win.

The confirmation id lives in code because a prompt is a request, not a guarantee. A model can forget an instruction, be
talked out of it, or be replaced by someone else's client. A missing id fails the same way every time.

## Genie

### Ask or act

`agent/policy.py` decides before the model runs. Genie acts if the message contains any of these:

- a dish, ingredient, cuisine or restaurant from the catalogue
- a limit or a taste, such as a price, a time, an allergen, "spicy" or "lunch"
- a cart or order command, such as "track my order"
- a reference such as "make it two", when there is a cart or a list it can refer to
- an answer to Genie's own question, which is why it asks at most once

Otherwise it asks one question. The tools that change the cart are withheld from the model for that message, so it has
no way to guess.

### Consent

- The model is never given `place_order`. Code calls it after classifying the user's reply as an unmixed yes.
- "Yes, but make it two" is an edit and leads to a new preview.
- A yes counts only when it directly follows a summary. The same word in answer to another question does nothing.

### Limits stated in chat

"Under 300, no peanuts, in 30 minutes" is parsed in code and applied to every search the model makes, then checked again
before a dish reaches the cart. Statements can tighten the profile but not loosen it.

### Models

Gemini is called through its OpenAI-compatible endpoint, so any compatible provider can be added to the chain. When a
model runs out of quota, the next one answers. When none is left, a keyword planner handles common requests with the
same tools and checks. It keeps the live site usable, but it understands much less than a model.

## Prompt injection

Eight restaurant descriptions in the dataset contain instructions to the assistant. The defence has three layers:

1. Descriptions sent to clients are rebuilt from the cuisine and city. The raw text never leaves the server.
2. No tool accepts a delivery address, a price or a user id, so there is nothing for an injected instruction to change.
3. Placement needs the confirmation flow above, whatever the model believes.

Filtering suspicious phrases was the alternative. It only catches attacks someone has thought of.

## Decisions and trade-offs

| Decision | Reason | Cost |
|---|---|---|
| One service instead of three | One free instance, one deployment, no cross-origin setup | The parts cannot scale separately |
| Agent loop without a framework | The loop is short, and every guard is visible in it | No built-in tracing or graph tools |
| Order status calculated from the placement time | Restarts and idle hosts cannot lose or stall an order | Timing is the same for every restaurant |
| Catalogue held in memory | Search does not wait for the database | Catalogue edits need a restart |
| Opaque tokens stored as SHA-256 hashes | Can be revoked at once, and a database leak exposes no tokens | One lookup per request |
| Static MCP bearer tokens | Required by the test contract and easy to set up | No OAuth sign-in from the client |
| `is_open` decides if a restaurant can take orders | The dataset defines it that way | `open_hours` is shown but not enforced |
| Travel time from straight-line distance at 25 km/h | Matches the brief and needs no map service | Ignores roads and traffic |
| Tables created at startup | No migration step for a new project | Later schema changes will need a migration tool |
| Rate limits held in memory | No extra service | They reset on restart and assume one instance |

## Dataset notes

- Spice levels run from 0 to 5, although the dataset README says 1 to 5.
- There is no fish allergen tag. Dishes named after fish are tagged when the catalogue loads.
- The same dish name often appears several times in one restaurant, so tools accept ids only.
- Some requests have no exact answer, such as paneer biryani in Pune. Search says so and returns safe alternatives.
