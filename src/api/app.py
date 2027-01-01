import json
from contextlib import asynccontextmanager
from datetime import date
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from ..storage.db import NEO4J_ENABLED, init_db, neo4j_driver, pg_cursor, redis_client

BASE_DIR = Path(__file__).resolve().parents[2]


@asynccontextmanager
async def lifespan(app):
    init_db()
    yield


app = FastAPI(title="Bsky_FR_elections2027", lifespan=lifespan)
app.add_middleware(GZipMiddleware, minimum_size=1024)
app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")


def as_json(value):
    if isinstance(value, str):
        return json.loads(value)
    return value or {}


@app.get("/")
def index():
    return FileResponse(BASE_DIR / "static" / "index.html")


@app.get("/api/health")
def health():
    status = {}
    healthy = True
    try:
        with pg_cursor() as cur:
            cur.execute("SELECT 1")
        status["postgresql"] = "ok"
    except Exception:
        healthy = False
        status["postgresql"] = "unavailable"
    try:
        redis_client().ping()
        status["redis"] = "ok"
    except Exception:
        healthy = False
        status["redis"] = "unavailable"
    if NEO4J_ENABLED:
        try:
            with neo4j_driver() as driver:
                with driver.session() as session:
                    session.run("RETURN 1").single()
            status["neo4j"] = "ok"
        except Exception:
            status["neo4j"] = "unavailable"
    else:
        status["neo4j"] = "disabled"
    if not healthy:
        return JSONResponse(status_code=503, content={"status": "unavailable"})
    return status


@app.get("/api/graph")
def graph():
    with pg_cursor() as cur:
        cur.execute(
            """
            SELECT did, handle, display_name, entity_type, party, role, is_seed,
                   community, x, y, z, metrics
            FROM nodes ORDER BY is_seed DESC, did
            """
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
                "community": row[7],
                "x": row[8],
                "y": row[9],
                "z": row[10],
                "metrics": as_json(row[11]),
            }
            for row in cur.fetchall()
        ]
        cur.execute("SELECT source_did, target_did, kind, ref_uri FROM edges")
        edges = [
            {"source": row[0], "target": row[1], "kind": row[2], "ref": row[3]}
            for row in cur.fetchall()
        ]
        cur.execute(
            """
            SELECT community, handle FROM nodes
            WHERE community IS NOT NULL AND is_seed AND handle IS NOT NULL
            ORDER BY community, COALESCE((metrics->>'weighted_degree')::float, 0) DESC, handle
            """
        )
        main_seeds = {}
        for community, handle in cur.fetchall():
            main_seeds.setdefault(community, handle)
        cur.execute("SELECT DISTINCT community FROM nodes WHERE community IS NOT NULL ORDER BY community")
        communities = [
            {"id": row[0], "label": main_seeds.get(row[0]) or f"Communauté {row[0]}"}
            for row in cur.fetchall()
        ]
    return {"nodes": nodes, "edges": edges, "communities": communities}


