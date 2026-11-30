-- MediDoc AI schema. Executed once by the postgres image on first start
-- (mounted into /docker-entrypoint-initdb.d). Idempotent, so it is also safe
-- to run by hand or from the integration tests.
--
-- Production note: this would be managed by a migration tool (Alembic/Flyway),
-- not a bootstrap script.

CREATE EXTENSION IF NOT EXISTS vector;   -- pgvector
-- gen_random_uuid() is built into PostgreSQL 13+, no pgcrypto needed.

-- ---------------------------------------------------------------------------
-- documents: one row per uploaded file
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS documents (
    -- Random UUIDs (not serials) so IDs are not guessable/enumerable.
    id               UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    filename         TEXT        NOT NULL,
    content_type     TEXT        NOT NULL,
    -- Content hash: makes re-uploading the same file idempotent.
    sha256           TEXT        NOT NULL UNIQUE,
    page_count       INTEGER     NOT NULL CHECK (page_count > 0),
    -- Full OCR text; pages are separated by form feed (\f), the same
    -- convention pdftotext uses, so page boundaries survive.
    raw_text         TEXT        NOT NULL,
    -- Validated LabReport JSON (NULL if structured extraction failed).
    extracted        JSONB,
    extraction_error TEXT,
    ocr_provider     TEXT        NOT NULL,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS documents_created_at_idx ON documents (created_at DESC);

-- ---------------------------------------------------------------------------
-- chunks: retrieval units for RAG. Never span pages, so every chunk has
-- exactly one page number to cite.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS chunks (
    id          BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    document_id UUID    NOT NULL REFERENCES documents (id) ON DELETE CASCADE,
    page        INTEGER NOT NULL CHECK (page > 0),
    chunk_index INTEGER NOT NULL CHECK (chunk_index >= 0),
    content     TEXT    NOT NULL,
    token_count INTEGER NOT NULL,
    -- 384 dims: bge-small-en-v1.5 (local ONNX, the default), or text-embedding-3-small
    -- with dimensions=384. Must equal EMBEDDING_DIMENSIONS (checked at startup).
    embedding   vector(384) NOT NULL,
    -- Generated column: the full-text vector can never drift out of sync
    -- with `content`.
    tsv         tsvector GENERATED ALWAYS AS (to_tsvector('english', content)) STORED,
    UNIQUE (document_id, chunk_index)
);

-- Approximate nearest neighbour index for cosine distance (the `<=>` operator).
-- HNSW: better recall/latency trade-off than IVFFlat and needs no training step,
-- so it can be built on an empty table.
CREATE INDEX IF NOT EXISTS chunks_embedding_hnsw_idx
    ON chunks USING hnsw (embedding vector_cosine_ops);

-- Inverted index for keyword search.
CREATE INDEX IF NOT EXISTS chunks_tsv_gin_idx ON chunks USING gin (tsv);

-- ---------------------------------------------------------------------------
-- audit_logs: who did what, to which resource, from where, and when.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS audit_logs (
    id          BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id     TEXT        NOT NULL,
    role        TEXT        NOT NULL,
    action      TEXT        NOT NULL,        -- e.g. document.view, document.upload, chat.query
    resource    TEXT,                        -- e.g. document:<uuid>
    ip          INET,
    status_code INTEGER,                     -- outcome, so denied attempts are visible too
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS audit_logs_created_at_idx ON audit_logs (created_at DESC);
CREATE INDEX IF NOT EXISTS audit_logs_user_idx ON audit_logs (user_id, created_at DESC);

-- Audit trail is append-only at the database level: UPDATE/DELETE/TRUNCATE are
-- rejected. (In production the app role would also only be GRANTed INSERT/SELECT,
-- and logs would be shipped to immutable storage, e.g. S3 Object Lock.)
CREATE OR REPLACE FUNCTION audit_logs_block_mutation() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'audit_logs is append-only';
END;
$$;

CREATE OR REPLACE TRIGGER audit_logs_no_update_delete
    BEFORE UPDATE OR DELETE ON audit_logs
    FOR EACH ROW EXECUTE FUNCTION audit_logs_block_mutation();

CREATE OR REPLACE TRIGGER audit_logs_no_truncate
    BEFORE TRUNCATE ON audit_logs
    FOR EACH STATEMENT EXECUTE FUNCTION audit_logs_block_mutation();
