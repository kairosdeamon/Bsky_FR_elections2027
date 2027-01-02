import argparse
import hashlib
import json
import math
import os
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import networkx as nx
import requests

from ..analysis.metrics import build_graph, community_metrics, layout_graph
from ..analysis.sentiment import SentimentQualifier
from ..storage.db import (
    NEO4J_ENABLED,
    collection_lock,
    completed_run_stats,
    finish_collection_run,
    init_db,
    init_neo4j,
    latest_collection_run,
    neo4j_driver,
    pg_connect,
    pg_cursor,
    redis_client,
    start_collection_run,
)

ROOT_DIR = Path(__file__).resolve().parents[2]
SEEDS_PATH = ROOT_DIR / "seeds.json"

API_BASE = "https://public.api.bsky.app/xrpc/"


def parse_datetime(value):
    if not value:
        return None
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def did_from_uri(uri):
    if not uri or not uri.startswith("at://"):
        return None
    return uri[5:].split("/", 1)[0]


def extract_link(record):
    embed = record.get("embed") or {}
    external = embed.get("external")
    if external:
        return external.get("uri")
    media = embed.get("media") or {}
    external = media.get("external")
    if external:
        return external.get("uri")
    return None


def sanitize(value):
    if isinstance(value, str):
        return value.replace("\x00", "")
    if isinstance(value, list):
        return [sanitize(item) for item in value]
    if isinstance(value, dict):
        return {key: sanitize(item) for key, item in value.items()}
    return value


def analysis_fingerprint():
    digest = hashlib.sha256()
    here = Path(__file__).resolve()
    for path in (here, here.parent.parent / "analysis" / "metrics.py", here.parent.parent / "analysis" / "sentiment.py"):
        digest.update(path.read_bytes())
    return digest.hexdigest()


def run_status(failed_seeds, threads_failed=0):
    return "partial" if failed_seeds or threads_failed else "completed"


def excluded_handles():
    return {handle.strip() for handle in os.getenv("EXCLUDED_HANDLES", "").split(",") if handle.strip()}


def excluded_dids_env():
    return {item.strip() for item in os.getenv("EXCLUDED_DIDS", "").split(",") if item.strip()}


def resolve_excluded_dids(client):
    """DID des comptes exclus (RGPD) : EXCLUDED_DIDS + résolution de EXCLUDED_HANDLES.
    Lève une erreur si un handle exclu est irrésolvable (publication annulée)."""
    dids = excluded_dids_env()
    for handle in sorted(excluded_handles()):
        try:
            profile = client.profile(handle)
        except Exception as exc:
            raise RuntimeError(
                f"exclusion RGPD : handle {handle} irrésolvable ({exc}) ; publication annulée"
            ) from exc
        dids.add(profile["did"])
    return dids


def purge_excluded(cur, dids, schema=None):
    """Supprime nœuds, posts et arêtes des comptes exclus (staging ou public)."""
    if not dids:
        return
    prefix = f"{schema}." if schema else "public."
    values = sorted(dids)
    cur.execute(
        f"DELETE FROM {prefix}edges WHERE source_did = ANY(%s) OR target_did = ANY(%s)"
        " OR split_part(ref_uri, '/', 3) = ANY(%s)",
        (values, values, values),
    )
    cur.execute(f"DELETE FROM {prefix}posts WHERE did = ANY(%s)", (values,))
    cur.execute(f"DELETE FROM {prefix}nodes WHERE did = ANY(%s)", (values,))


