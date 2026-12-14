"""knowledge base in Postgres: documents, chunks (+ pgvector, full-text), versions (spec 10.2-10.4)

Revision ID: 0007
Revises: 0006

- `kb_documents`: one row per source in kb/sources.yaml; `status` active|retired. Retired documents'
  chunks are invisible to everyone except admins and the system (RLS), so a retired source can
  never be cited again (spec 16.21 row 5, CC-44).
- `kb_chunks`: chunk text + LLM-written context (D-037), tags, `content_tsv` (generated, `simple`
  config: PostgreSQL has no Bangla stemmer, spec 10.4) and `embedding vector(384)` (e5-small,
  L2-normalised; NULL until embedded, so keyword search still works in keyword_only mode).
  HNSW (cosine) + GIN indexes.
- `kb_versions`: sha256 of the active chunk ids + contents after each load (spec 10.2 step 6);
  cache keys use the latest one (spec 10.9).
Reads: any app context (the KB is public guidance, not tenant data). Writes: the system or a
REAL-tenant admin only (`kb_editor()`): the KB is shared, so a demo admin must not change it.
The `vector` extension was created in 0001.
"""

from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None

TABLES_SQL = """
CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE kb_documents (
  source_id     text PRIMARY KEY CHECK (source_id ~ '^[a-z0-9_]{3,64}$'),
  title         text NOT NULL CHECK (char_length(title) BETWEEN 1 AND 400),
  publisher     text NOT NULL CHECK (char_length(publisher) BETWEEN 1 AND 300),
  url           text NOT NULL CHECK (url ~ '^https?://'),
  language      text NOT NULL CHECK (language IN ('bn','en')),
  licence_note  text NOT NULL CHECK (char_length(licence_note) BETWEEN 1 AND 1000),
  sha256        text CHECK (sha256 IS NULL OR sha256 ~ '^[0-9a-f]{64}$'),
  status        text NOT NULL DEFAULT 'active' CHECK (status IN ('active','retired')),
  retired_at    timestamptz,
  created_at    timestamptz NOT NULL DEFAULT now(),
  updated_at    timestamptz NOT NULL DEFAULT now(),
  CHECK ((status = 'retired') = (retired_at IS NOT NULL))
);

CREATE TABLE kb_chunks (
  id             text PRIMARY KEY CHECK (id ~ '^[a-z0-9-]{3,64}$'),
  source_id      text NOT NULL REFERENCES kb_documents(source_id) ON DELETE CASCADE,
  page           integer NOT NULL CHECK (page >= 1),
  heading_path   text[] NOT NULL DEFAULT '{}',
  crop           text NOT NULL DEFAULT 'rice' CHECK (crop = 'rice'),
  disease        text NOT NULL CHECK (disease ~ '^[a-z_]{3,40}$'),
  topic          text NOT NULL CHECK (topic IN ('symptom','cause','prevention','cultural',
                   'biological','chemical','safety','weather','overview')),
  stage          text CHECK (stage IS NULL OR stage ~ '^[a-z_]{2,30}$'),
  text           text NOT NULL CHECK (char_length(text) BETWEEN 1 AND 8000),
  context        text NOT NULL DEFAULT '' CHECK (char_length(context) <= 1000),
  tokens         integer NOT NULL CHECK (tokens >= 0),
  method         text NOT NULL CHECK (method IN ('text_layer','ocr','manual_transcription')),
  content_sha256 text NOT NULL CHECK (content_sha256 ~ '^[0-9a-f]{64}$'),
  content_tsv    tsvector GENERATED ALWAYS AS
                   (to_tsvector('simple'::regconfig, context || ' ' || text)) STORED,
  embedding      vector(384),
  embedder       text CHECK (embedder IS NULL OR embedder ~ '^[0-9a-f]{64}$'),
  created_at     timestamptz NOT NULL DEFAULT now(),
  updated_at     timestamptz NOT NULL DEFAULT now(),
  CHECK ((embedding IS NULL) = (embedder IS NULL))
);
CREATE INDEX ix_kb_chunks_embedding ON kb_chunks USING hnsw (embedding vector_cosine_ops);
CREATE INDEX ix_kb_chunks_tsv ON kb_chunks USING gin (content_tsv);
CREATE INDEX ix_kb_chunks_filter ON kb_chunks (crop, disease);
CREATE INDEX ix_kb_chunks_source ON kb_chunks (source_id);

CREATE TABLE kb_versions (
  version      text PRIMARY KEY CHECK (version ~ '^[0-9a-f]{64}$'),
  chunk_count  integer NOT NULL CHECK (chunk_count >= 0),
  embedded     integer NOT NULL CHECK (embedded >= 0 AND embedded <= chunk_count),
  embedder     text CHECK (embedder IS NULL OR embedder ~ '^[0-9a-f]{64}$'),
  created_at   timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ix_kb_versions_time ON kb_versions (created_at DESC);

CREATE TRIGGER kb_documents_touch BEFORE UPDATE ON kb_documents
  FOR EACH ROW EXECUTE FUNCTION touch_updated_at();
CREATE TRIGGER kb_chunks_touch BEFORE UPDATE ON kb_chunks
  FOR EACH ROW EXECUTE FUNCTION touch_updated_at();
"""

