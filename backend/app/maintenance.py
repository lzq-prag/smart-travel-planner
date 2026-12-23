"""定期回收超过保留期限的临时数据，由运维显式启用。"""
import psycopg

from app.db import database_url
from app.observability import log_event, prune_old_logs
from app.services.exporting import resolve_path

BATCH_SIZE = 100


def prune_expired() -> dict[str, int]:
    with psycopg.connect(database_url()) as conn, conn.cursor() as cur:
        cur.execute(
            """with expired as (
                   select id from user_sessions where expires_at < now() - interval '7 days'
                   order by expires_at limit %s for update skip locked
               )
               delete from user_sessions s using expired where s.id = expired.id""",
            (BATCH_SIZE,),
        )
        sessions = cur.rowcount
        cur.execute(
            """with expired as (
                   select i.id from itineraries i
                   where i.status = 'draft' and i.current_revision_id is null
                     and i.updated_at < now() - interval '24 hours'
                     and not exists (select 1 from revisions r
                                     where r.itinerary_id = i.id and r.status = 'confirmed')
                     and not exists (select 1 from jobs j where j.status in ('queued', 'running')
                                     and j.input ->> 'itinerary_id' = i.id::text)
                   order by i.updated_at limit %s for update of i skip locked
               )
               delete from itineraries i using expired where i.id = expired.id""",
            (BATCH_SIZE,),
        )
        drafts = cur.rowcount
        cur.execute(
            """with expired as (
                   select r.id from revisions r join itineraries i on i.id = r.itinerary_id
                   where r.status = 'candidate' and r.parent_revision_id is not null
                     and r.created_at < now() - interval '24 hours'
                     and i.current_revision_id is distinct from r.id
                     and not exists (select 1 from revisions child where child.parent_revision_id = r.id)
                     and not exists (select 1 from exports e where e.revision_id = r.id)
                     and not exists (select 1 from jobs j where j.status in ('queued', 'running')
                                     and j.input ->> 'base_revision_id' = r.id::text)
                   order by r.created_at limit %s for update of r, i skip locked
               )
               delete from revisions r using expired where r.id = expired.id""",
            (BATCH_SIZE,),
        )
        candidates = cur.rowcount
        cur.execute(
            """select id, format, storage_key from exports
               where expires_at <= now() and status in ('ready', 'expired', 'failed')
                 and storage_key is not null
               order by expires_at limit %s for update skip locked""",
            (BATCH_SIZE,),
        )
        exports = 0
        for export_id, fmt, key in cur.fetchall():
            extension = {"markdown": "md", "pdf": "pdf", "ics": "ics"}.get(fmt)
            if not extension or key != f"{export_id}.{extension}":
                log_event("retention_invalid_storage_key", export_id=str(export_id))
                continue
            try:
                resolve_path(key).unlink(missing_ok=True)
            except OSError:
                continue
            cur.execute("update exports set status = 'expired', storage_key = null where id = %s", (export_id,))
            exports += 1
    counts = {"sessions": sessions, "drafts": drafts, "candidates": candidates,
              "exports": exports, "logs": prune_old_logs()}
    log_event("retention", **counts)
    return counts
