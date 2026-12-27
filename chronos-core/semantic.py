"""Local embeddings and exact pgvector search over approved Chronos records."""

import json
from functools import cached_property
from pathlib import Path

from goals import CoreError, render_note


MODEL = "BAAI/bge-small-en-v1.5"
MODEL_CACHE = Path("/var/lib/chronos-core/embeddings")
CHUNK_SIZE = 700
CHUNK_OVERLAP = 100


def chunks(payload, text):
    for start in range(0, len(text), CHUNK_SIZE - CHUNK_OVERLAP):
        end = start + CHUNK_SIZE
        yield f"{payload['title']}\n{text[start:end]}"
        if end >= len(text):
            break


def vector_literal(embedding):
    return json.dumps([float(value) for value in embedding], allow_nan=False)


class SemanticSearch:
    def __init__(self, core):
        self.core = core

    @staticmethod
    def load_model(*, local_files_only):
        try:
            from fastembed import TextEmbedding

            return TextEmbedding(
                model_name=MODEL, cache_dir=str(MODEL_CACHE), threads=2, cuda=False, local_files_only=local_files_only
            )
        except Exception:
            raise CoreError("The local embedding model could not be loaded. Check the Chronos installer output.") from None

    @cached_property
    def model(self):
        return self.load_model(local_files_only=True)

    def embed(self, texts, *, query=False):
        try:
            embeddings = self.model.query_embed(texts) if query else self.model.passage_embed(texts)
            return [vector_literal(embedding) for embedding in embeddings]
        except CoreError:
            raise
        except Exception:
            raise CoreError("The local model could not create a search embedding.") from None

    def initialize(self):
        self.model = self.load_model(local_files_only=False)
        with self.core.connect() as conn:
            conn.execute(Path(__file__).with_name("search.sql").read_text(encoding="utf-8"))
            # Check the model output and pgvector together even when memory is empty.
            conn.execute("SELECT vector_dims(%s::vector(384))", (self.embed(["Chronos setup check"], query=True)[0],))
            return self.refresh(conn)

    def refresh(self, conn):
        conn.execute("SELECT pg_advisory_xact_lock(31513, 1)")
        unindexed = conn.execute(
            """SELECT m.* FROM chronos_current_memories AS m
               WHERE NOT EXISTS (
                   SELECT 1 FROM chronos_memory_chunks AS c
                   WHERE (c.kind, c.memory_key, c.revision_id) = (m.kind, m.memory_key, m.revision_id)
               )"""
        ).fetchall()
        conn.execute(
            """DELETE FROM chronos_memory_chunks AS c
               WHERE NOT EXISTS (
                   SELECT 1 FROM chronos_current_memories AS m
                   WHERE (m.kind, m.memory_key, m.revision_id) = (c.kind, c.memory_key, c.revision_id)
               )"""
        )
        indexed_count = 0
        with conn.cursor() as cursor:
            for record in unindexed:
                payload = record["payload"]
                if record["kind"] == "goal":
                    body = render_note(record["memory_key"], {"plan": payload, "id": record["revision_id"]})
                else:
                    body = payload["markdown"]
                excerpts = list(chunks(payload, body))
                embeddings = self.embed(excerpts)
                cursor.executemany(
                    """INSERT INTO chronos_memory_chunks
                           (kind, memory_key, revision_id, chunk_index, excerpt, embedding)
                       VALUES (%s, %s, %s, %s, %s, %s::vector)""",
                    [
                        (record["kind"], record["memory_key"], record["revision_id"], index, excerpt, vector)
                        for index, (excerpt, vector) in enumerate(zip(excerpts, embeddings, strict=True))
                    ],
                )
                indexed_count += len(excerpts)
        return indexed_count

    def find(self, query):
        query = query.strip()
        if not 1 <= len(query) <= 600:
            raise CoreError("Provide a search query between 1 and 600 characters.")
        query_vector = self.embed([query], query=True)[0]
        with self.core.connect() as conn:
            self.refresh(conn)
            matches = conn.execute(
                """WITH nearest_per_record AS (
                       SELECT DISTINCT ON (c.kind, c.memory_key)
                              c.kind, c.memory_key, c.revision_id, c.excerpt,
                              c.embedding <=> %s::vector AS distance
                       FROM chronos_memory_chunks AS c
                       JOIN chronos_current_memories AS m USING (kind, memory_key, revision_id)
                       ORDER BY c.kind, c.memory_key, distance, c.chunk_index
                   )
                   SELECT kind, memory_key, revision_id, excerpt, 1 - distance AS similarity
                   FROM nearest_per_record
                   ORDER BY distance, kind, memory_key LIMIT 5""",
                (query_vector,),
            ).fetchall()
        return matches
