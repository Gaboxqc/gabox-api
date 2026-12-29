"""The public track record: how StatPitch's predictions and picks did, in totals.

StatPitch scores each prediction it saved before kickoff and publishes the
totals on `/performance`, beside those of its betting picks. The sync copies
them here and the public route reads the copy. Nothing in this module touches a
single pick or a settled bet; those stay behind the Pro routes.
"""

from sqlalchemy import delete
from sqlmodel import Session, select

from api.statpitch.models import (
    EXPERIMENTAL,
    CompetitionPerformanceRead,
    ModelPerformanceRead,
    PerformanceRead,
    PerformanceTotalsRead,
    PicksRead,
    PickTotalsRead,
    SPPerformance,
    SPPerformanceTotals,
    SPPickTotals,
    StatPitchPerformance,
    StatPitchPickPerformance,
)


def store(session: Session, payload: SPPerformance) -> int:
    """Replace the whole copy in one transaction. Returns the matches scored.

    Replaced rather than updated, so a competition or model that StatPitch no
    longer reports cannot linger beside a total that excludes it.
    """

    def _row(scope: str, key: str, totals: SPPerformanceTotals) -> StatPitchPerformance:
        return StatPitchPerformance(
            scope=scope,
            key=key,
            minimum_matches=payload.minimum_matches,
            **totals.model_dump(include=set(SPPerformanceTotals.model_fields)),
        )

    rows = [_row("total", "all", payload.total)]
    rows += [_row("competition", t.competition_id, t) for t in payload.by_competition]
    rows += [_row("model_version", t.model_version, t) for t in payload.by_model_version]

    picks = [
        StatPitchPickPerformance(
            evidence=evidence,
            minimum_picks=payload.picks.minimum_picks,
            **totals.model_dump(include=set(SPPickTotals.model_fields)),
        )
        for evidence, totals in (
            ("proven", payload.picks.proven),
            (EXPERIMENTAL, payload.picks.experimental),
        )
    ]

    session.execute(delete(StatPitchPerformance))
    session.execute(delete(StatPitchPickPerformance))
    session.add_all(rows)
    session.add_all(picks)
    session.commit()
    return payload.total.matches


def build_performance(session: Session) -> PerformanceRead:
    """The stored copy, or an empty answer if there has never been one."""
    rows = sorted(session.exec(select(StatPitchPerformance)).all(), key=lambda row: row.key)
    total = next((row for row in rows if row.scope == "total"), None)
    if total is None:
        return PerformanceRead()

    return PerformanceRead(
        updated_at=total.updated_at,
        minimum_matches=total.minimum_matches,
        total=PerformanceTotalsRead(**_totals(total)),
        by_competition=[
            CompetitionPerformanceRead(competition_id=row.key, **_totals(row))
            for row in rows
            if row.scope == "competition"
        ],
        by_model_version=[
            ModelPerformanceRead(model_version=row.key, **_totals(row))
            for row in rows
            if row.scope == "model_version"
        ],
        picks=_picks(session),
    )


def _picks(session: Session) -> PicksRead | None:
    """Null until the first sync after the picks were added to the copy."""
    rows = {row.evidence: row for row in session.exec(select(StatPitchPickPerformance)).all()}
    proven, experimental = rows.get("proven"), rows.get(EXPERIMENTAL)
    if proven is None or experimental is None:
        return None
    fields = set(PickTotalsRead.model_fields)
    return PicksRead(
        minimum_picks=proven.minimum_picks,
        proven=PickTotalsRead(**proven.model_dump(include=fields)),
        experimental=PickTotalsRead(**experimental.model_dump(include=fields)),
    )


def _totals(row: StatPitchPerformance) -> dict:
    return row.model_dump(include=set(PerformanceTotalsRead.model_fields))
