"""advice feedback, alert weather/templates/fan-out marker, simulation runs (DECISIONS D-054, D-055)

Revision ID: 0006
Revises: 0005

- `advice_feedback`: the farmer's "was this helpful?" on one scan OR one voice turn (one per user
  per target; changing your mind updates it). Owner reads/writes; reviewers/admins of the same
  tenant read it (it holds no words, only yes/no and a fixed reason code).
- `outbreak_alerts`: `risk_band` + `weather` (Open-Meteo snapshot for the division, never a farm
  location), fixed-template `message_bn` / `message_en`, and `notified_at` (fan-out done once).
- `scans.sim_run`: rows made by the demo simulation (S1-S4); only ever on synthetic rows, so a run
  can be removed without touching anything else.
"""

from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None

TABLES_SQL = """
CREATE TABLE advice_feedback (
  id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id   text NOT NULL DEFAULT 'real' CHECK (tenant_id IN ('real','demo')),
  user_id     uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  scan_id     uuid REFERENCES scans(id) ON DELETE CASCADE,
  turn_id     uuid REFERENCES voice_turns(id) ON DELETE CASCADE,
  helpful     boolean NOT NULL,
  reason      text CHECK (reason IS NULL OR reason IN
                ('wrong_disease','unclear','not_practical','worked','other')),
  synthetic   boolean NOT NULL DEFAULT false,
  created_at  timestamptz NOT NULL DEFAULT now(),
  updated_at  timestamptz NOT NULL DEFAULT now(),
  CHECK ((scan_id IS NULL) <> (turn_id IS NULL)),
  CONSTRAINT uq_feedback_scan UNIQUE (user_id, scan_id),
  CONSTRAINT uq_feedback_turn UNIQUE (user_id, turn_id)
);
CREATE INDEX ix_feedback_tenant_time ON advice_feedback (tenant_id, created_at DESC);

ALTER TABLE outbreak_alerts
  ADD COLUMN risk_band   text NOT NULL DEFAULT 'unknown'
                         CHECK (risk_band IN ('low','medium','high','unknown')),
  ADD COLUMN weather     jsonb NOT NULL DEFAULT '{}',
  ADD COLUMN message_bn  text CHECK (message_bn IS NULL OR char_length(message_bn) <= 600),
  ADD COLUMN message_en  text CHECK (message_en IS NULL OR char_length(message_en) <= 600),
  ADD COLUMN notified_at timestamptz;

ALTER TABLE scans
  ADD COLUMN sim_run text CHECK (sim_run IS NULL OR sim_run ~ '^S[1-4]-[0-9a-f]{8}$'),
  ADD CONSTRAINT scans_sim_only_synthetic CHECK (sim_run IS NULL OR synthetic);
CREATE INDEX ix_scans_sim_run ON scans (sim_run) WHERE sim_run IS NOT NULL;
"""

RLS_SQL = """
ALTER TABLE advice_feedback ENABLE ROW LEVEL SECURITY;
ALTER TABLE advice_feedback FORCE ROW LEVEL SECURITY;

CREATE POLICY feedback_select ON advice_feedback FOR SELECT TO cg_app, cg_worker
  USING (is_system() OR (tenant_id = app_tenant()
         AND (user_id::text = app_uid() OR app_role() IN ('reviewer','admin'))));
CREATE POLICY feedback_insert ON advice_feedback FOR INSERT TO cg_app, cg_worker
  WITH CHECK (is_system() OR (tenant_id = app_tenant() AND user_id::text = app_uid()));
CREATE POLICY feedback_update ON advice_feedback FOR UPDATE TO cg_app, cg_worker
  USING (is_system() OR (tenant_id = app_tenant() AND user_id::text = app_uid()))
  WITH CHECK (is_system() OR (tenant_id = app_tenant() AND user_id::text = app_uid()));
CREATE POLICY feedback_delete ON advice_feedback FOR DELETE TO cg_app, cg_worker
  USING (is_system());
"""

GRANTS_SQL = """
GRANT SELECT, INSERT, UPDATE, DELETE ON advice_feedback TO cg_app, cg_worker;
DO $$
DECLARE r text;
BEGIN
  FOREACH r IN ARRAY ARRAY['anon', 'authenticated'] LOOP
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = r) THEN
      EXECUTE format('REVOKE ALL ON advice_feedback FROM %I', r);
    END IF;
  END LOOP;
END $$;
"""

DOWNGRADE_SQL = """
DROP TABLE IF EXISTS advice_feedback CASCADE;
DROP INDEX IF EXISTS ix_scans_sim_run;
-- simulation rows exist only for the demo; remove them before the column goes
ALTER TABLE scans NO FORCE ROW LEVEL SECURITY;
DELETE FROM scans WHERE sim_run IS NOT NULL;
ALTER TABLE scans FORCE ROW LEVEL SECURITY;
ALTER TABLE scans DROP CONSTRAINT IF EXISTS scans_sim_only_synthetic, DROP COLUMN IF EXISTS sim_run;
ALTER TABLE outbreak_alerts
  DROP COLUMN IF EXISTS risk_band, DROP COLUMN IF EXISTS weather,
  DROP COLUMN IF EXISTS message_bn, DROP COLUMN IF EXISTS message_en,
  DROP COLUMN IF EXISTS notified_at;
"""


def upgrade() -> None:
    for block in (TABLES_SQL, RLS_SQL, GRANTS_SQL):
        op.execute(block)


def downgrade() -> None:
    op.execute(DOWNGRADE_SQL)
