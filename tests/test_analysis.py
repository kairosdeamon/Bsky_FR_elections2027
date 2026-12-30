from analysis import build_graph, community_metrics, sentiment_fr


def test_sentiment_fr():
    score, label = sentiment_fr("Quel excellent et heureux jour de victoire !")
    assert score > 0
    assert label == "positive"
    score, label = sentiment_fr("Une fausse info et une crise dangereux")
    assert score < 0
    assert label == "negative"
    assert sentiment_fr("Bonjour") == (0.0, "neutral")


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
