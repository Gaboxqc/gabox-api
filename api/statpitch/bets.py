"""Today's pick, read back from cache.

Served from `statpitch_bet_day` and `statpitch_selection` rather than proxied
upstream. StatPitch is a free instance that sleeps after fifteen minutes idle,
so a proxied read would pay a cold start of tens of seconds on the endpoint
most likely to be hit first — and would drop the caveats entirely whenever it
was unreachable, which is the worst possible moment to lose them.

The caveat is the reason this module is careful rather than a two-line query. A
recommendation carries a claim, and the statement qualifying that claim is not
decoration: the rule behind these picks has five seasons of measured closing-line
value but runs on a 25-book panel that has none, so its calibration is inherited
rather than re-measured. A reader shown the pick without that has been told
something untrue by us, not by StatPitch. So a pick is never served bare — if
the stored caveat is missing, one is built from the rule status carried on the
row itself.
"""

from datetime import date
from typing import Any

from sqlmodel import Session, col, func, select

from api.statpitch.accounts.models import Tier
from api.statpitch.leagues import STAKEABLE_LEAGUES
from api.statpitch.models import (
    EXPERIMENTAL,
    BetPickRead,
    BetsTodayRead,
    StatPitchBetDay,
    StatPitchFixture,
    StatPitchSelection,
)
from api.statpitch.tiers import visible_competitions

# The status a rule reaches once its calibration has been measured on the panel
# it actually runs on. Anything short of it needs saying out loud.
FITTED = "fitted"


def caveat_for(status: str | None) -> str | None:
    """The statement that has to accompany a pick from an unfitted rule.

    Only a fallback. The upstream string is better written and more specific,
    and is preferred whenever it was stored; this exists so that a sync which
    fetched the card but not `/bets/today` cannot result in a recommendation
    rendered with nothing qualifying it.
    """
    if status == FITTED:
        return None
    if status is None:
        return (
            "This pick's selection rule publishes no calibration status, so how "
            "well measured it is cannot be established. Treat it as unvalidated."
        )
    return (
        f"selection_rule.status={status}. This pick came from a rule that is not yet "
        "fitted, so its calibration is inherited rather than measured on the price "
        "panel it now runs on. Treat it as a live test of a rule, not a validated edge."
    )


def stakeable_competitions(session: Session) -> frozenset[str]:
    """Which competitions can currently produce a bet.

    Read from the most recently synced day rather than from a constant, and the
    difference matters. The scope is a **measurement**, re-run upstream against
    accumulating closing-line data, and it moves: the Primeira Liga sits outside
    it on sample size (n=974, t=+1.07) rather than on a negative estimate, and is
    expected to be reconsidered. A hardcoded set would keep answering last
    season's question, and the first symptom would be our UI telling users a
    league cannot be bet while the service quietly bets it.

    `STAKEABLE_LEAGUES` is the fallback for a database that has never synced —
    a fresh deploy answering `/competitions` before its first sync. It is not
    the authority, and nothing else should read it.

    Ordered by date descending rather than by `synced_at`: a re-sync of an older
    day must not outrank the newest measurement we hold.
    """
    stored = session.exec(
        select(StatPitchBetDay.selection_rule_competitions)
        .where(col(StatPitchBetDay.selection_rule_competitions).is_not(None))
        .order_by(col(StatPitchBetDay.match_date).desc())
    ).first()

    # Empty as well as null: a scope of nothing is not a scope, and returning it
    # would mark every competition unbettable on one malformed sync.
    return frozenset(stored) if stored else STAKEABLE_LEAGUES


def _picks_on(session: Session, day: date, tier: Tier) -> tuple[
    list[tuple[StatPitchSelection, StatPitchFixture]],
    list[tuple[StatPitchSelection, StatPitchFixture]],
]:
    """The day's picks with their fixtures: those with a stake, then Experimental.

    Two lists rather than one, because only the first is a recommendation.

    Scoped in SQL rather than filtered afterwards, so a free caller's counts
    describe what they actually received.
    """
    on_the_day = (
        select(StatPitchSelection, StatPitchFixture)
        .join(
            StatPitchFixture,
            col(StatPitchSelection.fixture_id) == col(StatPitchFixture.fixture_id),
        )
        .where(
            StatPitchFixture.match_date == day,
            col(StatPitchFixture.competition_id).in_(visible_competitions(tier)),
        )
    )
    staked = session.exec(
        on_the_day.where(StatPitchSelection.stake_fraction > 0).order_by(
            col(StatPitchSelection.stake_fraction).desc()
        )
    ).all()
    experimental = session.exec(
        on_the_day.where(
            StatPitchSelection.evidence == EXPERIMENTAL,
            col(StatPitchSelection.shown).is_(True),
        ).order_by(col(StatPitchSelection.rule_edge).desc())
    ).all()
    return list(staked), list(experimental)


