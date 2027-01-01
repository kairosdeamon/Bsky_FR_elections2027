import argparse
import asyncio
import json
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlencode

import websockets

from collector import (
    BlueskyClient,
    did_from_uri,
    upsert_edge,
    upsert_node,
    upsert_post,
)
from db import (
    finish_collection_run,
    init_db,
    pg_cursor,
    redis_client,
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
    if commit.get("operation") != "create" or commit.get("collection") != POST_COLLECTION:
        return None
    repo = commit.get("repo") or message.get("did")
    rkey = commit.get("rkey")
    if not repo or not rkey:
        return None
    time_us = message.get("time_us")
    indexed_at = None
    if time_us:
        indexed_at = datetime.fromtimestamp(time_us / 1_000_000, tz=timezone.utc).isoformat()
    return {
        "uri": f"at://{repo}/{POST_COLLECTION}/{rkey}",
        "record": commit.get("record") or {},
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
    return post["author"]["did"], target, "reply", post["uri"]


def store_message(cur, message, stats, handle_lookup=None):
    post = post_from_message(message)
    if not post:
        return False
    if handle_lookup:
        handle = handle_lookup(post["author"]["did"])
        if handle:
            post["author"]["handle"] = handle
    upsert_post(cur, post)
    edge = reply_edge(post)
    if edge:
        upsert_edge(cur, *edge)
        stats["comments"] += 1
    else:
        stats["posts"] += 1
    return True


async def consume(wanted_dids, cur, stats, max_seconds, handle_lookup=None, cursor=None):
    deadline = time.monotonic() + max_seconds
    while time.monotonic() < deadline:
        url = subscribe_url(wanted_dids, cursor)
        try:
            async with websockets.connect(url, max_size=None) as ws:
                while True:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        return cursor
                    try:
                        raw = await asyncio.wait_for(ws.recv(), timeout=remaining)
                    except asyncio.TimeoutError:
                        return cursor
                    message = json.loads(raw)
                    cursor = message.get("time_us") or cursor
                    store_message(cur, message, stats, handle_lookup)
        except (websockets.WebSocketException, OSError) as exc:
            print(f"jetstream disconnected: {exc}; reconnecting")
            await asyncio.sleep(2)
    return cursor


def main():
    parser = argparse.ArgumentParser(description="Collecte temps reel Jetstream des posts des seeds")
    parser.add_argument("--seconds", type=int, default=60)
    args = parser.parse_args()

    init_db()
    seeds = json.loads(Path(__file__).with_name("seeds.json").read_text(encoding="utf-8"))
    cache = redis_client()
    client = BlueskyClient(cache)
    stats = {"posts": 0, "comments": 0}
    with pg_cursor() as cur:
        dids = []
        for seed in seeds:
            try:
                profile = client.profile(seed["handle"])
                dids.append(upsert_node(cur, profile, seed))
                print(f"seed ok: {seed['handle']}")
            except Exception as exc:
                print(f"seed failed: {seed['handle']}: {exc}")
        if not dids:
            raise SystemExit("no seed resolved")

        def handle_lookup(did):
            cur.execute("SELECT handle FROM nodes WHERE did = %s", (did,))
            row = cur.fetchone()
            return row[0] if row else None

        run_id = start_collection_run(days=None)
        try:
            asyncio.run(consume(dids, cur, stats, args.seconds, handle_lookup))
        except BaseException as exc:
            finish_collection_run(run_id, "failed", error=f"{type(exc).__name__}: {exc}")
            raise
        finish_collection_run(run_id, "completed", stats)
    print(json.dumps(stats, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
