"""The daily sync, run from end to end against a fake StatPitch.

Most of the sync is only ever wrong across days: a match is stored as
tomorrow's, then met again as today's. So these tests run the whole pass, and
move the clock between runs.
"""

from datetime import UTC, date, datetime, timedelta

import httpx
import pytest
from sqlmodel import Session, select

from api.statpitch.competitions import seed as seed_competitions
from api.statpitch.models import StatPitchFixture, StatPitchSelection, StatPitchSettledBet
from api.statpitch.scores_service import MatchScore, ScoresFetch

SATURDAY = date(2026, 12, 26)
SUNDAY = SATURDAY + timedelta(days=1)

NO_PICKS = {
    "picks": 0,
    "settled": 0,
    "average_gain": None,
    "gain_margin": None,
    "profit_units": None,
    "average_return": None,
    "minimum_reached": False,
}

#: What StatPitch's `/performance` sent on 29 December 2026.
NOTHING_SCORED = {
    "filters": {"competition_id": None, "model_version": None},
    "minimum_matches": 450,
    "total": {
        "matches": 0,
        "log_loss": None,
        "brier": None,
        "matches_with_odds": 0,
        "market_log_loss": None,
        "gap": None,
        "gap_margin": None,
        "minimum_reached": False,
    },
    "by_competition": [],
    "by_model_version": [],
    "picks": {
        "minimum_picks": 1000,
        "proven": NO_PICKS,
        "experimental": NO_PICKS,
        "by_competition": [],
    },
    "model_version": "elo-poisson-2.0.0.dev0",
    "schema_version": 1,
}


def _fixture(home: str, away: str, day: date, home_win: float) -> dict:
    """A match as `/fixtures/upcoming` sends it."""
    return {
        "fixture_id": f"ENG.PL|2026-2027|{home}|{away}",
        "competition_id": "ENG.PL",
        "date": day.isoformat(),
        "date_confirmed": True,
        "home_team": home,
        "away_team": away,
        "prediction": {
            "probabilities": {"home": home_win, "draw": 0.2, "away": round(0.8 - home_win, 2)},
            "expected_goals": {"home": 1.5, "away": 1.1},
            "over_under": {"over_1.5": 0.75, "over_2.5": 0.5, "over_3.5": 0.3},
            "btts": 0.55,
        },
        "prediction_model_version": "statpitch-test-0001",
    }


class FakeStatPitch:
    """Answers every address the sync asks for, from a list of matches."""

    def __init__(self) -> None:
        self.fixtures: list[dict] = []
        self.performance = httpx.Response(200, json=NOTHING_SCORED)
        self.card: dict = {}

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.url.path == "/health":
            return httpx.Response(200, json={"status": "ok", "ready": True})
        if request.url.path == "/fixtures/upcoming":
            start, end = request.url.params["from"], request.url.params["to"]
            found = [f for f in self.fixtures if start <= f["date"] <= end]
            return httpx.Response(
                200, json={"fixtures": found, "count": len(found), "total": len(found)}
            )
        if request.url.path == "/card/upcoming":
            return httpx.Response(200, json=self.card)
        # No prices and no picks: a well-formed, empty answer.
        if request.url.path in ("/bets/today", "/odds/matchday"):
            return httpx.Response(200, json={})
        if request.url.path == "/performance":
            return self.performance
        return httpx.Response(404)


@pytest.fixture(name="statpitch")
def statpitch_fixture(engine, monkeypatch) -> FakeStatPitch:
    fake = FakeStatPitch()

    async def _no_results(competitions):
        return ScoresFetch()

    monkeypatch.setattr(
        "api.statpitch.sync.build_client",
        lambda: httpx.AsyncClient(
            base_url="https://statpitch.test", transport=httpx.MockTransport(fake)
        ),
    )
    monkeypatch.setattr("api.statpitch.sync.fetch_scores", _no_results)
    with Session(engine) as db:
        seed_competitions(db)
    return fake


