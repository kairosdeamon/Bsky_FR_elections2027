import json
import os
from contextlib import contextmanager

import psycopg
import redis
from neo4j import GraphDatabase

PG_DSN = os.getenv(
    "PG_DSN",
    "postgresql://politoscope:local-dev-only@127.0.0.1:5432/politoscope",
)
REDIS_URL = os.getenv("REDIS_URL", "redis://:local-dev-only@127.0.0.1:6379/0")
NEO4J_URI = os.getenv("NEO4J_URI", "bolt://127.0.0.1:7687")
NEO4J_USER = os.getenv("NEO4J_USER", "neo4j")
NEO4J_PASSWORD = os.getenv("NEO4J_PASSWORD", "local-dev-only")
COLLECT_LOCK_KEY = 727272
NEO4J_ENABLED = os.getenv("NEO4J_ENABLED", "0") == "1"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS nodes (
    did TEXT PRIMARY KEY,
    handle TEXT,
    display_name TEXT,
    description TEXT,
    entity_type TEXT,
    party TEXT,
    role TEXT,
    linkedin TEXT,
    candidature_declaree BOOLEAN DEFAULT FALSE,
    source_url TEXT,
    verifie_le DATE,
    is_seed BOOLEAN DEFAULT FALSE,
    community INTEGER,
    x DOUBLE PRECISION,
    y DOUBLE PRECISION,
    z DOUBLE PRECISION,
    metrics JSONB DEFAULT '{}'::jsonb,
    raw JSONB DEFAULT '{}'::jsonb,
    updated_at TIMESTAMPTZ DEFAULT now()
);
ALTER TABLE nodes ADD COLUMN IF NOT EXISTS linkedin TEXT;
ALTER TABLE nodes ADD COLUMN IF NOT EXISTS candidature_declaree BOOLEAN DEFAULT FALSE;
ALTER TABLE nodes ADD COLUMN IF NOT EXISTS source_url TEXT;
ALTER TABLE nodes ADD COLUMN IF NOT EXISTS verifie_le DATE;
CREATE TABLE IF NOT EXISTS posts (
    uri TEXT PRIMARY KEY,
    did TEXT,
    handle TEXT,
    created_at TIMESTAMPTZ,
    kind TEXT,
    text TEXT,
    parent_uri TEXT,
    root_uri TEXT,
    link_url TEXT,
    sentiment_score DOUBLE PRECISION,
    sentiment_label TEXT,
    sentiment_source TEXT,
    origin TEXT NOT NULL DEFAULT 'batch',
    raw JSONB DEFAULT '{}'::jsonb,
    updated_at TIMESTAMPTZ DEFAULT now()
);
ALTER TABLE posts ADD COLUMN IF NOT EXISTS sentiment_source TEXT;
ALTER TABLE posts ADD COLUMN IF NOT EXISTS origin TEXT NOT NULL DEFAULT 'batch';
ALTER TABLE posts ADD COLUMN IF NOT EXISTS updated_at TIMESTAMPTZ DEFAULT now();
CREATE TABLE IF NOT EXISTS edges (
    source_did TEXT,
    target_did TEXT,
    kind TEXT,
    ref_uri TEXT,
    occurred_at TIMESTAMPTZ,
    updated_at TIMESTAMPTZ DEFAULT now(),
    PRIMARY KEY (source_did, target_did, kind, ref_uri)
);
ALTER TABLE edges ADD COLUMN IF NOT EXISTS updated_at TIMESTAMPTZ DEFAULT now();
ALTER TABLE edges ADD COLUMN IF NOT EXISTS occurred_at TIMESTAMPTZ;
CREATE INDEX IF NOT EXISTS posts_did_idx ON posts(did);
CREATE INDEX IF NOT EXISTS posts_parent_idx ON posts(parent_uri);
CREATE INDEX IF NOT EXISTS edges_target_idx ON edges(target_did);
CREATE TABLE IF NOT EXISTS collection_runs (
    id BIGSERIAL PRIMARY KEY,
    started_at TIMESTAMPTZ DEFAULT now(),
    finished_at TIMESTAMPTZ,
    days INTEGER,
    status TEXT DEFAULT 'running',
    seeds INTEGER,
    nodes INTEGER,
    edges INTEGER,
    contents INTEGER,
    posts INTEGER,
    reposts INTEGER,
    comments INTEGER,
    error TEXT,
    params_key TEXT
);
ALTER TABLE collection_runs ADD COLUMN IF NOT EXISTS params_key TEXT;
ALTER TABLE collection_runs ADD COLUMN IF NOT EXISTS failed_seeds JSONB;
ALTER TABLE collection_runs ADD COLUMN IF NOT EXISTS truncations JSONB;
ALTER TABLE collection_runs ADD COLUMN IF NOT EXISTS modularity DOUBLE PRECISION;
CREATE TABLE IF NOT EXISTS jetstream_state (
    id INTEGER PRIMARY KEY,
    last_time_us BIGINT
);
CREATE TABLE IF NOT EXISTS sentiment_quality (
    id INTEGER PRIMARY KEY,
    annotated INTEGER,
    precision DOUBLE PRECISION,
    measured_at TIMESTAMPTZ DEFAULT now()
);
"""

MIGRATIONS = [
    (
        "003_constraints",
        """
        DO $$ BEGIN
            IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'edges_source_fk') THEN
                ALTER TABLE edges ADD CONSTRAINT edges_source_fk
                    FOREIGN KEY (source_did) REFERENCES nodes(did)
                    DEFERRABLE INITIALLY DEFERRED NOT VALID;
            END IF;
            IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'edges_target_fk') THEN
                ALTER TABLE edges ADD CONSTRAINT edges_target_fk
                    FOREIGN KEY (target_did) REFERENCES nodes(did)
                    DEFERRABLE INITIALLY DEFERRED NOT VALID;
            END IF;
            IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'posts_did_fk') THEN
                ALTER TABLE posts ADD CONSTRAINT posts_did_fk
                    FOREIGN KEY (did) REFERENCES nodes(did)
                    DEFERRABLE INITIALLY DEFERRED NOT VALID;
            END IF;
            IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'edges_kind_check') THEN
                ALTER TABLE edges ADD CONSTRAINT edges_kind_check
                    CHECK (kind IN ('follow', 'reply', 'repost')) NOT VALID;
            END IF;
            IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'posts_kind_check') THEN
                ALTER TABLE posts ADD CONSTRAINT posts_kind_check
                    CHECK (kind IN ('post', 'comment')) NOT VALID;
            END IF;
            IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'runs_status_check') THEN
                ALTER TABLE collection_runs ADD CONSTRAINT runs_status_check
                    CHECK (status IN ('running', 'completed', 'partial', 'failed')) NOT VALID;
            END IF;
            IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'posts_sentiment_label_check') THEN
                ALTER TABLE posts ADD CONSTRAINT posts_sentiment_label_check
                    CHECK (sentiment_label IN ('positive', 'negative', 'neutral')) NOT VALID;
            END IF;
            IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'posts_sentiment_score_check') THEN
                ALTER TABLE posts ADD CONSTRAINT posts_sentiment_score_check
                    CHECK (sentiment_score BETWEEN -1 AND 1) NOT VALID;
            END IF;
        END $$;
        """,
    ),
]



def pg_connect():
    return psycopg.connect(PG_DSN)


@contextmanager
def pg_cursor():
    with pg_connect() as conn:
        with conn.cursor() as cur:
            yield cur
        conn.commit()


@contextmanager
def collection_lock():
    """Verrou advisory de collecte, acquis avant toute création de run.

    La connexion reste ouverte jusqu'a la sortie du bloc : le verrou de session
    est detenu pendant toute la collecte (ou tout le Jetstream).
    """
    conn = psycopg.connect(PG_DSN, autocommit=True)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT pg_try_advisory_lock(%s)", (COLLECT_LOCK_KEY,))
            if not cur.fetchone()[0]:
                raise RuntimeError("une autre collecte ou un jetstream est en cours")
        yield
    finally:
        conn.close()


def get_jetstream_cursor():
    with pg_cursor() as cur:
        cur.execute("SELECT last_time_us FROM jetstream_state WHERE id = 1")
        row = cur.fetchone()
    return row[0] if row else None


def set_jetstream_cursor(cur, time_us):
    if time_us is None:
        return
    cur.execute(
        """
        INSERT INTO jetstream_state (id, last_time_us) VALUES (1, %s)
        ON CONFLICT (id) DO UPDATE SET last_time_us = EXCLUDED.last_time_us
        """,
        (time_us,),
    )


def redis_client():
    return redis.Redis.from_url(REDIS_URL, decode_responses=True)


def neo4j_driver():
    return GraphDatabase.driver(NEO4J_URI, auth=(NEO4J_USER, NEO4J_PASSWORD))


def migrate():
    with pg_connect() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT pg_advisory_lock(%s)", (COLLECT_LOCK_KEY,))
            cur.execute(_SCHEMA)
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS schema_migrations (
                    version TEXT PRIMARY KEY,
                    applied_at TIMESTAMPTZ DEFAULT now()
                )
                """
            )
            for version, sql in MIGRATIONS:
                cur.execute("SELECT 1 FROM schema_migrations WHERE version = %s", (version,))
                if cur.fetchone():
                    continue
                cur.execute(sql)
                cur.execute("INSERT INTO schema_migrations (version) VALUES (%s)", (version,))
        conn.commit()