def carry_over_failed(cur, failed_handles, cutoff):
    """Recopie dans le staging l'état public des seeds en échec (identité, posts, arêtes)
    pour éviter leur destruction par la publication partielle."""
    if not failed_handles:
        return
    cur.execute("SELECT did FROM public.nodes WHERE is_seed AND handle = ANY(%s)", (sorted(failed_handles),))
    dids = [row[0] for row in cur.fetchall()]
    if not dids:
        return
    values = sorted(dids)
    cur.execute(
        """
        INSERT INTO edges SELECT * FROM public.edges
        WHERE (source_did = ANY(%s) OR target_did = ANY(%s))
          AND (occurred_at IS NULL OR occurred_at >= %s)
        ON CONFLICT DO NOTHING
        """,
        (values, values, cutoff),
    )
    cur.execute(
        """
        INSERT INTO posts SELECT * FROM public.posts
        WHERE (did = ANY(%s) AND created_at >= %s)
           OR uri IN (SELECT ref_uri FROM edges WHERE source_did = ANY(%s) OR target_did = ANY(%s))
        ON CONFLICT DO NOTHING
        """,
        (values, cutoff, values, values),
    )
    cur.execute(
        """
        INSERT INTO nodes SELECT * FROM public.nodes WHERE did = ANY(%s)
        ON CONFLICT (did) DO UPDATE SET
            handle = EXCLUDED.handle, display_name = EXCLUDED.display_name,
            description = EXCLUDED.description, entity_type = EXCLUDED.entity_type,
            party = EXCLUDED.party, role = EXCLUDED.role, linkedin = EXCLUDED.linkedin,
            candidature_declaree = EXCLUDED.candidature_declaree,
            source_url = EXCLUDED.source_url, verifie_le = EXCLUDED.verifie_le,
            is_seed = EXCLUDED.is_seed, raw = EXCLUDED.raw
        """,
        (values,),
    )
    cur.execute(
        """
        INSERT INTO nodes SELECT * FROM public.nodes
        WHERE did IN (SELECT source_did FROM edges UNION SELECT target_did FROM edges
                      UNION SELECT did FROM posts)
        ON CONFLICT (did) DO NOTHING
        """
    )


def carry_over_jetstream(cur, cutoff):
    """Recopie dans le staging les posts Jetstream encore dans la fenetre, avec leurs aretes et noeuds."""
    cur.execute(
        """
        INSERT INTO posts SELECT * FROM public.posts
        WHERE origin = 'jetstream' AND created_at >= %s
        ON CONFLICT DO NOTHING
        """,
        (cutoff,),
    )
    cur.execute(
        """
        INSERT INTO edges SELECT * FROM public.edges
        WHERE ref_uri IN (SELECT uri FROM posts WHERE origin = 'jetstream')
        ON CONFLICT DO NOTHING
        """
    )
    cur.execute(
        """
        INSERT INTO nodes SELECT * FROM public.nodes
        WHERE did IN (SELECT source_did FROM edges UNION SELECT target_did FROM edges
                      UNION SELECT did FROM posts)
        ON CONFLICT (did) DO NOTHING
        """
    )


MIN_SEED_SUCCESS_RATIO = 0.9
MAX_FOLLOW_PAGES = 10


def min_required_seeds(total, ratio=MIN_SEED_SUCCESS_RATIO):
    return max(1, math.ceil(total * ratio))


class BlueskyClient:
    def __init__(self, cache, use_cache=True):
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": "Bsky_FR_elections2027/0.1"})
        self.cache = cache
        self.use_cache = use_cache

    def get(self, endpoint, params=None, ttl=300):
        params = params or {}
        raw = json.dumps(params, sort_keys=True).encode()
        key = "cache:" + endpoint + ":" + hashlib.sha256(raw).hexdigest()
        if self.use_cache:
            cached = self.cache.get(key)
            if cached:
                return json.loads(cached)
        for attempt in range(3):
            try:
                response = self.session.get(API_BASE + endpoint, params=params, timeout=30)
                response.raise_for_status()
                data = sanitize(response.json())
                if self.use_cache:
                    self.cache.setex(key, ttl, json.dumps(data))
                time.sleep(0.05)
                return data
            except requests.RequestException:
                if attempt == 2:
                    raise
                time.sleep(2**attempt)

    def profile(self, actor):
        return self.get("app.bsky.actor.getProfile", {"actor": actor})

    def author_feed(self, actor, cursor=None, limit=100):
        params = {"actor": actor, "limit": limit}
        if cursor:
            params["cursor"] = cursor
        return self.get("app.bsky.feed.getAuthorFeed", params)

    def thread(self, uri, depth=1):
        return self.get("app.bsky.feed.getPostThread", {"uri": uri, "depth": depth})

    def follows(self, actor, limit=100, cursor=None):
        params = {"actor": actor, "limit": limit}
        if cursor:
            params["cursor"] = cursor
        return self.get("app.bsky.graph.getFollows", params)


def is_full_profile(profile):
    return "description" in profile or "followersCount" in profile


