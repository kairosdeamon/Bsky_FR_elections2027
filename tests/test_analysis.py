import networkx as nx

from src.analysis.metrics import build_graph, community_metrics, layout_graph, sentiment_fr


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


def test_layout_graph_dynamic_spacing():
    def weighted(graph):
        for source, target in graph.edges:
            graph[source][target]["weight"] = 1
        return graph

    def extent(graph):
        positions = layout_graph(graph)
        return max(max(abs(coordinate) for coordinate in position) for position in positions.values())

    small = weighted(nx.gnm_random_graph(50, 120, seed=1))
    large = weighted(nx.gnm_random_graph(500, 2000, seed=1))
    assert extent(large) > extent(small)
