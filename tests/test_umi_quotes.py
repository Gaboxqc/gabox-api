"""Umi's quote requests: the public form and the admin list."""

from sqlmodel import Session, select

from api.umi.models import UmiQuoteRequest

REQUEST = {
    "name": "  Ana  ",
    "email": "Ana@Example.com",
    "description": "A shy librarian who loves rainy days.",
    "languages": "Spanish and Japanese",
    "lang": "es",
}


def _rows(engine) -> list[UmiQuoteRequest]:
    with Session(engine) as db:
        return list(db.exec(select(UmiQuoteRequest)).all())


def test_a_request_is_stored_cleaned_up(client, engine):
    response = client.post("/umi/quotes", json=REQUEST)

    assert response.status_code == 201
    assert response.content == b""
    [row] = _rows(engine)
    assert row.name == "Ana"
    assert row.email == "ana@example.com"
    assert row.description == REQUEST["description"]
    assert row.languages == "Spanish and Japanese"
    assert row.lang == "es"


def test_asking_twice_is_two_requests(client, engine):
    client.post("/umi/quotes", json=REQUEST)
    client.post("/umi/quotes", json=REQUEST)

    assert len(_rows(engine)) == 2


def test_the_honeypot_is_answered_like_a_person_and_not_stored(client, engine):
    response = client.post("/umi/quotes", json={**REQUEST, "website": "http://spam.example"})

    assert response.status_code == 201
    assert response.content == b""
    assert _rows(engine) == []


def test_bad_input_is_rejected(client, engine):
    for change in (
        {"email": "not-an-email"},
        {"name": ""},
        {"name": "   "},
        {"description": ""},
        {"description": "x" * 2001},
        {"languages": ""},
        {"lang": "de"},
    ):
        assert client.post("/umi/quotes", json={**REQUEST, **change}).status_code == 422
    assert _rows(engine) == []


def test_the_list_needs_an_admin(client):
    assert client.get("/umi/admin/quotes").status_code == 401


def test_the_list_is_newest_first_with_a_total(client, auth):
    for name in ("First", "Second", "Third"):
        client.post("/umi/quotes", json={**REQUEST, "name": name})

    response = client.get("/umi/admin/quotes", params={"limit": 2}, headers=auth)

    assert response.status_code == 200
    assert response.headers["X-Total-Count"] == "3"
    assert [row["name"] for row in response.json()] == ["Third", "Second"]
    assert set(response.json()[0]) == {
        "id",
        "name",
        "email",
        "description",
        "languages",
        "lang",
        "created_at",
    }
