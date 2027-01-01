import json
import re
from pathlib import Path

SEEDS_PATH = Path(__file__).parent.parent / "seeds.json"
REQUIRED_FIELDS = {
    "handle", "name", "entity_type", "party", "role",
    "candidature_declaree", "source_url", "verifie_le",
}
ENTITY_TYPES = {"person", "organization"}
ROLE_VALUES = {"candidat", "campagne", "parti", "coalition", "media_seed", "impersonator", "non_official"}

IMPERSONATORS = {"manuelbompard.bsky.social", "philippepoutou.bsky.social", "ericzemmour.bsky.social"}
NON_OFFICIAL = {
    "ep2027.bsky.social",
    "rnationaloff.bsky.social",
    "lesrepublicains.bsky.social",
    "horizons.bsky.social",
    "brunoretailleau.bsky.social",
    "renaissance.bsky.social",
    "npa.bsky.social",
}


def load_seeds():
    return json.loads(SEEDS_PATH.read_text(encoding="utf-8"))


def test_seeds_structure():
    seeds = load_seeds()
    assert isinstance(seeds, list) and seeds
    for seed in seeds:
        assert REQUIRED_FIELDS <= set(seed), seed
        assert seed["entity_type"] in ENTITY_TYPES, seed
        assert seed["role"] in ROLE_VALUES, seed
        assert seed["handle"] and seed["name"] and seed["party"], seed


def test_seeds_handles_unique():
    handles = [seed["handle"] for seed in load_seeds()]
    assert len(handles) == len(set(handles))


def test_seeds_impersonators_marked():
    seeds = {seed["handle"]: seed for seed in load_seeds()}
    for handle in IMPERSONATORS:
        assert seeds[handle]["role"] == "impersonator"
        assert "impersonation" in seeds[handle]["note"]
    assert seeds["mbompard.bsky.social"]["role"] == "candidat"
    assert seeds["philippe-poutou.bsky.social"]["role"] == "candidat"
    assert seeds["eric-zemmour.bsky.social"]["role"] == "candidat"


def test_seeds_non_official_marked():
    seeds = {seed["handle"]: seed for seed in load_seeds()}
    for handle in NON_OFFICIAL:
        assert seeds[handle]["role"] == "non_official"


def test_seeds_linkedin_format():
    for seed in load_seeds():
        if "linkedin" in seed:
            url = seed["linkedin"]
            assert url.startswith("https://") and "linkedin.com/in/" in url, seed


def test_seeds_provenance_fields():
    for seed in load_seeds():
        assert isinstance(seed["candidature_declaree"], bool), seed
        assert seed["candidature_declaree"] == (seed["role"] == "candidat"), seed
        assert seed["source_url"].startswith("https://"), seed
        assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", seed["verifie_le"]), seed


def test_seeds_attal_party():
    seeds = {seed["handle"]: seed for seed in load_seeds()}
    assert seeds["gabriel-attal.bsky.social"]["party"] == "Renaissance"
