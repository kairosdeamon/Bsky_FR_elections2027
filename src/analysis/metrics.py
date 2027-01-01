import math
from collections import defaultdict

import networkx as nx

from .sentiment import sentiment_fr


def build_graph(nodes, edges):
    graph = nx.Graph()
    for node in nodes:
        graph.add_node(node["did"], **node)
    for edge in edges:
        weight = 2 if edge["kind"] in {"reply", "repost"} else 1
        if graph.has_edge(edge["source_did"], edge["target_did"]):
            graph[edge["source_did"]][edge["target_did"]]["weight"] += weight
        else:
            graph.add_edge(
                edge["source_did"], edge["target_did"], weight=weight, kind=edge["kind"]
            )
    return graph


def community_metrics(graph, communities, edges):
    node_community = {}
    for community_id, members in enumerate(communities):
        for node in members:
            node_community[node] = community_id

    interaction_counts = defaultdict(lambda: {"internal": 0, "external": 0})
    for edge in edges:
        if edge["kind"] not in {"reply", "repost"}:
            continue
        source = edge["source_did"]
        target = edge["target_did"]
        if node_community.get(source) == node_community.get(target):
            interaction_counts[source]["internal"] += 1
            interaction_counts[target]["internal"] += 1
        else:
            interaction_counts[source]["external"] += 1
            interaction_counts[target]["external"] += 1

    degree_centrality = nx.degree_centrality(graph)
    try:
        pagerank = nx.pagerank(graph)
    except Exception:
        pagerank = {node: 0.0 for node in graph.nodes}
    metrics = {}
    for node in graph.nodes:
        counts = interaction_counts[node]
        total = counts["internal"] + counts["external"]
        metrics[node] = {
            "degree": graph.degree[node],
            "weighted_degree": graph.degree(node, weight="weight"),
            "centrality": round(degree_centrality.get(node, 0.0), 4),
            "pagerank": round(pagerank.get(node, 0.0), 6),
            "loyalty": round(counts["internal"] / total, 4) if total else None,
            "interference": round(counts["external"] / total, 4) if total else None,
            "internal_interactions": counts["internal"],
            "external_interactions": counts["external"],
        }
    return node_community, metrics


def layout_k(count):
    """Dispersion cible du layout spring : k par défaut (1/√n) amplifié pour les
    grands graphes afin de limiter les amas, sans multiplier les coordonnées."""
    if count <= 1:
        return 1.0
    return max(1.0, (count / 100) ** (1 / 3)) / math.sqrt(count)


def layout_graph(graph, k=None):
    count = graph.number_of_nodes()
    if count == 0:
        return {}
    if count == 1:
        return {next(iter(graph.nodes)): (0.0, 0.0, 0.0)}
    positions = nx.spring_layout(graph, dim=3, seed=42, weight="weight", k=k or layout_k(count))
    return {
        node: tuple(position)
        for node, position in positions.items()
    }
