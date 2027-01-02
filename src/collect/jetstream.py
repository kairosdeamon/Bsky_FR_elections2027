import argparse
import asyncio
import json
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlencode

import websockets

from .collector import (
    BlueskyClient,
    SEEDS_PATH,
    analyse_and_store,
    did_from_uri,
    ensure_node,
    excluded_handles,
    process_sentiment_queue,
    publish_neo4j,
    resolve_excluded_dids,
    run_status,
    sanitize,
    upsert_edge,
    upsert_node,
    upsert_post,
)
from ..storage.db import (
    COLLECT_LOCK_KEY,
    finish_collection_run,
    get_jetstream_cursor,
    init_db,
    neo4j_driver,
    pg_connect,
    redis_client,
    set_jetstream_cursor,
    start_collection_run,
)

JETSTREAM_URL = "wss://jetstream2.bsky.app/subscribe"
POST_COLLECTION = "app.bsky.feed.post"


def subscribe_url(wanted_dids, cursor=None):
    params = [("wantedCollections", POST_COLLECTION)]
    for did in wanted_dids:
        params.append(("wantedDids", did))
    if cursor:
        params.append(("cursor", str(cursor)))
    return JETSTREAM_URL + "?" + urlencode(params)


def post_from_message(message):
    if message.get("kind") != "commit":
        return None
    commit = message.get("commit") or {}
    if commit.get("collection") != POST_COLLECTION:
        return None
    repo = commit.get("repo") or message.get("did")
    rkey = commit.get("rkey")
    if not repo or not rkey:
        return None
    uri = f"at://{repo}/{POST_COLLECTION}/{rkey}"
    operation = commit.get("operation")
    if operation == "delete":
        return {"uri": uri, "deleted": True}
    if operation not in {"create", "update"}:
        return None
    time_us = message.get("time_us")
    indexed_at = None
    if time_us:
        indexed_at = datetime.fromtimestamp(time_us / 1_000_000, tz=timezone.utc).isoformat()
    return {
        "uri": uri,
        "record": sanitize(commit.get("record") or {}),
        "author": {"did": repo},
        "indexedAt": indexed_at,
    }


def reply_edge(post):
    reply = (post.get("record") or {}).get("reply") or {}
    parent_uri = (reply.get("parent") or {}).get("uri")
    if not parent_uri:
        return None
    target = did_from_uri(parent_uri)
    if not target:
        return None
    occurred_at = None
    indexed_at = post.get("indexedAt")
    if indexed_at:
        occurred_at = datetime.fromisoformat(indexed_at)
    return post["author"]["did"], target, "reply", post["uri"], occurred_at


def store_message(cur, message, stats, handle_lookup=None, excluded_dids=None):
    post = post_from_message(message)
    if not post:
        return False
    if post.get("deleted"):
        cur.execute("DELETE FROM edges WHERE ref_uri = %s", (post["uri"],))
        cur.execute("DELETE FROM posts WHERE uri = %s", (post["uri"],))
        return True
    if excluded_dids and post["author"]["did"] in excluded_dids:
        return True
    if handle_lookup:
        handle = handle_lookup(post["author"]["did"])
        if handle:
            post["author"]["handle"] = handle
    ensure_node(cur, post["author"]["did"])
    upsert_post(cur, post)
    edge = reply_edge(post)
    if edge and not (excluded_dids and edge[1] in excluded_dids):
        ensure_node(cur, edge[1])
        upsert_edge(cur, *edge)
    if edge:
        stats["comments"] += 1
    else:
        stats["posts"] += 1
    return True


async def consume(wanted_dids, conn, stats, max_seconds, handle_lookup=None, cursor=None, excluded_dids=None):
    deadline = time.monotonic() + max_seconds
    cur = conn.cursor()
    pending = 0
    last_commit = time.monotonic()
    while time.monotonic() < deadline:
        url = subscribe_url(wanted_dids, cursor)
        try:
            async with websockets.connect(url, max_size=None) as ws:
                while True:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        conn.commit()
                        return cursor
                    try:
                        raw = await asyncio.wait_for(ws.recv(), timeout=remaining)
                    except asyncio.TimeoutError:
                        conn.commit()
                        return cursor
                    message = json.loads(raw)
                    cursor = message.get("time_us") or cursor
                    set_jetstream_cursor(cur, cursor)
                    if store_message(cur, message, stats, handle_lookup, excluded_dids):
                        pending += 1
                        if pending >= 100 or time.monotonic() - last_commit >= 5:
                            conn.commit()
                            pending = 0
                            last_commit = time.monotonic()
        except (websockets.WebSocketException, OSError) as exc:
            conn.commit()
            pending = 0
            last_commit = time.monotonic()
            print(f"jetstream disconnected: {exc}; reconnecting")
            await asyncio.sleep(2)
    conn.commit()
    return cursor


