from fastapi.testclient import TestClient

from src.api.app import app


def test_health_and_graph():
    with TestClient(app) as client:
        health = client.get("/api/health").json()
        assert all(value in {"ok", "disabled"} for value in health.values()), health
        graph = client.get("/api/graph").json()
        assert "nodes" in graph and "edges" in graph
