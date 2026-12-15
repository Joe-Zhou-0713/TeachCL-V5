-- Run once as the database owner before starting the application.
-- Safe to apply to the tables created by v1.0.0.
BEGIN;

CREATE TABLE IF NOT EXISTS teachcl_sessions (
    session_run_id TEXT PRIMARY KEY,
    participant_code TEXT NOT NULL,
    arm_code SMALLINT,
    group_label TEXT,
    study_phase TEXT,
    phase_code TEXT,
    scenario_id TEXT,
    composite_serial TEXT,
    filename_prefix TEXT,
    status TEXT NOT NULL,
    started_at TIMESTAMPTZ,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    completed_at TIMESTAMPTZ,
    analysis_json JSONB NOT NULL DEFAULT '{}'::jsonb
);

ALTER TABLE teachcl_sessions ADD COLUMN IF NOT EXISTS sosci_session_run_id TEXT;
ALTER TABLE teachcl_sessions ADD COLUMN IF NOT EXISTS attempt_number INTEGER NOT NULL DEFAULT 1
    CHECK (attempt_number > 0);

UPDATE teachcl_sessions SET sosci_session_run_id = session_run_id
WHERE sosci_session_run_id IS NULL AND arm_code IS NOT NULL AND study_phase IS NOT NULL;

CREATE UNIQUE INDEX IF NOT EXISTS teachcl_sessions_attempt_idx
    ON teachcl_sessions (participant_code, arm_code, study_phase, attempt_number);
CREATE INDEX IF NOT EXISTS teachcl_sessions_participant_idx
    ON teachcl_sessions (participant_code, study_phase);

CREATE TABLE IF NOT EXISTS teachcl_messages (
    session_run_id TEXT NOT NULL REFERENCES teachcl_sessions(session_run_id) ON DELETE CASCADE,
    message_index INTEGER NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
    content TEXT NOT NULL,
    created_at TIMESTAMPTZ,
    message_status TEXT NOT NULL DEFAULT 'complete',
    PRIMARY KEY (session_run_id, message_index)
);

COMMIT;
