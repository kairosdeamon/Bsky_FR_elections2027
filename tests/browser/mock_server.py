"""Serveur HTTP mocké pour les tests navigateur : sert le frontend et des API
avec des fixtures déterministes, sans PostgreSQL/Redis/Neo4j."""

import json
from collections import defaultdict
from datetime import date, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

ROOT = Path(__file__).parent.parent.parent

NODES = [
    {"did": "did:plc:alice", "candidature_declaree": True, "handle": "alice.bsky.social", "display_name": "Alice Candidate", "entity_type": "person", "party": "Parti A", "role": "candidat", "is_seed": True, "community": 0, "linkedin": "https://www.linkedin.com/in/alice"},
    {"did": "did:plc:bob", "handle": "bob.bsky.social", "display_name": "Bob Parti", "entity_type": "organization", "party": "Parti B", "role": "parti", "is_seed": True, "community": 1},
    {"did": "did:plc:carol", "candidature_declaree": True, "handle": "carol.bsky.social", "display_name": "Carol Candidate", "entity_type": "person", "party": "Parti A", "role": "candidat", "is_seed": True, "community": 0},
    {"did": "did:plc:dave", "handle": "dave.bsky.social", "display_name": "Dave Parti", "entity_type": "organization", "party": "Parti C", "role": "parti", "is_seed": True, "community": 2},
    {"did": "did:plc:erin", "handle": "erin.bsky.social", "display_name": "Erin Impostor", "entity_type": "person", "party": "Parti A", "role": "impersonator", "is_seed": True, "community": 0},
    {"did": "did:plc:frank", "handle": "frank.bsky.social", "display_name": "Frank Officieux", "entity_type": "organization", "party": "Parti B", "role": "non_official", "is_seed": True, "community": 1},
    {"did": "did:plc:gina", "handle": "gina.bsky.social", "display_name": "Gina", "entity_type": "person", "party": None, "role": None, "is_seed": False, "community": 0},
    {"did": "did:plc:henry", "handle": "henry.bsky.social", "display_name": "Henry", "entity_type": "person", "party": None, "role": None, "is_seed": False, "community": 0},
    {"did": "did:plc:iris", "handle": "iris.bsky.social", "display_name": "Iris", "entity_type": "person", "party": None, "role": None, "is_seed": False, "community": 2},
    {"did": "did:plc:jack", "handle": "jack.bsky.social", "display_name": "Jack", "entity_type": "person", "party": None, "role": None, "is_seed": False, "community": 0},
    {"did": "did:plc:kate", "handle": "kate.bsky.social", "display_name": "Kate", "entity_type": "person", "party": None, "role": None, "is_seed": False, "community": 0},
    {"did": "did:plc:liam", "handle": "liam.bsky.social", "display_name": "Liam", "entity_type": "person", "party": None, "role": None, "is_seed": False, "community": 2},
]

POSITIONS = [
    (1.5, 0.0, 0.0), (-1.5, 0.0, 0.0), (0.0, 1.5, 0.0), (0.0, -1.5, 0.0),
    (0.0, 0.0, 1.5), (0.0, 0.0, -1.5), (1.0, 1.0, 1.0), (-1.0, 1.0, -1.0),
    (1.0, -1.0, -1.0), (-1.0, -1.0, 1.0), (0.7, 0.7, -0.7), (-0.7, -0.7, 0.7),
]
for index, (node, position) in enumerate(zip(NODES, POSITIONS)):
    node["x"], node["y"], node["z"] = position
    node["metrics"] = {
        "degree": 3,
        "centrality": 0.2,
        "pagerank": round(0.05 + (index % 5) * 0.02, 3),
        "loyalty": 0.5,
        "interference": 0.5,
    }
    node["description"] = f"Profil de test de {node['display_name']}."

