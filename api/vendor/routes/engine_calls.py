"""The search engine's endpoints. Only the engine on Render calls them, with the secret header
(decision 032 in the Vendor repo).

- `POST /api/engine/start` says which sites to read, or that no search is due.
- `POST /api/engine/runs/{id}` takes one site's result: what it read, or why it failed.
"""

import hmac
from collections.abc import Callable
from datetime import datetime
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends, Header
from pydantic import AwareDatetime, BaseModel, Field
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from api.core.config import settings
from api.vendor import search
from api.vendor.models import SourceRun
from api.vendor.routes import ApiError, get_clock, get_engine
from api.vendor.sites import DEALNEWS

# Far above any real read (about 120 deals and 450 items per shop), but small enough that a
# mistaken or hostile call cannot fill the database.
MOST_PER_SITE = 5000

PositiveMoney = Annotated[Decimal, Field(gt=0, max_digits=12, decimal_places=2)]


def secret_is_right(given: str | None) -> bool:
    """True only if the server has a secret and the header carries exactly that one."""
    expected = settings.vendor_search_secret
    if not expected or not given:
        return False
    return hmac.compare_digest(given.encode(), expected.encode())


def engine_only(x_search_secret: Annotated[str | None, Header()] = None) -> None:
    if not secret_is_right(x_search_secret):
        raise ApiError(401, "wrong_secret", "The search secret is missing or wrong.")


router = APIRouter(prefix="/engine", dependencies=[Depends(engine_only)])


class Run(BaseModel):
    id: int
    site: str


class Started(BaseModel):
    """`started` is false when the last search began less than 2 hours ago; then `runs` is
    empty and the engine reads nothing."""

    started: bool
    runs: list[Run]


class DealIn(BaseModel):
    title: str = Field(min_length=1, max_length=1000)
    price_usd: PositiveMoney
    usual_usd: PositiveMoney | None = None
    posted: AwareDatetime
    ends: AwareDatetime | None = None
    url: str = Field(min_length=1, max_length=1000)
    image_url: str | None = Field(default=None, max_length=1000)


class ShopItemIn(BaseModel):
    product_id: str = Field(min_length=1, max_length=50)
    title: str = Field(min_length=1, max_length=500)
    price_nio: PositiveMoney
    url: str = Field(min_length=1, max_length=1000)


class Result(BaseModel):
    """One site's result. `ok` false says the site failed, and `message` why; then nothing is
    saved. A shop sends `shop_items`, DealNews sends `deals`."""

    ok: bool
    message: str = Field(default="", max_length=2000)
    deals: list[DealIn] = Field(default_factory=list, max_length=MOST_PER_SITE)
    shop_items: list[ShopItemIn] = Field(default_factory=list, max_length=MOST_PER_SITE)


class Finished(BaseModel):
    site: str
    ok: bool
    count: int
    message: str


@router.post("/start")
def start_search(
    engine: Annotated[Engine, Depends(get_engine)],
    clock: Annotated[Callable[[], datetime], Depends(get_clock)],
) -> Started:
    with Session(engine) as session:
        runs = search.start(session, clock())
        if runs is None:
            return Started(started=False, runs=[])
        return Started(started=True, runs=[Run(id=run.id, site=run.site) for run in runs])


@router.post("/runs/{run_id}")
def finish_run(
    run_id: int,
    result: Result,
    engine: Annotated[Engine, Depends(get_engine)],
    clock: Annotated[Callable[[], datetime], Depends(get_clock)],
) -> Finished:
    with Session(engine) as session:
        run = session.get(SourceRun, run_id)
        if run is None:
            raise ApiError(404, "run_not_found", "There is no such run.")
        try:
            if not result.ok:
                search.fail(session, run, result.message or "the engine gave no reason", clock())
            elif run.site == DEALNEWS:
                search.finish_deals(
                    session, run, [search.ReadDeal(**d.model_dump()) for d in result.deals], clock()
                )
            else:
                items = [search.ReadShopItem(**i.model_dump()) for i in result.shop_items]
                search.finish_shop(session, run, items, clock())
        except search.RunClosed as closed:
            raise ApiError(409, "run_closed", str(closed)) from closed
        return Finished(site=run.site, ok=run.ok, count=run.count, message=run.message)