@app.get("/api/indicators")
def indicators():
    with pg_cursor() as cur:
        cur.execute("SELECT count(*) FROM nodes")
        nodes = cur.fetchone()[0]
        cur.execute("SELECT count(*) FROM nodes WHERE is_seed")
        seeds = cur.fetchone()[0]
        cur.execute("SELECT count(DISTINCT community) FROM nodes WHERE community IS NOT NULL")
        communities = cur.fetchone()[0]
        cur.execute("SELECT count(*) FROM nodes WHERE role IN ('impersonator', 'non_official')")
        flagged = cur.fetchone()[0]
        cur.execute("SELECT kind, count(*) FROM edges GROUP BY kind")
        edges = {row[0]: row[1] for row in cur.fetchall()}
        cur.execute(
            """
            SELECT count(*), coalesce(avg(sentiment_score), 0),
                   count(*) FILTER (WHERE sentiment_label = 'positive'),
                   count(*) FILTER (WHERE sentiment_label = 'negative'),
                   count(*) FILTER (WHERE sentiment_label = 'neutral')
            FROM posts
            """
        )
        row = cur.fetchone()
        cur.execute("SELECT sentiment_source, count(*) FROM posts GROUP BY sentiment_source")
        coverage = {source or "inconnu": count for source, count in cur.fetchall()}
        cur.execute("SELECT annotated, precision FROM sentiment_quality ORDER BY measured_at DESC LIMIT 1")
        quality = cur.fetchone()
        cur.execute("SELECT kind, count(*) FROM posts GROUP BY kind")
        contents_by_kind = {kind: count for kind, count in cur.fetchall()}
        cur.execute("SELECT count(*) FROM nodes WHERE is_seed AND (role IS NULL OR role NOT IN ('impersonator', 'non_official'))")
        seeds_reliable = cur.fetchone()[0]
        cur.execute("SELECT count(*) FROM nodes WHERE candidature_declaree")
        candidates_declared = cur.fetchone()[0]
        cur.execute("SELECT community, count(*) FROM nodes WHERE community IS NOT NULL GROUP BY community ORDER BY community")
        community_sizes = cur.fetchall()
        cur.execute(
            """
            SELECT community, handle FROM nodes
            WHERE community IS NOT NULL AND is_seed AND handle IS NOT NULL
            ORDER BY community, COALESCE((metrics->>'weighted_degree')::float, 0) DESC, handle
            """
        )
        main_seeds = {}
        for community, handle in cur.fetchall():
            main_seeds.setdefault(community, handle)
        cur.execute(
            "SELECT modularity FROM collection_runs WHERE status IN ('completed', 'partial') AND modularity IS NOT NULL ORDER BY id DESC LIMIT 1"
        )
        modularity_row = cur.fetchone()
        cur.execute(
            """
            SELECT n.community, count(*), coalesce(avg(p.sentiment_score), 0),
                   count(*) FILTER (WHERE p.sentiment_label = 'positive'),
                   count(*) FILTER (WHERE p.sentiment_label = 'negative'),
                   count(*) FILTER (WHERE p.sentiment_label = 'neutral')
            FROM posts p JOIN nodes n ON n.did = p.did
            WHERE n.community IS NOT NULL
            GROUP BY n.community
            """
        )
        sentiment_rows = cur.fetchall()
        cur.execute(
            """
            SELECT n.community, p.sentiment_source, count(*)
            FROM posts p JOIN nodes n ON n.did = p.did
            WHERE n.community IS NOT NULL
            GROUP BY n.community, p.sentiment_source
            """
        )
        sentiment_sources_rows = cur.fetchall()
        cur.execute(
            "SELECT id, finished_at, days, status, failed_seeds, truncations FROM collection_runs ORDER BY id DESC LIMIT 1"
        )
        last_run_row = cur.fetchone()
    measured = bool(quality and quality[0])
    candidates_total = sum(
        1
        for seed in json.loads((BASE_DIR / "seeds.json").read_text(encoding="utf-8"))
        if seed.get("candidature_declaree")
    )
    sources_by_community = {}
    for community, source, count in sentiment_sources_rows:
        sources_by_community.setdefault(community, {})[source or "inconnu"] = count
    sentiment_by_community = [
        {
            "community": row[0],
            "label": main_seeds.get(row[0]) or f"Communauté {row[0]}",
            "count": row[1],
            "average": row[2] if measured else None,
            "positive": row[3],
            "negative": row[4],
            "neutral": row[5],
            "sources": sources_by_community.get(row[0], {}),
        }
        for row in sentiment_rows
    ]
    last_run = None
    if last_run_row:
        last_run = {
            "id": last_run_row[0],
            "finished_at": str(last_run_row[1]) if last_run_row[1] else None,
            "days": last_run_row[2],
            "status": last_run_row[3],
            "failed_seeds": last_run_row[4] or [],
            "truncations": last_run_row[5] or {},
        }
    return {
        "nodes": nodes,
        "seeds": seeds,
        "seeds_reliable": seeds_reliable,
        "candidates_declared": candidates_declared,
        "candidates_total": candidates_total,
        "communities": communities,
        "communities_detail": [
            {
                "id": community,
                "label": main_seeds.get(community) or f"Communauté {community}",
                "size": size,
            }
            for community, size in community_sizes
        ],
        "modularity": modularity_row[0] if modularity_row else None,
        "flagged": flagged,
        "edges": edges,
        "posts": row[0],
        "contents_by_kind": contents_by_kind,
        "sentiment_avg": row[1] if measured else None,
        "sentiment_avg_status": "mesure" if measured else "nonMesure",
        "sentiment_coverage": coverage,
        "sentiment_quality": (
            {"annotated": quality[0], "precision": quality[1]} if measured else None
        ),
        "sentiment_by_community": sentiment_by_community,
        "last_run": last_run,
        "positive": row[2],
        "negative": row[3],
        "neutral": row[4],
    }