def upsert_node(cur, profile, seed=None):
    did = profile["did"]
    is_seed = bool(seed)
    cur.execute(
        """
        INSERT INTO nodes (did, handle, display_name, description, entity_type, party, role, linkedin,
                           candidature_declaree, source_url, verifie_le, is_seed, raw)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb)
        ON CONFLICT (did) DO UPDATE SET
            handle = COALESCE(EXCLUDED.handle, nodes.handle),
            display_name = COALESCE(EXCLUDED.display_name, nodes.display_name),
            description = COALESCE(EXCLUDED.description, nodes.description),
            entity_type = COALESCE(EXCLUDED.entity_type, nodes.entity_type),
            party = COALESCE(EXCLUDED.party, nodes.party),
            role = COALESCE(EXCLUDED.role, nodes.role),
            linkedin = COALESCE(EXCLUDED.linkedin, nodes.linkedin),
            candidature_declaree = CASE WHEN %s::boolean THEN EXCLUDED.candidature_declaree ELSE nodes.candidature_declaree END,
            source_url = COALESCE(EXCLUDED.source_url, nodes.source_url),
            verifie_le = COALESCE(EXCLUDED.verifie_le, nodes.verifie_le),
            is_seed = nodes.is_seed OR EXCLUDED.is_seed,
            raw = CASE WHEN %s::boolean THEN EXCLUDED.raw ELSE nodes.raw END,
            updated_at = now()
        """,
        (
            did,
            profile.get("handle"),
            profile.get("displayName"),
            profile.get("description"),
            (seed or {}).get("entity_type"),
            (seed or {}).get("party"),
            (seed or {}).get("role"),
            (seed or {}).get("linkedin"),
            bool((seed or {}).get("candidature_declaree")),
            (seed or {}).get("source_url"),
            (seed or {}).get("verifie_le"),
            is_seed,
            json.dumps(profile, ensure_ascii=False),
            is_seed,
            is_full_profile(profile),
        ),
    )
    return did


def upsert_post(cur, post, origin="batch"):
    record = post.get("record") or {}
    author = post.get("author") or {}
    reply = record.get("reply") or {}
    parent = reply.get("parent") or {}
    root = reply.get("root") or {}
    kind = "comment" if reply else "post"
    cur.execute(
        """
        INSERT INTO posts (uri, did, handle, created_at, kind, text, parent_uri, root_uri, link_url, raw, origin)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s)
        ON CONFLICT (uri) DO UPDATE SET
            did = EXCLUDED.did,
            handle = EXCLUDED.handle,
            created_at = EXCLUDED.created_at,
            kind = EXCLUDED.kind,
            text = EXCLUDED.text,
            parent_uri = EXCLUDED.parent_uri,
            root_uri = EXCLUDED.root_uri,
            link_url = EXCLUDED.link_url,
            raw = EXCLUDED.raw,
            sentiment_score = CASE WHEN posts.text IS DISTINCT FROM EXCLUDED.text THEN NULL ELSE posts.sentiment_score END,
            sentiment_label = CASE WHEN posts.text IS DISTINCT FROM EXCLUDED.text THEN NULL ELSE posts.sentiment_label END,
            sentiment_source = CASE WHEN posts.text IS DISTINCT FROM EXCLUDED.text THEN NULL ELSE posts.sentiment_source END,
            origin = CASE WHEN posts.origin = 'jetstream' THEN 'jetstream' ELSE EXCLUDED.origin END,
            updated_at = now()
        """,
        (
            post["uri"],
            author.get("did"),
            author.get("handle"),
            parse_datetime(record.get("createdAt")) or parse_datetime(post.get("indexedAt")),
            kind,
            record.get("text"),
            parent.get("uri"),
            root.get("uri"),
            extract_link(record),
            json.dumps(post, ensure_ascii=False),
            origin,
        ),
    )


def ensure_node(cur, did):
    if not did:
        return
    cur.execute(
        "INSERT INTO nodes (did) VALUES (%s) ON CONFLICT (did) DO UPDATE SET updated_at = now()",
        (did,),
    )


