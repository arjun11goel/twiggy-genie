import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool

from .catalog import init_catalog
from .config import get_settings
from .db import SessionLocal
from .errors import CommerceError
from .mcp_server import McpEndpoint, mcp
from .routes import accounts, chat, commerce
from .seed import init_database

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpx2").setLevel(logging.WARNING)
log = logging.getLogger("twiggy")


def _prepare() -> None:
    restaurants, dishes = init_database()
    with SessionLocal() as db:
        init_catalog(db)
    log.info("Catalogue loaded: %d restaurants, %d dishes", restaurants, dishes)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    await run_in_threadpool(_prepare)
    async with mcp.session_manager.run():
        yield


app = FastAPI(
    title="Twiggy Commerce API",
    version="1.0.0",
    lifespan=lifespan,
    docs_url="/api/docs",
    openapi_url="/api/openapi.json",
)
app.include_router(accounts.router, tags=["accounts"])
app.include_router(commerce.router, tags=["commerce"])
app.include_router(chat.router, tags=["genie"])


@app.exception_handler(CommerceError)
async def commerce_error(_request: Request, error: CommerceError) -> JSONResponse:
    return JSONResponse(error.as_dict(), status_code=error.status)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "same-origin"
    return response


# Added last so it is outermost: MCP traffic is authenticated and answered before the web app sees it.
app.add_middleware(McpEndpoint)


@app.api_route("/healthz", methods=["GET", "HEAD"], include_in_schema=False)
def health() -> dict[str, str]:
    """Used by the uptime monitor. It does not touch the database, so Neon can still scale to zero."""
    return {"status": "ok"}


_dist = get_settings().frontend_dist
if _dist.is_dir():
    app.mount("/assets", StaticFiles(directory=_dist / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    def web_app(path: str):
        if path.startswith("api/"):
            return JSONResponse({"detail": "Not found"}, status_code=404)
        file = (_dist / path).resolve()
        if path and file.is_file() and file.is_relative_to(_dist.resolve()):
            return FileResponse(file)
        return FileResponse(_dist / "index.html", headers={"Cache-Control": "no-cache"})
