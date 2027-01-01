import json

import requests

import src.analysis.sentiment as sentiment
from src.analysis.sentiment import sentiment_fr
from src.analysis.sentiment import SentimentQualifier


class FakeCache:
    def __init__(self):
        self.store = {}

    def get(self, key):
        return self.store.get(key)

    def setex(self, key, ttl, value):
        self.store[key] = value


class FakeResponse:
    def __init__(self, payload=None, status_code=200):
        self.payload = payload
        self.status_code = status_code

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"HTTP {self.status_code}")

    def json(self):
        return self.payload


def llm_payload(score, label):
    return {
        "choices": [
            {"message": {"content": json.dumps({"score": score, "label": label})}}
        ]
    }


def forbid_http(monkeypatch):
    def fail(*args, **kwargs):
        raise AssertionError("unexpected HTTP call")

    monkeypatch.setattr(sentiment.requests, "post", fail)


def test_qualify_without_api_key_uses_lexicon(monkeypatch):
    forbid_http(monkeypatch)
    qualifier = SentimentQualifier(api_key="")
    text = "Quel excellent et heureux jour de victoire !"
    score, label, source = qualifier.qualify(text)
    assert (score, label) == sentiment_fr(text)
    assert source == "lexicon"


def test_qualify_empty_text_short_circuits(monkeypatch):
    forbid_http(monkeypatch)
    qualifier = SentimentQualifier(api_key="test-key")
    assert qualifier.qualify("") == (0.0, "neutral", "lexicon")
    assert qualifier.qualify(None) == (0.0, "neutral", "lexicon")


def test_qualify_llm_success_and_cache(monkeypatch):
    calls = []

    def fake_post(url, headers=None, json=None, timeout=None):
        calls.append({"url": url, "headers": headers, "json": json})
        return FakeResponse(llm_payload(0.8, "positive"))

    monkeypatch.setattr(sentiment.requests, "post", fake_post)
    cache = FakeCache()
    qualifier = SentimentQualifier(api_key="test-key", cache=cache)
    assert qualifier.qualify("Un texte quelconque") == (0.8, "positive", "llm")
    assert len(calls) == 1
    assert calls[0]["headers"]["Authorization"] == "Bearer test-key"
    assert calls[0]["json"]["response_format"] == {"type": "json_object"}
    assert len(cache.store) == 1

    def fail(*args, **kwargs):
        raise AssertionError("cache should avoid HTTP")

    monkeypatch.setattr(sentiment.requests, "post", fail)
    assert qualifier.qualify("Un texte quelconque") == (0.8, "positive", "llm")


def test_qualify_llm_http_error_falls_back(monkeypatch):
    def fake_post(*args, **kwargs):
        return FakeResponse(status_code=500)

    monkeypatch.setattr(sentiment.requests, "post", fake_post)
    qualifier = SentimentQualifier(api_key="test-key")
    text = "Une fausse info et une crise dangereux"
    assert qualifier.qualify(text) == (*sentiment_fr(text), "lexicon")


def test_qualify_llm_connection_error_falls_back(monkeypatch):
    def fake_post(*args, **kwargs):
        raise requests.ConnectionError("network down")

    monkeypatch.setattr(sentiment.requests, "post", fake_post)
    qualifier = SentimentQualifier(api_key="test-key")
    text = "Bonjour"
    assert qualifier.qualify(text) == (*sentiment_fr(text), "lexicon")


def test_qualify_llm_invalid_payload_falls_back(monkeypatch):
    payloads = [
        {"choices": [{"message": {"content": "pas du json"}}]},
        llm_payload(5.0, "positive"),
        llm_payload(0.5, "excellent"),
        {"choices": []},
    ]
    responses = iter(FakeResponse(payload) for payload in payloads)
    monkeypatch.setattr(
        sentiment.requests, "post", lambda *args, **kwargs: next(responses)
    )
    qualifier = SentimentQualifier(api_key="test-key")
    text = "Bonjour"
    for _ in payloads:
        assert qualifier.qualify(text) == (*sentiment_fr(text), "lexicon")