def _prices_checked(session: Session, day: date, tier: Tier) -> int:
    """How many of the day's outcomes a bookmaker had priced.

    StatPitch's own `assessed` can't say it: that also counts the matches nobody
    has priced yet, which its card carries at the model's price.
    """
    return session.exec(
        select(func.count(col(StatPitchSelection.id)))
        .join(
            StatPitchFixture,
            col(StatPitchSelection.fixture_id) == col(StatPitchFixture.fixture_id),
        )
        .where(
            StatPitchFixture.match_date == day,
            col(StatPitchFixture.competition_id).in_(visible_competitions(tier)),
            col(StatPitchSelection.odds).is_not(None),
            func.coalesce(col(StatPitchSelection.pricing), "market") != "model",
        )
    ).one()


def _pick(selection: StatPitchSelection, fixture: StatPitchFixture) -> BetPickRead:
    """One of the day's picks, carrying enough fixture to render on its own."""
    values: dict[str, Any] = {
        field: getattr(selection, field)
        for field in BetPickRead.model_fields
        if hasattr(selection, field)
    }
    values.update(
        {
            "fixture_id": fixture.fixture_id,
            "competition_id": fixture.competition_id,
            "competition_name": fixture.competition_name,
            "competition_short_name": fixture.competition_short_name,
            "competition_icon_url": fixture.competition_icon_url,
            "home_team": fixture.home_team,
            "away_team": fixture.away_team,
            "home_crest_url": fixture.home_crest_url,
            "away_crest_url": fixture.away_crest_url,
            "match_date": fixture.match_date,
            "commence_time": fixture.commence_time,
        }
    )
    return BetPickRead(**values)


def build_bets_today(session: Session, day: date, tier: Tier) -> BetsTodayRead:
    """The day's picks and everything that qualifies them.

    An empty day is a normal answer, not a 404. Most days produce no qualifying
    bet at all — the rule fires only where a book misprices against the
    benchmark — so `reason` explains the absence rather than the response
    pretending the resource is missing.
    """
    stored = session.exec(select(StatPitchBetDay).where(StatPitchBetDay.match_date == day)).first()

    staked, unstaked = _picks_on(session, day, tier)
    bets = [_pick(selection, fixture) for selection, fixture in staked]
    experimental = [_pick(selection, fixture) for selection, fixture in unstaked]

    # Prefer the status the rows themselves carry: they are what these picks
    # were actually recommended under, which is not necessarily what the day
    # summary says if a promotion landed between the two fetches.
    picks = staked + unstaked
    row_status = next((s.selection_rule_status for s, _ in picks), None)
    rule_status = row_status or (stored.selection_rule_status if stored else None)
    config_status = next((s.config_status for s, _ in picks), None) or (
        stored.config_status if stored else None
    )

    caveat = stored.caveat if stored else None
    if picks and not caveat:
        caveat = caveat_for(rule_status)

    prices_checked = _prices_checked(session, day, tier)

    if stored is None:
        return BetsTodayRead(
            match_date=day,
            bets=bets,
            experimental=experimental,
            count=len(bets),
            assessed=0,
            prices_checked=prices_checked,
            qualified_by_rule=sum(1 for selection, _ in staked if selection.rule_qualified),
            total_exposure=round(sum(selection.stake_fraction for selection, _ in staked), 6),
            caveat=caveat,
            confidence_caveat=None,
            disclaimer=None,
            reason=("No daily pick has been synced for this date yet. Run POST /statpitch/sync."),
            binding_constraint=None,
            empty_because=None,
            by_basis=None,
            selection_rule=None,
            selection_rule_competitions=None,
            config_status=config_status,
            selection_rule_status=rule_status,
            model_version=None,
            config_version=None,
            generated_at=None,
            synced_at=None,
        )

    return BetsTodayRead(
        match_date=day,
        bets=bets,
        experimental=experimental,
        # Counted from what is actually being returned rather than copied from
        # the upstream tally, which was taken across every competition and
        # before this tier's scope was applied.
        count=len(bets),
        assessed=stored.assessed,
        prices_checked=prices_checked,
        qualified_by_rule=stored.qualified_by_rule,
        total_exposure=stored.total_exposure,
        caveat=caveat,
        confidence_caveat=stored.confidence_caveat,
        disclaimer=stored.disclaimer,
        reason=stored.reason,
        binding_constraint=stored.binding_constraint,
        empty_because=stored.empty_because,
        by_basis=stored.by_basis,
        selection_rule=stored.selection_rule,
        selection_rule_competitions=stored.selection_rule_competitions,
        config_status=config_status,
        selection_rule_status=rule_status,
        model_version=stored.model_version,
        config_version=stored.config_version,
        generated_at=stored.generated_at,
        synced_at=stored.synced_at,
    )
