"""voice agent (plan.md P2): conversations, turns, voice_processing consent

Revision ID: 0005
Revises: 0004

Privacy (DECISIONS D-043, proposed): audio is never stored. A turn keeps the transcript ENCRYPTED by the
application (`transcript_enc`), the photo only as its SHA-256 (D-032), and nothing else personal.
Conversations expire after 30 days (`expires_at`) and are purged by a job; deleting a conversation
deletes its turns. Staff cannot read farmers' conversations: the policies have no staff branch.
"""

from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None

TABLES_SQL = """
CREATE TABLE voice_conversations (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id     text NOT NULL DEFAULT 'real' CHECK (tenant_id IN ('real','demo')),
  user_id       uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  scan_id       uuid REFERENCES scans(id) ON DELETE SET NULL,
  region_code   text NOT NULL CHECK (region_code ~ '^BD-[A-H]$'),
  status        text NOT NULL DEFAULT 'open' CHECK (status IN ('open','closed','escalated')),
  clarify_count integer NOT NULL DEFAULT 0 CHECK (clarify_count BETWEEN 0 AND 2),
  synthetic     boolean NOT NULL DEFAULT false,
  created_at    timestamptz NOT NULL DEFAULT now(),
  updated_at    timestamptz NOT NULL DEFAULT now(),
  expires_at    timestamptz NOT NULL DEFAULT now() + interval '30 days',
  CHECK (expires_at > created_at),
  -- target of the composite FK below: a turn can only belong to its own user's conversation
  CONSTRAINT uq_voice_conv_owner UNIQUE (id, user_id)
);
CREATE INDEX ix_voice_conv_user ON voice_conversations (user_id, created_at DESC);
CREATE INDEX ix_voice_conv_expiry ON voice_conversations (expires_at);

CREATE TABLE voice_turns (
  id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  conversation_id  uuid NOT NULL,
  tenant_id        text NOT NULL DEFAULT 'real' CHECK (tenant_id IN ('real','demo')),
  user_id          uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  idempotency_key  text NOT NULL CHECK (char_length(idempotency_key) BETWEEN 8 AND 80),
  input_kind       text NOT NULL CHECK (input_kind IN ('audio','text','answer')),
  transcript_enc   text CHECK (transcript_enc IS NULL OR char_length(transcript_enc) <= 8000),
  stt_source       text CHECK (stt_source IS NULL OR stt_source IN ('server','browser')),
  stt_confidence   real CHECK (stt_confidence IS NULL OR stt_confidence BETWEEN 0 AND 1),
  image_sha256     text CHECK (image_sha256 IS NULL OR image_sha256 ~ '^[0-9a-f]{64}$'),
  scan_id          uuid REFERENCES scans(id) ON DELETE SET NULL,
  answer_option_id text CHECK (answer_option_id IS NULL OR answer_option_id ~ '^[a-z0-9_]{1,40}$'),
  status           text NOT NULL DEFAULT 'queued'
                     CHECK (status IN ('queued','processing','done','failed')),
  action           text CHECK (action IS NULL OR action IN
                     ('ask','advise','not_sure','escalate','out_of_scope','area_alerts')),
  question_id      text CHECK (question_id IS NULL OR question_id ~ '^[a-z0-9_]{1,40}$'),
  reply            jsonb NOT NULL DEFAULT '{}',
  citations        text[] NOT NULL DEFAULT '{}',
  error_code       text CHECK (error_code IS NULL OR error_code ~ '^[a-z0-9_]{2,40}$'),
  model            text CHECK (model IS NULL OR char_length(model) <= 120),
  prompt_version   text CHECK (prompt_version IS NULL OR char_length(prompt_version) <= 40),
  latency_ms       integer CHECK (latency_ms IS NULL OR latency_ms BETWEEN 0 AND 600000),
  synthetic        boolean NOT NULL DEFAULT false,
  created_at       timestamptz NOT NULL DEFAULT now(),
  updated_at       timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT uq_voice_turns_user_idem UNIQUE (user_id, idempotency_key),
  CONSTRAINT fk_voice_turns_conversation FOREIGN KEY (conversation_id, user_id)
    REFERENCES voice_conversations (id, user_id) ON DELETE CASCADE,
  -- a finished turn always says what the agent did; a failed one always says why
  CHECK (status <> 'done' OR action IS NOT NULL),
  CHECK (status <> 'failed' OR error_code IS NOT NULL),
  -- an answer turn names the option; an audio/text turn does not
  CHECK ((input_kind = 'answer') = (answer_option_id IS NOT NULL))
);
CREATE INDEX ix_voice_turns_conv ON voice_turns (conversation_id, created_at);

ALTER TABLE consents DROP CONSTRAINT consents_purpose_check;
ALTER TABLE consents ADD CONSTRAINT consents_purpose_check
  CHECK (purpose IN ('service','training_use','push_alerts','voice_processing'));
"""

