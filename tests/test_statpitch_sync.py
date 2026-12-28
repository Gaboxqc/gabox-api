"""The daily sync, run from end to end against a fake StatPitch.

Most of the sync is only ever wrong across days: a match is stored as
tomorrow's, then met again as today's. So these tests run the whole pass, and
move the clock between runs.
"""

from datetime import UTC, date, datetime, timedelta

import httpx
import pytest
from sqlmodel import Session

from api.statpitch.competitions import seed as seed_competitions
from api.statpitch.scores_service import MatchScore, ScoresFetch

SATURDAY = date(2026, 12, 26)
SUNDAY = SATURDAY + timedelta(days=1)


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

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.url.path == "/health":
            return httpx.Response(200, json={"status": "ok", "ready": True})
        if request.url.path == "/fixtures/upcoming":
            start, end = request.url.params["from"], request.url.params["to"]
            found = [f for f in self.fixtures if start <= f["date"] <= end]
            return httpx.Response(
                200, json={"fixtures": found, "count": len(found), "total": len(found)}
            )
        # No prices and no picks: a well-formed, empty answer.
        if request.url.path in ("/card/upcoming", "/bets/today", "/odds/matchday"):
            return httpx.Response(200, json={})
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