def upsert_edge(cur, source, target, kind, ref_uri, occurred_at=None):
    if not source or not target or source == target:
        return
    cur.execute(
        """
        INSERT INTO edges (source_did, target_did, kind, ref_uri, occurred_at)
        VALUES (%s, %s, %s, %s, %s)
        ON CONFLICT (source_did, target_did, kind, ref_uri) DO UPDATE SET
            occurred_at = COALESCE(EXCLUDED.occurred_at, edges.occurred_at),
            updated_at = now()
        """,
        (source, target, kind, ref_uri, occurred_at),
    )


def activity_datetime(item):
    post = item.get("post") or {}
    record = post.get("record") or {}
    reason = item.get("reason") or {}
    return (
        parse_datetime(reason.get("indexedAt"))
        or parse_datetime(post.get("indexedAt"))
        or parse_datetime(record.get("createdAt"))
    )


def collect_seed(client, cur, seed, cutoff, max_pages, max_threads, max_replies, stats):
    profile = client.profile(seed["handle"])
    did = upsert_node(cur, profile, seed)

    follow_cursor = None
    for _ in range(MAX_FOLLOW_PAGES):
        follows = client.follows(did, limit=100, cursor=follow_cursor)
        for account in follows.get("follows") or []:
            upsert_node(cur, account)
            upsert_edge(cur, did, account["did"], "follow", account["did"])
        follow_cursor = follows.get("cursor")
        if not follow_cursor:
            break
    else:
        stats["follows_truncated"] = stats.get("follows_truncated", 0) + 1

    seed_post_uris = []
    cursor = None
    for _ in range(max_pages):
        data = client.author_feed(did, cursor=cursor)
        feed = data.get("feed") or []
        if not feed:
            break
        oldest = None
        for item in feed:
            post = item.get("post") or {}
            record = post.get("record") or {}
            when = activity_datetime(item)
            if when and when < cutoff:
                oldest = when
                continue
            author = post.get("author") or {}
            author_did = author.get("did")
            if author_did and author_did != did:
                upsert_node(cur, author)
            upsert_post(cur, post)
            reason_type = (item.get("reason") or {}).get("$type", "")
            if reason_type.endswith("reasonRepost"):
                original_did = did_from_uri(post.get("uri"))
                ensure_node(cur, original_did)
                upsert_edge(cur, did, original_did, "repost", post.get("uri"), activity_datetime(item))
                stats["reposts"] += 1
            elif record.get("reply"):
                parent_uri = record["reply"].get("parent", {}).get("uri")
                parent_did = did_from_uri(parent_uri)
                ensure_node(cur, parent_did)
                upsert_edge(cur, author_did, parent_did, "reply", post.get("uri"), activity_datetime(item))
                stats["comments"] += 1
            else:
                stats["posts"] += 1
                seed_post_uris.append(post.get("uri"))
        cursor = data.get("cursor")
        if not cursor or (oldest and oldest < cutoff):
            break
    else:
        if cursor:
            stats["pages_truncated"] += 1

    if len(seed_post_uris) > max_threads:
        stats["threads_truncated"] += len(seed_post_uris) - max_threads
    for uri in seed_post_uris[:max_threads]:
        try:
            thread = client.thread(uri, depth=1)
        except requests.RequestException:
            stats["threads_failed"] = stats.get("threads_failed", 0) + 1
            continue
        all_replies = thread.get("thread", {}).get("replies", [])
        if len(all_replies) > max_replies:
            stats["replies_truncated"] += len(all_replies) - max_replies
        replies = all_replies[:max_replies]
        for reply in replies:
            post = reply.get("post")
            if not post:
                continue
            when = parse_datetime((post.get("record") or {}).get("createdAt"))
            if when and when < cutoff:
                continue
            author = post.get("author") or {}
            author_did = author.get("did")
            if author_did and author_did != did:
                upsert_node(cur, author)
            upsert_post(cur, post)
            record = post.get("record") or {}
            parent_uri = record.get("reply", {}).get("parent", {}).get("uri") or uri
            parent_did = did_from_uri(parent_uri)
            ensure_node(cur, parent_did)
            upsert_edge(cur, author_did, parent_did, "reply", post.get("uri"), parse_datetime(post.get("indexedAt")) or when)
            stats["comments"] += 1


