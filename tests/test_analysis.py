import math
import time

import networkx as nx
import pytest

from src.analysis.metrics import build_graph, community_metrics, layout_graph, layout_k, sentiment_fr


def test_sentiment_fr():
    score, label = sentiment_fr("Quel excellent et heureux jour de victoire !")
    assert score > 0
    assert label == "positive"
    score, label = sentiment_fr("Une fausse info et une crise dangereux")
    assert score < 0
    assert label == "negative"
    assert sentiment_fr("Bonjour") == (0.0, "neutral")


def test_sentiment_fr_negation_and_plurals():
    score, label = sentiment_fr("Ce n'est pas bien")
    assert score < 0 and label == "negative"
    score, label = sentiment_fr("Les violences continuent")
    assert score < 0 and label == "negative"
    score, label = sentiment_fr("Il a bien menti")
    assert score <= 0 and label != "positive"
    score, label = sentiment_fr("Aucune violence")
    assert score >= 0 and label != "negative"


def test_community_metrics():
    nodes = [{"did": "a"}, {"did": "b"}, {"did": "c"}]
    edges = [
        {"source_did": "a", "target_did": "b", "kind": "reply", "ref_uri": "1"},
        {"source_did": "b", "target_did": "a", "kind": "repost", "ref_uri": "2"},
        {"source_did": "a", "target_did": "c", "kind": "reply", "ref_uri": "3"},
        {"source_did": "b", "target_did": "c", "kind": "follow", "ref_uri": "4"},
    ]
    graph = build_graph(nodes, edges)
    _, metrics = community_metrics(graph, [{"a", "b"}, {"c"}], edges)
    assert metrics["a"]["internal_interactions"] == 2
    assert metrics["a"]["external_interactions"] == 1
    assert metrics["a"]["loyalty"] == round(2 / 3, 4)
    assert metrics["a"]["interference"] == round(1 / 3, 4)
    assert metrics["c"]["internal_interactions"] == 0
    assert metrics["c"]["external_interactions"] == 1
    assert metrics["a"]["pagerank"] > 0


def test_community_metrics_loyalty_null_without_interactions():
    nodes = [{"did": "a"}, {"did": "b"}]
    edges = [{"source_did": "a", "target_did": "b", "kind": "follow", "ref_uri": "1"}]
    graph = build_graph(nodes, edges)
    _, metrics = community_metrics(graph, [{"a"}, {"b"}], edges)
    assert metrics["a"]["loyalty"] is None
    assert metrics["a"]["interference"] is None
    assert metrics["a"]["pagerank"] > 0


def test_layout_k_adapts_to_count():
    assert layout_k(0) == 1.0
    assert layout_k(1) == 1.0
    assert layout_k(50) == pytest.approx(1 / math.sqrt(50))
    assert layout_k(500) == pytest.approx(max(1.0, 5 ** (1 / 3)) / math.sqrt(500))
    assert layout_k(500) > 1 / math.sqrt(500)
    assert layout_k(1400) * math.sqrt(1400) > layout_k(500) * math.sqrt(500)


def test_layout_graph_positions_normalized():
    graph = nx.gnm_random_graph(200, 400, seed=1)
    positions = layout_graph(graph)
    extent = max(max(abs(coordinate) for coordinate in position) for position in positions.values())
    assert extent <= 2.0
    assert len(positions) == graph.number_of_nodes()


def test_layout_graph_is_deterministic():
    nodes = [{"did": f"n{i}"} for i in range(30)]
    edges = [
        {"source_did": "n0", "target_did": "n1", "kind": "reply", "ref_uri": "1"},
        {"source_did": "n1", "target_did": "n2", "kind": "repost", "ref_uri": "2"},
        {"source_did": "n2", "target_did": "n3", "kind": "follow", "ref_uri": "3"},
        {"source_did": "n3", "target_did": "n0", "kind": "follow", "ref_uri": "4"},
    ]
    graph = build_graph(nodes, edges)
    assert layout_graph(graph) == layout_graph(graph)


def test_layout_graph_places_follow_only_nodes_near_targets():
    nodes = [{"did": did} for did in ("a", "b", "c")]
    edges = [
        {"source_did": "a", "target_did": "b", "kind": "reply", "ref_uri": "1"},
        {"source_did": "c", "target_did": "a", "kind": "follow", "ref_uri": "2"},
    ]
    positions = layout_graph(build_graph(nodes, edges))
    assert set(positions) == {"a", "b", "c"}
    assert math.dist(positions["c"], positions["a"]) < 0.5


