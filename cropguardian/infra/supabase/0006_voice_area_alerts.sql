-- Crop Guardian: bring the hosted Supabase DB from 0005 to 0006 (voice agent `area_alerts` action).
-- Paste into Supabase Dashboard -> SQL Editor and Run ONCE, after 0005_voice.sql.
-- Mirrors backend/alembic/versions/0006_voice_area_alerts.py. The guard stops a wrong starting point.
BEGIN;
DO $$ BEGIN IF (SELECT version_num FROM alembic_version) <> '0005' THEN RAISE EXCEPTION 'expected alembic_version 0005'; END IF; END $$;
ALTER TABLE voice_turns DROP CONSTRAINT voice_turns_action_check;
ALTER TABLE voice_turns ADD CONSTRAINT voice_turns_action_check
  CHECK (action IS NULL OR action IN ('ask','advise','not_sure','escalate','out_of_scope','area_alerts'));
UPDATE alembic_version SET version_num = '0006';
COMMIT;
-- verify: SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conname = 'voice_turns_action_check';
