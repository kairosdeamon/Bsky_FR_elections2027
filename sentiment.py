import hashlib
import json
import os

import requests

from analysis import sentiment_fr

API_URL = "https://api.mistral.ai/v1/chat/completions"
DEFAULT_MODEL = "mistral-small-latest"
CACHE_TTL_SECONDS = 24 * 3600
LABELS = {"positive", "negative", "neutral"}

SYSTEM_PROMPT = (
    "Tu qualifies le sentiment de posts publics français liés à l'élection "
    "présidentielle 2027. Réponds uniquement avec un objet JSON de la forme "
    '{"score": <float entre -1 et 1>, "label": <"positive"|"negative"|"neutral">}. '
    "score supérieur à 0 pour un sentiment positif, inférieur à 0 pour négatif, "
    "0 pour neutre."
)


class SentimentQualifier:
    def __init__(self, api_key=None, cache=None, model=None, timeout=20):
        self.api_key = api_key if api_key is not None else os.getenv("MISTRAL_API_KEY")
        self.cache = cache
        self.model = model or os.getenv("MISTRAL_MODEL") or DEFAULT_MODEL
        self.timeout = timeout

    def qualify(self, text):
        if not text:
            return 0.0, "neutral", "lexicon"
        if not self.api_key:
            score, label = sentiment_fr(text)
            return score, label, "lexicon"
        cache_key = "sentiment:llm:" + hashlib.sha256(text.encode("utf-8")).hexdigest()
        if self.cache is not None:
            cached = self.cache.get(cache_key)
            if cached:
                data = json.loads(cached)
                return data["score"], data["label"], "llm"
        result = self._call_llm(text)
        if result is None:
            score, label = sentiment_fr(text)
            return score, label, "lexicon"
        score, label = result
        if self.cache is not None:
            self.cache.setex(
                cache_key,
                CACHE_TTL_SECONDS,
                json.dumps({"score": score, "label": label}),
            )
        return score, label, "llm"

    def _call_llm(self, text):
        try:
            response = requests.post(
                API_URL,
                headers={
                    "Authorization": f"Bearer {self.api_key}",
                    "Content-Type": "application/json",
                },
                json={
                    "model": self.model,
                    "temperature": 0,
                    "response_format": {"type": "json_object"},
                    "messages": [
                        {"role": "system", "content": SYSTEM_PROMPT},
                        {"role": "user", "content": text},
                    ],
                },
                timeout=self.timeout,
            )
            response.raise_for_status()
            content = response.json()["choices"][0]["message"]["content"]
            data = json.loads(content)
            score = float(data["score"])
            label = str(data["label"])
            if not -1.0 <= score <= 1.0 or label not in LABELS:
                return None
            return round(score, 4), label
        except Exception:
            return None
