"""`scripts/vendor_admin.py`: the way back in when nobody can log in to Vendor."""

import io

import pytest
from sqlalchemy import Engine

from api.vendor.accounts import create_account, list_accounts, log_in
from scripts.vendor_admin import main
from tests.vendor.common import NOW, PASSWORD

NEW = "a-brand-new-password"


def run(database: Engine, monkeypatch: pytest.MonkeyPatch, *args: str, password: str) -> int:
    monkeypatch.setattr("sys.stdin", io.StringIO(password + "\n"))
    return main([*args, "--password-stdin"], engine=database)


def test_creates_the_admin_when_there_is_none(
    database: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert run(database, monkeypatch, "Gabox", password=NEW) == 0
    [account] = list_accounts(database)
    assert (account.username, account.is_admin) == ("Gabox", True)
    assert log_in(database, "gabox", NEW, NOW) is not None


def test_resets_a_locked_account(database: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
    create_account(database, "gabox", PASSWORD, NOW, is_admin=True)
    for _ in range(10):
        log_in(database, "gabox", "wrong-password", NOW)
    assert log_in(database, "gabox", PASSWORD, NOW) is None  # locked

    assert run(database, monkeypatch, "GABOX", password=NEW) == 0
    assert len(list_accounts(database)) == 1
    assert log_in(database, "gabox", NEW, NOW) is not None
    assert log_in(database, "gabox", PASSWORD, NOW) is None


def test_refuses_a_short_password(database: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
    assert run(database, monkeypatch, "gabox", password="short") == 1
    assert list_accounts(database) == []
