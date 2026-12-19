"""Umi's routes, mounted at /umi.

The public POSTs take no key: the landing page is static and anything it sent
would be public. A honeypot field keeps out the simplest bots. Reading the list
needs the admin session or the master key.
"""

from fastapi import APIRouter, Depends, Response, status
from sqlmodel import col, select

from api.core.auth.deps import require_admin
from api.core.database import SessionDep
from api.core.deps import PageDep
from api.portfolio.deps import count_matching, set_total_count
from api.umi import quotes, waitlist
from api.umi.models import (
    UmiQuoteCreate,
    UmiQuoteRead,
    UmiQuoteRequest,
    UmiWaitlistCreate,
    UmiWaitlistRead,
    UmiWaitlistSignup,
)

public_router = APIRouter()
admin_router = APIRouter(prefix="/admin", dependencies=[Depends(require_admin)])


@public_router.post(
    "/waitlist",
    status_code=status.HTTP_201_CREATED,
    response_class=Response,
    summary="Join Umi's waitlist",
    description=(
        "Always 201 with an empty body, whether the address is new, already on the "
        "list, or a bot's: the answer never tells anyone who has signed up."
    ),
)
async def join_waitlist(payload: UmiWaitlistCreate, db: SessionDep):
    waitlist.join(db, payload)
    return Response(status_code=status.HTTP_201_CREATED)


@public_router.post(
    "/quotes",
    status_code=status.HTTP_201_CREATED,
    response_class=Response,
    summary="Ask for a quote on a custom companion",
    description="Always 201 with an empty body, a bot's request included.",
)
async def request_quote(payload: UmiQuoteCreate, db: SessionDep):
    quotes.request_quote(db, payload)
    return Response(status_code=status.HTTP_201_CREATED)


@admin_router.get("/waitlist", response_model=list[UmiWaitlistRead])
async def list_waitlist(db: SessionDep, page: PageDep, response: Response):
    """Newest first. The total is in X-Total-Count."""
    query = select(UmiWaitlistSignup)
    set_total_count(response, count_matching(db, query))
    query = query.order_by(
        col(UmiWaitlistSignup.created_at).desc(), col(UmiWaitlistSignup.id).desc()
    )
    return db.exec(query.offset(page.offset).limit(page.limit)).all()


@admin_router.get("/quotes", response_model=list[UmiQuoteRead])
async def list_quotes(db: SessionDep, page: PageDep, response: Response):
    """Newest first. The total is in X-Total-Count."""
    query = select(UmiQuoteRequest)
    set_total_count(response, count_matching(db, query))
    query = query.order_by(col(UmiQuoteRequest.created_at).desc(), col(UmiQuoteRequest.id).desc())
    return db.exec(query.offset(page.offset).limit(page.limit)).all()


umi_router = APIRouter()
umi_router.include_router(public_router, tags=["Umi"])
umi_router.include_router(admin_router, tags=["Umi: Admin"])
