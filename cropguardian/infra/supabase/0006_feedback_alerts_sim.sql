-- Crop Guardian: bring the hosted Supabase DB from 0005 to 0006 (feedback, alert weather/templates,
-- in-app notifications, demo simulation; DECISIONS D-054, D-055).
-- Paste into Supabase Dashboard -> SQL Editor and Run ONCE, BEFORE deploying the API that needs it.
-- Generated from backend/alembic/versions/0006_feedback_alerts_sim.py; do not edit by hand.
-- Not safe to re-run (CREATE TABLE): the guard below stops a second run.
BEGIN;
DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM alembic_version WHERE version_num = '0005') THEN RAISE EXCEPTION 'database is not at 0005: apply 0005 first (or 0006 was already applied)'; END IF; END $$;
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
UPDATE alembic_version SET version_num = '0006';
COMMIT;
