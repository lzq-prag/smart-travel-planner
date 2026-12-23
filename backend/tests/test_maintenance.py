from contextlib import nullcontext
from types import SimpleNamespace
from uuid import uuid4

import psycopg
import pytest

from app import maintenance
from app.db import database_url


@pytest.mark.parametrize("fmt,suffix", [("pdf", "pdf"), ("ics", "ics"), ("markdown", "md")])
def test_retention_prunes_only_expired_temporary_records(monkeypatch, tmp_path, fmt, suffix):
    try:
        conn = psycopg.connect(database_url(), connect_timeout=3)
    except psycopg.OperationalError:
        pytest.skip("PostgreSQL 不可用")
    with conn:
        # 在同一连接中走真实 SQL，临时表与开发库中的业务表隔离。
        conn.execute("""
            create temp table user_sessions (id integer, expires_at timestamptz);
            create temp table itineraries (id integer, status text, current_revision_id integer, updated_at timestamptz);
            create temp table revisions (id integer, itinerary_id integer, status text,
                                         parent_revision_id integer, created_at timestamptz);
            create temp table jobs (status text, input jsonb);
            create temp table exports (id uuid, revision_id integer, status text,
                                       format text, storage_key text, expires_at timestamptz);
            insert into user_sessions values (1, now() - interval '8 days'), (2, now());
            insert into itineraries values
                (1, 'draft', null, now() - interval '2 days'),
                (2, 'confirmed', 10, now() - interval '2 days'),
                (3, 'draft', null, now() - interval '2 days'),
                (4, 'draft', null, now());
            insert into revisions values
                (10, 2, 'confirmed', null, now() - interval '4 days'),
                (11, 2, 'candidate', 10, now() - interval '2 days'),
                (12, 2, 'candidate', 10, now() - interval '2 days'),
                (13, 2, 'candidate', 12, now());
            insert into jobs values ('running', '{"itinerary_id": "3"}');
        """)
        export_id = uuid4()
        key = f"{export_id}.{suffix}"
        file = tmp_path / key
        file.write_bytes(b"test")
        conn.execute(
            """insert into exports values (%s, 10, 'ready', %s, %s, now() - interval '1 day')""",
            (export_id, fmt, key),
        )
        monkeypatch.setattr(maintenance, "psycopg", SimpleNamespace(connect=lambda _: nullcontext(conn)))
        monkeypatch.setattr(maintenance, "resolve_path", lambda key: tmp_path / key)
        monkeypatch.setattr(maintenance, "prune_old_logs", lambda: 0)
        monkeypatch.setattr(maintenance, "log_event", lambda *args, **kwargs: None)

        counts = maintenance.prune_expired()
        assert counts == {"sessions": 1, "drafts": 1, "candidates": 1, "exports": 1, "logs": 0}
        assert conn.execute("select id from itineraries order by id").fetchall() == [(2,), (3,), (4,)]
        assert conn.execute("select id from revisions order by id").fetchall() == [(10,), (12,), (13,)]
        assert conn.execute("select status, storage_key from exports").fetchone() == ("expired", None)
        assert not file.exists()
