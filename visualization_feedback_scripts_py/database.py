"""PostgreSQL persistence for SoSci-linked TeachCL sessions."""

from functools import lru_cache

SCHEMA_SQL = (
"""
CREATE TABLE IF NOT EXISTS collaborations (
    session_run_id TEXT PRIMARY KEY,
    participant_id TEXT NOT NULL,
    study_group TEXT NOT NULL,
    study_phase TEXT NOT NULL,
    run_label TEXT NOT NULL,
    started_at TIMESTAMPTZ NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL,
    status TEXT NOT NULL DEFAULT 'in_progress',
    analysis JSONB
);
""",
"""
CREATE TABLE IF NOT EXISTS collaboration_messages (
    session_run_id TEXT NOT NULL REFERENCES collaborations(session_run_id) ON DELETE CASCADE,
    message_index INTEGER NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
    content TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL,
    partial BOOLEAN NOT NULL DEFAULT FALSE,
    PRIMARY KEY (session_run_id, message_index)
);
""",
)


@lru_cache(maxsize=4)
def _pool_for_dsn(dsn):
    from psycopg.rows import dict_row
    from psycopg_pool import ConnectionPool

    pool = ConnectionPool(
        conninfo=dsn,
        kwargs={"row_factory": dict_row},
        min_size=1,
        max_size=8,
        timeout=10,
        open=True,
    )
    try:
        with pool.connection() as connection:
            for statement in SCHEMA_SQL:
                connection.execute(statement)
    except Exception:
        pool.close()
        raise
    return pool


def get_pool(database_url):
    """Return a shared connection pool, or None when PostgreSQL is not configured."""
    dsn = str(database_url or "").strip()
    return _pool_for_dsn(dsn) if dsn else None


def load_or_create_session(pool, study_id, participant_id, study_group, study_phase, run_label, started_at):
    """Create a session once, then return its saved messages and analysis on revisits."""
    with pool.connection() as connection:
        inserted = connection.execute(
            """
            INSERT INTO collaborations (
                session_run_id, participant_id, study_group, study_phase,
                run_label, started_at, updated_at, status
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, 'in_progress')
            ON CONFLICT (session_run_id) DO NOTHING
            RETURNING session_run_id
            """,
            (study_id, participant_id, study_group, study_phase, run_label, started_at, started_at),
        ).fetchone()

        session = connection.execute(
            """
            SELECT started_at, status, analysis
            FROM collaborations
            WHERE session_run_id = %s
            """,
            (study_id,),
        ).fetchone()
        messages = connection.execute(
            """
            SELECT message_index, role, content, created_at, partial
            FROM collaboration_messages
            WHERE session_run_id = %s
            ORDER BY message_index
            """,
            (study_id,),
        ).fetchall()

    return {
        "created": inserted is not None,
        "started_at": session["started_at"].isoformat(),
        "status": session["status"],
        "analysis": session["analysis"],
        "messages": [
            {
                "role": row["role"],
                "content": row["content"],
                "timestamp": row["created_at"].isoformat(),
                "partial": row["partial"],
                "message_index": row["message_index"],
            }
            for row in messages
        ],
    }


def save_message(pool, study_id, message_index, role, content, timestamp, partial=False):
    """Persist one user or completed assistant message, keyed for retry safety."""
    with pool.connection() as connection:
        connection.execute(
            """
            INSERT INTO collaboration_messages (
                session_run_id, message_index, role, content, created_at, partial
            ) VALUES (%s, %s, %s, %s, %s, %s)
            ON CONFLICT (session_run_id, message_index) DO UPDATE SET
                role = EXCLUDED.role,
                content = EXCLUDED.content,
                created_at = EXCLUDED.created_at,
                partial = EXCLUDED.partial
            """,
            (study_id, message_index, role, content, timestamp, partial),
        )
        connection.execute(
            "UPDATE collaborations SET updated_at = %s WHERE session_run_id = %s",
            (timestamp, study_id),
        )


def save_analysis(pool, study_id, analysis, status):
    """Persist analysis progress or completed results as JSONB."""
    from psycopg.types.json import Jsonb

    with pool.connection() as connection:
        connection.execute(
            """
            UPDATE collaborations
            SET analysis = %s, status = %s, updated_at = NOW()
            WHERE session_run_id = %s
            """,
            (Jsonb(analysis), status, study_id),
        )
