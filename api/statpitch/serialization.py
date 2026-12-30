"""Fixture shapes, by tier and by unlock.

Three shapes, and the split is not purely by tier — the free tier has two of
them, because its predictions are rationed:

    teaser  ->  identity, teams, crests, kickoff, result. No prediction.
    free    ->  the teaser plus the model's 1X2 probabilities and, in words, why
    full    ->  all of that, plus every market, price, edge and explanation

A free account sees teasers until it spends one of its three daily unlocks; see
`quota`. Anonymous visitors only ever see teasers, since there is no honest way
to count three a day against somebody with no account.

There is no Elite-only shape. The pricing page gives Elite nothing Pro does not
already have except API access, so inventing one would be a rule the product
does not sell — `test_pro_and_elite_receive_identical_shapes` keeps that honest.

Gated fields are **absent**, never null. A `null` on `odds_over_2_5` is
indistinguishable from "no market was offered", and a frontend would render it
as missing data rather than as something worth paying for. Leaving the key out
entirely is unambiguous; `locked` says why.
"""

from collections.abc import Container, Sequence
from datetime import date, datetime
from typing import Any, Literal

from sqlmodel import SQLModel

from api.statpitch.accounts.models import Tier
from api.statpitch.models import SelectionRead, StatPitchFixture
from api.statpitch.tiers import Feature, allows


class FixtureTeaserRead(SQLModel):
    """A fixture with its prediction withheld.

    What an anonymous visitor sees, and what a free account sees once its three
    daily unlocks are spent. Everything here is the part of the product that was
    never for sale — who is playing, when, the crests, and the result once it is
    in. The probabilities are the thing being rationed.
    """

    id: int
    fixture_id: str
    competition_id: str
    season: str | None
    stage: str | None
    format: str | None

    match_date: date
    source_date: date
    kickoff: str | None
    commence_time: datetime | None
    date_confirmed: bool

    # Read through the registry, so a name or an icon exists in one place only.
    competition_name: str
    competition_short_name: str
    competition_icon_url: str | None

    home_team: str
    away_team: str
    neutral_venue: bool
    home_crest_url: str | None
    away_crest_url: str | None

    prediction_source: str | None
    model_version: str
    synced_at: datetime

    home_score: int | None
    away_score: int | None
    actual_result: str | None

    # Tells the frontend it is looking at a reduced object, so an upsell — or an
    # "unlock this prediction" control — can be rendered where the numbers would
    # be, rather than an empty state.
    locked: bool = True


class FixtureFreeRead(FixtureTeaserRead):
    """An unlocked fixture on the free tier: the teaser plus the model's call.

    Deliberately no bookmaker prices. "Market breakdown (Book vs ML)" is a paid
    line, and a price is half of that comparison — showing odds here would give
    away the more interesting half for nothing.
    """

    locked: bool = False

    home_win_prob: float
    draw_prob: float
    away_win_prob: float

    # Repeats the three chances above, so it belongs to whoever sees those and
    # never to the teaser. Null when StatPitch has none.
    explanation_text: str | None
    explanation_source: str | None


