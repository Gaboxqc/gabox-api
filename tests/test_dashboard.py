"""Demo checks and notes behind the dashboard's Overview page."""

from datetime import timedelta
from functools import partial

import httpx
import pytest
from sqlmodel import Session, select

import api.portfolio.demos as demos
from api.core.auth.models import utcnow
from api.portfolio.models import DemoCheck


@pytest.fixture(name="fake_web")
def fake_web_fixture(monkeypatch):
    """Answer the checker's requests from a table instead of the internet."""
    answers: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        answer = answers[str(request.url)]
        if isinstance(answer, Exception):
            raise answer
        return httpx.Response(answer)

    real_client = httpx.AsyncClient
    monkeypatch.setattr(
        demos.httpx,
        "AsyncClient",
        partial(real_client, transport=httpx.MockTransport(handler)),
    )
    return answers


@pytest.fixture(name="demo_projects")
def demo_projects_fixture(create, seed):
    def make(deploy_url, position):
        return create(
            "/portfolio/projects",
            year=2026,
            position=position,
            deploy_url=deploy_url,
            project_type_id=seed["project_type"],
            difficulty_level_id=seed["difficulty_level"],
        )["id"]

    return {
        "up": make("https://up.example/", 1),
        "broken": make("https://broken.example/", 2),
        "asleep": make("https://asleep.example/", 3),
        "no_link": make(None, 4),
    }


def test_demo_routes_need_admin(client):
    assert client.get("/portfolio/demos").status_code == 401
    assert client.post("/portfolio/demos/check").status_code == 401
    assert client.get("/portfolio/notes").status_code == 401


def test_check_records_every_demo(client, auth, demo_projects, fake_web):
    fake_web["https://up.example/"] = 200
    fake_web["https://broken.example/"] = 503
    fake_web["https://asleep.example/"] = httpx.ReadTimeout("slow")

    response = client.post("/portfolio/demos/check", headers=auth)
    assert response.status_code == 200, response.text
    results = response.json()
    assert len(results) == 3  # the project without a live link is skipped

    status = {row["project_id"]: row for row in client.get("/portfolio/demos", headers=auth).json()}
    assert set(status) == {demo_projects["up"], demo_projects["broken"], demo_projects["asleep"]}

    up = status[demo_projects["up"]]["history"][-1]
    assert up["ok"] is True and up["status_code"] == 200 and up["response_ms"] >= 0

    broken = status[demo_projects["broken"]]["history"][-1]
    assert broken["ok"] is False and broken["status_code"] == 503

    asleep = status[demo_projects["asleep"]]["history"][-1]
    assert asleep["ok"] is False
    assert asleep["status_code"] is None and asleep["error"] == "ReadTimeout"


def test_old_checks_are_pruned_and_hidden(client, auth, engine, demo_projects, fake_web):
    for url in ("https://up.example/", "https://broken.example/", "https://asleep.example/"):
        fake_web[url] = 200
    with Session(engine) as db:
        db.add(
            DemoCheck(
                project_id=demo_projects["up"], ok=True, checked_at=utcnow() - timedelta(days=8)
            )
        )
        db.add(
            DemoCheck(
                project_id=demo_projects["up"], ok=True, checked_at=utcnow() - timedelta(days=2)
            )
        )
        db.commit()

    client.post("/portfolio/demos/check", headers=auth)

    with Session(engine) as db:
        kept = db.exec(select(DemoCheck).where(DemoCheck.project_id == demo_projects["up"])).all()
    assert len(kept) == 2  # the 8-day-old row is gone, the 2-day-old one stays

    status = {row["project_id"]: row for row in client.get("/portfolio/demos", headers=auth).json()}
    assert len(status[demo_projects["up"]]["history"]) == 1  # only the last day is returned


def test_notes_round_trip(client, auth):
    first = client.post(
        "/portfolio/notes", json={"text": "Retake StatPitch screenshot"}, headers=auth
    )
    assert first.status_code == 201
    second = client.post("/portfolio/notes", json={"text": "Translate area names"}, headers=auth)
    note_id = first.json()["id"]
    assert first.json()["done"] is False

    done = client.patch(f"/portfolio/notes/{note_id}", json={"done": True}, headers=auth)
    assert done.status_code == 200 and done.json()["done"] is True

    listed = client.get("/portfolio/notes", headers=auth).json()
    assert [n["id"] for n in listed] == [second.json()["id"], note_id]  # open notes first

    assert client.delete(f"/portfolio/notes/{note_id}", headers=auth).status_code == 204
    assert (
        client.patch(f"/portfolio/notes/{note_id}", json={"done": False}, headers=auth).status_code
        == 404
    )


def test_note_text_is_validated(client, auth):
    assert client.post("/portfolio/notes", json={"text": ""}, headers=auth).status_code == 422
    assert (
        client.post("/portfolio/notes", json={"text": "x" * 501}, headers=auth).status_code == 422
    )


def test_notes_work_from_the_dashboard_session(client, login):
    csrf = login()
    response = client.post("/portfolio/notes", json={"text": "From the browser"}, headers=csrf)
    assert response.status_code == 201
