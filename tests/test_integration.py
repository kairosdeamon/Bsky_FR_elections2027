"""Tests d’intégration sur PostgreSQL/Redis/Neo4j réels avec un faux client Bluesky.

S’exécutent uniquement si INTEGRATION=1 est défini et si les services sont
disponibles. Ils utilisent une base de test dédiée (politoscope_test) pour ne
jamais toucher au corpus de développement.
"""

import os
from datetime import datetime, timedelta, timezone

import psycopg
import pytest
import redis
import requests
from fastapi.testclient import TestClient
from neo4j import GraphDatabase

import src.collect.collector as collector
import src.storage.db as db
from src.api.app import app
from src.storage.quality import run_checks
from src.storage.db import COLLECT_LOCK_KEY, NEO4J_PASSWORD, NEO4J_URI, NEO4J_USER, REDIS_URL, migrate, pg_connect

INTEGRATION_ENABLED = os.getenv("INTEGRATION") == "1"
TEST_DSN = os.getenv("TEST_PG_DSN", "postgresql://politoscope:local-dev-only@127.0.0.1:5432/politoscope_test")


def _services_up():
    try:
        with pg_connect() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT 1")
        redis.Redis.from_url(REDIS_URL).ping()
        if os.getenv("NEO4J_ENABLED") == "1":
            with GraphDatabase.driver(NEO4J_URI, auth=(NEO4J_USER, NEO4J_PASSWORD)) as driver:
                with driver.session() as session:
                    session.run("RETURN 1").single()
        return True
    except Exception:
        return False


pytestmark = pytest.mark.skipif(not INTEGRATION_ENABLED or not _services_up(), reason="INTEGRATION=1 et services requis")


