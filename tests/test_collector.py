from datetime import datetime, timedelta, timezone

import src.collect.collector as collector
from src.collect.collector import (
    BlueskyClient,
    cache_reusable,
    collect_seed,
    min_required_seeds,
    params_key,
    run_status,
    sanitize,
)


def test_params_key_stable_and_sensitive():
    seeds = [{"handle": "a.bsky.social"}]
    key = params_key(14, 10, 20, 50, seeds)
    assert key == params_key(14, 10, 20, 50, seeds)
    assert key != params_key(3, 10, 20, 50, seeds)
    assert key != params_key(14, 5, 20, 50, seeds)
    assert key != params_key(14, 10, 20, 50, [{"handle": "b.bsky.social"}])


def test_params_key_includes_window_start():
    seeds = [{"handle": "a.bsky.social"}]
    assert params_key(14, 10, 20, 50, seeds, "2026-12-18") == params_key(14, 10, 20, 50, seeds, "2026-12-18")
    assert params_key(14, 10, 20, 50, seeds, "2026-12-18") != params_key(14, 10, 20, 50, seeds, "2026-12-19")


def test_cache_reusable_only_for_latest_completed_same_key():
    key = "k"
    assert cache_reusable({"id": 1, "status": "completed", "params_key": key}, key)
    assert not cache_reusable({"id": 2, "status": "completed", "params_key": "autre"}, key)
    assert not cache_reusable({"id": 3, "status": "failed", "params_key": key}, key)
    assert not cache_reusable({"id": 4, "status": "running", "params_key": key}, key)
    assert not cache_reusable({"id": 5, "status": "partial", "params_key": key}, key)
    assert not cache_reusable(None, key)


def test_params_key_includes_analysis_version():
    seeds = [{"handle": "a.bsky.social"}]
    assert params_key(14, 10, 20, 50, seeds, None, "v1") != params_key(14, 10, 20, 50, seeds, None, "v2")


def test_params_key_includes_sentiment_config():
    seeds = [{"handle": "a.bsky.social"}]
    base = params_key(14, 10, 20, 50, seeds, None, "v1", "lexicon", "mistral-small-latest")
    assert base != params_key(14, 10, 20, 50, seeds, None, "v1", "llm", "mistral-small-latest")
    assert base != params_key(14, 10, 20, 50, seeds, None, "v1", "lexicon", "autre-modele")


def test_cache_reusable_respects_validity_duration():
    key = "k"
    recent = {"id": 1, "status": "completed", "params_key": key, "started_at": datetime.now(timezone.utc)}
    old = {"id": 1, "status": "completed", "params_key": key, "started_at": datetime.now(timezone.utc) - timedelta(hours=48)}
    assert cache_reusable(recent, key)
    assert not cache_reusable(old, key)


def test_run_status():
    assert run_status([]) == "completed"
    assert run_status(["seed.a"]) == "partial"
    assert run_status([], 1) == "partial"


def test_min_required_seeds():
    assert min_required_seeds(35, 0.9) == 32
    assert min_required_seeds(1, 0.9) == 1
    assert min_required_seeds(10, 0.5) == 5
    assert min_required_seeds(0, 0.9) == 1


def test_sanitize_removes_nul():
    assert sanitize("a\x00b") == "ab"
    assert sanitize({"text": "a\x00b", "nested": ["x\x00"]}) == {"text": "ab", "nested": ["x"]}


def _post(did, handle, uri, parent_uri=None, repost=False):
    record = {"createdAt": datetime.now(timezone.utc).isoformat(), "text": "test"}
    if parent_uri:
        record["reply"] = {"parent": {"uri": parent_uri}, "root": {"uri": parent_uri}}
    item = {"post": {"uri": uri, "author": {"did": did, "handle": handle, "displayName": handle}, "record": record}}
    if repost:
        item["reason"] = {"$type": "app.bsky.feed.defs#reasonRepost", "indexedAt": record["createdAt"]}
    return item


class _FakeCursor:
    def __init__(self):
        self.placeholder_nodes = []

    def execute(self, sql, params=None):
        if "INSERT INTO nodes (did)" in sql:
            self.placeholder_nodes.append(params[0])


