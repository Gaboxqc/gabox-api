"""The search engine's endpoints: which sites are due, and saving what each site read.

`run_search` plays the engine on Render: it starts a search, reads each due site with the given
readers, and sends each result, exactly as the engine does over HTTP. The reads are the real
pages Vendor's engine parsed, saved as JSON in `data/`.
"""

import json
import secrets
from collections.abc import Callable, Iterator, Sequence
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, func, select, update
from sqlalchemy.orm import Session

from api.core.config import settings
from api.vendor.app import app
from api.vendor.models import Deal, Match, Product, ShopItem, SourceRun
from api.vendor.routes import get_clock, get_engine
from api.vendor.search import NEVER_FINISHED

DATA = Path(__file__).parent / "data"
Read = dict[str, Any]


def _load(name: str) -> list[Read]:
    return json.loads((DATA / name).read_text(encoding="utf-8"))


SIMAN_ITEMS = _load("siman_items.json")
WALMART_ITEMS = _load("walmart_items.json")
# 11 real deals, of which 3 give a product key, plus two made to match a saved shop product.
FEED_DEALS = _load("dealnews_deals.json")
S26 = {
    "title": "Samsung Galaxy S26 Ultra 256GB Unlocked Smartphone for $899 + free shipping",
    "price_usd": "899.00",
    "usual_usd": "1299.99",
    "posted": "2026-12-16T15:00:00+00:00",
    "ends": None,
    "url": "https://www.dealnews.com/products/Samsung/Galaxy-S26-Ultra/1.html",
    "image_url": None,
}
DUALSENSE = {
    "title": "Sony PlayStation 5 DualSense Wireless Controller for $54 + free shipping",
    "price_usd": "54.00",
    "usual_usd": "74.99",
    "posted": "2026-12-16T16:00:00+00:00",
    "ends": None,
    "url": "https://www.dealnews.com/products/Sony/Play-Station-5-Dual-Sense/2.html",
    "image_url": None,
}
DEALS = [*FEED_DEALS, S26, DUALSENSE]

MORNING = datetime(2026, 12, 17, 12, tzinfo=UTC)
SIMAN_S26 = "Celular Samsung S26 Ultra"
WALMART_DUALSENSE = "Control PlayStation 5 Dualsense"
SECRET = secrets.token_urlsafe(16)  # made fresh for each test run

Reader = Callable[[], Sequence[Read]]


class SourceError(Exception):
    """A site that answered wrongly, as the engine reports it."""


def readers(
    siman: Reader = lambda: SIMAN_ITEMS,
    walmart: Reader = lambda: WALMART_ITEMS,
    deals: Reader = lambda: DEALS,
) -> dict[str, Reader]:
    return {"Siman": siman, "Walmart": walmart, "DealNews": deals}


def fails(site: str) -> Reader:
    def read() -> Sequence[Read]:
        raise SourceError("/api/catalog_system answered 503")

    return read


def at(when: datetime) -> Callable[[], datetime]:
    return lambda: when


@dataclass(frozen=True)
class SiteResult:
    site: str
    ok: bool
    count: int
    message: str


@dataclass(frozen=True)
class SearchResult:
    ran: bool
    sites: list[SiteResult] = field(default_factory=list)


def run_search(
    database: Engine, read: dict[str, Reader], clock: Callable[[], datetime]
) -> SearchResult:
    """One search, as the engine on Render runs it."""
    saved_overrides = dict(app.dependency_overrides)
    saved_secret = settings.vendor_search_secret
    app.dependency_overrides[get_engine] = lambda: database
    app.dependency_overrides[get_clock] = lambda: clock
    settings.vendor_search_secret = SECRET
    try:
        engine = TestClient(app, base_url="https://testserver", headers={"X-Search-Secret": SECRET})
        started = engine.post("/api/engine/start")
        assert started.status_code == 200, started.text
        if not started.json()["started"]:
            return SearchResult(ran=False)
        sites = []
        for run in started.json()["runs"]:
            try:
                found = list(read[run["site"]]())
            except Exception as error:  # the engine reports any failure of one site
                message = str(error) if isinstance(error, SourceError) else repr(error)
                body: dict[str, Any] = {"ok": False, "message": message}
            else:
                kind = "deals" if run["site"] == "DealNews" else "shop_items"
                body = {"ok": True, kind: found}
            answer = engine.post(f"/api/engine/runs/{run['id']}", json=body)
            assert answer.status_code == 200, answer.text
            sites.append(SiteResult(**answer.json()))
        return SearchResult(ran=True, sites=sites)
    finally:
        settings.vendor_search_secret = saved_secret
        app.dependency_overrides.clear()
        app.dependency_overrides.update(saved_overrides)


