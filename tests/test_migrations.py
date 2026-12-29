"""The migration chain must be able to build a database from nothing.

It could not, for a long time: the initial revision's `upgrade()` was an empty
`pass`, because the tables had been created out of band with
`SQLModel.metadata.create_all()` and the database stamped. The next revision then
tried to ADD COLUMN to a table no migration created, so `alembic upgrade head`
failed on any fresh database — no reproducible schema, and no clean disaster
recovery.

This test is the guard. It runs the real chain against a throwaway database and
compares the result to the ORM, so a future migration that only works against an
already-populated database fails here instead of at recovery time.
"""

import sqlite3
from pathlib import Path

import pytest
from alembic.config import Config
from sqlmodel import SQLModel

# Importing these registers every table on the metadata the chain is compared to.
import api.core.auth.models  # noqa: F401
import api.portfolio.models  # noqa: F401
import api.statpitch.accounts  # noqa: F401
import api.statpitch.accounts.keys  # noqa: F401
import api.statpitch.admin.grants  # noqa: F401
import api.statpitch.competitions  # noqa: F401
import api.statpitch.models  # noqa: F401
import api.statpitch.motd  # noqa: F401
import api.statpitch.quota  # noqa: F401
import api.statpitch.teams  # noqa: F401
import api.statpitch.trials  # noqa: F401
import api.umi.models  # noqa: F401
from alembic import command
from api.vendor.models import Base as VendorBase

REPO_ROOT = Path(__file__).resolve().parent.parent
# Vendor keeps its own SQLAlchemy metadata beside SQLModel's.
MODEL_TABLES = {**SQLModel.metadata.tables, **VendorBase.metadata.tables}


def _alembic_config(database_url: str) -> Config:
    config = Config(str(REPO_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(REPO_ROOT / "alembic"))
    config.set_main_option("sqlalchemy.url", database_url)
    return config


@pytest.fixture(name="migrated")
def migrated_fixture(tmp_path, monkeypatch):
    """A database built purely by `alembic upgrade head`."""
    db_file = tmp_path / "migrated.db"
    url = f"sqlite:///{db_file}"
    # alembic/env.py reads DATABASE_URL directly rather than through settings.
    monkeypatch.setenv("DATABASE_URL", url)
    command.upgrade(_alembic_config(url), "head")
    return db_file


def _tables(db_file: Path) -> set[str]:
    with sqlite3.connect(db_file) as conn:
        return {
            row[0]
            for row in conn.execute(
                "select name from sqlite_master " "where type='table' and name != 'alembic_version'"
            )
        }


def test_chain_builds_a_database_from_scratch(migrated):
    assert _tables(migrated), "upgrade head produced no tables"


def test_every_model_table_exists(migrated):
    assert set(MODEL_TABLES) - _tables(migrated) == set()


def test_no_table_exists_that_the_models_do_not_define(migrated):
    assert _tables(migrated) - set(MODEL_TABLES) == set()


def test_columns_match_the_models(migrated):
    """Catches a migration that creates a table with the wrong shape."""
    drift = {}
    with sqlite3.connect(migrated) as conn:
        for name, table in MODEL_TABLES.items():
            found = {row[1] for row in conn.execute(f"PRAGMA table_info({name})")}
            expected = {column.name for column in table.columns}
            if found != expected:
                drift[name] = {
                    "missing": sorted(expected - found),
                    "extra": sorted(found - expected),
                }
    assert drift == {}


def test_nullability_matches_the_models(migrated):
    mismatches = []
    with sqlite3.connect(migrated) as conn:
        for name, table in MODEL_TABLES.items():
            nullable = {row[1]: not row[3] for row in conn.execute(f"PRAGMA table_info({name})")}
            for column in table.columns:
                if column.name in nullable and nullable[column.name] != column.nullable:
                    mismatches.append(f"{name}.{column.name}")
    assert mismatches == []


def test_chain_rolls_all_the_way_back(tmp_path, monkeypatch):
    """A downgrade path that does not reach base means the schema cannot be
    rebuilt, which is half of what recovery needs."""
    db_file = tmp_path / "roundtrip.db"
    url = f"sqlite:///{db_file}"
    monkeypatch.setenv("DATABASE_URL", url)
    config = _alembic_config(url)

    command.upgrade(config, "head")
    command.downgrade(config, "base")

    assert _tables(db_file) == set()


def test_the_conference_league_joins_an_existing_registry(tmp_path, monkeypatch):
    """Production has the other fifteen. A database built from nothing already has
    all sixteen, so the row is taken out first."""
    url = f"sqlite:///{tmp_path / 'registry.db'}"
    monkeypatch.setenv("DATABASE_URL", url)
    config = _alembic_config(url)
    row = "FROM statpitch_competition WHERE competition_id = 'UEFA.UECL'"

    def run(sql: str) -> list[tuple]:
        with sqlite3.connect(tmp_path / "registry.db") as conn:
            return conn.execute(sql).fetchall()

    command.upgrade(config, "7c3e9a15d2f8")
    run(f"DELETE {row}")
    others = run("SELECT * FROM statpitch_competition ORDER BY competition_id")
    assert len(others) == 15

    command.upgrade(config, "2b6d9f41c8a3")
    assert run(f"SELECT name, short_name, espn_slug {row}") == [
        ("UEFA Conference League", "Conference League", "uefa.europa.conf")
    ]
    command.downgrade(config, "7c3e9a15d2f8")
    assert run("SELECT * FROM statpitch_competition ORDER BY competition_id") == others

    # In use, the row stays: deleting it would orphan the match.
    command.upgrade(config, "2b6d9f41c8a3")
    columns = {r[1]: r[2] for r in run("PRAGMA table_info(statpitch_match_of_the_day)") if r[3]}
    values = {
        name: "1" if "INT" in kind or "FLOAT" in kind else "'x'" for name, kind in columns.items()
    }
    values["competition_id"] = "'UEFA.UECL'"
    run(
        f"INSERT INTO statpitch_match_of_the_day ({', '.join(values)}) "
        f"VALUES ({', '.join(values.values())})"
    )
    command.downgrade(config, "7c3e9a15d2f8")
    assert len(run(f"SELECT 1 {row}")) == 1
