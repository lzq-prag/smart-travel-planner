BEGIN;
ALTER TABLE cities ADD COLUMN center_lng numeric(9,6) CHECK(center_lng BETWEEN -180 AND 180);
ALTER TABLE cities ADD COLUMN center_lat numeric(9,6) CHECK(center_lat BETWEEN -90 AND 90);
ALTER TABLE cities ADD CONSTRAINT cities_center_pair CHECK((center_lng IS NULL)=(center_lat IS NULL));
COMMIT;