def process_sentiment_queue(cur, cache):
    qualifier = SentimentQualifier(cache=cache)
    cur.execute("SELECT uri, text FROM posts WHERE sentiment_score IS NULL")
    for uri, text in cur.fetchall():
        score, label, source = qualifier.qualify(text)
        cur.execute(
            "UPDATE posts SET sentiment_score = %s, sentiment_label = %s, sentiment_source = %s WHERE uri = %s",
            (score, label, source, uri),
        )


def write_neo4j(driver, nodes, edges):
    with driver.session() as session:
        session.run("MATCH (n:Account) DETACH DELETE n").consume()
        if nodes:
            session.run(
                """
                UNWIND $rows AS row
                MERGE (n:Account {did: row.did})
                SET n.handle = row.handle, n.display_name = row.display_name,
                    n.entity_type = row.entity_type, n.party = row.party,
                    n.is_seed = row.is_seed
                """,
                rows=nodes,
            ).consume()
        if edges:
            session.run(
                """
                UNWIND $rows AS row
                MATCH (a:Account {did: row.source_did})
                MATCH (b:Account {did: row.target_did})
                MERGE (a)-[:INTERACT {kind: row.kind, ref: row.ref_uri}]->(b)
                """,
                rows=edges,
            ).consume()


def analyse_and_store(cur, nodes, edges):
    graph = build_graph(nodes, edges)
    previous = dict(
        cur.execute("SELECT did, community FROM public.nodes WHERE community IS NOT NULL").fetchall()
    )
    if graph.number_of_edges() == 0:
        communities = [{node} for node in graph.nodes]
        modularity = 0.0
    else:
        communities = nx.community.louvain_communities(graph, weight="weight", seed=42)
        modularity = nx.community.modularity(graph, communities, weight="weight")
    node_community, metrics = community_metrics(graph, communities, edges, previous=previous)
    positions = layout_graph(graph)
    for node in nodes:
        did = node["did"]
        position = positions.get(did, (0.0, 0.0, 0.0))
        cur.execute(
            """
            UPDATE nodes SET community = %s, x = %s, y = %s, z = %s, metrics = %s::jsonb
            WHERE did = %s
            """,
            (
                node_community.get(did),
                float(position[0]),
                float(position[1]),
                float(position[2]),
                json.dumps(metrics.get(did, {})),
                did,
            ),
        )
    return node_community, metrics, modularity


def publish_neo4j(driver, nodes, edges, node_community, metrics):
    if not NEO4J_ENABLED:
        return
    init_neo4j()
    write_neo4j(driver, nodes, edges)
    with driver.session() as session:
        for node in nodes:
            did = node["did"]
            session.run(
                "MATCH (n:Account {did: $did}) SET n.community = $community, n.metrics = $metrics",
                did=did,
                community=node_community.get(did),
                metrics=json.dumps(metrics.get(did, {})),
            ).consume()


NODE_COLUMNS = ["did", "handle", "display_name", "description", "entity_type", "party", "role", "linkedin", "candidature_declaree", "source_url", "verifie_le", "is_seed", "community", "x", "y", "z", "metrics", "raw", "updated_at"]
POST_COLUMNS = ["uri", "did", "handle", "created_at", "kind", "text", "parent_uri", "root_uri", "link_url", "sentiment_score", "sentiment_label", "sentiment_source", "raw", "origin", "updated_at"]
EDGE_COLUMNS = ["source_did", "target_did", "kind", "ref_uri", "occurred_at", "updated_at"]


def _delete_stale_sql(schema, table, pk_columns):
    pk = ", ".join(pk_columns)
    if table == "nodes":
        return f"""
            DELETE FROM public.nodes n
            WHERE n.updated_at < %s AND n.did NOT IN (SELECT did FROM {schema}.nodes)
              AND NOT EXISTS (
                  SELECT 1 FROM public.edges e
                  WHERE e.source_did = n.did OR e.target_did = n.did
              )
              AND NOT EXISTS (SELECT 1 FROM public.posts p WHERE p.did = n.did)
        """
    return f"DELETE FROM public.{table} WHERE updated_at < %s AND ({pk}) NOT IN (SELECT {pk} FROM {schema}.{table})"


