"""Tests d’intégration sur PostgreSQL/Redis/Neo4j réels avec un faux client Bluesky.

Ignorés si les services ne sont pas disponibles ; en CI, les services Docker
sont démarrés avant l’exécution de pytest.
"""

from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from neo4j import GraphDatabase

import src.collect.collector as collector
import redis
from src.api.app import app
from src.storage.db import COLLECT_LOCK_KEY, NEO4J_PASSWORD, NEO4J_URI, NEO4J_USER, REDIS_URL, migrate, pg_connect


def _services_up():
    try:
        with pg_connect() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT 1")
        redis.Redis.from_url(REDIS_URL).ping()
        with GraphDatabase.driver(NEO4J_URI, auth=(NEO4J_USER, NEO4J_PASSWORD)) as driver:
            with driver.session() as session:
                session.run("RETURN 1").single()
        migrate()
        return True
    except Exception:
        return False


pytestmark = pytest.mark.skipif(not _services_up(), reason="services PostgreSQL/Redis/Neo4j indisponibles")


class FakeBluesky:
    def __init__(self, fail_handle=None, fail_all=False):
        self.fail_handle = fail_handle
        self.fail_all = fail_all

    def profile(self, handle):
        if self.fail_all or handle == self.fail_handle:
            raise RuntimeError("boom")
        return {"did": "did:plc:" + handle.replace(".", "_"), "handle": handle, "displayName": handle}

    def follows(self, did, limit=100, cursor=None):
        return {"follows": []}

    def author_feed(self, did, cursor=None, limit=100):
        handle = did[len("did:plc:"):].replace("_", ".")
        post = {
            "uri": f"at://{did}/app.bsky.feed.post/p1",
            "author": {"did": did, "handle": handle},
            "record": {"createdAt": datetime.now(timezone.utc).isoformat(), "text": "Bonjour le monde"},
        }
        return {"feed": [{"post": post}]}

    def thread(self, uri, depth=1):
        reply = {
            "uri": "at://did:plc:replier/app.bsky.feed.post/r1",
            "author": {"did": "did:plc:replier", "handle": "replier.bsky.social"},
            "record": {
                "createdAt": datetime.now(timezone.utc).isoformat(),
                "text": "reply",
                "reply": {"parent": {"uri": uri}, "root": {"uri": uri}}},
        }
        return {"thread": {"replies": [{"post": reply}]}}


def _collect(monkeypatch, fail_handle=None, fail_all=False, force=False):
    monkeypatch.setattr(collector.time, "sleep", lambda *args: None)
    monkeypatch.setattr(collector, "BlueskyClient", lambda cache, use_cache=True: FakeBluesky(fail_handle, fail_all))
    return collector.collect(days=3, max_pages=1, max_threads=1, max_replies=2, force=force)


def _latest_run():
    with pg_connect() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT id, status, failed_seeds FROM collection_runs ORDER BY id DESC LIMIT 1")
            return cur.fetchone()


def test_collect_completed_cache_and_authors(monkeypatch):
    stats = _collect(monkeypatch, force=True)
    assert stats["failed_seeds"] == []
    _run_id, status, _failed = _latest_run()
    assert status == "completed"
    cached = _collect(monkeypatch)
    assert cached.get("cached") is True
    with pg_connect() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT did FROM nodes")
            node_dids = {row[0] for row in cur.fetchall()}
            cur.execute("SELECT source_did, target_did FROM edges")
            for source, target in cur.fetchall():
                assert source in node_dids
                assert target in node_dids
    assert "did:plc:replier" in node_dids


def test_partial_status_on_failed_seed(monkeypatch):
    stats = _collect(monkeypatch, fail_handle="jlmelenchon.bsky.social", force=True)
    assert stats["failed_seeds"] == ["jlmelenchon.bsky.social"]
    _run_id, status, failed_seeds = _latest_run()
    assert status == "partial"
    assert failed_seeds == ["jlmelenchon.bsky.social"]
    again = _collect(monkeypatch, fail_handle="jlmelenchon.bsky.social")
    assert not again.get("cached")


def test_sankey_api_contract(monkeypatch):
    _collect(monkeypatch, force=True)
    client = TestClient(app)
    response = client.get("/api/sankey", params={"from": "2020-01-01", "to": "2030-01-01"})
    assert response.status_code == 200
    payload = response.json()
    assert "labels" in payload and "links" in payload
    assert client.get("/api/sankey", params={"from": "not-a-date"}).status_code == 422


def test_total_failure_preserves_corpus(monkeypatch):
    _collect(monkeypatch, force=True)
    with pg_connect() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM nodes")
            before = cur.fetchone()[0]
    with pytest.raises(RuntimeError):
        _collect(monkeypatch, fail_all=True, force=True)
    _run_id, status, _failed = _latest_run()
    assert status == "failed"
    with pg_connect() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM nodes")
            after = cur.fetchone()[0]
            cur.execute("SELECT schema_name FROM information_schema.schemata WHERE schema_name LIKE 'staging_%'")
            leftover = cur.fetchall()
    assert after == before
    assert leftover == []


def test_seed_profile_not_overwritten_by_author_view():
    from src.collect.collector import upsert_node

    with pg_connect() as conn:
        with conn.cursor() as cur:
            upsert_node(cur, {"did": "did:plc:probe", "handle": "probe", "description": "bio complete"}, {"role": "candidat"})
            upsert_node(cur, {"did": "did:plc:probe", "handle": "probe"})
            cur.execute("SELECT description, raw ? 'description' FROM nodes WHERE did = 'did:plc:probe'")
            description, has_description = cur.fetchone()
            assert description == "bio complete"
            assert has_description is True
        conn.rollback()


def test_collect_refused_when_lock_held(monkeypatch):
    _collect(monkeypatch, force=True)
    with pg_connect() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT pg_try_advisory_lock(%s)", (COLLECT_LOCK_KEY,))
            assert cur.fetchone()[0]
            with pytest.raises(RuntimeError):
                _collect(monkeypatch, force=True)