def test_layout_graph_only_follows_positions_all_nodes():
    nodes = [{"did": did} for did in ("a", "b", "c", "d")]
    edges = [
        {"source_did": "a", "target_did": "b", "kind": "follow", "ref_uri": "1"},
        {"source_did": "b", "target_did": "c", "kind": "follow", "ref_uri": "2"},
        {"source_did": "c", "target_did": "d", "kind": "follow", "ref_uri": "3"},
    ]
    graph = build_graph(nodes, edges)
    positions = layout_graph(graph)
    assert len(positions) == 4
    assert len(set(positions.values())) == 4
    assert positions == layout_graph(graph)


def test_layout_graph_large_graph_under_10_seconds():
    core_size, periphery_size = 1200, 4800
    nodes = [{"did": f"core{i}"} for i in range(core_size)] + [
        {"did": f"periph{i}"} for i in range(periphery_size)
    ]
    edges = []
    for i in range(core_size):
        edges.append({"source_did": f"core{i}", "target_did": f"core{(i + 1) % core_size}", "kind": "reply", "ref_uri": f"r{i}"})
        if i % 2 == 0:
            edges.append({"source_did": f"core{i}", "target_did": f"core{(i + 7) % core_size}", "kind": "repost", "ref_uri": f"p{i}"})
    for i in range(periphery_size):
        for j in range(2):
            edges.append({"source_did": f"periph{i}", "target_did": f"core{(i + j) % core_size}", "kind": "follow", "ref_uri": f"f{i}_{j}"})
    graph = build_graph(nodes, edges)
    started = time.monotonic()
    positions = layout_graph(graph)
    elapsed = time.monotonic() - started
    assert len(positions) == core_size + periphery_size
    assert elapsed < 10, f"layout_graph a pris {elapsed:.1f}s"


def test_stabilize_community_ids_reuses_previous_ids():
    from src.analysis.metrics import stabilize_community_ids

    previous = {"a": 0, "b": 0, "c": 1, "d": 1}
    communities = [{"a", "b"}, {"c", "d"}, {"x", "y"}]
    result = stabilize_community_ids(communities, previous)
    assert result["a"] == 0 and result["b"] == 0
    assert result["c"] == 1 and result["d"] == 1
    assert result["x"] == result["y"]
    assert result["x"] not in (0, 1)


def test_stabilize_community_ids_jaccard_threshold():
    from src.analysis.metrics import stabilize_community_ids

    previous = {"a": 0, "b": 0, "c": 0, "d": 0}
    low = stabilize_community_ids([{"a", "x"}], previous)
    assert low["a"] != 0
    high = stabilize_community_ids([{"a", "b", "x", "y"}], previous)
    assert high["a"] == 0


def test_community_ids_stable_when_edges_removed():
    import random

    import networkx as nx

    from src.analysis.metrics import stabilize_community_ids

    nodes = [{"did": f"a{i}"} for i in range(50)] + [{"did": f"b{i}"} for i in range(50)]
    edges = []
    for i in range(50):
        for j in range(i + 1, 50):
            if (i + j) % 3 == 0:
                edges.append({"source_did": f"a{i}", "target_did": f"a{j}", "kind": "reply", "ref_uri": f"ra{i}_{j}"})
                edges.append({"source_did": f"b{i}", "target_did": f"b{j}", "kind": "reply", "ref_uri": f"rb{i}_{j}"})
    edges.append({"source_did": "a0", "target_did": "b0", "kind": "reply", "ref_uri": "bridge1"})
    edges.append({"source_did": "a1", "target_did": "b1", "kind": "repost", "ref_uri": "bridge2"})
    graph = build_graph(nodes, edges)
    communities = nx.community.louvain_communities(graph, weight="weight", seed=42)
    previous = {node: index for index, members in enumerate(communities) for node in members}
    rng = random.Random(7)
    removed = set(rng.sample(range(len(edges)), max(1, len(edges) // 100)))
    remaining = [edge for index, edge in enumerate(edges) if index not in removed]
    graph2 = build_graph(nodes, remaining)
    communities2 = nx.community.louvain_communities(graph2, weight="weight", seed=42)
    stabilized = stabilize_community_ids(communities2, previous)
    stable = sum(1 for node, cid in previous.items() if stabilized.get(node) == cid) / len(previous)
    assert stable >= 0.8, f"stabilité {stable:.1%}"
