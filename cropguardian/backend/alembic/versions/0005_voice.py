"""voice agent (phase 13, DECISIONS D-044): conversations, turns, voice consent purpose

Revision ID: 0005
Revises: 0004

Privacy: audio is never stored (it lives in memory until the speech-to-text call returns). A turn
keeps the transcript ENCRYPTED by the application (`transcript_enc`, AES-GCM with a purpose-bound
key), the photo's SHA-256 only, and the checked reply. Rows expire after VOICE_RETENTION_DAYS and are
removed with the conversation, or with the user (ON DELETE CASCADE). Only the farmer who owns a row
can read it: staff have no access to transcripts.
"""

from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None

TABLES_SQL = """
CREATE TABLE voice_conversations (
  id                 uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id          text NOT NULL DEFAULT 'real' CHECK (tenant_id IN ('real','demo')),
  user_id            uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  scan_id            uuid REFERENCES scans(id) ON DELETE SET NULL,
  region_code        text NOT NULL CHECK (region_code ~ '^BD-[A-H]$'),
  status             text NOT NULL DEFAULT 'open' CHECK (status IN ('open','closed','escalated')),
  clarify_count      integer NOT NULL DEFAULT 0 CHECK (clarify_count BETWEEN 0 AND 2),
  not_sure_count     integer NOT NULL DEFAULT 0 CHECK (not_sure_count BETWEEN 0 AND 20),
  asked_question_ids text[] NOT NULL DEFAULT '{}',
  disease            text CHECK (disease IS NULL OR disease ~ '^[a-z_]{2,40}$'),
  synthetic          boolean NOT NULL DEFAULT false,
  created_at         timestamptz NOT NULL DEFAULT now(),
  expires_at         timestamptz NOT NULL,
  CHECK (expires_at > created_at)
);
CREATE INDEX ix_voice_conv_user ON voice_conversations (user_id, created_at DESC);
CREATE INDEX ix_voice_conv_expiry ON voice_conversations (expires_at);

CREATE TABLE voice_turns (
  id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  conversation_id  uuid NOT NULL REFERENCES voice_conversations(id) ON DELETE CASCADE,
  tenant_id        text NOT NULL DEFAULT 'real' CHECK (tenant_id IN ('real','demo')),
  user_id          uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  seq              integer NOT NULL CHECK (seq BETWEEN 1 AND 200),
  idempotency_key  text NOT NULL CHECK (char_length(idempotency_key) BETWEEN 8 AND 80),
  input_kind       text NOT NULL CHECK (input_kind IN ('audio','text','answer')),
  has_audio        boolean NOT NULL DEFAULT false,
  image_sha256     text CHECK (image_sha256 IS NULL OR image_sha256 ~ '^[0-9a-f]{64}$'),
  answer_option_id text CHECK (answer_option_id IS NULL OR answer_option_id ~ '^[a-z0-9_.]{1,80}$'),
  transcript_enc   text CHECK (transcript_enc IS NULL OR char_length(transcript_enc) <= 8000),
  stt_confidence   real CHECK (stt_confidence IS NULL OR stt_confidence BETWEEN 0 AND 1),
  status           text NOT NULL DEFAULT 'queued'
                     CHECK (status IN ('queued','transcribed','done','failed')),
  action           text CHECK (action IS NULL OR action IN
                     ('ask','advise','not_sure','escalate','out_of_scope')),
  question_id      text CHECK (question_id IS NULL OR question_id ~ '^[a-z0-9_]{1,60}$'),
  scan_id          uuid REFERENCES scans(id) ON DELETE SET NULL,
  reply            jsonb NOT NULL DEFAULT '{}',
  citations        text[] NOT NULL DEFAULT '{}',
  error_code       text CHECK (error_code IS NULL OR error_code ~ '^[a-z_]{2,40}$'),
  model            text CHECK (model IS NULL OR char_length(model) <= 120),
  prompt_version   text CHECK (prompt_version IS NULL OR char_length(prompt_version) <= 40),
  latency_ms       integer CHECK (latency_ms IS NULL OR latency_ms BETWEEN 0 AND 600000),
  synthetic        boolean NOT NULL DEFAULT false,
  created_at       timestamptz NOT NULL DEFAULT now(),
  updated_at       timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT uq_voice_turns_user_idem UNIQUE (user_id, idempotency_key),
  CONSTRAINT uq_voice_turns_seq UNIQUE (conversation_id, seq),
  CHECK ((status = 'failed') = (error_code IS NOT NULL)),
  CHECK ((status = 'done') = (action IS NOT NULL))
);
CREATE INDEX ix_voice_turns_conv ON voice_turns (conversation_id, seq);
CREATE INDEX ix_voice_turns_pending ON voice_turns (created_at)
  WHERE status IN ('queued','transcribed');

-- consents: voice needs its own purpose (audio goes to an outside speech-to-text service)
ALTER TABLE consents DROP CONSTRAINT consents_purpose_check;
ALTER TABLE consents ADD CONSTRAINT consents_purpose_check
  CHECK (purpose IN ('service','training_use','push_alerts','voice_processing'));
"""

