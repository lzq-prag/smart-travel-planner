BEGIN;
ALTER TABLE jobs ADD COLUMN result_meta jsonb;
COMMIT;
