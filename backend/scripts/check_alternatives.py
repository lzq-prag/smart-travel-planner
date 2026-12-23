"""在 backend 目录运行 python -m scripts.check_alternatives，真实调用模型并清理临时数据。"""
import asyncio
from uuid import uuid4

import psycopg

from app import auth_store, security
from app.db import database_url
from app.services.alternatives import styles_for
from app.services.generation import run_generation
from scripts.check_generate import REQUEST


def main():
    username = "alt_" + uuid4().hex[:12]
    user = auth_store.create_user(username, security.hash_password(uuid4().hex))
    try:
        result = asyncio.run(run_generation(
            {"request": REQUEST, "alternatives": 2}, lambda _: None, str(user["id"])
        ))
        variants = result["variants"]
        print(f"variants={len(variants)}")
        assert len({v["itinerary_id"] for v in variants}) == 2
        with psycopg.connect(database_url()) as conn:
            for item, style in zip(variants, styles_for(2), strict=True):
                title, activities, budget = conn.execute(
                    """select i.title,
                              (select count(*) from activities where revision_id=r.id),
                              (select count(*) from budget_items where revision_id=r.id)
                       from itineraries i join revisions r on r.itinerary_id=i.id
                       where i.id=%s and r.id=%s and i.owner_user_id=%s
                         and i.status='draft' and r.status='candidate'""",
                    (item["itinerary_id"], item["revision_id"], user["id"]),
                ).fetchone()
                print(f"{title} | activities={activities} | budget_items={budget}")
                assert title.endswith(" · " + style["label"]) and activities and budget
    finally:
        auth_store.delete_user(username)
        print("已清理临时账号及行程")


if __name__ == "__main__":
    main()