@pytest.fixture(name="sync_on")
def sync_on_fixture(client, auth, monkeypatch):
    """Run the sync as the scheduled job does, on a given day."""

    def _sync_on(day: date) -> dict:
        monkeypatch.setattr("api.statpitch.clock.today_local", lambda: day)
        response = client.post("/statpitch/sync", headers=auth)
        assert response.status_code == 200, response.text
        return response.json()

    return _sync_on


def test_the_pick_can_be_a_match_stored_the_day_before(statpitch, sync_on):
    """This crashed with the real matches of 27 December 2026, and skipped
    results, settling and pruning with it."""
    statpitch.fixtures = [
        _fixture("Hull City", "Liverpool", SATURDAY, 0.15),
        _fixture("Crystal Palace", "Arsenal", SUNDAY, 0.14),
        _fixture("Coventry City", "Chelsea", SUNDAY, 0.30),
    ]

    assert sync_on(SATURDAY)["match_of_the_day"] == "Hull City vs Liverpool"
    assert sync_on(SUNDAY)["match_of_the_day"] == "Crystal Palace vs Arsenal"


def test_the_first_sync_of_a_day_still_settles_results(statpitch, sync_on, monkeypatch):
    statpitch.fixtures = [
        _fixture("Hull City", "Liverpool", SATURDAY, 0.15),
        _fixture("Crystal Palace", "Arsenal", SUNDAY, 0.14),
    ]
    sync_on(SATURDAY)

    async def _results(competitions):
        return ScoresFetch(
            scores=[
                MatchScore(
                    competition_id="ENG.PL",
                    home_team="Hull City",
                    away_team="Liverpool",
                    commence_time=datetime(2026, 12, 26, 15, tzinfo=UTC),
                    completed=True,
                    home_score=1,
                    away_score=1,
                )
            ]
        )

    monkeypatch.setattr("api.statpitch.sync.fetch_scores", _results)

    assert sync_on(SUNDAY)["settled"] == 1


# ── The pick labels ──────────────────────────────────────────────────────────


def _priced(fixture: dict, selection: str, **overrides) -> dict:
    """A row of `/card/upcoming`, as StatPitch has sent it since 29 December."""
    return {
        "fixture_id": fixture["fixture_id"],
        "competition_id": fixture["competition_id"],
        "selection": selection,
        "market_family": "1x2",
        "odds": 2.5,
        "reference_odds": 2.4,
        "p_used": 0.41,
        "rule_edge": 0.02,
        "rule_qualified": True,
        "grade": "B",
        "stake_fraction": 0.0,
        "evidence": None,
        "shown": False,
        "pricing": "market",
        **overrides,
    }


def test_the_labels_travel_from_statpitch_to_the_settled_bets(
    statpitch, sync_on, client, auth, monkeypatch
):
    hull = _fixture("Hull City", "Liverpool", SATURDAY, 0.15)
    palace = _fixture("Crystal Palace", "Arsenal", SATURDAY, 0.14)
    statpitch.fixtures = [hull, palace]
    proven = _priced(hull, "1x2_home", evidence="proven", shown=True, stake_fraction=0.002)
    # A stake that StatPitch must never send. It may not get past the sync.
    experimental = _priced(
        palace, "1x2_draw", evidence="experimental", shown=True, stake_fraction=0.01
    )
    hidden = _priced(palace, "1x2_away", evidence="experimental", grade="F")
    statpitch.card = {
        "bets": [proven, experimental],
        "assessments": [proven, experimental, hidden, _priced(hull, "1x2_draw")],
    }

    assert sync_on(SATURDAY)["rule_bets"] == 1

    today = client.get("/statpitch/bets/today", headers=auth).json()
    assert [(p["home_team"], p["evidence"]) for p in today["bets"]] == [("Hull City", "proven")]
    (pick,) = today["experimental"]
    assert (pick["home_team"], pick["evidence"], pick["stake_fraction"]) == (
        "Crystal Palace",
        "experimental",
        0,
    )
    assert client.get("/statpitch/stats", headers=auth).json()["rule_bets_today"] == 1

    async def _results(competitions):
        return ScoresFetch(
            scores=[
                MatchScore(
                    competition_id="ENG.PL",
                    home_team=match["home_team"],
                    away_team=match["away_team"],
                    commence_time=datetime(2026, 12, 26, 15, tzinfo=UTC),
                    completed=True,
                    home_score=1,
                    away_score=1,
                )
                for match in (hull, palace)
            ]
        )

    monkeypatch.setattr("api.statpitch.sync.fetch_scores", _results)
    sync_on(SUNDAY)

    def _settled(basis: str) -> list[tuple]:
        rows = client.get(f"/statpitch/ledger?basis={basis}", headers=auth).json()
        return [(row["home_team"], row["selection"], row["pnl_units"]) for row in rows]

    assert _settled("rule") == [("Hull City", "home_win", -1.0)]
    assert _settled("experimental") == [("Crystal Palace", "draw", 1.5)]