def init_neo4j():
    if not NEO4J_ENABLED:
        return
    with neo4j_driver() as driver:
        with driver.session() as session:
            session.run(
                "CREATE CONSTRAINT account_did_unique IF NOT EXISTS "
                "FOR (n:Account) REQUIRE n.did IS UNIQUE"
            ).consume()


def init_db():
    with pg_cursor() as cur:
        cur.execute("SELECT 1")
    redis_client().ping()
    if NEO4J_ENABLED:
        with neo4j_driver() as driver:
            with driver.session() as session:
                session.run("RETURN 1").single()


if __name__ == "__main__":
    migrate()
    print("migrations appliquées")


def start_collection_run(days, params_key=None):
    with pg_connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO collection_runs (days, status, params_key) VALUES (%s, 'running', %s) RETURNING id",
                (days, params_key),
            )
            run_id = cur.fetchone()[0]
        conn.commit()
    return run_id


def latest_collection_run():
    with pg_cursor() as cur:
        cur.execute("SELECT id, status, params_key, started_at FROM collection_runs ORDER BY id DESC LIMIT 1")
        row = cur.fetchone()
    if row is None:
        return None
    return {"id": row[0], "status": row[1], "params_key": row[2], "started_at": row[3]}


def completed_run_stats(run_id):
    with pg_cursor() as cur:
        cur.execute(
            """
            SELECT id, seeds, nodes, edges, contents, posts, reposts, comments
            FROM collection_runs
            WHERE id = %s AND status = 'completed'
            """,
            (run_id,),
        )
        row = cur.fetchone()
    if row is None:
        return None
    return {
        "id": row[0],
        "seeds": row[1],
        "nodes": row[2],
        "edges": row[3],
        "contents": row[4],
        "posts": row[5],
        "reposts": row[6],
        "comments": row[7],
        "cached": True,
    }