def _merge_sql(schema, table, pk_columns, columns):
    pk = ", ".join(pk_columns)
    if table == "nodes":
        coalesce_columns = {
            "handle", "display_name", "description", "entity_type", "party", "role",
            "linkedin", "source_url", "verifie_le",
        }
        or_columns = {"is_seed", "candidature_declaree"}
        assignments = []
        for column in columns:
            if column in pk_columns:
                continue
            if column in coalesce_columns:
                assignments.append(f"{column} = COALESCE(EXCLUDED.{column}, public.nodes.{column})")
            elif column in or_columns:
                assignments.append(f"{column} = public.nodes.{column} OR EXCLUDED.{column}")
            elif column == "raw":
                assignments.append(
                    "raw = CASE WHEN EXCLUDED.raw = '{}'::jsonb THEN public.nodes.raw ELSE EXCLUDED.raw END"
                )
            else:
                assignments.append(f"{column} = EXCLUDED.{column}")
        updates = ", ".join(assignments)
    elif table == "posts":
        assignments = []
        for column in columns:
            if column in pk_columns:
                continue
            if column == "origin":
                assignments.append(
                    "origin = CASE WHEN public.posts.origin = 'jetstream' THEN 'jetstream' ELSE EXCLUDED.origin END"
                )
            else:
                assignments.append(f"{column} = EXCLUDED.{column}")
        updates = ", ".join(assignments)
    else:
        updates = ", ".join(f"{column} = EXCLUDED.{column}" for column in columns if column not in pk_columns)
    cols = ", ".join(columns)
    return (
        f"INSERT INTO public.{table} ({cols}) SELECT {cols} FROM {schema}.{table} "
        f"ON CONFLICT ({pk}) DO UPDATE SET {updates} WHERE public.{table}.updated_at < %s"
    )


def _collect(days=14, max_pages=10, max_threads=20, max_replies=50, force=False, run_id=None, min_seed_ratio=MIN_SEED_SUCCESS_RATIO, seeds=None):
    if seeds is None:
        seeds = json.loads(SEEDS_PATH.read_text(encoding="utf-8"))
    batch_started_at = datetime.now(timezone.utc)
    cutoff = batch_started_at - timedelta(days=days)
    cache = redis_client()
    client = BlueskyClient(cache, use_cache=not force)
    excluded = resolve_excluded_dids(client)
    stats = {"posts": 0, "reposts": 0, "comments": 0, "seeds": 0, "threads_failed": 0,
             "pages_truncated": 0, "threads_truncated": 0, "replies_truncated": 0, "follows_truncated": 0}
    failed_seeds = []
    schema = f"staging_{run_id or 'tmp'}"
    with pg_connect() as conn:
        with conn.cursor() as cur:
            cur.execute(f"CREATE SCHEMA {schema}")
            for table in ("nodes", "posts", "edges"):
                cur.execute(f"CREATE TABLE {schema}.{table} (LIKE public.{table} INCLUDING ALL)")
            cur.execute(f"SET search_path TO {schema}, public")
            for seed in seeds:
                seed_stats = {"posts": 0, "reposts": 0, "comments": 0, "threads_failed": 0,
                              "pages_truncated": 0, "threads_truncated": 0, "replies_truncated": 0, "follows_truncated": 0}
                try:
                    with conn.transaction():
                        collect_seed(client, cur, seed, cutoff, max_pages, max_threads, max_replies, seed_stats)
                    for key in ("posts", "reposts", "comments", "threads_failed",
                                "pages_truncated", "threads_truncated", "replies_truncated", "follows_truncated"):
                        stats[key] += seed_stats[key]
                    stats["seeds"] += 1
                    print(f"seed ok: {seed['handle']}")
                except Exception as exc:
                    failed_seeds.append(seed["handle"])
                    print(f"seed failed: {seed['handle']}: {exc}")
            required = min_required_seeds(len(seeds), min_seed_ratio)
            if stats["seeds"] < required:
                raise RuntimeError(
                    f"publication annulée : {stats['seeds']}/{len(seeds)} seeds réussis "
                    f"(seuil {required}) ; corpus existant préservé"
                )
            carry_over_failed(cur, failed_seeds, cutoff)
            carry_over_jetstream(cur, cutoff)
            purge_excluded(cur, excluded, schema=schema)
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
            conn.commit()
            for table, pk_columns, columns in (
                ("edges", ["source_did", "target_did", "kind", "ref_uri"], EDGE_COLUMNS),
                ("posts", ["uri"], POST_COLUMNS),
                ("nodes", ["did"], NODE_COLUMNS),
            ):
                cur.execute(_delete_stale_sql(schema, table, pk_columns), (batch_started_at,))
                cur.execute(_merge_sql(schema, table, pk_columns, columns), (batch_started_at,))
            purge_excluded(cur, excluded)
            cur.execute(f"DROP SCHEMA {schema} CASCADE")
            conn.commit()
    try:
        with neo4j_driver() as driver:
            publish_neo4j(driver, nodes, edges, node_community, metrics)
    except Exception as exc:
        print(f"publication Neo4j en échec (ignorée) : {exc}")
    stats["failed_seeds"] = failed_seeds
    print(json.dumps(stats, ensure_ascii=False, indent=2))
    return stats, run_status(failed_seeds, stats["threads_failed"])