def test_a_pick_that_stops_qualifying_loses_its_label(statpitch, sync_on, client, auth):
    match = _fixture("Hull City", "Liverpool", SATURDAY, 0.15)
    statpitch.fixtures = [match]
    pick = _priced(match, "1x2_home", evidence="experimental", shown=True)
    statpitch.card = {"bets": [pick], "assessments": [pick]}
    sync_on(SATURDAY)
    assert client.get("/statpitch/bets/today", headers=auth).json()["experimental"]

    statpitch.card = {"bets": [], "assessments": [_priced(match, "1x2_home")]}
    sync_on(SATURDAY)

    assert client.get("/statpitch/bets/today", headers=auth).json()["experimental"] == []


# ── The performance totals ───────────────────────────────────────────────────

#: Two matches scored by hand, as in StatPitch's own tests.
TWO_SCORED = {
    "matches": 2,
    "log_loss": 0.804719,
    "brier": 0.4425,
    "matches_with_odds": 2,
    "market_log_loss": 0.827979,
    "gap": -0.02326,
    "gap_margin": 0.220543,
    "minimum_reached": False,
}
ONE_SCORED = {
    "matches": 1,
    "log_loss": 0.693147,
    "brier": 0.375,
    "matches_with_odds": 0,
    "market_log_loss": None,
    "gap": None,
    "gap_margin": None,
    "minimum_reached": False,
}
PROVEN_PICKS = {
    "picks": 4,
    "settled": 3,
    "average_gain": 0.0061,
    "gain_margin": 0.0123,
    "profit_units": -0.42,
    "average_return": -0.14,
    "minimum_reached": False,
}
EXPERIMENTAL_PICKS = {**NO_PICKS, "picks": 1}
#: The two labels as the public page should receive them.
PICKS = {"minimum_picks": 1000, "proven": PROVEN_PICKS, "experimental": EXPERIMENTAL_PICKS}
PERFORMANCE = {
    **NOTHING_SCORED,
    "total": TWO_SCORED,
    "by_competition": [
        {"competition_id": "ENG.PL", **ONE_SCORED},
        {"competition_id": "ITA.SERIEA", **ONE_SCORED},
    ],
    "by_model_version": [{"model_version": "statpitch-20261228-d7d320d0", **TWO_SCORED}],
    "picks": {
        **PICKS,
        "by_competition": [{"competition_id": "ENG.PL", "evidence": "proven", **PROVEN_PICKS}],
    },
}


@pytest.fixture(name="public")
def public_fixture(client):
    """The track record as a visitor without an account sees it."""

    def _public() -> dict:
        response = client.get("/statpitch/performance")
        assert response.status_code == 200, response.text
        return response.json()

    return _public


def test_nothing_copied_yet_is_not_zero_matches(public):
    assert public() == {
        "updated_at": None,
        "minimum_matches": None,
        "total": None,
        "by_competition": [],
        "by_model_version": [],
        "picks": None,
    }


def test_nothing_scored_yet_has_empty_averages(statpitch, sync_on, public):
    assert sync_on(SATURDAY)["performance_matches"] == 0

    body = public()
    assert body["total"] == NOTHING_SCORED["total"]
    assert body["updated_at"] is not None


