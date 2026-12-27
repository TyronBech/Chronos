CREATE TABLE IF NOT EXISTS chronos_memory_chunks (
    kind text NOT NULL CHECK (kind IN ('goal', 'note')),
    memory_key text NOT NULL,
    revision_id bigint NOT NULL,
    chunk_index integer NOT NULL CHECK (chunk_index >= 0),
    excerpt text NOT NULL,
    embedding vector(384) NOT NULL,
    PRIMARY KEY (kind, memory_key, revision_id, chunk_index)
);