@pytest.fixture(scope="module", autouse=True)
def dedicated_test_database():
    if not INTEGRATION_ENABLED:
        yield
        return
    admin_dsn = db.PG_DSN
    with psycopg.connect(admin_dsn, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT 1 FROM pg_database WHERE datname = 'politoscope_test'")
            if not cur.fetchone():
                cur.execute("CREATE DATABASE politoscope_test")
    db.PG_DSN = TEST_DSN
    migrate()
    yield
    db.PG_DSN = admin_dsn


class FakeBluesky:
    def __init__(self, fail_handle=None, fail_all=False, fail_threads=False):
        self.fail_handle = fail_handle
        self.fail_all = fail_all
        self.fail_threads = fail_threads

    def profile(self, handle):
        if self.fail_all or handle == self.fail_handle:
            raise RuntimeError("boom")
        return {
            "did": "did:plc:" + handle.replace(".", "_"),
            "handle": handle,
            "displayName": handle,
            "description": f"bio de {handle}",
            "followersCount": 10,
        }

    def follows(self, did, limit=100, cursor=None):
        follows = []
        for index in range(3):
            handle = f"follow{index}.bsky.social"
            follows.append({
                "did": "did:plc:" + handle.replace(".", "_"),
                "handle": handle,
                "displayName": f"Follow {index}",
            })
        return {"follows": follows}

    def author_feed(self, did, cursor=None, limit=100):
        handle = did[len("did:plc:"):].replace("_", ".")
        post = {
            "uri": f"at://{did}/app.bsky.feed.post/p1",
            "author": {"did": did, "handle": handle},
            "record": {"createdAt": datetime.now(timezone.utc).isoformat(), "text": "Bonjour le monde"},
        }
        old_post = {
            "uri": "at://did:plc:external/app.bsky.feed.post/old",
            "author": {"did": "did:plc:external", "handle": "external.bsky.social"},
            "record": {
                "createdAt": (datetime.now(timezone.utc) - timedelta(days=400)).isoformat(),
                "text": "ancien post",
            },
        }
        repost = {
            "post": old_post,
            "reason": {
                "$type": "app.bsky.feed.defs#reasonRepost",
                "indexedAt": datetime.now(timezone.utc).isoformat(),
            },
        }
        return {"feed": [{"post": post}, repost]}

    def thread(self, uri, depth=1):
        if self.fail_threads:
            raise requests.ConnectionError("thread boom")
        reply = {
            "uri": "at://did:plc:replier/app.bsky.feed.post/r1",
            "author": {"did": "did:plc:replier", "handle": "replier.bsky.social"},
            "record": {
                "createdAt": datetime.now(timezone.utc).isoformat(),
                "text": "reply",
                "reply": {"parent": {"uri": uri}, "root": {"uri": uri}}},
        }
        return {"thread": {"replies": [{"post": reply}]}}


def _collect(monkeypatch, fail_handle=None, fail_all=False, fail_threads=False, force=False):
    monkeypatch.setattr(collector.time, "sleep", lambda *args: None)
    monkeypatch.setattr(collector, "BlueskyClient", lambda cache, use_cache=True: FakeBluesky(fail_handle, fail_all, fail_threads))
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


def test_failed_threads_mark_partial(monkeypatch):
    stats = _collect(monkeypatch, fail_threads=True, force=True)
    assert stats["threads_failed"] > 0
    _run_id, status, _failed = _latest_run()
    assert status == "partial"


def test_sankey_api_contract(monkeypatch):
    _collect(monkeypatch, force=True)
    client = TestClient(app)
    response = client.get("/api/sankey", params={"from": "2020-01-01", "to": "2030-01-01"})
    assert response.status_code == 200
    payload = response.json()
    assert "labels" in payload and "links" in payload
    assert "matrix" in payload and "labels" in payload["matrix"] and "values" in payload["matrix"]
    for link in payload["links"]:
        assert link["value"] == link["comments"] + link["reposts"]
    assert client.get("/api/sankey", params={"from": "not-a-date"}).status_code == 422


def test_indicators_extended_and_node_sentiment_source(monkeypatch):
    _collect(monkeypatch, force=True)
    client = TestClient(app)
    response = client.get("/api/indicators")
    assert response.status_code == 200
    payload = response.json()
    assert payload["contents_by_kind"]
    assert payload["candidates_total"] == 15
    assert payload["seeds_reliable"] <= payload["seeds"]
    assert payload["communities_detail"]
    assert payload["modularity"] is not None
    assert payload["sentiment_by_community"]
    assert payload["last_run"]["status"] in {"completed", "partial"}
    did = client.get("/api/graph").json()["nodes"][0]["did"]
    detail = client.get(f"/api/nodes/{did}").json()
    assert detail["sentiment"]["sources"]


def test_timeline_api_series(monkeypatch):
    _collect(monkeypatch, force=True)
    client = TestClient(app)
    response = client.get("/api/timeline")
    assert response.status_code == 200
    payload = response.json()
    assert payload["dates"]
    assert payload["series"]
    for entry in payload["series"]:
        assert len(entry["values"]) == len(payload["dates"])
        assert len(entry["details"]) == len(payload["dates"])
        assert entry["label"]
    assert any(value > 0 for entry in payload["series"] for value in entry["values"])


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


def test_repost_edge_occurred_at_uses_repost_date(monkeypatch):
    _collect(monkeypatch, force=True)
    with pg_connect() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT occurred_at FROM edges WHERE kind = 'repost'")
            rows = cur.fetchall()
            assert rows
            for (occurred_at,) in rows:
                assert occurred_at is not None
                assert occurred_at > datetime.now(timezone.utc) - timedelta(days=1)
            cur.execute("SELECT created_at FROM posts WHERE uri = 'at://did:plc:external/app.bsky.feed.post/old'")
            old = cur.fetchone()
            assert old and old[0] < datetime.now(timezone.utc) - timedelta(days=300)


def test_check_quality_passes_after_collect(monkeypatch):
    _collect(monkeypatch, force=True)
    _collect(monkeypatch, force=True)
    results = run_checks()
    failures = [r for r in results if r["severity"] == "blocking" and not r["ok"]]
    assert failures == [], failures


def test_check_quality_detects_future_date_and_missing_score(monkeypatch):
    _collect(monkeypatch, force=True)
    with pg_connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE posts SET created_at = now() + interval '1 day', sentiment_score = NULL
                WHERE uri = (SELECT uri FROM posts ORDER BY uri LIMIT 1)
                """
            )
            results = run_checks(cur=cur)
        conn.rollback()
    by_control = {r["control"]: r for r in results}
    assert by_control["future_dates"]["severity"] == "blocking"
    assert by_control["future_dates"]["ok"] is False
    assert by_control["contents_without_score"]["ok"] is False


def test_graph_communities_named_by_main_seed(monkeypatch):
    _collect(monkeypatch, force=True)
    client = TestClient(app)
    response = client.get("/api/graph")
    assert response.status_code == 200
    payload = response.json()
    communities = payload.get("communities") or []
    assert communities
    labels = {entry["label"] for entry in communities}
    assert any(label.endswith((".bsky.social", ".fr")) for label in labels)


def test_sankey_date_filter_has_effect(monkeypatch):
    """F1 : le curseur from/to doit filtrer réellement les flux (vrai serveur)."""
    _collect(monkeypatch, force=True)
    with pg_connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO nodes (did, handle, community, candidature_declaree) VALUES
                ('did:plc:qa_a', 'qa-a.bsky.social', 0, TRUE),
                ('did:plc:qa_b', 'qa-b.bsky.social', 1, FALSE)
                """
            )
            cur.execute(
                """
                INSERT INTO posts (uri, did, handle, created_at, kind, text, parent_uri,
                                   sentiment_score, sentiment_label, sentiment_source) VALUES
                ('at://did:plc:qa_a/app.bsky.feed.post/orig', 'did:plc:qa_a', 'qa-a.bsky.social',
                 now(), 'post', 'original', NULL, 0.0, 'neutral', 'lexicon'),
                ('at://did:plc:qa_b/app.bsky.feed.post/qa1', 'did:plc:qa_b', 'qa-b.bsky.social',
                 now(), 'comment', 'reply', 'at://did:plc:qa_a/app.bsky.feed.post/orig',
                 0.0, 'neutral', 'lexicon')
                """
            )
            cur.execute(
                """
                INSERT INTO edges (source_did, target_did, kind, ref_uri, occurred_at) VALUES
                ('did:plc:qa_b', 'did:plc:qa_a', 'reply',
                 'at://did:plc:qa_b/app.bsky.feed.post/qa1', now())
                """
            )
        conn.commit()
    client = TestClient(app)
    wide = client.get("/api/sankey", params={"from": "2020-01-01", "to": "2030-01-01"})
    assert wide.status_code == 200
    assert wide.json()["links"] != [], "un flux de test doit être visible sur la plage large"
    narrow = client.get("/api/sankey", params={"from": "2030-01-01", "to": "2030-01-02"})
    assert narrow.status_code == 200
    assert narrow.json()["links"] == [], "la plage sans activité doit retourner zéro lien"
    unfiltered = client.get("/api/sankey")
    assert unfiltered.status_code == 200
    assert unfiltered.json()["links"] == wide.json()["links"]


