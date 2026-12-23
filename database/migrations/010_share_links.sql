BEGIN;

CREATE TABLE share_links (
    id uuid PRIMARY KEY,
    owner_user_id uuid NOT NULL REFERENCES users (id) ON DELETE CASCADE,
    itinerary_id uuid NOT NULL REFERENCES itineraries (id) ON DELETE CASCADE,
    revision_id uuid NOT NULL REFERENCES revisions (id) ON DELETE CASCADE,
    token text NOT NULL UNIQUE,
    expires_at timestamptz NOT NULL,
    revoked_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX share_links_itinerary ON share_links (owner_user_id, itinerary_id, created_at DESC);

COMMIT;
