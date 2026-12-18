"""`GET /api/sources`: the last result of each site, so the screen can name a site that failed and
say when its prices were last read."""

from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session

from api.vendor.models import SourceRun
from api.vendor.routes import get_engine
from api.vendor.sites import SITES

router = APIRouter()


class Run(BaseModel):
    started: datetime
    ended: datetime | None
    ok: bool
    count: int
    message: str


class Site(BaseModel):
    site: str
    last_run: Run | None
    last_good_read: datetime | None


class Sources(BaseModel):
    sites: list[Site]


def utc(when: datetime | None) -> datetime | None:
    return when.astimezone(UTC) if when else None


@router.get("/sources")
def get_sources(engine: Annotated[Engine, Depends(get_engine)]) -> Sources:
    with Session(engine) as session:
        result = []
        for site in SITES:
            last = session.scalars(
                select(SourceRun).where(SourceRun.site == site).order_by(SourceRun.id.desc())
            ).first()
            good = session.scalar(
                select(func.max(SourceRun.started)).where(SourceRun.site == site, SourceRun.ok)
            )
            run = None
            if last is not None:
                run = Run(
                    started=last.started.astimezone(UTC),
                    ended=utc(last.ended),
                    ok=last.ok,
                    count=last.count,
                    message=last.message,
                )
            result.append(Site(site=site, last_run=run, last_good_read=utc(good)))
        return Sources(sites=result)