def shop_items(engine: Engine, shop: str) -> dict[str, tuple[Any, bool, datetime]]:
    with Session(engine) as session:
        return {
            i.title: (i.price_nio, i.in_stock, i.last_seen)
            for i in session.scalars(select(ShopItem).where(ShopItem.shop == shop))
        }


def runs(engine: Engine) -> list[tuple[str, bool, int, str]]:
    with Session(engine) as session:
        return [
            (r.site, r.ok, r.count, r.message)
            for r in session.scalars(select(SourceRun).order_by(SourceRun.id))
        ]


def matched_titles(engine: Engine) -> set[tuple[str, str]]:
    with Session(engine) as session:
        rows = session.execute(
            select(Product.name, ShopItem.title)
            .join(Match, Match.product_id == Product.id)
            .join(ShopItem, ShopItem.id == Match.shop_item_id)
            .where(Match.rejected.is_(False))
        )
        return {(name, title) for name, title in rows}


# Saving and matching


def test_a_search_saves_every_site_and_matches_by_key(database: Engine) -> None:
    result = run_search(database, readers(), at(MORNING))

    assert result.ran
    assert [(s.site, s.ok, s.count) for s in result.sites] == [
        ("Siman", True, 4),
        ("Walmart", True, 3),
        ("DealNews", True, 13),
    ]
    assert runs(database)[2] == ("DealNews", True, 13, "8 without a product key")
    assert len(shop_items(database, "Siman")) == 4
    assert all(in_stock for _, in_stock, _ in shop_items(database, "Walmart").values())
    with Session(database) as session:
        assert session.scalar(select(func.count()).select_from(Deal)) == 5
        s26 = session.scalars(select(Product).where(Product.brand == "samsung")).all()
        phone = next(p for p in s26 if "S26" in p.name)
        assert phone.name == "Samsung Galaxy S26 Ultra 256GB Unlocked Smartphone"
        assert phone.is_phone
        assert phone.weight_lb is None
    matches = matched_titles(database)
    assert len(matches) == 2
    assert {product for product, _ in matches} == {
        "Samsung Galaxy S26 Ultra 256GB Unlocked Smartphone",
        "Sony PlayStation 5 DualSense Wireless Controller",
    }
    shop_titles = sorted(title for _, title in matches)
    assert shop_titles[0].startswith(SIMAN_S26)
    assert shop_titles[1].startswith(WALMART_DUALSENSE)


def cheaper(items: list[Read], by: int) -> list[Read]:
    changed = deepcopy(items)
    for item in changed:
        item["price_nio"] = str(float(item["price_nio"]) - by)
    return changed


def test_a_failing_site_keeps_its_old_prices(database: Engine) -> None:
    run_search(database, readers(), at(MORNING))
    siman_before = shop_items(database, "Siman")
    walmart_cheaper = cheaper(WALMART_ITEMS, 100)

    result = run_search(
        database,
        readers(siman=fails("Siman"), walmart=lambda: walmart_cheaper),
        at(MORNING + timedelta(days=1)),
    )

    assert [(s.site, s.ok) for s in result.sites] == [
        ("Siman", False),
        ("Walmart", True),
        ("DealNews", True),
    ]
    assert runs(database)[3] == ("Siman", False, 0, "/api/catalog_system answered 503")
    # Siman: the same prices, still in stock, with the date they were really read.
    assert shop_items(database, "Siman") == siman_before
    assert all(seen == MORNING for _, _, seen in siman_before.values())
    # Walmart still updated.
    walmart_prices = {f"{price:.2f}" for price, _, _ in shop_items(database, "Walmart").values()}
    assert walmart_prices == {f"{float(i['price_nio']):.2f}" for i in walmart_cheaper}
    # Matches with Siman's saved items still count.
    assert len(matched_titles(database)) == 2