def _seed_snapshot(cur, did):
    cur.execute(
        "SELECT is_seed, party, role, candidature_declaree, description FROM nodes WHERE did = %s",
        (did,),
    )
    identity = cur.fetchone()
    cur.execute("SELECT count(*) FROM posts WHERE did = %s", (did,))
    posts = cur.fetchone()[0]
    cur.execute("SELECT count(*) FROM edges WHERE source_did = %s OR target_did = %s", (did, did))
    edges = cur.fetchone()[0]
    cur.execute(
        "SELECT count(*) FROM posts p JOIN posts parent ON p.parent_uri = parent.uri WHERE parent.did = %s",
        (did,),
    )
    replies = cur.fetchone()[0]
    return identity, posts, edges, replies


def test_partial_collection_preserves_failed_seed(monkeypatch):
    """B1 : un seed en panne lors d'un run partial conserve identité, posts et arêtes."""
    _collect(monkeypatch, force=True)
    handle = "delphinebatho.bsky.social"
    with pg_connect() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT did FROM nodes WHERE handle = %s", (handle,))
            did = cur.fetchone()[0]
            before = _seed_snapshot(cur, did)
            cur.execute("SELECT count(*) FROM nodes WHERE is_seed")
            seeds_before = cur.fetchone()[0]
    _collect(monkeypatch, fail_handle=handle, force=True)
    _run_id, status, failed = _latest_run()
    assert status == "partial"
    assert failed == [handle]
    with pg_connect() as conn:
        with conn.cursor() as cur:
            after = _seed_snapshot(cur, did)
            assert after == before, f"données du seed en échec perdues : {before} -> {after}"
            cur.execute("SELECT count(*) FROM nodes WHERE is_seed")
            assert cur.fetchone()[0] == seeds_before
    results = run_checks()
    failures = [r for r in results if r["severity"] == "blocking" and not r["ok"]]
    assert failures == [], failures


def test_check_quality_detects_failed_seed_loss(monkeypatch):
    _collect(monkeypatch, force=True)
    handle = "delphinebatho.bsky.social"
    _collect(monkeypatch, fail_handle=handle, force=True)
    with pg_connect() as conn:
        with conn.cursor() as cur:
            cur.execute("UPDATE nodes SET is_seed = FALSE WHERE handle = %s", (handle,))
            results = run_checks(cur=cur)
        conn.rollback()
    by_control = {r["control"]: r for r in results}
    assert by_control["failed_seeds_preserved"]["ok"] is False


