from src.collect.jetstream import post_from_message, reply_edge, store_message, subscribe_url

TIME_US = 1767225600000000


def make_message(record=None, operation="create", collection="app.bsky.feed.post", kind="commit"):
    return {
        "did": "did:plc:alice",
        "time_us": TIME_US,
        "kind": kind,
        "commit": {
            "operation": operation,
            "collection": collection,
            "rkey": "3lxyz",
            "repo": "did:plc:alice",
            "record": record if record is not None else {"text": "Bonjour le monde", "createdAt": "2026-01-01T00:00:00Z"},
        },
    }


class FakeCursor:
    def __init__(self):
        self.calls = []

    def execute(self, query, params=None):
        self.calls.append((query, params))


def test_post_from_message_commit():
    post = post_from_message(make_message())
    assert post["uri"] == "at://did:plc:alice/app.bsky.feed.post/3lxyz"
    assert post["author"] == {"did": "did:plc:alice"}
    assert post["record"]["text"] == "Bonjour le monde"
    assert post["indexedAt"].startswith("2026-01-01T00:00:00")


def test_post_from_message_ignores_other_messages():
    assert post_from_message(make_message(kind="identity")) is None
    assert post_from_message(make_message(collection="app.bsky.feed.repost")) is None
    assert post_from_message({"kind": "commit", "commit": {}}) is None


def test_post_from_message_delete_and_update():
    deleted = post_from_message(make_message(operation="delete"))
    assert deleted == {"uri": "at://did:plc:alice/app.bsky.feed.post/3lxyz", "deleted": True}
    updated = post_from_message(make_message(operation="update"))
    assert updated["uri"] == "at://did:plc:alice/app.bsky.feed.post/3lxyz"
    assert "deleted" not in updated


def test_reply_edge():
    record = {
        "text": "reply",
        "reply": {"parent": {"uri": "at://did:plc:bob/app.bsky.feed.post/abc"}},
    }
    post = post_from_message(make_message(record=record))
    edge = reply_edge(post)
    assert edge[:4] == (
        "did:plc:alice",
        "did:plc:bob",
        "reply",
        "at://did:plc:alice/app.bsky.feed.post/3lxyz",
    )
    assert edge[4] is not None
    assert reply_edge(post_from_message(make_message())) is None


def test_subscribe_url():
    url = subscribe_url(["did:plc:alice", "did:plc:bob"], cursor=TIME_US)
    assert url.startswith("wss://jetstream2.bsky.app/subscribe?")
    assert "wantedCollections=app.bsky.feed.post" in url
    assert "wantedDids=did%3Aplc%3Aalice" in url
    assert "wantedDids=did%3Aplc%3Abob" in url
    assert f"cursor={TIME_US}" in url
    assert "cursor=" not in subscribe_url(["did:plc:alice"])


def test_store_message_post_and_comment():
    cur = FakeCursor()
    stats = {"posts": 0, "comments": 0}
    assert store_message(cur, make_message(), stats, handle_lookup=lambda did: "alice.bsky.social")
    assert stats == {"posts": 1, "comments": 0}
    insert = next(call for call in cur.calls if "INSERT INTO posts" in call[0])
    assert insert[1][2] == "alice.bsky.social"

    record = {"text": "reply", "reply": {"parent": {"uri": "at://did:plc:bob/app.bsky.feed.post/abc"}}}
    assert store_message(cur, make_message(record=record), stats)
    assert stats == {"posts": 1, "comments": 1}
    edge = cur.calls[-1]
    assert "INSERT INTO edges" in edge[0]
    assert edge[1][:3] == ("did:plc:alice", "did:plc:bob", "reply")


def test_store_message_ensures_nodes_for_author_and_target():
    cur = FakeCursor()
    stats = {"posts": 0, "comments": 0}
    record = {"text": "reply", "reply": {"parent": {"uri": "at://did:plc:bob/app.bsky.feed.post/abc"}}}
    assert store_message(cur, make_message(record=record), stats)
    node_inserts = [call[1][0] for call in cur.calls if "INSERT INTO nodes (did)" in call[0]]
    assert "did:plc:alice" in node_inserts
    assert "did:plc:bob" in node_inserts


def test_store_message_delete():
    cur = FakeCursor()
    stats = {"posts": 0, "comments": 0}
    assert store_message(cur, make_message(operation="delete"), stats)
    queries = [call[0] for call in cur.calls]
    assert any("DELETE FROM edges" in query for query in queries)
    assert any("DELETE FROM posts" in query for query in queries)
    assert stats == {"posts": 0, "comments": 0}


def test_store_message_ignores_non_post():
    cur = FakeCursor()
    stats = {"posts": 0, "comments": 0}
    assert not store_message(cur, make_message(kind="identity"), stats)
    assert cur.calls == []
    assert stats == {"posts": 0, "comments": 0}