EDGES = [
    {"source": "did:plc:alice", "target": "did:plc:bob", "kind": "follow", "ref": "did:plc:bob"},
    {"source": "did:plc:carol", "target": "did:plc:alice", "kind": "reply", "ref": "at://did:plc:carol/app.bsky.feed.post/1", "date": "2026-12-21"},
    {"source": "did:plc:dave", "target": "did:plc:alice", "kind": "repost", "ref": "at://did:plc:dave/app.bsky.feed.post/2", "date": "2026-12-22"},
    {"source": "did:plc:erin", "target": "did:plc:carol", "kind": "reply", "ref": "at://did:plc:erin/app.bsky.feed.post/3", "date": "2026-12-23"},
    {"source": "did:plc:frank", "target": "did:plc:bob", "kind": "follow", "ref": "did:plc:bob"},
    {"source": "did:plc:gina", "target": "did:plc:alice", "kind": "follow", "ref": "did:plc:alice"},
    {"source": "did:plc:henry", "target": "did:plc:bob", "kind": "reply", "ref": "at://did:plc:henry/app.bsky.feed.post/4", "date": "2026-12-24"},
    {"source": "did:plc:iris", "target": "did:plc:dave", "kind": "repost", "ref": "at://did:plc:iris/app.bsky.feed.post/5", "date": "2026-12-25"},
    {"source": "did:plc:jack", "target": "did:plc:carol", "kind": "follow", "ref": "did:plc:carol"},
    {"source": "did:plc:kate", "target": "did:plc:frank", "kind": "reply", "ref": "at://did:plc:kate/app.bsky.feed.post/6", "date": "2026-12-26"},
]

TEXTS = [
    "Quelle belle victoire pour la démocratie !", "Une fausse info et une crise dangereux",
    "Bonjour tout le monde", "Excellent jour de victoire", "Une attaque injuste",
    "Je suis optimiste pour 2027", "Déception après ce débat", "Bravo pour ce résultat",
]

POSTS = []
start = date(2026, 12, 20)
for index in range(24):
    day = start + timedelta(days=index % 10)
    kind = "comment" if index % 3 == 0 else "post"
    label = ["positive", "negative", "neutral"][index % 3]
    score = {"positive": 0.8, "negative": -0.6, "neutral": 0.0}[label]
    POSTS.append({
        "uri": f"at://did:plc:alice/app.bsky.feed.post/{index}",
        "did": ["did:plc:alice", "did:plc:carol", "did:plc:bob"][index % 3],
        "handle": ["alice.bsky.social", "carol.bsky.social", "bob.bsky.social"][index % 3],
        "created_at": f"{day.isoformat()}T10:00:00+00:00",
        "kind": kind,
        "text": TEXTS[index % len(TEXTS)],
        "sentiment_label": label,
        "sentiment_score": score,
        "sentiment_source": "lexicon",
        "link_url": None,
        "parent_uri": None,
    })


def community_labels():
    labels = {}
    for community in sorted({node["community"] for node in NODES if node["community"] is not None}):
        seeds = sorted(
            node["handle"] for node in NODES
            if node["community"] == community and node["is_seed"]
        )
        labels[community] = seeds[0] if seeds else f"Communauté {community}"
    return labels


def sankey_row(from_date=None, to_date=None):
    community_of = {node["did"]: node["community"] for node in NODES}
    candidate_communities = {node["community"] for node in NODES if node.get("candidature_declaree")}
    flows = {}
    for edge in EDGES:
        if edge["kind"] not in {"reply", "repost"}:
            continue
        edge_date = edge.get("date")
        if from_date and edge_date and edge_date < from_date:
            continue
        if to_date and edge_date and edge_date > to_date:
            continue
        source = community_of[edge["target"]]
        target = community_of[edge["source"]]
        if source == target:
            continue
        if candidate_communities and source not in candidate_communities and target not in candidate_communities:
            continue
        flow = flows.setdefault((source, target), {"posts": set(), "comments": 0, "reposts": 0})
        flow["posts"].add(edge["ref"])
        if edge["kind"] == "reply":
            flow["comments"] += 1
        else:
            flow["reposts"] += 1
    communities = sorted({community for flow in flows for community in flow})
    index = {community: position for position, community in enumerate(communities)}
    labels_map = community_labels()
    labels = [labels_map.get(community, f"Communauté {community}") for community in communities]
    links = [
        {
            "source": index[source],
            "target": index[target],
            "value": flow["comments"] + flow["reposts"],
            "posts": len(flow["posts"]),
            "comments": flow["comments"],
            "reposts": flow["reposts"],
        }
        for (source, target), flow in sorted(flows.items())
    ]
    matrix_values = [[0] * len(communities) for _ in communities]
    for (source, target), flow in flows.items():
        matrix_values[index[source]][index[target]] += flow["comments"] + flow["reposts"]
    dates = sorted(post["created_at"][:10] for post in POSTS)
    return {
        "range": {"min": dates[0], "max": dates[-1]},
        "candidates": [index[community] for community in candidate_communities if community in index],
        "labels": labels,
        "links": links,
        "matrix": {"labels": labels, "values": matrix_values},
    }