@app.get("/api/sankey")
def sankey(
    from_date: date | None = Query(default=None, alias="from"),
    to_date: date | None = Query(default=None, alias="to"),
):
    date_filter = ""
    params: list = []
    if from_date:
        date_filter += " AND COALESCE(e.occurred_at, p.created_at)::date >= %s"
        params.append(from_date)
    if to_date:
        date_filter += " AND COALESCE(e.occurred_at, p.created_at)::date <= %s"
        params.append(to_date)
    with pg_cursor() as cur:
        cur.execute(
            """
            SELECT min(d)::date, max(d)::date FROM (
                SELECT created_at AS d FROM posts
                UNION ALL
                SELECT occurred_at AS d FROM edges WHERE occurred_at IS NOT NULL
            ) t
            """
        )
        range_row = cur.fetchone()
        cur.execute("SELECT DISTINCT community FROM nodes WHERE candidature_declaree AND community IS NOT NULL")
        candidate_communities = {row[0] for row in cur.fetchall()}
        cur.execute(
            f"""
            SELECT na.community, nb.community, p.parent_uri, count(*)
            FROM edges e
            JOIN nodes na ON na.did = e.target_did
            JOIN nodes nb ON nb.did = e.source_did
            JOIN posts p ON p.uri = e.ref_uri
            WHERE e.kind = 'reply' AND na.community IS NOT NULL AND nb.community IS NOT NULL
            {date_filter}
            GROUP BY na.community, nb.community, p.parent_uri
            """,
            params,
        )
        comment_rows = cur.fetchall()
        cur.execute(
            f"""
            SELECT na.community, nb.community, e.ref_uri, count(*)
            FROM edges e
            JOIN nodes na ON na.did = e.target_did
            JOIN nodes nb ON nb.did = e.source_did
            JOIN posts p ON p.uri = e.ref_uri
            WHERE e.kind = 'repost' AND na.community IS NOT NULL AND nb.community IS NOT NULL
            {date_filter}
            GROUP BY na.community, nb.community, e.ref_uri
            """,
            params,
        )
        repost_rows = cur.fetchall()
        cur.execute(
            """
            SELECT community, handle FROM nodes
            WHERE community IS NOT NULL AND is_seed AND handle IS NOT NULL
            ORDER BY community, COALESCE((metrics->>'weighted_degree')::float, 0) DESC, handle
            """
        )
        main_seeds = {}
        for community, handle in cur.fetchall():
            main_seeds.setdefault(community, handle)
    flows: dict = {}
    for source, target, post_uri, count in comment_rows:
        flow = flows.setdefault((source, target), {"posts": set(), "comments": 0, "reposts": 0})
        flow["posts"].add(post_uri)
        flow["comments"] += count
    for source, target, post_uri, count in repost_rows:
        flow = flows.setdefault((source, target), {"posts": set(), "comments": 0, "reposts": 0})
        flow["posts"].add(post_uri)
        flow["reposts"] += count
    flows = {key: value for key, value in flows.items() if key[0] != key[1]}
    if candidate_communities:
        flows = {
            key: value
            for key, value in flows.items()
            if key[0] in candidate_communities or key[1] in candidate_communities
        }
    communities = sorted({community for flow in flows for community in flow})
    index = {community: position for position, community in enumerate(communities)}
    labels = [main_seeds.get(community) or f"Communauté {community}" for community in communities]
    links = []
    for (source, target), flow in sorted(flows.items()):
        links.append(
            {
                "source": index[source],
                "target": index[target],
                "value": flow["comments"] + flow["reposts"],
                "posts": len(flow["posts"]),
                "comments": flow["comments"],
                "reposts": flow["reposts"],
            }
        )
    matrix_values = [[0] * len(communities) for _ in communities]
    for (source, target), flow in flows.items():
        matrix_values[index[source]][index[target]] += flow["comments"] + flow["reposts"]
    return {
        "range": {"min": str(range_row[0]), "max": str(range_row[1])} if range_row[0] else None,
        "candidates": [index[community] for community in candidate_communities if community in index],
        "labels": labels,
        "links": links,
        "matrix": {"labels": labels, "values": matrix_values},
    }