def params_key(days, max_pages, max_threads, max_replies, seeds, window_start=None, analysis_version=None, sentiment_mode=None, sentiment_model=None):
    payload = json.dumps(
        {
            "days": days,
            "max_pages": max_pages,
            "max_threads": max_threads,
            "max_replies": max_replies,
            "seeds": seeds,
            "window_start": window_start,
            "analysis_version": analysis_version,
            "sentiment_mode": sentiment_mode,
            "sentiment_model": sentiment_model,
        },
        sort_keys=True,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def cache_reusable(latest_run, key, max_age_hours=24):
    if not (latest_run and latest_run["status"] == "completed" and latest_run["params_key"] == key):
        return False
    started_at = latest_run.get("started_at")
    if started_at is None:
        return True
    return datetime.now(timezone.utc) - started_at <= timedelta(hours=max_age_hours)


def collect(days=14, max_pages=10, max_threads=20, max_replies=50, force=False, min_seed_ratio=MIN_SEED_SUCCESS_RATIO):
    init_db()
    with collection_lock():
        return _collect_locked(days, max_pages, max_threads, max_replies, force, min_seed_ratio)


def _collect_locked(days=14, max_pages=10, max_threads=20, max_replies=50, force=False, min_seed_ratio=MIN_SEED_SUCCESS_RATIO):
    seeds = json.loads(SEEDS_PATH.read_text(encoding="utf-8"))
    seeds = [seed for seed in seeds if seed["handle"] not in excluded_handles()]
    window_start = (datetime.now(timezone.utc) - timedelta(days=days)).date().isoformat()
    sentiment_mode = "llm" if os.getenv("MISTRAL_API_KEY") else "lexicon"
    sentiment_model = os.getenv("MISTRAL_MODEL", "mistral-small-latest")
    key = params_key(days, max_pages, max_threads, max_replies, seeds, window_start, analysis_fingerprint(), sentiment_mode, sentiment_model)
    if not force:
        latest_run = latest_collection_run()
        if cache_reusable(latest_run, key):
            cached = completed_run_stats(latest_run["id"])
            if cached is not None:
                print(f"Collecte identique déjà en base (run {cached['id']}) ; utiliser --force pour recollecter.")
                print(json.dumps(cached, ensure_ascii=False, indent=2))
                return cached
    run_id = start_collection_run(days, key)
    try:
        stats, status = _collect(days, max_pages, max_threads, max_replies, force=force, run_id=run_id, min_seed_ratio=min_seed_ratio, seeds=seeds)
    except BaseException as exc:
        finish_collection_run(run_id, "failed", error=f"{type(exc).__name__}: {exc}")
        raise
    finish_collection_run(run_id, status, stats, failed_seeds=stats.get("failed_seeds"))
    return stats


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--days", type=int, default=14)
    parser.add_argument("--max-pages", type=int, default=10)
    parser.add_argument("--max-threads", type=int, default=20)
    parser.add_argument("--max-replies", type=int, default=50)
    parser.add_argument("--force", action="store_true", help="force une nouvelle collecte même si les paramètres sont identiques")
    parser.add_argument("--min-seed-ratio", type=float, default=MIN_SEED_SUCCESS_RATIO, help="ratio minimal de seeds réussis requis pour publier le corpus")
    args = parser.parse_args()
    collect(args.days, args.max_pages, args.max_threads, args.max_replies, force=args.force, min_seed_ratio=args.min_seed_ratio)


if __name__ == "__main__":
    main()
