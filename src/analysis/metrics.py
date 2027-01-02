import hashlib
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


def stabilize_community_ids(communities, previous, threshold=0.3):
    """Réattribue les identifiants de communautés en réutilisant l'identifiant
    précédent quand le coefficient de Jaccard avec l'ancienne communauté atteint
    `threshold` (affectation gloutonne par similarité décroissante)."""
    if not previous:
        return {node: index for index, members in enumerate(communities) for node in members}
    previous_members = defaultdict(set)
    for node, community_id in previous.items():
        previous_members[community_id].add(node)
    candidates = []
    for index, members in enumerate(communities):
        members = set(members)
        for community_id, old_members in previous_members.items():
            union = len(members | old_members)
            if not union:
                continue
            score = len(members & old_members) / union
            if score >= threshold:
                candidates.append((score, index, community_id))
    candidates.sort(key=lambda candidate: (-candidate[0], candidate[1], candidate[2]))
    assigned = {}
    used = set()
    for score, index, community_id in candidates:
        if index in assigned or community_id in used:
            continue
        assigned[index] = community_id
        used.add(community_id)
    next_id = max(previous_members, default=-1) + 1
    node_community = {}
    for index, members in enumerate(communities):
        community_id = assigned.get(index)
        if community_id is None:
            while next_id in used:
                next_id += 1
            community_id = next_id
            next_id += 1
            used.add(community_id)
        for node in members:
            node_community[node] = community_id
    return node_community


def community_metrics(graph, communities, edges, previous=None):
    node_community = stabilize_community_ids(communities, previous or {})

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


INTERACTION_KINDS = {"reply", "repost"}


def layout_graph(graph, k=None, core=None):
    """Positions 3D : layout spring sur le noyau d'interactions (réponses/reposts),
    puis placement déterministe des nœuds reliés uniquement par des follows à
    proximité de leurs cibles déjà positionnées. Le spring ne coûte que sur le
    noyau ; les arêtes sans kind (graphes génériques) sont traités comme des
    interactions."""
    count = graph.number_of_nodes()
    if count == 0:
        return {}
    if count == 1:
        return {next(iter(graph.nodes)): (0.0, 0.0, 0.0)}
    interaction_edges = [
        (source, target)
        for source, target, data in graph.edges(data=True)
        if data.get("kind") in INTERACTION_KINDS or data.get("kind") is None
    ]
    if core is None:
        core = {node for edge in interaction_edges for node in edge}
    core = [node for node in core if node in graph]
    positions = {}
    if core:
        core_set = set(core)
        core_graph = nx.Graph()
        core_graph.add_nodes_from(core)
        for source, target in interaction_edges:
            if source in core_set and target in core_set:
                core_graph.add_edge(source, target, weight=graph[source][target].get("weight", 1))
        spring = nx.spring_layout(
            core_graph, dim=3, seed=42, weight="weight", k=k or layout_k(len(core))
        )
        positions = {node: tuple(position) for node, position in spring.items()}
    follow_neighbors = defaultdict(list)
    for source, target, data in graph.edges(data=True):
        if data.get("kind") == "follow":
            follow_neighbors[source].append(target)
            follow_neighbors[target].append(source)
    for node in sorted(set(graph.nodes) - set(positions)):
        references = [
            positions[neighbor]
            for neighbor in sorted(follow_neighbors.get(node, ()))
            if neighbor in positions
        ]
        if references:
            base = tuple(sum(coordinates) / len(references) for coordinates in zip(*references))
        else:
            base = (0.0, 0.0, 0.0)
        digest = hashlib.sha256(str(node).encode("utf-8")).digest()
        angle = 2 * math.pi * int.from_bytes(digest[:2], "big") / 65536
        radius = 0.05 + 0.15 * int.from_bytes(digest[2:4], "big") / 65536
        height = 0.1 * (int.from_bytes(digest[4:6], "big") / 65536 - 0.5)
        offset = (radius * math.cos(angle), radius * math.sin(angle), height)
        positions[node] = tuple(
            base_coordinate + delta for base_coordinate, delta in zip(base, offset)
        )
    return positions