@app.get("/api/timeline")
def timeline():
    with pg_cursor() as cur:
        cur.execute(
            """
            SELECT p.created_at::date AS day, n.community, p.kind, count(*)
            FROM posts p JOIN nodes n ON n.did = p.did
            WHERE n.community IS NOT NULL
            GROUP BY day, n.community, p.kind
            """
        )
        content_rows = cur.fetchall()
        cur.execute(
            """
            SELECT e.occurred_at::date AS day, n.community, count(*)
            FROM edges e JOIN nodes n ON n.did = e.source_did
            WHERE e.kind = 'repost' AND n.community IS NOT NULL AND e.occurred_at IS NOT NULL
            GROUP BY day, n.community
            """
        )
        repost_rows = cur.fetchall()
        cur.execute(
            """
            SELECT community, handle FROM nodes
            WHERE community IS NOT NULL AND is_seed AND handle IS NOT NULL
            ORDER BY community, COALESCE((metrics->>'weighted_degree')::float, 0) DESC, handle
            """
        )
        main_seeds = {}
        for community, handle in cur.fetchall():
            main_seeds.setdefault(community, handle)
    days = sorted({row[0] for row in content_rows} | {row[0] for row in repost_rows})
    communities = sorted({row[1] for row in content_rows} | {row[1] for row in repost_rows})
    data: dict = {}
    for day, community, kind, count in content_rows:
        entry = data.setdefault((community, day), {"post": 0, "comment": 0, "repost": 0})
        entry["post" if kind == "post" else "comment"] += count
    for day, community, count in repost_rows:
        entry = data.setdefault((community, day), {"post": 0, "comment": 0, "repost": 0})
        entry["repost"] += count
    series = []
    for community in communities:
        values = []
        details = []
        for day in days:
            entry = data.get((community, day), {"post": 0, "comment": 0, "repost": 0})
            values.append(entry["post"] + entry["comment"] + entry["repost"])
            details.append(entry)
        series.append(
            {
                "community": community,
                "label": main_seeds.get(community) or f"Communauté {community}",
                "values": values,
                "details": details,
            }
        )
    return {"dates": [str(day) for day in days], "series": series}


