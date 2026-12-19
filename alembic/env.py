from logging.config import fileConfig
from os import getenv

from dotenv import load_dotenv
from sqlalchemy import engine_from_config, pool
from sqlmodel import SQLModel

# Importing these modules registers every table on SQLModel.metadata, which is
# what autogenerate diffs against. A module missing here reads as "table was
# deleted" and autogenerate will happily write a DROP TABLE for it.
import api.core.audit  # noqa: F401
import api.core.auth.models  # noqa: F401
import api.portfolio.models  # noqa: F401
import api.statpitch.models  # noqa: F401
import api.umi.models  # noqa: F401
from alembic import context
from api.vendor.models import Base as VendorBase

# this is the Alembic Config object, which provides
# access to the values within the .ini file in use.
config = context.config

# Deliberately not importing api.core.config: a migration needs a database URL
# and nothing else. Routing through app settings would make `alembic upgrade`
# fail wherever an unrelated key such as API_MASTER_KEY is absent (CI, a
# release hook), and would build an application engine that goes unused.
load_dotenv()
database_url = getenv("DATABASE_URL")
if not database_url:
    raise RuntimeError("DATABASE_URL is not set — Alembic has no database to connect to.")

# `%` is ConfigParser's interpolation marker, so a password containing one
# would blow up here rather than in the connection.
config.set_main_option("sqlalchemy.url", database_url.replace("%", "%%"))

# Interpret the config file for Python logging.
# This line sets up loggers basically.
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

# add your model's MetaData object here
# for 'autogenerate' support
# from myapp import mymodel
# target_metadata = mymodel.Base.metadata
# Vendor keeps its plain SQLAlchemy tables, with their own naming convention, beside SQLModel's.
target_metadata = [SQLModel.metadata, VendorBase.metadata]

# other values from the config, defined by the needs of env.py,
# can be acquired:
# my_important_option = config.get_main_option("my_important_option")
# ... etc.


def run_migrations_offline() -> None:
    """Run migrations in 'offline' mode.

    This configures the context with just a URL
    and not an Engine, though an Engine is acceptable
    here as well.  By skipping the Engine creation
    we don't even need a DBAPI to be available.

    Calls to context.execute() here emit the given string to the
    script output.

    """
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Run migrations in 'online' mode.

    In this scenario we need to create an Engine
    and associate a connection with the context.

    """
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )

    with connectable.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata)

        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