def test_excluded_dids_purged_from_corpus(monkeypatch):
    """B2 : EXCLUDED_DIDS purge nœuds, posts et arêtes des comptes exclus."""
    monkeypatch.setenv("EXCLUDED_DIDS", "did:plc:external")
    _collect(monkeypatch, force=True)
    with pg_connect() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM nodes WHERE did = 'did:plc:external'")
            assert cur.fetchone()[0] == 0
            cur.execute("SELECT count(*) FROM posts WHERE did = 'did:plc:external'")
            assert cur.fetchone()[0] == 0
            cur.execute(
                """
                SELECT count(*) FROM edges
                WHERE source_did = 'did:plc:external' OR target_did = 'did:plc:external'
                   OR split_part(ref_uri, '/', 3) = 'did:plc:external'
                """
            )
            assert cur.fetchone()[0] == 0
    results = run_checks()
    assert [r for r in results if r["severity"] == "blocking" and not r["ok"]] == []


def test_excluded_handles_purged_for_third_parties(monkeypatch):
    """B2 : EXCLUDED_HANDLES s'applique aussi aux comptes tiers (résolution en DID)."""
    monkeypatch.setenv("EXCLUDED_HANDLES", "follow0.bsky.social")
    _collect(monkeypatch, force=True)
    with pg_connect() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT did FROM nodes WHERE handle = 'follow0.bsky.social'")
            assert cur.fetchone() is None
            cur.execute(
                """
                SELECT count(*) FROM edges e
                LEFT JOIN nodes s ON s.did = e.source_did
                LEFT JOIN nodes t ON t.did = e.target_did
                WHERE s.handle = 'follow0.bsky.social' OR t.handle = 'follow0.bsky.social'
                """
            )
            assert cur.fetchone()[0] == 0
    results = run_checks()
    assert [r for r in results if r["severity"] == "blocking" and not r["ok"]] == []


def test_check_quality_detects_excluded_rows(monkeypatch):
    monkeypatch.setenv("EXCLUDED_DIDS", "did:plc:external")
    _collect(monkeypatch, force=True)
    with pg_connect() as conn:
        with conn.cursor() as cur:
            cur.execute("INSERT INTO nodes (did, handle) VALUES ('did:plc:external', 'external.bsky.social')")
            results = run_checks(cur=cur)
        conn.rollback()
    by_control = {r["control"]: r for r in results}
    assert by_control["rgpd_exclusions"]["ok"] is False


def test_jetstream_ignores_excluded_author_and_target(monkeypatch):
    """B2 : Jetstream ignore l'auteur exclu et ne crée pas d'arête vers une cible exclue."""
    _collect(monkeypatch, force=True)
    from src.collect.jetstream import store_message

    excluded = "did:plc:excluded"
    stats = {"posts": 0, "comments": 0}
    author_msg = {
        "did": excluded,
        "time_us": 1767225600000000,
        "kind": "commit",
        "commit": {
            "operation": "create",
            "collection": "app.bsky.feed.post",
            "rkey": "excluded1",
            "repo": excluded,
            "record": {"text": "exclu", "createdAt": "2026-01-01T00:00:00Z"},
        },
    }
    reply_msg = {
        "did": "did:plc:normal",
        "time_us": 1767225600000000,
        "kind": "commit",
        "commit": {
            "operation": "create",
            "collection": "app.bsky.feed.post",
            "rkey": "normal1",
            "repo": "did:plc:normal",
            "record": {
                "text": "réponse",
                "createdAt": "2026-01-01T00:00:00Z",
                "reply": {
                    "parent": {"uri": "at://did:plc:excluded/app.bsky.feed.post/x"},
                    "root": {"uri": "at://did:plc:excluded/app.bsky.feed.post/x"},
                },
            },
        },
    }
    with pg_connect() as conn:
        with conn.cursor() as cur:
            store_message(cur, author_msg, stats, excluded_dids={excluded})
            store_message(cur, reply_msg, stats, excluded_dids={excluded})
        conn.commit()
    with pg_connect() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM posts WHERE did = %s", (excluded,))
            assert cur.fetchone()[0] == 0
            cur.execute("SELECT count(*) FROM nodes WHERE did = %s", (excluded,))
            assert cur.fetchone()[0] == 0
            cur.execute("SELECT count(*) FROM edges WHERE source_did = %s OR target_did = %s", (excluded, excluded))
            assert cur.fetchone()[0] == 0
            cur.execute("SELECT count(*) FROM posts WHERE uri = 'at://did:plc:normal/app.bsky.feed.post/normal1'")
            assert cur.fetchone()[0] == 1


def test_collect_refused_when_lock_held(monkeypatch):
    _collect(monkeypatch, force=True)
    with pg_connect() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT pg_try_advisory_lock(%s)", (COLLECT_LOCK_KEY,))
            assert cur.fetchone()[0]
            with pytest.raises(RuntimeError):
                _collect(monkeypatch, force=True)