class FixtureFullRead(FixtureFreeRead):
    """Pro and Elite. Everything the model and the market have to say."""

    odds_coverage: bool
    fully_rated: bool

    # "AI confidence scoring" on the pricing page. Bands rather than a score: a
    # number implies a precision these inputs cannot justify. `fully_rated` and
    # the elo sources below are the raw material it is built from, kept so the
    # band can be argued with rather than merely trusted.
    confidence: Literal["low", "medium", "high"]
    confidence_reasons: list[str]

    home_xg: float
    away_xg: float
    home_elo: float | None
    away_elo: float | None
    home_elo_source: str | None
    away_elo_source: str | None

    over_1_5: float
    over_2_5: float
    over_3_5: float
    btts_yes: float
    btts_no: float
    correct_scores: list[dict[str, Any]] | None
    explanation: dict[str, Any] | None

    odds_home: float | None
    odds_draw: float | None
    odds_away: float | None
    odds_over_1_5: float | None
    odds_under_1_5: float | None
    odds_over_2_5: float | None
    odds_under_2_5: float | None
    odds_over_3_5: float | None
    odds_under_3_5: float | None
    odds_btts_yes: float | None
    odds_btts_no: float | None

    ev_home: float | None
    ev_draw: float | None
    ev_away: float | None
    ev_over_1_5: float | None
    ev_under_1_5: float | None
    ev_over_2_5: float | None
    ev_under_2_5: float | None
    ev_over_3_5: float | None
    ev_under_3_5: float | None
    ev_btts_yes: float | None
    ev_btts_no: float | None

    kelly_home: float | None
    kelly_draw: float | None
    kelly_away: float | None
    kelly_over_1_5: float | None
    kelly_under_1_5: float | None
    kelly_over_2_5: float | None
    kelly_under_2_5: float | None
    kelly_over_3_5: float | None
    kelly_under_3_5: float | None
    kelly_btts_yes: float | None
    kelly_btts_no: float | None

    best_bet: str | None
    best_bet_odds: float | None
    best_bet_prob: float | None
    best_overall_bet: str | None
    best_overall_odds: float | None
    best_overall_prob: float | None
    best_overall_ev: float | None
    best_overall_kelly: float | None

    # StatPitch's own priced selections, one row per outcome, with the four
    # prices kept apart. This is the "Market breakdown (Book vs ML)" line on the
    # pricing page in its fullest form: `odds` is what a book is offering,
    # `reference_odds` what the benchmark says, and `p_model` against `q_fair`
    # is the model set beside the market.
    #
    # Empty rather than absent when a fixture is unpriced, which is normal days
    # ahead of kickoff — the price feed publishes per matchday block.
    selections: list[SelectionRead] = []


# The paid shape needs every one of these; a tier missing any of them gets the
# free shape. Written as a set rather than a single flag so that moving one
# line between tiers on the pricing page is one edit in `tiers.POLICIES`.
_FULL_DEPTH = (Feature.MARKET_BREAKDOWN, Feature.EDGE_INDICATORS, Feature.CONFIDENCE)


def sees_full_depth(tier: Tier) -> bool:
    return all(allows(tier, feature) for feature in _FULL_DEPTH)


def _shape_for(tier: Tier, unlocked: bool) -> type[FixtureTeaserRead]:
    """Which model this caller gets for this fixture.

    A paid tier is never rationed, so `unlocked` only decides anything on free.
    """
    if sees_full_depth(tier):
        return FixtureFullRead
    return FixtureFreeRead if unlocked else FixtureTeaserRead


def serialize_fixture(
    fixture: StatPitchFixture, tier: Tier, *, unlocked: bool = False
) -> FixtureTeaserRead:
    """One fixture, shaped for the caller.

    The return type is the teaser because it is the common ancestor; the richer
    shapes are subclasses, so FastAPI serialises whichever it is actually
    handed.
    """
    return _shape_for(tier, unlocked).model_validate(fixture, from_attributes=True)


def serialize_fixtures(
    fixtures: Sequence[StatPitchFixture],
    tier: Tier,
    *,
    unlocked_ids: Container[str] | None = None,
) -> list[FixtureTeaserRead]:
    """The list form.

    `unlocked_ids` is the set of fixtures this account has already revealed,
    fetched once by the caller. Listing never *spends* an unlock — browsing what
    is on today is not the thing being sold, and charging for it would make the
    fixture list useless.
    """
    if sees_full_depth(tier):
        return [
            FixtureFullRead.model_validate(fixture, from_attributes=True) for fixture in fixtures
        ]

    already = unlocked_ids or ()
    return [
        _shape_for(tier, fixture.fixture_id in already).model_validate(
            fixture, from_attributes=True
        )
        for fixture in fixtures
    ]
