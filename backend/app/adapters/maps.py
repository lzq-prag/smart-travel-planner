"""Map contract is independent of the model provider. No calls until keys arrive."""
from typing import Protocol
from pydantic import BaseModel, ConfigDict


class Place(BaseModel):
    model_config = ConfigDict(extra="forbid")
    poi_id: str
    city_code: str
    name: str
    address: str
    lng: float
    lat: float


class MapProvider(Protocol):
    async def search_places(self, city_code: str, query: str) -> list[Place]: ...
