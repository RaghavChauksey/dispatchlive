from collections.abc import AsyncGenerator
from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.config import get_settings
from app.models import Base

settings = get_settings()

connect_args = {"check_same_thread": False} if settings.database_url.startswith("sqlite") else {}
engine = create_async_engine(settings.database_url, echo=False, future=True, connect_args=connect_args)
AsyncSessionLocal = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

# Enforce append-only audit_logs at SQLite level too (Postgres uses trigger + REVOKE)
if settings.database_url.startswith("sqlite"):
    @event.listens_for(engine.sync_engine, "connect")
    def _set_sqlite_pragmas(dbapi_connection, _connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON;")
        cursor.close()


async def init_db() -> None:
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        if conn.dialect.name == "sqlite":
            await conn.execute(
                text(
                    """
                    CREATE TRIGGER IF NOT EXISTS trg_audit_logs_no_update
                    BEFORE UPDATE ON audit_logs
                    BEGIN
                        SELECT RAISE(ABORT, 'audit_logs is append-only; UPDATE is forbidden');
                    END;
                    """
                )
            )
            await conn.execute(
                text(
                    """
                    CREATE TRIGGER IF NOT EXISTS trg_audit_logs_no_delete
                    BEFORE DELETE ON audit_logs
                    BEGIN
                        SELECT RAISE(ABORT, 'audit_logs is append-only; DELETE is forbidden');
                    END;
                    """
                )
            )
            await conn.execute(
                text(
                    """
                    CREATE TRIGGER IF NOT EXISTS trg_assignment_outcomes_no_update
                    BEFORE UPDATE ON assignment_outcomes
                    BEGIN
                        SELECT RAISE(ABORT, 'assignment_outcomes is append-only; UPDATE is forbidden');
                    END;
                    """
                )
            )
            await conn.execute(
                text(
                    """
                    CREATE TRIGGER IF NOT EXISTS trg_assignment_outcomes_no_delete
                    BEFORE DELETE ON assignment_outcomes
                    BEGIN
                        SELECT RAISE(ABORT, 'assignment_outcomes is append-only; DELETE is forbidden');
                    END;
                    """
                )
            )


async def apply_rls_context(session: AsyncSession, org_id: str | None, bypass: bool = False) -> None:
    """Apply PostgreSQL Row-Level Security session variables inside transaction."""
    bind = session.get_bind()
    if bind.dialect.name == "postgresql":
        await session.execute(text("SELECT set_config('app.bypass_rls', :b, true)"), {"b": "true" if bypass else "false"})
        await session.execute(text("SELECT set_config('app.current_org_id', :org, true)"), {"org": org_id or ""})


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    async with AsyncSessionLocal() as session:
        yield session
