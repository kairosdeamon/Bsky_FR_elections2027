from datetime import date

from fastapi.testclient import TestClient

import src.api.app as app_module


def test_sankey_from_to_aliases_and_validation(monkeypatch):
    calls = []

    class FakeCursor:
        def execute(self, sql, params=None):
            calls.append(params)

        def fetchone(self):
            return (date(2026, 12, 20), date(2026, 12, 29))

        def fetchall(self):
            return []

    class FakeContext:
        def __enter__(self):
            return FakeCursor()

        def __exit__(self, *args):
            return False

    monkeypatch.setattr(app_module, "pg_cursor", lambda: FakeContext())
    client = TestClient(app_module.app)

    response = client.get("/api/sankey", params={"from": "2026-12-22", "to": "2026-12-26"})
    assert response.status_code == 200
    flattened = [value for call in calls if call for value in call]
    assert date(2026, 12, 22) in flattened
    assert date(2026, 12, 26) in flattened

    assert client.get("/api/sankey", params={"from": "not-a-date"}).status_code == 422