def test_the_totals_are_copied_exactly(statpitch, sync_on, public):
    statpitch.performance = httpx.Response(200, json=PERFORMANCE)

    report = sync_on(SATURDAY)

    assert report["performance_matches"] == 2
    assert report["warnings"] == []
    body = public()
    assert body.pop("updated_at") is not None
    assert body == {
        **{
            name: PERFORMANCE[name]
            for name in ("minimum_matches", "total", "by_competition", "by_model_version")
        },
        # Side by side, with nothing that adds the two together.
        "picks": PICKS,
    }


def test_a_second_sync_replaces_the_first(statpitch, sync_on, public):
    """A competition whose only score was withdrawn has to disappear."""
    statpitch.performance = httpx.Response(200, json=PERFORMANCE)
    sync_on(SATURDAY)
    statpitch.performance = httpx.Response(
        200,
        json={
            **PERFORMANCE,
            "total": ONE_SCORED,
            "by_competition": PERFORMANCE["by_competition"][:1],
            "picks": NOTHING_SCORED["picks"],
        },
    )

    sync_on(SATURDAY)

    body = public()
    assert body["total"] == ONE_SCORED
    assert [c["competition_id"] for c in body["by_competition"]] == ["ENG.PL"]
    assert body["picks"]["proven"] == NO_PICKS


@pytest.mark.parametrize(
    "broken",
    [
        httpx.Response(404, json={"detail": "Not Found"}),
        httpx.Response(503, json={"detail": "the saved scores can't be read"}),
        httpx.Response(200, text="<html>starting up</html>"),
        httpx.Response(200, json={}),
        httpx.Response(200, json=[]),
        httpx.Response(200, json={**PERFORMANCE, "total": {"matches": 2}}),
        httpx.Response(200, text='{"minimum_matches": 450, "total": {"log_loss": NaN}}'),
        httpx.Response(200, json={**PERFORMANCE, "picks": None}),
        # The same competition twice, which the table refuses.
        httpx.Response(
            200, json={**PERFORMANCE, "by_competition": PERFORMANCE["by_competition"][:1] * 2}
        ),
    ],
    ids=[
        "missing",
        "unreadable",
        "html",
        "empty",
        "list",
        "partial",
        "nan",
        "no picks",
        "duplicate",
    ],
)
def test_a_failed_copy_keeps_the_old_totals_and_the_rest_of_the_sync(
    statpitch, sync_on, public, broken, monkeypatch
):
    async def _no_wait(seconds):
        return None

    monkeypatch.setattr("api.statpitch.client.asyncio.sleep", _no_wait)
    statpitch.performance = httpx.Response(200, json=PERFORMANCE)
    sync_on(SATURDAY)
    before = public()

    statpitch.performance = broken
    statpitch.fixtures = [_fixture("Crystal Palace", "Arsenal", SUNDAY, 0.14)]
    report = sync_on(SUNDAY)

    assert public() == before
    assert report["performance_matches"] is None
    assert any("Kept the previous performance totals" in w for w in report["warnings"])
    assert report["stored"] == 1


def test_a_later_crash_does_not_cost_the_totals(statpitch, sync_on, public, monkeypatch):
    async def _crash(competitions):
        raise RuntimeError("a step after the copy failed")

    statpitch.performance = httpx.Response(200, json=PERFORMANCE)
    statpitch.fixtures = [_fixture("Hull City", "Liverpool", SATURDAY, 0.15)]
    monkeypatch.setattr("api.statpitch.sync.fetch_scores", _crash)

    with pytest.raises(RuntimeError):
        sync_on(SATURDAY)

    assert public()["total"]["matches"] == 2


