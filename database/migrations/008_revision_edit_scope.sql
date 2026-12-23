BEGIN;

ALTER TABLE revisions ADD COLUMN edit_day_index integer
    CHECK (edit_day_index BETWEEN 1 AND 5);

COMMIT;
