"""Send one tool-calling request to every configured model: python -m app.agent.check"""

import asyncio

import httpx

from .llm import Completion, _stream, model_chain

_TOOL = {
    "type": "function",
    "function": {
        "name": "search_restaurants",
        "description": "Search for food",
        "parameters": {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]},
    },
}


async def main() -> None:
    chain = model_chain()
    if not chain:
        print("No API key found. Set GEMINI_API_KEY in .env")
    async with httpx.AsyncClient(timeout=40) as http:
        for model in chain:
            try:
                async for piece in _stream(
                    http, model, [{"role": "user", "content": "Find me a masala dosa"}], [_TOOL]
                ):
                    if isinstance(piece, Completion):
                        called = [c["function"]["name"] for c in piece.tool_calls]
                        print(f"OK    {model.name}: called {called or 'no tool'}, {piece.input_tokens} input tokens")
            except (httpx.HTTPError, ValueError) as error:
                print(f"FAIL  {model.name}: {error}")


if __name__ == "__main__":
    asyncio.run(main())
