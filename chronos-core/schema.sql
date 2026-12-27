CREATE TABLE IF NOT EXISTS chronos_goal_revisions (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    goal_key text NOT NULL CHECK (length(goal_key) <= 80 AND goal_key ~ '^[a-z0-9]+(-[a-z0-9]+)*$'),
    based_on bigint REFERENCES chronos_goal_revisions(id),
    plan jsonb NOT NULL CHECK (jsonb_typeof(plan) = 'object'),
    submitted_at timestamptz NOT NULL DEFAULT now(),
    approved_at timestamptz
);

CREATE INDEX IF NOT EXISTS chronos_goal_approved_idx
    ON chronos_goal_revisions (goal_key, id DESC) WHERE approved_at IS NOT NULL;
