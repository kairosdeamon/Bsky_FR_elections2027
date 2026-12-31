import json
from pathlib import Path

SEEDS_PATH = Path(__file__).parent.parent / "seeds.json"
REQUIRED_FIELDS = {"handle", "name", "entity_type", "party", "role"}
ENTITY_TYPES = {"person", "organization"}


def load_seeds():
    return json.loads(SEEDS_PATH.read_text(encoding="utf-8"))


def test_seeds_structure():
    seeds = load_seeds()
    assert isinstance(seeds, list) and seeds
    for seed in seeds:
        assert REQUIRED_FIELDS <= set(seed), seed
        assert seed["entity_type"] in ENTITY_TYPES, seed
        assert seed["handle"] and seed["name"] and seed["party"] and seed["role"], seed


def test_seeds_handles_unique():
    handles = [seed["handle"] for seed in load_seeds()]
    assert len(handles) == len(set(handles))


def test_seeds_no_impersonation_prone_duplicates():
    handles = {seed["handle"] for seed in load_seeds()}
    assert "manuelbompard.bsky.social" not in handles
    assert "philippepoutou.bsky.social" not in handles
    assert "rnationaloff.bsky.social" not in handles
