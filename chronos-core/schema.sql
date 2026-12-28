CREATE TABLE IF NOT EXISTS chronos_goal_revisions (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    goal_key text NOT NULL CHECK (length(goal_key) <= 80 AND goal_key ~ '^[a-z0-9]+(-[a-z0-9]+)*$'),
    based_on bigint REFERENCES chronos_goal_revisions(id),
    plan jsonb NOT NULL CHECK (jsonb_typeof(plan) = 'object'),
    submitted_at timestamptz NOT NULL DEFAULT now(),
    approved_at timestamptz
);

CREATE INDEX IF NOT EXISTS chronos_goal_pending_idx
    ON chronos_goal_revisions (submitted_at) WHERE approved_at IS NULL;

CREATE INDEX IF NOT EXISTS chronos_goal_approved_idx
    ON chronos_goal_revisions (goal_key, id DESC) WHERE approved_at IS NOT NULL;

CREATE TABLE IF NOT EXISTS chronos_note_revisions (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    note_key text NOT NULL CHECK (length(note_key) <= 80 AND note_key ~ '^[a-z0-9]+(-[a-z0-9]+)*$'),
    based_on bigint REFERENCES chronos_note_revisions(id),
    note jsonb NOT NULL CHECK (jsonb_typeof(note) = 'object'),
    submitted_at timestamptz NOT NULL DEFAULT now(),
    approved_at timestamptz
);

CREATE INDEX IF NOT EXISTS chronos_note_pending_idx
    ON chronos_note_revisions (submitted_at) WHERE approved_at IS NULL;

CREATE INDEX IF NOT EXISTS chronos_note_approved_idx
    ON chronos_note_revisions (note_key, id DESC) WHERE approved_at IS NOT NULL;

CREATE OR REPLACE VIEW chronos_current_memories AS
    (SELECT DISTINCT ON (goal_key) 'goal'::text AS kind, goal_key AS memory_key,
            id AS revision_id, plan AS payload
     FROM chronos_goal_revisions
     WHERE approved_at IS NOT NULL
     ORDER BY goal_key, id DESC)
    UNION ALL
    (SELECT DISTINCT ON (note_key) 'note'::text AS kind, note_key AS memory_key,
            id AS revision_id, note AS payload
     FROM chronos_note_revisions
     WHERE approved_at IS NOT NULL
     ORDER BY note_key, id DESC);

CREATE TABLE IF NOT EXISTS chronos_hermes_memory_revisions (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    file_key text NOT NULL CHECK (file_key IN ('user', 'memory')),
    based_on bigint REFERENCES chronos_hermes_memory_revisions(id),
    note jsonb NOT NULL CHECK (jsonb_typeof(note) = 'object'),
    submitted_at timestamptz NOT NULL DEFAULT now(),
    approved_at timestamptz
);

CREATE INDEX IF NOT EXISTS chronos_hermes_memory_pending_idx
    ON chronos_hermes_memory_revisions (submitted_at) WHERE approved_at IS NULL;

CREATE INDEX IF NOT EXISTS chronos_hermes_memory_approved_idx
    ON chronos_hermes_memory_revisions (file_key, id DESC) WHERE approved_at IS NOT NULL;

ALTER TABLE chronos_note_revisions
    ADD COLUMN IF NOT EXISTS approval_source text CHECK (approval_source = 'automatic');

ALTER TABLE chronos_hermes_memory_revisions
    ADD COLUMN IF NOT EXISTS approval_source text CHECK (approval_source = 'automatic');