def timeline_row():
    labels_map = community_labels()
    node_community = {node["did"]: node["community"] for node in NODES}
    days = sorted(
        {post["created_at"][:10] for post in POSTS}
        | {edge["date"] for edge in EDGES if edge["kind"] == "repost" and edge.get("date")}
    )
    communities = sorted({node["community"] for node in NODES if node["community"] is not None})
    series = []
    for community in communities:
        values = []
        details = []
        for day in days:
            entry = {"post": 0, "comment": 0, "repost": 0}
            for post in POSTS:
                if node_community.get(post["did"]) == community and post["created_at"][:10] == day:
                    entry["post" if post["kind"] == "post" else "comment"] += 1
            for edge in EDGES:
                if (
                    edge["kind"] == "repost"
                    and edge.get("date") == day
                    and node_community.get(edge["source"]) == community
                ):
                    entry["repost"] += 1
            values.append(entry["post"] + entry["comment"] + entry["repost"])
            details.append(entry)
        series.append({
            "community": community,
            "label": labels_map.get(community, f"Communauté {community}"),
            "values": values,
            "details": details,
        })
    return {"dates": days, "series": series}


def indicator_row():
    labels = defaultdict(int)
    for post in POSTS:
        labels[post["sentiment_label"]] += 1
    edges = defaultdict(int)
    for edge in EDGES:
        edges[edge["kind"]] += 1
    contents_by_kind = defaultdict(int)
    for post in POSTS:
        contents_by_kind[post["kind"]] += 1
    labels_map = community_labels()
    node_community = {node["did"]: node["community"] for node in NODES}
    communities_detail = [
        {
            "id": community,
            "label": labels_map[community],
            "size": sum(1 for node in NODES if node["community"] == community),
        }
        for community in sorted({node["community"] for node in NODES})
    ]
    sentiment_by_community = []
    for community in sorted({node["community"] for node in NODES}):
        posts_c = [post for post in POSTS if node_community.get(post["did"]) == community]
        labels_c = defaultdict(int)
        for post in posts_c:
            labels_c[post["sentiment_label"]] += 1
        sentiment_by_community.append({
            "community": community,
            "label": labels_map[community],
            "count": len(posts_c),
            "average": None,
            "positive": labels_c["positive"],
            "negative": labels_c["negative"],
            "neutral": labels_c["neutral"],
            "sources": {"lexicon": len(posts_c)},
        })
    return {
        "nodes": len(NODES),
        "seeds": sum(1 for node in NODES if node["is_seed"]),
        "seeds_reliable": sum(
            1 for node in NODES
            if node["is_seed"] and node["role"] not in {"impersonator", "non_official"}
        ),
        "candidates_declared": sum(1 for node in NODES if node.get("candidature_declaree")),
        "candidates_total": 2,
        "communities": len({node["community"] for node in NODES}),
        "communities_detail": communities_detail,
        "modularity": 0.42,
        "flagged": sum(1 for node in NODES if node["role"] in {"impersonator", "non_official"}),
        "edges": dict(edges),
        "posts": len(POSTS),
        "contents_by_kind": dict(contents_by_kind),
        "sentiment_by_community": sentiment_by_community,
        "last_run": {
            "id": 1,
            "finished_at": "2026-12-31T10:00:00+00:00",
            "days": 14,
            "status": "completed",
            "failed_seeds": [],
            "truncations": {},
        },
        "sentiment_avg": None,
        "sentiment_avg_status": "nonMesure",
        "sentiment_coverage": {"lexicon": len(POSTS)},
        "sentiment_quality": None,
        "positive": labels["positive"],
        "negative": labels["negative"],
        "neutral": labels["neutral"],
    }