def test_refused_collection_creates_no_run(monkeypatch):
    """M3 : une commande refusée (verrou détenu) ne crée aucun run et ne casse ni cache ni check-quality."""
    _collect(monkeypatch, force=True)
    with pg_connect() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT pg_try_advisory_lock(%s)", (COLLECT_LOCK_KEY,))
            assert cur.fetchone()[0]
            cur.execute("SELECT count(*) FROM collection_runs")
            runs_before = cur.fetchone()[0]
            with pytest.raises(RuntimeError):
                _collect(monkeypatch, force=True)
            cur.execute("SELECT count(*) FROM collection_runs")
            assert cur.fetchone()[0] == runs_before, "un run a été créé malgré le refus"
            cur.execute("SELECT status FROM collection_runs ORDER BY id DESC LIMIT 1")
            assert cur.fetchone()[0] == "completed"
    cached = _collect(monkeypatch)
    assert cached.get("cached") is True, "le cache a été invalidé par le refus"
    results = run_checks()
    assert [r for r in results if r["severity"] == "blocking" and not r["ok"]] == []


def test_jetstream_commits_on_silence(monkeypatch):
    """M2 : en flux calme (un message puis silence), le post est visible en moins de 6 s."""
    _collect(monkeypatch, force=True)
    import asyncio
    import json
    import time

    from src.collect import jetstream as jetstream_module

    message = {
        "did": "did:plc:js_test",
        "time_us": int(datetime.now(timezone.utc).timestamp() * 1_000_000),
        "kind": "commit",
        "commit": {
            "operation": "create",
            "collection": "app.bsky.feed.post",
            "rkey": "silence1",
            "repo": "did:plc:js_test",
            "record": {"text": "silence", "createdAt": datetime.now(timezone.utc).isoformat()},
        },
    }

    class FakeWS:
        def __init__(self):
            self.calls = 0

        async def recv(self):
            self.calls += 1
            if self.calls == 1:
                return json.dumps(message)
            await asyncio.sleep(3600)

    class FakeConnect:
        async def __aenter__(self):
            return FakeWS()

        async def __aexit__(self, *args):
            return False

    monkeypatch.setattr(jetstream_module.websockets, "connect", lambda url, max_size=None: FakeConnect())

    async def scenario():
        start = time.monotonic()
        with pg_connect() as conn:
            task = asyncio.create_task(
                jetstream_module.consume(["did:plc:js_test"], conn, {"posts": 0, "comments": 0}, 12)
            )
            visible_at = None
            while time.monotonic() - start < 10:
                await asyncio.sleep(0.5)
                with pg_connect() as peek:
                    with peek.cursor() as cur:
                        cur.execute("SELECT count(*) FROM posts WHERE uri LIKE '%silence1%'")
                        if cur.fetchone()[0] > 0:
                            visible_at = time.monotonic() - start
                            break
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
        return visible_at

    visible_at = asyncio.run(scenario())
    assert visible_at is not None, "post Jetstream jamais visible en flux calme"
    assert visible_at < 6, f"commit trop tardif : {visible_at:.1f} s"


def test_batch_preserves_jetstream_posts(monkeypatch):
    """M1 : un post Jetstream écrit entre deux lots survit au collect par lots suivant."""
    _collect(monkeypatch, force=True)
    from src.collect.jetstream import store_message

    seed_did = "did:plc:delphinebatho_bsky_social"
    message = {
        "did": seed_did,
        "time_us": int(datetime.now(timezone.utc).timestamp() * 1_000_000),
        "kind": "commit",
        "commit": {
            "operation": "create",
            "collection": "app.bsky.feed.post",
            "rkey": "jetstream1",
            "repo": seed_did,
            "record": {"text": "via jetstream", "createdAt": datetime.now(timezone.utc).isoformat()},
        },
    }
    with pg_connect() as conn:
        with conn.cursor() as cur:
            store_message(cur, message, {"posts": 0, "comments": 0})
        conn.commit()
    with pg_connect() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM posts WHERE uri LIKE '%jetstream1%'")
            assert cur.fetchone()[0] == 1
    _collect(monkeypatch, force=True)
    with pg_connect() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM posts WHERE uri LIKE '%jetstream1%'")
            assert cur.fetchone()[0] == 1, "le post Jetstream a été effacé par le lot"
            cur.execute("SELECT origin FROM posts WHERE uri LIKE '%jetstream1%'")
            assert cur.fetchone()[0] == "jetstream"