RLS_SQL = """
ALTER TABLE voice_conversations ENABLE ROW LEVEL SECURITY;
ALTER TABLE voice_conversations FORCE ROW LEVEL SECURITY;
ALTER TABLE voice_turns ENABLE ROW LEVEL SECURITY;
ALTER TABLE voice_turns FORCE ROW LEVEL SECURITY;

-- Only the farmer (or SYSTEM, i.e. the job) reads, creates and deletes; only SYSTEM updates.
-- A linked scan must be the farmer's own. No staff branch: reviewers never read conversations.
CREATE POLICY voice_conv_select ON voice_conversations FOR SELECT TO cg_app, cg_worker
  USING (is_system() OR (tenant_id = app_tenant() AND user_id::text = app_uid()));
CREATE POLICY voice_conv_insert ON voice_conversations FOR INSERT TO cg_app, cg_worker
  WITH CHECK (is_system() OR (tenant_id = app_tenant() AND user_id::text = app_uid()
    AND (scan_id IS NULL OR EXISTS (SELECT 1 FROM scans s WHERE s.id = scan_id
                                    AND s.user_id = voice_conversations.user_id))));
CREATE POLICY voice_conv_update ON voice_conversations FOR UPDATE TO cg_app, cg_worker
  USING (is_system()) WITH CHECK (is_system());
CREATE POLICY voice_conv_delete ON voice_conversations FOR DELETE TO cg_app, cg_worker
  USING (is_system() OR (tenant_id = app_tenant() AND user_id::text = app_uid()));

CREATE POLICY voice_turns_select ON voice_turns FOR SELECT TO cg_app, cg_worker
  USING (is_system() OR (tenant_id = app_tenant() AND user_id::text = app_uid()));
CREATE POLICY voice_turns_insert ON voice_turns FOR INSERT TO cg_app, cg_worker
  WITH CHECK (is_system() OR (tenant_id = app_tenant() AND user_id::text = app_uid()
    AND (scan_id IS NULL OR EXISTS (SELECT 1 FROM scans s WHERE s.id = scan_id
                                    AND s.user_id = voice_turns.user_id))));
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
-- consents is FORCE RLS with no policy for the migrator: delete as the worker in SYSTEM context,
-- otherwise the DELETE silently removes nothing and the old CHECK below cannot be restored
SET LOCAL ROLE cg_worker;
SELECT set_config('app.role', 'system', true);
DELETE FROM consents WHERE purpose = 'voice_processing';
RESET ROLE;
ALTER TABLE consents DROP CONSTRAINT consents_purpose_check;
ALTER TABLE consents ADD CONSTRAINT consents_purpose_check
  CHECK (purpose IN ('service','training_use','push_alerts'));
"""


def upgrade() -> None:
    for block in (TABLES_SQL, RLS_SQL, GRANTS_SQL):
        op.execute(block)


def downgrade() -> None:
    op.execute(DOWNGRADE_SQL)