class _FakeClient:
    def profile(self, handle):
        return {"did": "did:seed", "handle": handle, "displayName": "Seed"}

    def follows(self, did, limit=100, cursor=None):
        return {"follows": []}

    def author_feed(self, did, cursor=None):
        return {
            "feed": [
                _post("did:orig", "orig.bsky.social", "at://did:orig/app.bsky.feed.post/p1", repost=True),
                _post("did:seed", "seed.bsky.social", "at://did:seed/app.bsky.feed.post/p2", parent_uri="at://did:other/app.bsky.feed.post/p3"),
                _post("did:seed", "seed.bsky.social", "at://did:seed/app.bsky.feed.post/p4"),
            ]
        }

    def thread(self, uri, depth=1):
        return {"thread": {"replies": [_post("did:replier", "replier.bsky.social", "at://did:replier/app.bsky.feed.post/r1", parent_uri=uri)]}}


def test_collect_seed_upserts_interaction_authors(monkeypatch):
    nodes = {}
    edges = []

    def fake_upsert_node(cur, profile, seed=None):
        nodes[profile["did"]] = profile
        return profile["did"]

    monkeypatch.setattr(collector, "upsert_node", fake_upsert_node)
    monkeypatch.setattr(collector, "upsert_post", lambda cur, post: None)
    monkeypatch.setattr(collector, "upsert_edge", lambda cur, source, target, kind, ref, occurred_at=None: edges.append((source, target, kind)))

    cur = _FakeCursor()
    stats = {"posts": 0, "reposts": 0, "comments": 0}
    cutoff = datetime.now(timezone.utc) - timedelta(days=1)
    collect_seed(_FakeClient(), cur, {"handle": "seed.bsky.social"}, cutoff, 1, 1, 5, stats)

    assert "did:orig" in nodes
    assert "did:replier" in nodes
    assert "did:other" in cur.placeholder_nodes
    assert edges
    for source, target, _kind in edges:
        assert source in nodes or source in cur.placeholder_nodes
        assert target in nodes or target in cur.placeholder_nodes


def test_collect_seed_signals_truncations():
    class TruncClient:
        def profile(self, handle):
            return {"did": "did:seed", "handle": handle, "displayName": "Seed"}

        def follows(self, did, limit=100, cursor=None):
            return {"follows": []}

        def author_feed(self, did, cursor=None):
            return {
                "feed": [
                    _post("did:seed", "seed.bsky.social", "at://did:seed/app.bsky.feed.post/p1"),
                    _post("did:seed", "seed.bsky.social", "at://did:seed/app.bsky.feed.post/p2"),
                ],
                "cursor": "page2",
            }

        def thread(self, uri, depth=1):
            return {
                "thread": {
                    "replies": [
                        _post("did:replier", "replier.bsky.social", f"at://did:replier/app.bsky.feed.post/r{i}", parent_uri=uri)
                        for i in range(3)
                    ]
                }
            }

    stats = {"posts": 0, "reposts": 0, "comments": 0, "threads_failed": 0,
             "pages_truncated": 0, "threads_truncated": 0, "replies_truncated": 0, "follows_truncated": 0}
    cutoff = datetime.now(timezone.utc) - timedelta(days=1)
    collect_seed(TruncClient(), _FakeCursor(), {"handle": "seed.bsky.social"}, cutoff, 1, 1, 1, stats)

    assert stats["pages_truncated"] == 1
    assert stats["threads_truncated"] == 1
    assert stats["replies_truncated"] == 2


def test_bluesky_client_force_bypasses_cache(monkeypatch):
    import src.collect.collector as collector

    class FakeCache:
        def __init__(self):
            self.calls = []

        def get(self, key):
            self.calls.append(key)
            return None

        def setex(self, key, ttl, value):
            self.calls.append(key)

    class FakeResponse:
        def raise_for_status(self):
            pass

        def json(self):
            return {"text": "a\x00b"}

    class FakeSession:
        def __init__(self):
            self.headers = {}

        def get(self, *args, **kwargs):
            return FakeResponse()

    monkeypatch.setattr(collector.time, "sleep", lambda *args: None)
    cache = FakeCache()
    client = BlueskyClient(cache, use_cache=False)
    client.session = FakeSession()
    assert client.get("endpoint") == {"text": "ab"}
    assert cache.calls == []
