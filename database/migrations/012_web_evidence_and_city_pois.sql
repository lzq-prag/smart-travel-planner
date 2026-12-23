BEGIN;
ALTER TABLE evidence DROP CONSTRAINT evidence_source_type_check;
ALTER TABLE evidence DROP CONSTRAINT evidence_source_ref;
ALTER TABLE evidence ADD CONSTRAINT evidence_source_type_check CHECK (source_type IN ('guide','map','estimate','web'));
ALTER TABLE evidence ADD CONSTRAINT evidence_source_ref CHECK (
    (source_type='guide' AND chunk_id IS NOT NULL) OR (source_type='map' AND poi_id IS NOT NULL)
    OR source_type IN ('estimate','web'));
ALTER TABLE pois DROP CONSTRAINT pois_provider_provider_poi_id_key;
ALTER TABLE pois ADD CONSTRAINT pois_provider_provider_poi_id_city_code_key UNIQUE(provider,provider_poi_id,city_code);
COMMIT;
