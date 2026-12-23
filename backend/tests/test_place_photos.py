import asyncio

from app.services import place_photos


def test_optional_photo_lookup_failure_is_ignored(monkeypatch):
    def failed_lookup(ids):
        raise RuntimeError("photo lookup unavailable")

    monkeypatch.setattr(place_photos, "provider_ids_for", failed_lookup)
    asyncio.run(place_photos.enrich_photos(["poi"], None))
