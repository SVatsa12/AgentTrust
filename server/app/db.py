from collections.abc import Iterator
from contextlib import contextmanager
from sqlite3 import Connection

from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from .config import Settings
from .models import Agent, Base, NetworkState


def configure_connection(connection: Connection, record: object) -> None:
    connection.execute("PRAGMA busy_timeout=5000")
    connection.execute("PRAGMA foreign_keys=ON")
    connection.execute("PRAGMA journal_mode=WAL").close()


class Database:
    def __init__(self, settings: Settings) -> None:
        url = settings.database_url
        if not url:
            settings.runtime_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
            url = f"sqlite:///{settings.runtime_dir / 'agenttrust.db'}"
        if not url.startswith("sqlite:///"):
            raise ValueError("Expected sqlite:/// URL")
        self.memory = url.endswith(":memory:")
        self.engine: Engine = create_engine(
            url, hide_parameters=True, connect_args={"check_same_thread": False},
            poolclass=StaticPool if self.memory else None,
        )
        event.listen(self.engine, "connect", configure_connection)
        self.sessions = sessionmaker(self.engine, expire_on_commit=False)

        @event.listens_for(self.sessions, "before_flush")
        def set_initial_trust(session: Session, context: object, instances: object) -> None:
            for item in session.new:
                if isinstance(item, Agent) and item.trust_score is None:
                    item.trust_score = settings.default_trust

    def initialize(self) -> None:
        with self.engine.begin() as connection:
            # Start before inspecting the schema so concurrent startups serialize the upgrade.
            connection.exec_driver_sql("BEGIN IMMEDIATE")
            Base.metadata.create_all(connection)
            if "owner_user_id" not in {column["name"] for column in inspect(connection).get_columns("runs")}:
                connection.exec_driver_sql(
                    "ALTER TABLE runs ADD COLUMN owner_user_id VARCHAR REFERENCES users (id)"
                )
                connection.exec_driver_sql("CREATE INDEX ix_runs_owner_user_id ON runs (owner_user_id)")
            connection.execute(insert(NetworkState).values(id=1).on_conflict_do_nothing(index_elements=["id"]))

    @contextmanager
    def transaction(self, *, write: bool = False) -> Iterator[Session]:
        with self.sessions.begin() as session:
            if write:
                session.execute(text("BEGIN IMMEDIATE"))
            elif not self.memory:
                # sqlite3's legacy transaction mode does not begin a transaction on SELECT.
                session.execute(text("BEGIN"))
            yield session
