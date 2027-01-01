"""Check that every project's live demo answers, and keep a short history.

An external cron (cron-job.org) calls the check endpoint every hour; this API
runs on a serverless host, so it cannot schedule anything itself. An hourly
check does not keep a free Render service awake (it sleeps after ~15 idle
minutes), so a slow first answer is expected there and is not counted as down
unless it passes the timeout.
"""

import asyncio
import logging
import time
from datetime import timedelta

import httpx
from sqlmodel import Session, col, delete, select

from api.core.auth.models import utcnow
from api.portfolio.models import DemoCheck, Project

logger = logging.getLogger(__name__)

# A sleeping Render service took 27.8 s to wake on 2026-12-18. Anything slower
# than this is down as far as a visitor is concerned.
TIMEOUT_SECONDS = 30.0

# A week of hourly checks; older rows are deleted on every run.
KEEP_FOR = timedelta(days=7)

# The dashboard draws the last day (up to 24 hourly checks).
HISTORY_WINDOW = timedelta(hours=24)


def projects_with_demos(db: Session) -> list[Project]:
    query = select(Project).where(col(Project.deploy_url).is_not(None), Project.deploy_url != "")
    return list(db.exec(query.order_by(Project.position, Project.id)).all())


async def _ping(client: httpx.AsyncClient, project_id: int, url: str) -> DemoCheck:
    started = time.perf_counter()
    try:
        response = await client.get(url)
    except httpx.HTTPError as exc:
        # Recorded, not swallowed: a demo that does not answer is exactly what
        # this check exists to report.
        logger.warning("Demo check failed for project %s (%s): %r", project_id, url, exc)
        return DemoCheck(
            project_id=project_id,
            ok=False,
            error=type(exc).__name__,
        )
    elapsed_ms = round((time.perf_counter() - started) * 1000)
    ok = response.status_code < 400
    if not ok:
        logger.warning(
            "Demo check got %s for project %s (%s)", response.status_code, project_id, url
        )
    return DemoCheck(
        project_id=project_id,
        ok=ok,
        status_code=response.status_code,
        response_ms=elapsed_ms,
    )


async def run_checks(db: Session) -> list[DemoCheck]:
    """Ping every demo at once, store the results and prune old ones."""
    targets = [(p.id, p.deploy_url) for p in projects_with_demos(db)]

    async with httpx.AsyncClient(
        timeout=TIMEOUT_SECONDS,
        follow_redirects=True,
        headers={"User-Agent": "gabox-api demo check"},
    ) as client:
        checks = await asyncio.gather(*(_ping(client, pid, url) for pid, url in targets))

    db.add_all(checks)
    db.exec(delete(DemoCheck).where(col(DemoCheck.checked_at) < utcnow() - KEEP_FOR))
    db.commit()
    for check in checks:
        db.refresh(check)
    return list(checks)


def recent_history(db: Session, project_ids: list[int]) -> dict[int, list[DemoCheck]]:
    """The last day of checks per project, oldest first."""
    if not project_ids:
        return {}
    since = utcnow() - HISTORY_WINDOW
    rows = db.exec(
        select(DemoCheck)
        .where(col(DemoCheck.project_id).in_(project_ids), DemoCheck.checked_at >= since)
        .order_by(DemoCheck.checked_at, DemoCheck.id)
    ).all()
    history: dict[int, list[DemoCheck]] = {pid: [] for pid in project_ids}
    for row in rows:
        history[row.project_id].append(row)
    return history