def test_any_error_in_a_site_is_a_failure_of_that_site_only(database: Engine) -> None:
    def broken() -> Sequence[Read]:
        raise KeyError("productName")

    result = run_search(database, readers(walmart=broken), at(MORNING))

    assert [(s.site, s.ok, s.message) for s in result.sites] == [
        ("Siman", True, ""),
        ("Walmart", False, "KeyError('productName')"),
        ("DealNews", True, "8 without a product key"),
    ]
    assert shop_items(database, "Walmart") == {}


def test_zero_products_counts_as_a_failure(database: Engine) -> None:
    run_search(database, readers(), at(MORNING))
    walmart_before = shop_items(database, "Walmart")

    result = run_search(
        database, readers(walmart=lambda: [], deals=lambda: []), at(MORNING + timedelta(days=1))
    )

    assert [(s.site, s.ok, s.message) for s in result.sites] == [
        ("Siman", True, ""),
        ("Walmart", False, "answered with zero products"),
        ("DealNews", False, "answered with zero products"),
    ]
    # Nothing marked out of stock, nothing deleted.
    assert shop_items(database, "Walmart") == walmart_before
    with Session(database) as session:
        assert session.scalar(select(func.count()).select_from(Deal)) == 5


def test_a_product_gone_from_a_good_read_is_out_of_stock_not_deleted(database: Engine) -> None:
    run_search(database, readers(), at(MORNING))
    [gone, *rest] = WALMART_ITEMS

    result = run_search(database, readers(walmart=lambda: rest), at(MORNING + timedelta(days=1)))

    assert result.sites[1].message == "1 no longer in stock"
    walmart = shop_items(database, "Walmart")
    price, in_stock, seen = walmart[gone["title"]]
    assert (f"{price:.2f}", in_stock, seen) == (gone["price_nio"], False, MORNING)
    assert all(in_stock for title, (_, in_stock, _) in walmart.items() if title != gone["title"])


def test_shops_are_read_once_a_day_and_deals_every_run(database: Engine) -> None:
    run_search(database, readers(), at(MORNING))

    def must_not_read() -> Sequence[Read]:
        raise AssertionError("the shop was read again too soon")

    later = run_search(
        database,
        readers(siman=must_not_read, walmart=must_not_read),
        at(MORNING + timedelta(hours=6)),
    )
    next_day = run_search(database, readers(), at(MORNING + timedelta(hours=20)))

    assert [s.site for s in later.sites] == ["DealNews"]
    assert [s.site for s in next_day.sites] == ["Siman", "Walmart", "DealNews"]


def test_a_shop_that_failed_is_read_again_on_the_next_run(database: Engine) -> None:
    run_search(database, readers(siman=fails("Siman")), at(MORNING))

    result = run_search(database, readers(), at(MORNING + timedelta(hours=6)))

    assert [s.site for s in result.sites] == ["Siman", "DealNews"]
    assert len(shop_items(database, "Siman")) == 4


def test_a_rejected_match_stays_rejected(database: Engine) -> None:
    run_search(database, readers(), at(MORNING))
    with Session(database) as session:
        session.execute(update(Match).values(rejected=True))
        session.commit()

    run_search(database, readers(), at(MORNING + timedelta(days=1)))

    with Session(database) as session:
        assert [m.rejected for m in session.scalars(select(Match))] == [True, True]


def test_a_deal_read_again_is_updated_not_repeated(database: Engine) -> None:
    run_search(database, readers(), at(MORNING))
    lower = S26 | {"price_usd": "849.00", "usual_usd": S26["usual_usd"]}

    run_search(database, readers(deals=lambda: [lower]), at(MORNING + timedelta(hours=6)))

    with Session(database) as session:
        [deal] = session.scalars(select(Deal).where(Deal.url == S26["url"])).all()
        assert f"{deal.price_usd:.2f}" == "849.00"
        assert deal.last_seen == MORNING + timedelta(hours=6)
        assert session.scalar(select(func.count()).select_from(Product)) == 5


# Starting a search, and the secret


