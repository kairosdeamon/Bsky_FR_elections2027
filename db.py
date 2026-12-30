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

_SCHEMA = """
CREATE TABLE IF NOT EXISTS nodes (
    did TEXT PRIMARY KEY,
    handle TEXT,
    display_name TEXT,
    description TEXT,
    entity_type TEXT,
    party TEXT,
    role TEXT,
    is_seed BOOLEAN DEFAULT FALSE,
    community INTEGER,
    x DOUBLE PRECISION,
    y DOUBLE PRECISION,
    z DOUBLE PRECISION,
    metrics JSONB DEFAULT '{}'::jsonb,
    raw JSONB DEFAULT '{}'::jsonb,
    updated_at TIMESTAMPTZ DEFAULT now()
);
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
    raw JSONB DEFAULT '{}'::jsonb
);
CREATE TABLE IF NOT EXISTS edges (
    source_did TEXT,
    target_did TEXT,
    kind TEXT,
    ref_uri TEXT,
    PRIMARY KEY (source_did, target_did, kind, ref_uri)
);
CREATE INDEX IF NOT EXISTS posts_did_idx ON posts(did);
CREATE INDEX IF NOT EXISTS posts_parent_idx ON posts(parent_uri);
CREATE INDEX IF NOT EXISTS edges_target_idx ON edges(target_did);
"""


def pg_connect():
    return psycopg.connect(PG_DSN)


@contextmanager
def pg_cursor():
    with pg_connect() as conn:
        with conn.cursor() as cur:
            yield cur
        conn.commit()


def redis_client():
    return redis.Redis.from_url(REDIS_URL, decode_responses=True)


def neo4j_driver():
    return GraphDatabase.driver(NEO4J_URI, auth=(NEO4J_USER, NEO4J_PASSWORD))


def init_db():
    with pg_cursor() as cur:
        cur.execute(_SCHEMA)
    r = redis_client()
    r.ping()
    with neo4j_driver() as driver:
        with driver.session() as session:
            session.run("RETURN 1").single()