def node_detail(did):
    node = next((item for item in NODES if item["did"] == did), None)
    if node is None:
        return None
    posts = [post for post in POSTS if post["did"] == did and post["kind"] == "post"]
    comments = [post for post in POSTS if post["did"] == did and post["kind"] == "comment"]
    labels = defaultdict(int)
    for post in POSTS:
        if post["did"] == did:
            labels[post["sentiment_label"]] += 1
    scores = [post["sentiment_score"] for post in POSTS if post["did"] == did]
    return {
        "node": node,
        "activity": {"post": len(posts), "comment": len(comments), "repost": 1, "follow": 1, "replies_received": 2},
        "sentiment": {
            "average": round(sum(scores) / len(scores), 4) if scores else 0,
            "positive": labels["positive"], "negative": labels["negative"], "neutral": labels["neutral"],
            "sources": {"lexicon": len(scores)},
        },
        "posts": posts,
        "comments": comments,
        "replies": [],
    }


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send_json(self, payload, status=200):
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def send_file(self, path, content_type):
        body = path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        parsed = urlparse(self.path)
        path = unquote(parsed.path)
        query = parse_qs(parsed.query)
        if path == "/":
            self.send_file(ROOT / "static" / "index.html", "text/html; charset=utf-8")
        elif path == "/static/plotly-2.35.2.min.js":
            self.send_file(ROOT / "static" / "plotly-2.35.2.min.js", "application/javascript")
            return
        dataset = self.server.dataset
        routes = {
            "/api/health": "health",
            "/api/graph": "graph",
            "/api/timeline": "timeline",
            "/api/sankey": "sankey",
            "/api/indicators": "indicators",
        }
        if path in routes:
            payload = dataset[routes[path]]
            if callable(payload):
                payload = payload(query) if path == "/api/sankey" else payload()
            self.send_json(payload)
        elif path.startswith("/api/nodes/"):
            detail = dataset["node_detail"](path[len("/api/nodes/"):])
            if detail is None:
                self.send_json({"detail": "Node not found"}, status=404)
            else:
                self.send_json(detail)
        else:
            self.send_json({"detail": "Not found"}, status=404)


def default_dataset():
    def graph_payload():
        labels = community_labels()
        return {
            "nodes": NODES,
            "edges": EDGES,
            "communities": [{"id": community, "label": label} for community, label in labels.items()],
        }

    return {
        "health": lambda: {"postgresql": "ok", "redis": "ok", "neo4j": "ok"},
        "graph": graph_payload,
        "timeline": timeline_row,
        "sankey": lambda query: sankey_row(
            from_date=query.get("from", [None])[0], to_date=query.get("to", [None])[0]
        ),
        "indicators": indicator_row,
        "node_detail": node_detail,
    }


def large_dataset(count=5000, communities_count=33):
    """Dataset volumineux (M5) : `count` nœuds répartis sur `communities_count`
    communautés, les 60 premiers étant des seeds."""
    nodes = []
    for index in range(count):
        nodes.append({
            "did": f"did:plc:large{index}",
            "handle": f"large{index:05d}.bsky.social",
            "display_name": f"Compte {index}",
            "entity_type": "person",
            "party": None,
            "role": "candidat" if index < 60 else None,
            "is_seed": index < 60,
            "community": index % communities_count,
            "x": (index % 100) * 0.1,
            "y": ((index // 100) % 100) * 0.1,
            "z": (index % 7) * 0.1,
            "metrics": {"degree": 1, "pagerank": 0.001 * (index % 10)},
        })
    edges = [
        {"source": f"did:plc:large{i}", "target": f"did:plc:large{(i + 1) % count}", "kind": "follow", "ref": f"did:plc:large{(i + 1) % count}"}
        for i in range(200)
    ] + [
        {"source": f"did:plc:large{i}", "target": f"did:plc:large{(i + 2) % count}", "kind": "reply", "ref": f"at://did:plc:large{i}/post/{i}", "date": "2026-12-21"}
        for i in range(50)
    ]
    return {
        "health": lambda: {"postgresql": "ok", "redis": "ok", "neo4j": "ok"},
        "graph": lambda: {
            "nodes": nodes,
            "edges": edges,
            "communities": [{"id": community, "label": f"Communauté {community}"} for community in range(communities_count)],
        },
        "timeline": timeline_row,
        "sankey": lambda query: sankey_row(),
        "indicators": indicator_row,
        "node_detail": lambda did: None,
    }


def create_server(port=0, dataset=None):
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.dataset = dataset if dataset is not None else default_dataset()
    return server


def create_large_server(count=5000):
    return create_server(dataset=large_dataset(count=count))


if __name__ == "__main__":
    server = create_server(port=8765)
    print("Mock server on http://127.0.0.1:8765")
    server.serve_forever()