@app.get("/api/nodes/{did}")
def node_detail(did: str):
    with pg_cursor() as cur:
        cur.execute(
            """
            SELECT did, handle, display_name, description, entity_type, party, role,
                   is_seed, community, metrics, raw, linkedin,
                   candidature_declaree, source_url, verifie_le
            FROM nodes WHERE did = %s
            """,
            (did,),
        )
        row = cur.fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Node not found")
        node = {
            "did": row[0],
            "handle": row[1],
            "display_name": row[2],
            "description": row[3],
            "entity_type": row[4],
            "party": row[5],
            "role": row[6],
            "is_seed": row[7],
            "community": row[8],
            "metrics": as_json(row[9]),
            "raw": as_json(row[10]),
            "linkedin": row[11],
            "candidature_declaree": row[12],
            "source_url": row[13],
            "verifie_le": str(row[14]) if row[14] else None,
        }
        cur.execute(
            """
            SELECT uri, created_at, text, link_url, sentiment_score, sentiment_label, sentiment_source
            FROM posts WHERE did = %s AND kind = 'post'
            ORDER BY created_at DESC LIMIT 100
            """,
            (did,),
        )
        posts = [
            {
                "uri": item[0],
                "created_at": item[1],
                "text": item[2],
                "link_url": item[3],
                "sentiment_score": item[4],
                "sentiment_label": item[5],
                "sentiment_source": item[6],
            }
            for item in cur.fetchall()
        ]
        cur.execute(
            """
            SELECT uri, created_at, text, parent_uri, sentiment_score, sentiment_label, sentiment_source
            FROM posts WHERE did = %s AND kind = 'comment'
            ORDER BY created_at DESC LIMIT 100
            """,
            (did,),
        )
        comments = [
            {
                "uri": item[0],
                "created_at": item[1],
                "text": item[2],
                "parent_uri": item[3],
                "sentiment_score": item[4],
                "sentiment_label": item[5],
                "sentiment_source": item[6],
            }
            for item in cur.fetchall()
        ]
        cur.execute(
            """
            SELECT p.uri, p.did, p.handle, p.created_at, p.text, p.parent_uri
            FROM posts p JOIN posts parent ON p.parent_uri = parent.uri
            WHERE parent.did = %s AND p.kind = 'comment'
            ORDER BY p.created_at DESC LIMIT 100
            """,
            (did,),
        )
        replies = [
            {
                "uri": item[0],
                "did": item[1],
                "handle": item[2],
                "created_at": item[3],
                "text": item[4],
                "parent_uri": item[5],
            }
            for item in cur.fetchall()
        ]
        cur.execute("SELECT kind, count(*) FROM edges WHERE source_did = %s GROUP BY kind", (did,))
        activity = {item[0]: item[1] for item in cur.fetchall()}
        cur.execute("SELECT kind, count(*) FROM posts WHERE did = %s GROUP BY kind", (did,))
        activity.update({item[0]: item[1] for item in cur.fetchall()})
        cur.execute(
            """
            SELECT count(*) FROM posts p JOIN posts parent ON p.parent_uri = parent.uri
            WHERE parent.did = %s AND p.kind = 'comment'
            """,
            (did,),
        )
        activity["replies_received"] = cur.fetchone()[0]
        cur.execute(
            """
            SELECT coalesce(avg(sentiment_score), 0),
                   count(*) FILTER (WHERE sentiment_label = 'positive'),
                   count(*) FILTER (WHERE sentiment_label = 'negative'),
                   count(*) FILTER (WHERE sentiment_label = 'neutral')
            FROM posts WHERE did = %s
            """,
            (did,),
        )
        sentiment = cur.fetchone()
        cur.execute(
            "SELECT sentiment_source, count(*) FROM posts WHERE did = %s GROUP BY sentiment_source",
            (did,),
        )
        sentiment_sources = {source or "inconnu": count for source, count in cur.fetchall()}
    return {
        "node": node,
        "activity": activity,
        "sentiment": {
            "average": sentiment[0],
            "positive": sentiment[1],
            "negative": sentiment[2],
            "neutral": sentiment[3],
            "sources": sentiment_sources,
        },
        "posts": posts,
        "comments": comments,
        "replies": replies,
    }