RLS_SQL = """
ALTER TABLE kb_documents ENABLE ROW LEVEL SECURITY;
ALTER TABLE kb_documents FORCE ROW LEVEL SECURITY;
ALTER TABLE kb_chunks ENABLE ROW LEVEL SECURITY;
ALTER TABLE kb_chunks FORCE ROW LEVEL SECURITY;
ALTER TABLE kb_versions ENABLE ROW LEVEL SECURITY;
ALTER TABLE kb_versions FORCE ROW LEVEL SECURITY;

-- The KB is shared by both tenants, so only a REAL-tenant admin or the system may change it: a
-- demo admin (db role 'admin', tenant 'demo') must never alter what real farmers are told.
CREATE OR REPLACE FUNCTION kb_editor() RETURNS boolean LANGUAGE sql STABLE
  SET search_path = pg_catalog, public
  AS $$ SELECT is_system() OR (is_admin() AND COALESCE(app_tenant() = 'real', false)) $$;

-- documents: everyone sees active ones (citations show title/publisher/link); editors see all
CREATE POLICY kb_documents_select ON kb_documents FOR SELECT TO cg_app, cg_worker
  USING (status = 'active' OR kb_editor());
CREATE POLICY kb_documents_write ON kb_documents FOR ALL TO cg_app, cg_worker
  USING (kb_editor()) WITH CHECK (kb_editor());

-- chunks: only those of active documents, except for editors (retired = never cited)
CREATE POLICY kb_chunks_select ON kb_chunks FOR SELECT TO cg_app, cg_worker
  USING (kb_editor() OR EXISTS (
    SELECT 1 FROM kb_documents d WHERE d.source_id = kb_chunks.source_id AND d.status = 'active'));
CREATE POLICY kb_chunks_write ON kb_chunks FOR ALL TO cg_app, cg_worker
  USING (kb_editor()) WITH CHECK (kb_editor());

CREATE POLICY kb_versions_select ON kb_versions FOR SELECT TO cg_app, cg_worker USING (true);
CREATE POLICY kb_versions_insert ON kb_versions FOR INSERT TO cg_app, cg_worker
  WITH CHECK (kb_editor());
"""

GRANTS_SQL = """
GRANT SELECT, INSERT, UPDATE, DELETE ON kb_documents, kb_chunks TO cg_app, cg_worker;
GRANT SELECT, INSERT ON kb_versions TO cg_app, cg_worker;
DO $$
DECLARE r text;
BEGIN
  FOREACH r IN ARRAY ARRAY['anon', 'authenticated'] LOOP
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = r) THEN
      EXECUTE format('REVOKE ALL ON kb_documents, kb_chunks, kb_versions FROM %I', r);
    END IF;
  END LOOP;
END $$;
"""

DOWNGRADE_SQL = """
DROP TABLE IF EXISTS kb_versions CASCADE;
DROP TABLE IF EXISTS kb_chunks CASCADE;
DROP TABLE IF EXISTS kb_documents CASCADE;
DROP FUNCTION IF EXISTS kb_editor();
"""


def upgrade() -> None:
    for block in (TABLES_SQL, RLS_SQL, GRANTS_SQL):
        op.execute(block)


def downgrade() -> None:
    op.execute(DOWNGRADE_SQL)