def test_a_visitor_never_receives_a_pick(
    statpitch, sync_on, public, client, engine, make_fixture, seed_fixtures
):
    """With a pick and a settled bet stored, neither may reach the public page."""
    (fixture,) = seed_fixtures(
        make_fixture(home_team="Secret Home", away_team="Secret Away", best_overall_bet="home_win")
    )
    with Session(engine) as db:
        db.add(
            StatPitchSelection(
                fixture_id=fixture.fixture_id,
                selection="1x2_home",
                market_family="1x2",
                odds=2.1,
                stake_fraction=0.02,
            )
        )
        db.add(
            StatPitchSettledBet(
                fixture_id=fixture.fixture_id,
                competition_id=fixture.competition_id,
                home_team_id=fixture.home_team_id,
                away_team_id=fixture.away_team_id,
                match_date=fixture.match_date,
                basis="rule",
                selection="home_win",
                probability=0.55,
                odds_taken=2.1,
                won=True,
                pnl_units=1.1,
                home_score=2,
                away_score=0,
                model_version="goals-test-0001",
            )
        )
        db.commit()
    statpitch.performance = httpx.Response(200, json=PERFORMANCE)
    sync_on(SATURDAY)

    body = public()

    assert set(body) == {
        "updated_at",
        "minimum_matches",
        "total",
        "by_competition",
        "by_model_version",
        "picks",
    }
    assert set(body["picks"]) == set(PICKS)
    assert set(body["picks"]["proven"]) == set(PROVEN_PICKS)
    assert set(body["total"]) == set(TWO_SCORED)
    assert all(set(c) == {"competition_id", *TWO_SCORED} for c in body["by_competition"])
    assert all(set(m) == {"model_version", *TWO_SCORED} for m in body["by_model_version"])
    assert "Secret" not in client.get("/statpitch/performance").text
    # The records it could have leaked from are there, and still closed.
    assert client.get("/statpitch/ledger").status_code == 402
    assert client.get("/statpitch/stats").status_code == 402


# ── Cups ─────────────────────────────────────────────────────────────────────


def test_a_cup_match_is_stored_with_the_kickoff_from_its_own_list(statpitch, sync_on, engine):
    """No price means no row on `/odds/matchday`, which is where leagues get it."""
    match = _fixture("Aston Villa FC", "Borussia Dortmund", SATURDAY, 0.5)
    match["fixture_id"] = "UEFA.UCL|2026-2027|league_phase|Aston Villa|Borussia Dortmund"
    match["competition_id"] = "UEFA.UCL"
    match["kickoff_utc"] = "2026-12-26T20:00:00+00:00"
    statpitch.fixtures = [match, _fixture("Hull City", "Liverpool", SATURDAY, 0.15)]
    report = sync_on(SATURDAY)

    assert report["stored"] == 2
    with Session(engine) as db:
        rows = {row.competition_id: row for row in db.exec(select(StatPitchFixture))}
    assert rows["UEFA.UCL"].commence_time.replace(tzinfo=UTC) == datetime(
        2026, 12, 26, 20, tzinfo=UTC
    )
    assert rows["UEFA.UCL"].match_date == SATURDAY
    assert rows["ENG.PL"].commence_time is None


# ── The written explanation ──────────────────────────────────────────────────


TEXT = "Hull City are the favourites with a 50% chance to win. Playing at home favours Hull City."


def test_the_text_travels_with_the_chances_it_repeats(statpitch, sync_on, client, auth):
    match = _fixture("Hull City", "Liverpool", SATURDAY, 0.5)
    statpitch.fixtures = [match | {"explanation_text": TEXT, "explanation_source": "llm"}]
    sync_on(SATURDAY)

    (row,) = client.get("/statpitch/fixtures/today", headers=auth).json()
    assert (row["explanation_text"], row["explanation_source"]) == (TEXT, "llm")
    assert row["home_win_prob"] == 0.5


def test_a_text_that_statpitch_withdraws_is_gone(statpitch, sync_on, client, auth):
    """The chances changed and there is no new text: the old one is false now."""
    match = _fixture("Hull City", "Liverpool", SATURDAY, 0.5)
    statpitch.fixtures = [match | {"explanation_text": TEXT, "explanation_source": "llm"}]
    sync_on(SATURDAY)
    statpitch.fixtures = [_fixture("Hull City", "Liverpool", SATURDAY, 0.4)]
    sync_on(SATURDAY)

    (row,) = client.get("/statpitch/fixtures/today", headers=auth).json()
    assert row["home_win_prob"] == 0.4
    assert row["explanation_text"] is None and row["explanation_source"] is None