def finish_collection_run(run_id, status, stats=None, error=None, failed_seeds=None):
    stats = stats or {}
    with pg_connect() as conn:
        with conn.cursor() as cur:
            if status in {"completed", "partial"}:
                cur.execute(
                    """
                    UPDATE collection_runs
                    SET finished_at = now(), status = %s, seeds = %s, nodes = %s,
                        edges = %s, contents = %s, posts = %s, reposts = %s, comments = %s,
                        failed_seeds = %s::jsonb, truncations = %s::jsonb,
                        modularity = %s
                    WHERE id = %s
                    """,
                    (
                        status,
                        stats.get("seeds"),
                        stats.get("nodes"),
                        stats.get("edges"),
                        stats.get("contents"),
                        stats.get("posts"),
                        stats.get("reposts"),
                        stats.get("comments"),
                        json.dumps(failed_seeds or []),
                        json.dumps(
                            {
                                "pages": stats.get("pages_truncated", 0),
                                "threads": stats.get("threads_truncated", 0),
                                "replies": stats.get("replies_truncated", 0),
                                "follows": stats.get("follows_truncated", 0),
                            }
                        ),
                        stats.get("modularity"),
                        run_id,
                    ),
                )
            else:
                cur.execute(
                    "UPDATE collection_runs SET finished_at = now(), status = %s, error = %s WHERE id = %s",
                    (status, error, run_id),
                )
        conn.commit()
