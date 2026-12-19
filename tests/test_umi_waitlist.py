"""Umi's waitlist: the public signup and the admin list."""

from sqlmodel import Session, select

from api.umi.models import UmiWaitlistSignup


def _rows(engine) -> list[UmiWaitlistSignup]:
    with Session(engine) as db:
        return list(db.exec(select(UmiWaitlistSignup)).all())


def test_join_stores_the_address_lowercased(client, engine):
    response = client.post("/umi/waitlist", json={"email": "Fan@Example.COM", "lang": "es"})

    assert response.status_code == 201
    assert response.content == b""
    [row] = _rows(engine)
    assert row.email == "fan@example.com"
    assert row.lang == "es"


def test_joining_twice_is_one_row_with_the_newest_language(client, engine):
    client.post("/umi/waitlist", json={"email": "fan@example.com", "lang": "en"})
    second = client.post("/umi/waitlist", json={"email": "FAN@example.com", "lang": "es"})

    assert second.status_code == 201
    [row] = _rows(engine)
    assert row.lang == "es"
    assert row.updated_at >= row.created_at


def test_language_defaults_to_english(client, engine):
    client.post("/umi/waitlist", json={"email": "fan@example.com"})

    assert _rows(engine)[0].lang == "en"


def test_the_honeypot_is_answered_like_a_person_and_not_stored(client, engine):
    response = client.post(
        "/umi/waitlist", json={"email": "bot@example.com", "website": "http://spam.example"}
    )

    assert response.status_code == 201
    assert response.content == b""
    assert _rows(engine) == []


def test_bad_input_is_rejected(client, engine):
    for payload in (
        {"email": "not-an-email"},
        {"email": "fan@example.com", "lang": "de"},
        {},
    ):
        assert client.post("/umi/waitlist", json=payload).status_code == 422
    assert _rows(engine) == []


def test_the_public_signup_needs_no_key(client):
    # The landing page is static: anything it sent would be public anyway.
    assert client.post("/umi/waitlist", json={"email": "fan@example.com"}).status_code == 201


def test_the_list_needs_an_admin(client):
    assert client.get("/umi/admin/waitlist").status_code == 401


def test_the_list_is_newest_first_with_a_total(client, auth):
    for name in ("first", "second", "third"):
        client.post("/umi/waitlist", json={"email": f"{name}@example.com"})

    response = client.get("/umi/admin/waitlist", params={"limit": 2}, headers=auth)

    assert response.status_code == 200
    assert response.headers["X-Total-Count"] == "3"
    assert [row["email"] for row in response.json()] == [
        "third@example.com",
        "second@example.com",
    ]


def test_the_list_works_with_the_dashboard_session(client, login):
    login()
    client.post("/umi/waitlist", json={"email": "fan@example.com", "lang": "es"})

    response = client.get("/umi/admin/waitlist")

    assert response.status_code == 200
    [row] = response.json()
    assert row["email"] == "fan@example.com"
    assert row["lang"] == "es"
    assert set(row) == {"id", "email", "lang", "created_at", "updated_at"}
