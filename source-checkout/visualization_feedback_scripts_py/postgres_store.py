"""PostgreSQL storage for separate SoSci attempts and their messages."""

from contextlib import contextmanager
from datetime import datetime, timezone
import json
import os


class DatabaseNotConfiguredError(RuntimeError):
    """Raised when no PostgreSQL connection string is configured."""


def _configured_settings():
    dsn = os.environ.get("DATABASE_URL", "").strip()
    sslmode = os.environ.get("POSTGRES_SSLMODE", "").strip()
    if dsn:
        return dsn, sslmode or "require"
    try:
        import streamlit as st

        postgres = st.secrets.get("postgres", {})
        if hasattr(postgres, "get"):
            dsn = str(postgres.get("url", "")).strip()
            sslmode = str(postgres.get("sslmode", "")).strip()
            if dsn:
                return dsn, sslmode or "require"
        dsn = str(st.secrets.get("DATABASE_URL", "")).strip()
        if dsn:
            return dsn, sslmode or "require"
    except Exception:
        pass
    return "", ""


@contextmanager
def _connection():
    dsn, sslmode = _configured_settings()
    if not dsn:
        raise DatabaseNotConfiguredError("Configure DATABASE_URL.")
    import psycopg
    from psycopg.types.json import Jsonb

    with psycopg.connect(dsn, connect_timeout=8, sslmode=sslmode) as connection:
        yield connection, Jsonb


def _as_datetime(value):
    if not value:
        return None
    result = value if isinstance(value, datetime) else datetime.fromisoformat(
        str(value).replace("Z", "+00:00")
    )
    return result if result.tzinfo else result.replace(tzinfo=timezone.utc)


def allocate_attempt(context):
    """Create one attempt under a transaction lock, including concurrent opens."""
    lock_key = json.dumps(
        [context.participant_code, context.arm_code, context.study_phase],
        separators=(",", ":"),
    )
    with _connection() as (connection, _):
        connection.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (lock_key,))
        number = connection.execute(
            """SELECT COALESCE(MAX(attempt_number), 0) + 1
               FROM teachcl_sessions
               WHERE participant_code = %s AND arm_code = %s AND study_phase = %s""",
            (context.participant_code, int(context.arm_code), context.study_phase),
        ).fetchone()[0]
        run_id = f"{context.group_label}_{context.participant_code}_{context.study_phase}_RUN{number}"
        prefix = f"{context.composite_serial}_RUN{number}"
        connection.execute(
            """INSERT INTO teachcl_sessions (
                   session_run_id, sosci_session_run_id, attempt_number,
                   participant_code, arm_code, group_label, study_phase, phase_code,
                   scenario_id, composite_serial, filename_prefix, status, started_at
               ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'in_progress', NOW())""",
            (run_id, context.session_run_id, number, context.participant_code,
             int(context.arm_code), context.group_label, context.study_phase,
             context.phase_code, context.scenario_id, context.composite_serial, prefix),
        )
    return run_id, number, prefix


def save_session_record(record):
    """Append messages and update analysis for an already allocated attempt."""
    run_id = record["session_id"]
    messages = record.get("messages") or []
    analysis = {
        key: record[key]
        for key in ("coding", "pattern", "evidence", "feedback", "visualization", "percentage_chart")
        if key in record
    }
    with _connection() as (connection, Jsonb):
        row = connection.execute(
            "SELECT status FROM teachcl_sessions WHERE session_run_id = %s FOR UPDATE",
            (run_id,),
        ).fetchone()
        if row is None:
            raise ValueError("The attempt does not exist.")
        if row[0] == "completed":
            if record.get("status") == "completed":
                return run_id
            raise ValueError("A completed attempt cannot be changed.")
        stored = connection.execute(
            """SELECT message_index, role, content, message_status
               FROM teachcl_messages WHERE session_run_id = %s ORDER BY message_index""",
            (run_id,),
        ).fetchall()
        incoming = {
            int(message["message_index"]): (
                message["role"], str(message.get("content", "")),
                message.get("message_status", "complete"),
            )
            for message in messages
        }
        for index, role, content, status in stored:
            if incoming.get(index) != (role, content, status):
                raise ValueError("A saved message cannot be replaced or removed.")
        existing_indices = {item[0] for item in stored}
        for message in messages:
            index = int(message["message_index"])
            if index in existing_indices:
                continue
            connection.execute(
                """INSERT INTO teachcl_messages
                   (session_run_id, message_index, role, content, created_at, message_status)
                   VALUES (%s, %s, %s, %s, %s, %s)""",
                (run_id, index, message["role"], str(message.get("content", "")),
                 _as_datetime(message.get("timestamp")), message.get("message_status", "complete")),
            )
        connection.execute(
            """UPDATE teachcl_sessions SET status = %s, updated_at = NOW(),
                   completed_at = COALESCE(%s, completed_at),
                   analysis_json = CASE WHEN %s THEN %s ELSE analysis_json END
               WHERE session_run_id = %s""",
            (record.get("status", "in_progress"), _as_datetime(record.get("completed_at")),
             bool(analysis), Jsonb(analysis), run_id),
        )
    return run_id