@pytest.fixture
def engine_client(database: Engine, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    """The engine on Render, with the right secret, at noon in Managua."""
    monkeypatch.setattr(settings, "vendor_search_secret", SECRET)
    app.dependency_overrides[get_engine] = lambda: database
    app.dependency_overrides[get_clock] = lambda: lambda: MORNING
    yield TestClient(app, base_url="https://testserver", headers={"X-Search-Secret": SECRET})
    app.dependency_overrides.clear()


@pytest.mark.parametrize("secret", [None, "wrong", ""])
@pytest.mark.parametrize("path", ["/api/engine/start", "/api/engine/runs/1"])
def test_the_engine_endpoints_refuse_a_missing_or_wrong_secret(
    engine_client: TestClient, database: Engine, secret: str | None, path: str
) -> None:
    headers = {"X-Search-Secret": secret} if secret is not None else {}
    stranger = TestClient(app, base_url="https://testserver", headers=headers)

    response = stranger.post(path, json={"ok": False})

    assert response.status_code == 401
    assert response.json()["code"] == "wrong_secret"
    assert runs(database) == []


def test_no_secret_on_the_server_refuses_every_call(
    engine_client: TestClient, database: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "vendor_search_secret", "")

    response = engine_client.post("/api/engine/start")

    assert response.status_code == 401
    assert runs(database) == []


def test_start_opens_a_run_for_each_site_that_is_due(engine_client: TestClient) -> None:
    response = engine_client.post("/api/engine/start")

    assert response.status_code == 200
    assert response.json() == {
        "started": True,
        "runs": [
            {"id": 1, "site": "Siman"},
            {"id": 2, "site": "Walmart"},
            {"id": 3, "site": "DealNews"},
        ],
    }


def test_a_search_that_is_not_due_does_not_start(
    engine_client: TestClient, database: Engine
) -> None:
    with Session(database) as session:
        session.add(
            SourceRun(
                site="DealNews",
                started=MORNING - timedelta(minutes=3),
                ok=True,
                count=13,
                message="",
            )
        )
        session.commit()

    response = engine_client.post("/api/engine/start")

    assert response.json() == {"started": False, "runs": []}
    assert len(runs(database)) == 1


def test_one_day_of_the_schedule_runs_three_searches(database: Engine) -> None:
    """cron-job.org calls the engine at minute 0 and minute 3 of 7:00, 13:00 and 19:00 in
    Managua (decision 017). Each pair starts one search."""
    morning = datetime(2026, 12, 17, 13, tzinfo=UTC)  # 7:00 in Managua
    started = []
    for hours in (0, 6, 12):
        for minutes in (0, 3):
            when = morning + timedelta(hours=hours, minutes=minutes)
            started.append(run_search(database, readers(), at(when)).ran)

    assert started == [True, False, True, False, True, False]


def test_a_run_left_open_is_closed_as_failed_by_the_next_search(
    engine_client: TestClient, database: Engine
) -> None:
    engine_client.post("/api/engine/start")  # the engine broke before sending anything

    result = run_search(database, readers(), at(MORNING + timedelta(hours=6)))

    assert result.ran
    assert runs(database)[:3] == [
        ("Siman", False, 0, NEVER_FINISHED),
        ("Walmart", False, 0, NEVER_FINISHED),
        ("DealNews", False, 0, NEVER_FINISHED),
    ]
    # The shops never gave a good read, so they are read again.
    assert [s.site for s in result.sites] == ["Siman", "Walmart", "DealNews"]


def test_a_run_takes_one_result_only(engine_client: TestClient, database: Engine) -> None:
    engine_client.post("/api/engine/start")
    assert (
        engine_client.post("/api/engine/runs/3", json={"ok": True, "deals": DEALS}).status_code
        == 200
    )

    again = engine_client.post("/api/engine/runs/3", json={"ok": False, "message": "late"})

    assert again.status_code == 409
    assert again.json()["code"] == "run_closed"
    assert runs(database)[2][:2] == ("DealNews", True)


def test_an_unknown_run_is_not_found(engine_client: TestClient) -> None:
    response = engine_client.post("/api/engine/runs/99", json={"ok": False})

    assert response.status_code == 404
    assert response.json()["code"] == "run_not_found"


@pytest.mark.parametrize(
    "bad",
    [
        {"price_usd": "0"},
        {"price_usd": "-5"},
        {"posted": "2026-12-16T15:00:00"},  # no time zone
        {"title": ""},
    ],
)
def test_a_deal_that_looks_wrong_is_refused_whole(
    engine_client: TestClient, database: Engine, bad: dict[str, str]
) -> None:
    engine_client.post("/api/engine/start")

    response = engine_client.post("/api/engine/runs/3", json={"ok": True, "deals": [S26 | bad]})

    assert response.status_code == 422
    with Session(database) as session:
        assert session.scalar(select(func.count()).select_from(Deal)) == 0
