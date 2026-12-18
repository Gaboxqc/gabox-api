"""Vendor's API, mounted at /vendor (decision 032 in the Vendor repo).

A sub-application rather than a router, so Vendor keeps its own error shape
(`{"code", "message"}`, which the screens turn into Spanish), its own origin
check and its own docs at /vendor/docs, without changing anything for
/portfolio or /statpitch. Every path keeps the `/api` the screens already call:
the personal site forwards `/vendor/api/...` here unchanged.
"""

import logging
from collections.abc import Awaitable, Callable
from typing import Annotated
from urllib.parse import urlsplit

from fastapi import Depends, FastAPI, Request, Response
from sqlalchemy import Engine, text
from sqlalchemy.exc import SQLAlchemyError

from api.vendor.routes import (
    add_error_handlers,
    admin,
    engine_calls,
    error,
    finds,
    get_engine,
    login,
    prices,
    products,
    public_url,
    purchases,
    sources,
)

log = logging.getLogger(__name__)

app = FastAPI(
    title="Vendor",
    description="Amazon tech deals worth reselling in Nicaragua. The screens call this API.",
)
add_error_handlers(app)
# Open to anyone: logging in, and the search engine's endpoints, which check their own secret.
app.include_router(login.public, prefix="/api")
app.include_router(engine_calls.router, prefix="/api")
# Everything else answers 401 without a live session. New routers go here.
for router in (
    login.private,
    finds.router,
    prices.router,
    products.router,
    purchases.router,
    sources.router,
    admin.router,
):
    app.include_router(router, prefix="/api", dependencies=[Depends(login.current_account)])

CHANGES = {"POST", "PUT", "PATCH", "DELETE"}

# The personal site leaves its own headers off /vendor, so Vendor sends these itself. The Gabox
# API's own middleware only adds what is still missing.
SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "same-origin",
}


def origin_is_ours(origin: str, host: str | None) -> bool:
    """True if the page that sent the request came from this server's own address, or from the
    address sellers use (VENDOR_PUBLIC_URL)."""
    sender = urlsplit(origin)
    if host is not None and sender.netloc == host:
        return True
    url = public_url()
    if url is None:
        return False
    public = urlsplit(url)
    return (sender.scheme, sender.netloc) == (public.scheme, public.netloc)


@app.middleware("http")
async def refuse_other_sites(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    """Refuse a change sent by a page on another site. Browsers always send Origin with a change
    from a page; the search engine sends none, and its secret protects it."""
    origin = request.headers.get("origin")
    if (
        request.method in CHANGES
        and origin is not None
        and not origin_is_ours(origin, request.headers.get("host"))
    ):
        refused = error(403, "wrong_origin", "Changes are only accepted from Vendor's own pages.")
        refused.headers.update(SECURITY_HEADERS)
        return refused
    response = await call_next(request)
    response.headers.update(SECURITY_HEADERS)
    if request.url.path.startswith("/api/") and "cache-control" not in response.headers:
        # Answers depend on who is logged in, so nothing between may keep a copy.
        response.headers["Cache-Control"] = "no-store"
    return response


@app.get("/api/health")
def health(engine: Annotated[Engine, Depends(get_engine)]) -> dict[str, str]:
    """Answer if the API is running, and whether the database answers."""
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
    except SQLAlchemyError:
        log.warning("Vendor health check: the database did not answer.", exc_info=True)
        return {"status": "ok", "database": "down"}
    return {"status": "ok", "database": "ok"}