def finalize(cur, cache, stats):
    process_sentiment_queue(cur, cache)
    cur.execute(
        "SELECT did, handle, display_name, entity_type, party, role, is_seed FROM nodes"
    )
    nodes = [
        {
            "did": row[0],
            "handle": row[1],
            "display_name": row[2],
            "entity_type": row[3],
            "party": row[4],
            "role": row[5],
            "is_seed": row[6],
        }
        for row in cur.fetchall()
    ]
    cur.execute("SELECT source_did, target_did, kind, ref_uri FROM edges")
    edges = [
        {"source_did": row[0], "target_did": row[1], "kind": row[2], "ref_uri": row[3]}
        for row in cur.fetchall()
    ]
    node_community, metrics, modularity = analyse_and_store(cur, nodes, edges)
    stats["modularity"] = modularity
    cur.execute("SELECT count(*) FROM nodes")
    stats["nodes"] = cur.fetchone()[0]
    cur.execute("SELECT count(*) FROM edges")
    stats["edges"] = cur.fetchone()[0]
    cur.execute("SELECT count(*) FROM posts")
    stats["contents"] = cur.fetchone()[0]
    return nodes, edges, node_community, metrics


def main():
    parser = argparse.ArgumentParser(description="Collecte temps reel Jetstream des posts des seeds")
    parser.add_argument("--seconds", type=int, default=60)
    args = parser.parse_args()

    init_db()
    seeds = json.loads(SEEDS_PATH.read_text(encoding="utf-8"))
    seeds = [seed for seed in seeds if seed["handle"] not in excluded_handles()]
    cache = redis_client()
    client = BlueskyClient(cache)
    try:
        excluded = resolve_excluded_dids(client)
    except RuntimeError as exc:
        raise SystemExit(str(exc))
    stats = {"posts": 0, "comments": 0}
    failed_seeds = []
    with pg_connect() as conn:
        cur = conn.cursor()
        cur.execute("SELECT pg_try_advisory_lock(%s)", (COLLECT_LOCK_KEY,))
        if not cur.fetchone()[0]:
            raise SystemExit("une autre collecte ou un jetstream est en cours")
        dids = []
        for seed in seeds:
            try:
                profile = client.profile(seed["handle"])
                dids.append(upsert_node(cur, profile, seed))
                print(f"seed ok: {seed['handle']}")
            except Exception as exc:
                failed_seeds.append(seed["handle"])
                print(f"seed failed: {seed['handle']}: {exc}")
        if not dids:
            raise SystemExit("no seed resolved")
        conn.commit()

        def handle_lookup(did):
            cur.execute("SELECT handle FROM nodes WHERE did = %s", (did,))
            row = cur.fetchone()
            return row[0] if row else None

        run_id = start_collection_run(days=None)
        cursor = get_jetstream_cursor()
        try:
            asyncio.run(consume(dids, conn, stats, args.seconds, handle_lookup, cursor=cursor, excluded_dids=excluded))
            conn.commit()
            nodes, edges, node_community, metrics = finalize(cur, cache, stats)
            conn.commit()
        except BaseException as exc:
            finish_collection_run(run_id, "failed", error=f"{type(exc).__name__}: {exc}")
            raise
        try:
            with neo4j_driver() as driver:
                publish_neo4j(driver, nodes, edges, node_community, metrics)
        except Exception as exc:
            print(f"publication Neo4j en échec (ignorée) : {exc}")
        status = run_status(failed_seeds)
        stats["failed_seeds"] = failed_seeds
        finish_collection_run(run_id, status, stats, failed_seeds=failed_seeds)
    print(json.dumps(stats, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
