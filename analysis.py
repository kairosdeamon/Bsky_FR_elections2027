import math
from collections import defaultdict

import networkx as nx

POSITIVE_WORDS = {
    "espoir", "espoirs", "bonus", "bon", "bonne", "bien", "bravo", "brillant",
    "content", "contente", "créatif", "créative", "excellent", "excellente", "fiable",
    "fort", "forte", "heureux", "heureuse", "joie", "optimiste", "positif", "positive",
    "réussi", "réussie", "succès", "soutien", "vertu", "victoire",
}
NEGATIVE_WORDS = {
    "attack", "attaque", "colère", "colérique", "crise", "dangereux", "dangereuse",
    "déception", "déçu", "déçue", "danger", "difficile", "difficulté", "erreur", "échec",
    "faible", "fausse", "fake", "hostile", "hostilité", "inquiétant", "inquiète", "mensonge",
    "négatif", "négative", "problème", "risque", "triste", "violence", "violent",
}


def sentiment_fr(text):
    if not text:
        return 0.0, "neutral"
    tokens = "".join(ch.lower() if ch.isalnum() else " " for ch in text).split()
    pos = sum(1 for token in tokens if token in POSITIVE_WORDS)
    neg = sum(1 for token in tokens if token in NEGATIVE_WORDS)
    if pos + neg == 0:
        return 0.0, "neutral"
    score = (pos - neg) / (pos + neg)
    label = "positive" if score > 0 else "negative" if score < 0 else "neutral"
    return round(score, 4), label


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
        eigenvector_centrality = nx.eigenvector_centrality_numpy(graph)
    except Exception:
        try:
            eigenvector_centrality = nx.pagerank(graph)
        except Exception:
            eigenvector_centrality = {node: 0.0 for node in graph.nodes}
    metrics = {}
    for node in graph.nodes:
        counts = interaction_counts[node]
        total = counts["internal"] + counts["external"]
        metrics[node] = {
            "degree": graph.degree[node],
            "weighted_degree": graph.degree(node, weight="weight"),
            "centrality": round(degree_centrality.get(node, 0.0), 4),
            "eigenvector_centrality": round(eigenvector_centrality.get(node, 0.0), 6),
            "loyalty": round(counts["internal"] / total, 4) if total else 0.0,
            "interference": round(counts["external"] / total, 4) if total else 0.0,
            "internal_interactions": counts["internal"],
            "external_interactions": counts["external"],
        }
    return node_community, metrics


def layout_graph(graph):
    count = graph.number_of_nodes()
    if count == 0:
        return {}
    if count == 1:
        return {next(iter(graph.nodes)): (0.0, 0.0, 0.0)}
    positions = nx.spring_layout(graph, dim=3, seed=42, weight="weight")
    scale = max(1.0, (count / 100) ** (1 / 3))
    return {
        node: tuple(coordinate * scale for coordinate in position)
        for node, position in positions.items()
    }