RLS_SQL = """
ALTER TABLE voice_conversations ENABLE ROW LEVEL SECURITY;
ALTER TABLE voice_conversations FORCE ROW LEVEL SECURITY;
ALTER TABLE voice_turns ENABLE ROW LEVEL SECURITY;
ALTER TABLE voice_turns FORCE ROW LEVEL SECURITY;

-- Only the owning farmer (same tenant) reads, creates and deletes; staff never see transcripts.
-- Processing (status, reply) is written by SYSTEM only.
CREATE POLICY voice_conv_select ON voice_conversations FOR SELECT TO cg_app, cg_worker
  USING (is_system() OR (tenant_id = app_tenant() AND user_id::text = app_uid()));
CREATE POLICY voice_conv_insert ON voice_conversations FOR INSERT TO cg_app, cg_worker
  WITH CHECK (is_system() OR (tenant_id = app_tenant() AND user_id::text = app_uid()));
CREATE POLICY voice_conv_update ON voice_conversations FOR UPDATE TO cg_app, cg_worker
  USING (is_system()) WITH CHECK (is_system());
CREATE POLICY voice_conv_delete ON voice_conversations FOR DELETE TO cg_app, cg_worker
  USING (is_system() OR (tenant_id = app_tenant() AND user_id::text = app_uid()));

CREATE POLICY voice_turns_select ON voice_turns FOR SELECT TO cg_app, cg_worker
  USING (is_system() OR (tenant_id = app_tenant() AND user_id::text = app_uid()));
CREATE POLICY voice_turns_insert ON voice_turns FOR INSERT TO cg_app, cg_worker
  WITH CHECK (is_system() OR (tenant_id = app_tenant() AND user_id::text = app_uid()));
CREATE POLICY voice_turns_update ON voice_turns FOR UPDATE TO cg_app, cg_worker
  USING (is_system()) WITH CHECK (is_system());
CREATE POLICY voice_turns_delete ON voice_turns FOR DELETE TO cg_app, cg_worker
  USING (is_system() OR (tenant_id = app_tenant() AND user_id::text = app_uid()));
"""

GRANTS_SQL = """
GRANT SELECT, INSERT, UPDATE, DELETE ON voice_conversations, voice_turns TO cg_app, cg_worker;
DO $$
DECLARE r text;
BEGIN
  FOREACH r IN ARRAY ARRAY['anon', 'authenticated'] LOOP
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = r) THEN
      EXECUTE format('REVOKE ALL ON voice_conversations, voice_turns FROM %I', r);
    END IF;
  END LOOP;
END $$;
"""

DOWNGRADE_SQL = """
DROP TABLE IF EXISTS voice_turns, voice_conversations CASCADE;
-- the migration role owns consents; FORCE RLS would hide the rows from it, so lift it briefly
ALTER TABLE consents NO FORCE ROW LEVEL SECURITY;
DELETE FROM consents WHERE purpose = 'voice_processing';
ALTER TABLE consents FORCE ROW LEVEL SECURITY;
ALTER TABLE consents DROP CONSTRAINT consents_purpose_check;
ALTER TABLE consents ADD CONSTRAINT consents_purpose_check
  CHECK (purpose IN ('service','training_use','push_alerts'));
"""


def upgrade() -> None:
    for block in (TABLES_SQL, RLS_SQL, GRANTS_SQL):
        op.execute(block)


def downgrade() -> None:
    op.execute(DOWNGRADE_SQL)
